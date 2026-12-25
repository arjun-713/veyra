"""PandaSet semantic segmentation with the published ScaLR+ WaffleIron network.

The network (WaffleIron WI-48-768, distilled from DINOv2 and fine-tuned on
PandaSet's Pandar64) and its preprocessing follow valeoai/ScaLR, branch
``scalr_plus``, Copyright 2026 Valeo Comfort and Driving Assistance, Apache
License 2.0. This is a modified, inference-only implementation: tokens are kept
as ``(points, channels)`` and the 2D convolutions run only on the cells that reach
a point, which gives the same result. It loads the published checkpoint
unchanged.

The checkpoint was trained on the 49 labelled PandaSet scenes recorded north of
latitude 37.6. Accuracy on those scenes is not a held-out result; see
``HELD_OUT_SEQUENCES``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.spatial import cKDTree

from datasets.pandaset.convert import PANDAR64_ORIGIN_OFFSET_M

from .semantic_provider import SemanticResult

DEVICES = ("auto", "cpu", "mps", "cuda")
CLASS_NAMES = (
    "road",
    "traffic sign",
    "barrier",
    "pedestrian",
    "vegetation",
    "road marking",
    "sidewalk",
    "manmade",
    "traffic cone",
    "car",
    "motorcycle",
    "truck",
    "bus",
    "bicycle",
    "other vehicle",
    "ground",
    "driveway",
)
# Traffic cones have no Veyra class, so they stay unknown. The network's
# "manmade" merges buildings with other static objects, and its "truck"
# includes pickups; both follow the closest Veyra class.
CLASS_TO_VEYRA = np.array(
    [9, 19, 14, 6, 15, 9, 11, 13, 0, 1, 3, 4, 5, 2, 5, 12, 12], dtype=np.int32
)
# Labelled scenes the checkpoint never saw (the authors' validation split).
HELD_OUT_SEQUENCES = frozenset(
    [
        "080",
        "084",
        "088",
        "089",
        "090",
        "094",
        "095",
        "097",
        "098",
        "101",
        "102",
        "103",
        "105",
        "106",
        "109",
        "110",
        "112",
        "113",
        "115",
        "116",
        "117",
        "119",
        "120",
        "122",
        "123",
        "124",
        "158",
    ]
)

CHECKPOINT = "scalr-plus-panda64/ckpt_last.pth"


def installed_checkpoint() -> Path:
    """Where ``scripts/fetch_semantic_model.py`` puts the weights.

    The repository copy wins; otherwise the user's cache, the only writable
    place for a packaged app. The path may not exist.
    """
    local = Path(__file__).resolve().parents[2] / "data/cache/models" / CHECKPOINT
    cached = Path.home() / ".cache/veyra/models" / CHECKPOINT
    return local if local.is_file() else cached


INTENSITY_MEAN, INTENSITY_STD = 18.23640649, 25.86983417
# The network was trained 1.6 m above the published pose; Veyra's converted
# frames sit at the estimated beam origin instead.
Z_SHIFT_M = PANDAR64_ORIGIN_OFFSET_M - 1.6
# Points closer than this count as one. 0.1 m is what the network was trained
# with; more is faster and coarser (docs/perception-terrain-temporal.md).
POINT_SPACING_M = 0.1
POINT_SPACING_LIMITS_M = (0.05, 0.5)
NEIGHBOURS = 16
DEPTH = 48
CHUNK = 4096


@dataclass(frozen=True)
class Design:
    """One published WaffleIron: its size, input frame and classes."""

    channels: int
    class_to_veyra: tuple[int, ...]
    fov_min: tuple[float, float, float]
    fov_max: tuple[float, float, float]
    # (first axis, second axis, rows, columns) of each projection plane, cycled
    # over the layers.
    planes: tuple[tuple[int, int, int, int], ...]
    # Intensity becomes (value - mean) / std; heights move up by z_shift_m.
    intensity: tuple[float, float]
    z_shift_m: float
    # The first WaffleIrons used batch norms and ReLU, and none before the head.
    original: bool = False


SCALR_PLUS = Design(
    channels=768,
    class_to_veyra=tuple(int(value) for value in CLASS_TO_VEYRA),
    fov_min=(-128.0, -128.0, -8.0),
    fov_max=(128.0, 128.0, 8.0),
    planes=((0, 1, 512, 512), (0, 2, 512, 32), (1, 2, 512, 32)),
    intensity=(INTENSITY_MEAN, INTENSITY_STD),
    z_shift_m=Z_SHIFT_M,
)


# torch's generic indexing dominates the network's time on Apple GPUs. These two
# kernels do the same work 7-11 times faster (Apple M5).
_METAL = """
#include <metal_stdlib>
using namespace metal;
kernel void cell_mean(device half* out [[buffer(0)]],
                      device const half* tokens [[buffer(1)]],
                      device const int* order [[buffer(2)]],
                      device const int* start [[buffer(3)]],
                      constant uint& channels [[buffer(4)]],
                      uint2 at [[thread_position_in_grid]]) {
  float total = 0;
  for (int i = start[at.y]; i < start[at.y + 1]; ++i)
    total += tokens[uint(order[i]) * channels + at.x];
  out[at.y * channels + at.x] = half(total / float(start[at.y + 1] - start[at.y]));
}
kernel void stencil(device half* out [[buffer(0)]],
                    device const half* cells [[buffer(1)]],
                    device const int* near [[buffer(2)]],
                    device const half* weight [[buffer(3)]],
                    device const half* bias [[buffer(4)]],
                    constant uint& channels [[buffer(5)]],
                    constant int& count [[buffer(6)]],
                    uint2 at [[thread_position_in_grid]]) {
  float total = bias[at.x];
  for (uint k = 0; k < 9; ++k) {
    int cell = near[at.y * 9 + k];
    if (cell < count)
      total += float(cells[uint(cell) * channels + at.x]) * weight[at.x * 9 + k];
  }
  out[at.y * channels + at.x] = half(total);
}
"""


def sparse_plane(index: np.ndarray, rows: int, columns: int):
    """Describe two 3x3 convolutions on one plane by the cells that matter.

    Returns ``(cell of each point, points per cell, stencil1, stencil2)``. The
    second convolution is needed at occupied cells only, so the first is needed
    at those and their neighbours. Each stencil row lists the nine inputs of one
    output cell, row-major; an index one past the end stands for zero.
    """
    occupied, cell, count = np.unique(index, return_inverse=True, return_counts=True)
    row, column = np.divmod(occupied, columns)
    steps = np.array([(dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)])

    def around(row, column):
        near_row, near_column = (
            row[:, None] + steps[:, 0],
            column[:, None] + steps[:, 1],
        )
        inside = (near_row >= 0) & (near_row < rows)
        inside &= (near_column >= 0) & (near_column < columns)
        return np.where(inside, near_row * columns + near_column, -1)

    wanted = around(row, column)
    reached = np.unique(wanted[wanted >= 0])
    # Position of every cell among the occupied and the reached ones; the extra
    # last entry answers index -1.
    occupied_at = np.full(rows * columns + 1, len(occupied))
    occupied_at[occupied] = np.arange(len(occupied))
    reached_at = np.full(rows * columns + 1, len(reached))
    reached_at[reached] = np.arange(len(reached))
    stencil1 = occupied_at[around(*np.divmod(reached, columns))]
    return cell, count, stencil1, reached_at[wanted]


def prepare(
    points: np.ndarray,
    spacing_m: float = POINT_SPACING_M,
    design: Design = SCALR_PLUS,
):
    """Return ``(features, neighbours, planes, upsample)`` for sensor-frame XYZI.

    ``upsample`` gives, for every input point, the network point nearest to it.
    """
    xyz = points[:, :3].astype(np.float64)
    xyz[:, 2] += design.z_shift_m
    low, high = np.array(design.fov_min), np.array(design.fov_max)
    voxels = ((xyz - xyz.min(axis=0)) / spacing_m).astype(np.int64)
    # Sorts exactly as np.unique(axis=0) does, several times faster.
    span = voxels.max(axis=0) + 1
    keys = (voxels[:, 0] * span[1] + voxels[:, 1]) * span[2] + voxels[:, 2]
    _, kept = np.unique(keys, return_index=True)
    kept = kept[((xyz[kept] > low + 1e-4) & (xyz[kept] < high - 1e-4)).all(axis=1)]
    if len(kept) <= NEIGHBOURS:
        return None
    sites = xyz[kept]
    tree = cKDTree(sites)
    _, neighbours = tree.query(sites, k=NEIGHBOURS + 1, workers=-1)
    _, upsample = tree.query(xyz, k=1, workers=-1)
    intensity = (points[kept, 3] - design.intensity[0]) / design.intensity[1]
    features = np.column_stack([intensity, sites, np.linalg.norm(sites, axis=1)])
    planes = []
    for first, second, rows, columns in design.planes:
        axes = [first, second]
        cell = (high[axes] - low[axes]) / (rows, columns)
        index = ((sites[:, axes] - low[axes]) / cell).astype(np.int64)
        planes.append(sparse_plane(index[:, 0] * columns + index[:, 1], rows, columns))
    return features.astype(np.float32), neighbours[:, 1:], planes, upsample


def _build_network(torch, design: Design = SCALR_PLUS):
    nn = torch.nn
    channels = design.channels
    norm = nn.BatchNorm1d if design.original else nn.LayerNorm
    activate = nn.functional.relu if design.original else nn.functional.gelu

    class Block(nn.Module):
        """One spatial mix on a 2D plane followed by one channel mix."""

        metal = None  # the kernels above, when running on an Apple GPU

        def __init__(self) -> None:
            super().__init__()
            self.spatial_norm = norm(channels)
            self.conv1 = nn.Conv2d(channels, channels, 3, padding=1, groups=channels)
            self.conv2 = nn.Conv2d(channels, channels, 3, padding=1, groups=channels)
            self.spatial_scale = nn.Parameter(torch.empty(channels))
            self.channel_norm = norm(channels)
            self.linear1 = nn.Linear(channels, channels)
            self.linear2 = nn.Linear(channels, channels)
            self.channel_scale = nn.Parameter(torch.empty(channels))

        def cell_mean(self, tokens, plane):
            if self.metal is None:
                grid = tokens.new_zeros(plane.cells, channels)
                return grid.index_add_(0, plane.cell, tokens * plane.share)
            grid = tokens.new_empty(plane.cells, channels)
            self.metal.cell_mean(
                grid,
                tokens.contiguous(),
                plane.order,
                plane.start,
                channels,
                threads=(channels, plane.cells),
            )
            return grid

        def convolve(self, conv, values, stencil):
            if self.metal is not None:
                result = values.new_empty(len(stencil), channels)
                self.metal.stencil(
                    result,
                    values,
                    stencil,
                    conv.weight,
                    conv.bias,
                    channels,
                    len(values),
                    threads=(channels, len(stencil)),
                )
                return result
            values = nn.functional.pad(values, (0, 0, 0, 1))  # the zero cell
            weights = conv.weight.reshape(channels, 9)
            total = conv.bias.expand(len(stencil), channels)
            for step in range(9):
                near = values.index_select(0, stencil[:, step])
                total = total.addcmul(near, weights[:, step])
            return total

        def forward(self, tokens, plane):
            grid = self.cell_mean(self.spatial_norm(tokens), plane)
            grid = activate(self.convolve(self.conv1, grid, plane.stencil1))
            grid = self.convolve(self.conv2, grid, plane.stencil2)
            tokens = tokens + grid.index_select(0, plane.cell) * self.spatial_scale
            mixed = self.linear2(activate(self.linear1(self.channel_norm(tokens))))
            return tokens + mixed * self.channel_scale

    class WaffleIron(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.input_norm = nn.BatchNorm1d(5)
            self.point = nn.Linear(5, channels)
            self.neighbour_norm1 = nn.BatchNorm1d(5)
            self.neighbour1 = nn.Linear(5, channels, bias=False)
            self.neighbour_norm2 = nn.BatchNorm1d(channels)
            self.neighbour2 = nn.Linear(channels, channels, bias=False)
            self.merge = nn.Linear(2 * channels, channels)
            self.blocks = nn.ModuleList(Block() for _ in range(DEPTH))
            self.head_norm = (
                nn.Identity() if design.original else nn.BatchNorm1d(channels)
            )
            self.head = nn.Linear(channels, len(design.class_to_veyra))

        def neighbourhood(self, offsets):
            flat = self.neighbour_norm1(offsets.flatten(0, 1))
            around = self.neighbour1(flat.to(self.point.weight.dtype))
            around = self.neighbour2(self.neighbour_norm2(around).relu_())
            return around.reshape(len(offsets), NEIGHBOURS, channels).amax(1)

        def forward(self, features, neighbours, planes):
            features = self.input_norm(features)
            # In chunks: all neighbourhoods at once would need several gigabytes.
            around = torch.cat(
                [
                    self.neighbourhood(features[near] - own[:, None])
                    for near, own in zip(
                        neighbours.split(CHUNK), features.split(CHUNK), strict=True
                    )
                ]
            )
            features = features.to(self.point.weight.dtype)
            tokens = self.merge(torch.cat((self.point(features), around), 1))
            for depth, block in enumerate(self.blocks):
                tokens = block(tokens, planes[depth % len(planes)])
            return self.head(self.head_norm(tokens))

    return WaffleIron()


def convert_state(published: dict) -> dict:
    """Rename the published tensors to this module's layout."""
    names = {
        "embed.norm": "input_norm",
        "embed.conv1": "point",
        "embed.conv2.0": "neighbour_norm1",
        "embed.conv2.1": "neighbour1",
        "embed.conv2.2": "neighbour_norm2",
        "embed.conv2.4": "neighbour2",
        "embed.final": "merge",
        "classif.0": "head_norm",
        "classif.1": "head",
        "classif": "head",
    }
    for depth in range(DEPTH):
        spatial, channel = (
            f"waffleiron.{kind}_mix.{depth}" for kind in ("spatial", "channel")
        )
        block = f"blocks.{depth}"
        names |= {
            f"{spatial}.norm": f"{block}.spatial_norm",
            f"{spatial}.ffn.0": f"{block}.conv1",
            f"{spatial}.ffn.2": f"{block}.conv2",
            f"{channel}.norm": f"{block}.channel_norm",
            f"{channel}.mlp.0": f"{block}.linear1",
            f"{channel}.mlp.2": f"{block}.linear2",
            f"{spatial}.scale": f"{block}.spatial_scale",
            f"{channel}.scale": f"{block}.channel_scale",
        }
    converted = {}
    for key, tensor in published.items():
        module, field = key.removeprefix("module.").rsplit(".", 1)
        target = names[module]
        if target.endswith("_scale"):
            converted[target] = tensor.reshape(-1)
            continue
        # 1x1 convolutions are linear layers once tokens are (points, channels).
        if field == "weight" and tensor.ndim > 2 and "conv" not in target:
            tensor = tensor.flatten(1)
        converted[f"{target}.{field}"] = tensor
    return converted


class WaffleIronSemanticProvider:
    """Run the published ScaLR+ Pandar64 weights on torch."""

    supported_datasets = frozenset({"pandaset"})

    def __init__(
        self,
        checkpoint_path: str | Path,
        *,
        device: str = "auto",
        point_spacing_m: float = POINT_SPACING_M,
        design: Design = SCALR_PLUS,
    ) -> None:
        try:
            import torch
        except ImportError as error:
            raise ValueError(
                "WaffleIron needs torch; install requirements-model.txt"
            ) from error
        if device not in DEVICES:
            raise ValueError(f"device must be one of {', '.join(DEVICES)}")
        low, high = POINT_SPACING_LIMITS_M
        if (
            isinstance(point_spacing_m, bool)
            or not isinstance(point_spacing_m, (int, float))
            or not low <= point_spacing_m <= high
        ):
            raise ValueError(f"point_spacing_m must be between {low} and {high}")
        self.point_spacing_m = float(point_spacing_m)
        self.checkpoint_path = Path(checkpoint_path)
        if not self.checkpoint_path.is_file():
            raise ValueError(
                f"WaffleIron checkpoint does not exist: {self.checkpoint_path}"
            )
        available = {
            "cuda": torch.cuda.is_available(),
            "mps": torch.backends.mps.is_available(),
            "cpu": True,
        }
        self.requested_device = device
        self.device_fallback_reason: str | None = None
        if device == "auto":
            device = next(name for name, usable in available.items() if usable)
            if device == "cpu":
                self.device_fallback_reason = "auto: no GPU backend; running on cpu"
        elif not available[device]:
            raise ValueError(f"device {device!r} is not available on this host")
        self.design = design
        network = _build_network(torch, design)
        try:
            payload = torch.load(
                self.checkpoint_path, map_location="cpu", weights_only=True
            )
            network.load_state_dict(convert_state(payload["net"]), strict=True)
        except Exception as error:
            raise ValueError(f"incompatible WaffleIron checkpoint: {error}") from error
        # Half precision on GPUs: about twice as fast at the same accuracy.
        self._dtype = torch.float32 if device == "cpu" else torch.float16
        self._torch, self._device = torch, device
        self._network = network.eval().to(device=device, dtype=self._dtype)
        # Coordinates need full precision: half rounds 50 m to steps of 3 cm.
        self._network.input_norm.float()
        self._network.neighbour_norm1.float()
        if device == "mps":
            metal = torch.mps.compile_shader(_METAL)
            for block in self._network.blocks:
                block.metal = metal

    @property
    def execution_device(self) -> str:
        return self._device

    def _tensor(self, array, dtype):
        # Convert before moving: Apple GPUs have no 64-bit floats.
        return self._torch.as_tensor(array).to(dtype).to(self._device)

    def infer_raw(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return the network's own class index (-1: none) and its confidence."""
        points = np.asarray(points, dtype=np.float32)
        if points.ndim != 2 or points.shape[1] != 4 or not np.isfinite(points).all():
            raise ValueError("WaffleIron needs finite sensor-frame XYZI (N, 4)")
        prepared = (
            prepare(points, self.point_spacing_m, self.design) if len(points) else None
        )
        if prepared is None:
            return np.full(len(points), -1, np.int64), np.zeros(len(points), np.float32)
        features, neighbours, planes, upsample = prepared
        torch = self._torch
        on_device = []
        for cell, count, stencil1, stencil2 in planes:
            share = (1.0 / count[cell]).astype(np.float32)[:, None]
            start = np.concatenate([[0], np.cumsum(count)])
            on_device.append(
                SimpleNamespace(
                    cells=len(count),
                    cell=self._tensor(cell, torch.int32),
                    share=self._tensor(share, self._dtype),
                    order=self._tensor(np.argsort(cell, kind="stable"), torch.int32),
                    start=self._tensor(start, torch.int32),
                    stencil1=self._tensor(stencil1, torch.int32),
                    stencil2=self._tensor(stencil2, torch.int32),
                )
            )
        with torch.inference_mode():
            logits = self._network(
                self._tensor(features, torch.float32),
                self._tensor(neighbours, torch.int64),
                on_device,
            )
            confidence, best = logits.float().softmax(1).max(1)
            best, confidence = best.cpu().numpy(), confidence.cpu().numpy()
        if not np.isfinite(confidence).all():
            raise RuntimeError("WaffleIron produced non-finite scores")
        return best[upsample], confidence[upsample]

    def infer(
        self, points: np.ndarray, labels: np.ndarray | None = None
    ) -> SemanticResult:
        del labels
        best, confidence = self.infer_raw(points)
        classes = np.where(best >= 0, np.array(self.design.class_to_veyra)[best], 0)
        return SemanticResult(classes, np.clip(confidence, 0.0, 1.0), "model")


__all__ = [
    "CLASS_NAMES",
    "CLASS_TO_VEYRA",
    "HELD_OUT_SEQUENCES",
    "SCALR_PLUS",
    "Design",
    "WaffleIronSemanticProvider",
    "convert_state",
    "installed_checkpoint",
    "prepare",
]
