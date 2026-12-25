"""Compare segmentation networks on the same PandaSet scans, accuracy and time.

Run from the repository root, after fetching each ``configs/*-model.json`` with
``scripts/fetch_semantic_model.py``::

    python -m scripts.compare_segmentation --sequences 090 097

The networks were trained on different datasets with different class lists, so
all are scored in seven classes that every one of them can express. Driveways,
traffic cones and unlabelled points are left out: the lists disagree on them.
Scenes 090 and 097 were unseen by every network. The published PandaSet network
was trained on other scenes from the same LiDAR; the others never saw it.

Networks take turns on each scan, so a warm or busy computer affects all alike.
"""

from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path
from time import perf_counter

import numpy as np

from datasets.pandaset.convert import SELF_RETURN_RADIUS_M
from perception.semantic.salsanext import SalsaNextSemanticProvider
from perception.semantic.waffleiron import (
    HELD_OUT_SEQUENCES,
    SCALR_PLUS,
    Design,
    WaffleIronSemanticProvider,
)

CLASSES = {
    # name: (PandaSet label IDs, Veyra class IDs)
    "road": ((7, 8, 9, 10), (9, 10)),
    "other ground": ((6, 11), (11, 12, 17)),
    "vehicle": ((13, 14, 15, 16, 17, 19, 20, 21, 22, 23, 27, 28, 29), (1, 4, 5)),
    "person": ((30, 31), (6,)),
    "two-wheeler": ((18, 26), (2, 3, 7, 8)),
    "structure": ((35, 36, 38, 39, 41, 42), (13, 14, 18, 19)),
    "vegetation": ((5,), (15, 16)),
}
NAMES = tuple(CLASSES)
GROUND, OBSTACLES = (0, 1), (2, 3, 4, 5, 6)
TRUTH = np.full(256, -1)
PREDICTED = np.full(20, len(NAMES))  # the extra column: no usable class
for _index, (_raw, _veyra) in enumerate(CLASSES.values()):
    TRUTH[list(_raw)] = _index
    PREDICTED[list(_veyra)] = _index
RANGES = ((0, 10), (10, 30), (30, 50), (50, 100))

# Laser intensity on scenes 011, 021 and 039 (mean, deviation), and the height
# of their road below the LiDAR. The other networks expect their own sensor's.
PANDASET_INTENSITY = (17.2, 27.6)
PANDASET_ROAD_M = -1.84


def intensity_like(mean: float, std: float) -> tuple[float, float]:
    """Shift and scale that give PandaSet intensity this mean and deviation."""
    scale = PANDASET_INTENSITY[1] / std
    return PANDASET_INTENSITY[0] - mean * scale, scale


# The grids are the authors' configs/WaffleIron-48-*.yaml. Matching PandaSet's
# intensity to the statistics stored in the checkpoint, or leaving it as it is,
# was decided on scenes 011, 021 and 039: matching helped the KITTI networks only.
KITTI = Design(
    channels=256,
    class_to_veyra=tuple(range(1, 20)),
    fov_min=(-50.0, -50.0, -3.0),
    fov_max=(50.0, 50.0, 2.0),
    planes=((0, 1, 250, 250), (0, 2, 250, 12), (1, 2, 250, 12)),
    intensity=intensity_like(0.291, 0.155),
    z_shift_m=-1.73 - PANDASET_ROAD_M,
    original=True,
)
NUSCENES = Design(
    channels=384,
    class_to_veyra=(14, 2, 5, 1, 5, 3, 6, 0, 5, 4, 9, 12, 11, 17, 13, 15),
    fov_min=(-50.0, -50.0, -5.0),
    fov_max=(50.0, 50.0, 5.0),
    planes=((0, 1, 166, 166), (0, 2, 166, 16), (1, 2, 166, 16)),
    intensity=(0.0, 1.0),
    z_shift_m=0.0,
    original=True,
)


class SalsaNext:
    """SalsaNext on the CPU, with intensity brought to its training range."""

    def __init__(self, path: Path) -> None:
        self.provider = SalsaNextSemanticProvider(path, threads=8)

    @property
    def execution_device(self) -> str:
        return "cpu"

    def infer(self, points: np.ndarray):
        shift, scale = intensity_like(0.21, 0.16)
        points = points.copy()
        points[:, 3] = np.clip((points[:, 3] - shift) / scale, 0, 1)
        return self.provider.infer(points)


def waffleiron(path: str, design: Design, spacing_m: float = 0.1):
    return lambda models, device: WaffleIronSemanticProvider(
        models / path, device=device, point_spacing_m=spacing_m, design=design
    )


NETWORKS = {
    # name: (millions of parameters, training data, factory)
    "salsanext": (
        6.7,
        "SemanticKITTI",
        lambda models, _: SalsaNext(models / "salsanext-onnx-float/salsanext.onnx"),
    ),
    "waffleiron-256": (
        6.8,
        "SemanticKITTI",
        waffleiron("waffleiron-kitti/ckpt_last.pth", KITTI),
    ),
    "waffleiron-384": (
        15.1,
        "nuScenes",
        waffleiron("waffleiron-nuscenes/ckpt_last.pth", NUSCENES),
    ),
    "scalr-768-0.2m": (
        59.5,
        "PandaSet",
        waffleiron("scalr-plus-panda64/ckpt_last.pth", SCALR_PLUS, 0.2),
    ),
    "scalr-768": (
        59.5,
        "PandaSet",
        waffleiron("scalr-plus-panda64/ckpt_last.pth", SCALR_PLUS),
    ),
}


def score(counts: np.ndarray) -> dict:
    """Scores of a ``[truth, prediction]`` count matrix."""
    size = len(NAMES)
    hits, truth = counts[:, :size].diagonal(), counts.sum(axis=1)
    union = truth + counts[:, :size].sum(axis=0) - hits
    present = np.flatnonzero(truth)

    def share(rows, columns):
        total = counts[list(rows)].sum()
        part = counts[np.ix_(list(rows), list(columns))].sum()
        return round(float(part / total), 4) if total else None

    iou = {NAMES[i]: round(float(hits[i] / union[i]), 4) for i in present}
    return {
        "points": int(truth.sum()),
        "accuracy": round(float(hits.sum() / max(truth.sum(), 1)), 4),
        "mean_iou": round(float(np.mean(list(iou.values()))), 4) if iou else None,
        "iou": iou,
        "found": {NAMES[i]: round(float(hits[i] / truth[i]), 4) for i in present},
        # The two mistakes that matter to a vehicle.
        "obstacle_called_ground": share(OBSTACLES, GROUND),
        "ground_called_obstacle": share(GROUND, OBSTACLES),
        "no_class": share(range(size), [size]),
    }


def compare(root: Path, models: Path, sequences, names, stride: int, device: str):
    networks = {name: NETWORKS[name][2](models, device) for name in names}
    size = len(NAMES)
    counts = {
        (name, sequence): np.zeros((len(RANGES), size, size + 1), np.int64)
        for name in names
        for sequence in sequences
    }
    seconds = {name: [] for name in names}
    turn = 0
    for sequence in sequences:
        for path in sorted((root / sequence).glob("*.xyzi.npy"))[::stride]:
            points = np.load(path)
            raw = np.load(path.with_name(path.name.replace(".xyzi.", ".labels.")))
            distance = np.hypot(points[:, 0], points[:, 1])
            kept = (distance >= SELF_RETURN_RADIUS_M) & (distance < RANGES[-1][1])
            points, distance, truth = points[kept], distance[kept], TRUTH[raw[kept]]
            band = np.digitize(distance, [low for low, _ in RANGES]) - 1
            scored = truth >= 0
            if not turn:  # the first call compiles GPU kernels
                for network in networks.values():
                    network.infer(points)
            for name in names[turn % len(names) :] + names[: turn % len(names)]:
                started = perf_counter()
                result = networks[name].infer(points)
                seconds[name].append(perf_counter() - started)
                predicted = PREDICTED[result.semantic_class]
                np.add.at(
                    counts[name, sequence],
                    (band[scored], truth[scored], predicted[scored]),
                    1,
                )
            turn += 1
    report = {
        "host": platform.platform(),
        "scans": turn,
        "sequences": {s: s in HELD_OUT_SEQUENCES for s in sequences},
        "networks": {},
    }
    for name in names:
        every = sum(counts[name, sequence] for sequence in sequences)
        p50, p95 = np.percentile(seconds[name], [50, 95])
        report["networks"][name] = {
            "parameters_millions": NETWORKS[name][0],
            "trained_on": NETWORKS[name][1],
            "device": networks[name].execution_device,
            "seconds_p50": round(float(p50), 3),
            "seconds_p95": round(float(p95), 3),
            "overall": score(every.sum(axis=0)),
            "within_50_m": score(every[:3].sum(axis=0)),
            "by_range_m": {
                f"{low}-{high}": score(every[i]) for i, (low, high) in enumerate(RANGES)
            },
            "by_sequence": {s: score(counts[name, s].sum(axis=0)) for s in sequences},
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--sequences", nargs="+", required=True)
    parser.add_argument("--networks", nargs="+", choices=NETWORKS, default=[*NETWORKS])
    parser.add_argument("--root", type=Path, default=Path("data/raw/pandaset/veyra"))
    parser.add_argument("--models", type=Path, default=Path("data/cache/models"))
    parser.add_argument("--stride", type=int, default=4, help="score every Nth scan")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = compare(
        args.root, args.models, args.sequences, args.networks, args.stride, args.device
    )
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"{'network':16}{'size':>7}{'p50 s':>8}{'correct':>9}{'mIoU':>7}  IoU by class"
    )
    for name, row in report["networks"].items():
        overall = row["overall"]
        by_class = " ".join(f"{k} {v:.2f}" for k, v in overall["iou"].items())
        print(
            f"{name:16}{row['parameters_millions']:6.1f}M{row['seconds_p50']:8.2f}"
            f"{overall['accuracy']:9.1%}{overall['mean_iou']:7.3f}  {by_class}"
        )


if __name__ == "__main__":
    main()
