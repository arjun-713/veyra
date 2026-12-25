"""Score segmentation and motion on converted PandaSet scenes.

Run from the repository root::

    python scripts/measure_pandaset.py semantics --sequences 090 097
    python scripts/measure_pandaset.py motion --sequences 011 021 039

``semantics`` scores the WaffleIron network against PandaSet's point labels, by
distance, in the network's own 17 classes (the authors' label mapping, for
comparison with their published figure) and in Veyra's classes. Only the
authors' validation scenes were unseen in training; the report says which are.

``motion`` scores the tracker against the annotated boxes. It uses dataset labels
as the semantic input, so it measures tracking alone.
"""

from __future__ import annotations

import argparse
import gzip
import json
import platform
import sys
from pathlib import Path
from time import perf_counter

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from datasets.common.taxonomy import PANDASET_LABELS, map_dataset_labels
from datasets.generic import ManifestDataset
from datasets.pandaset.convert import SELF_RETURN_RADIUS_M
from perception.semantic.waffleiron import (
    CLASS_NAMES,
    CLASS_TO_VEYRA,
    HELD_OUT_SEQUENCES,
    POINT_SPACING_M,
    WaffleIronSemanticProvider,
)

RANGES = ((0, 10), (10, 30), (30, 60), (60, 100))
VEYRA_CLASSES = 20
# Raw PandaSet ID -> network class index, as in the authors' loader. Everything
# else (noise, emergency vehicles, animals, ...) is ignored, as they do.
RAW_TO_NETWORK = np.full(256, -1)
for _index, _raw_ids in enumerate(
    (
        (7,),
        (36, 38),
        (35, 39),
        (30, 31),
        (5,),
        (8, 9, 10),
        (11,),
        (41, 42),
        (34, 37),
        (13,),
        (18,),
        (14, 15, 16),
        (23,),
        (26,),
        (17, 19, 20, 21, 27, 28, 29),
        (6,),
        (12,),
    )
):
    RAW_TO_NETWORK[list(_raw_ids)] = _index


def summarize(confusion: np.ndarray, names) -> dict:
    """Accuracy and IoU of a ``[truth, prediction]`` count matrix.

    The last column counts points that got no usable class. The mean covers
    classes present in the labels, so it depends on the scenes scored.
    """
    hits = confusion[:, : len(names)].diagonal()
    truth = confusion.sum(axis=1)
    union = truth + confusion[:, : len(names)].sum(axis=0) - hits
    present = np.flatnonzero(truth)
    iou = {names[i]: round(float(hits[i] / union[i]), 4) for i in present}
    return {
        "points": int(truth.sum()),
        "accuracy": round(float(hits.sum() / max(truth.sum(), 1)), 4),
        "mean_iou": round(float(np.mean(list(iou.values()))), 4) if iou else None,
        "iou": iou,
    }


def measure_semantics(
    root: Path, sequences, stride: int, checkpoint, device, spacing_m
) -> dict:
    provider = WaffleIronSemanticProvider(
        checkpoint, device=device, point_spacing_m=spacing_m
    )
    veyra_names = [str(i) for i in range(VEYRA_CLASSES)]
    totals: dict = {}
    seconds = []
    report: dict = {"sequences": {}}
    for sequence in sequences:
        folder = root / sequence
        frames = sorted(folder.glob("*.xyzi.npy"))[::stride]
        network = np.zeros((len(RANGES), 17, 18), np.int64)
        veyra = np.zeros((len(RANGES), VEYRA_CLASSES, VEYRA_CLASSES + 1), np.int64)
        for path in frames:
            points = np.load(path)
            raw = np.load(path.with_name(path.name.replace(".xyzi.", ".labels.")))
            distance = np.hypot(points[:, 0], points[:, 1])
            kept = (distance >= SELF_RETURN_RADIUS_M) & (distance < RANGES[-1][1])
            points, raw, distance = points[kept], raw[kept], distance[kept]
            started = perf_counter()
            best, _ = provider.infer_raw(points)
            seconds.append(perf_counter() - started)
            band = np.digitize(distance, [low for low, _ in RANGES]) - 1
            truth = RAW_TO_NETWORK[raw]
            scored = truth >= 0
            np.add.at(network, (band[scored], truth[scored], best[scored]), 1)
            truth = map_dataset_labels(raw, PANDASET_LABELS)
            predicted = np.where(best >= 0, CLASS_TO_VEYRA[best], 0)
            predicted[predicted == 0] = VEYRA_CLASSES
            scored = truth > 0
            np.add.at(veyra, (band[scored], truth[scored], predicted[scored]), 1)
        report["sequences"][sequence] = {
            "frames": len(frames),
            "unseen_in_training": sequence in HELD_OUT_SEQUENCES,
            "network_classes": summarize(network.sum(axis=0), CLASS_NAMES),
        }
        for name, counts in (("network", network), ("veyra", veyra)):
            totals[name] = totals.get(name, 0) + counts
    for name, names in (("network", CLASS_NAMES), ("veyra", veyra_names)):
        report[f"{name}_classes"] = {
            "overall": summarize(totals[name].sum(axis=0), names),
            "by_range_m": {
                f"{low}-{high}": summarize(totals[name][i], names)
                for i, (low, high) in enumerate(RANGES)
            },
        }
    # The first call compiles GPU kernels.
    p50, p95 = np.percentile(seconds[1:] or seconds, [50, 95])
    report["inference_seconds"] = {
        "device": provider.execution_device,
        "point_spacing_m": provider.point_spacing_m,
        "host": platform.platform(),
        "calls": len(seconds),
        "p50": round(float(p50), 3),
        "p95": round(float(p95), 3),
    }
    return report


def _inside(points: np.ndarray, box) -> np.ndarray:
    centre = (box["position.x"], box["position.y"], box["position.z"])
    offset = points - np.array(centre)
    cosine, sine = np.cos(box["yaw"]), np.sin(box["yaw"])
    along = offset[:, 0] * cosine + offset[:, 1] * sine
    across = offset[:, 1] * cosine - offset[:, 0] * sine
    return (
        (np.abs(along) <= box["dimensions.x"] / 2)
        & (np.abs(across) <= box["dimensions.y"] / 2)
        & (np.abs(offset[:, 2]) <= box["dimensions.z"] / 2)
    )


def measure_motion(root: Path, raw_root: Path, sequences, warmup: int) -> dict:
    import pandas as pd  # reads PandaSet's own annotation files

    from perception.temporal import TemporalTracker
    from runtime.config import DEFAULT_PIPELINE

    options = dict(DEFAULT_PIPELINE["temporal"])
    options.pop("enabled")
    report: dict = {"minimum_points_per_box": 10, "sequences": {}}
    for sequence in sequences:
        tracker = TemporalTracker(**options)
        # [truth moving, called moving] counts of boxes, for each kind.
        counts = {kind: np.zeros((2, 2), int) for kind in ("vehicle", "pedestrian")}
        boxes_dir = raw_root / sequence / "annotations" / "cuboids"
        for index, frame in enumerate(ManifestDataset(root).replay(sequence)):
            evidence = tracker.update(
                frame.points,
                frame.semantic_class,
                frame.pose.matrix,
                timestamp=float(frame.timestamp),
            )
            if index < warmup:
                continue
            with gzip.open(boxes_dir / f"{index:02d}.pkl.gz") as stream:
                boxes = pd.read_pickle(stream)
            tracked = np.isin(frame.semantic_class, range(1, 9))
            points = frame.points[tracked, :3].astype(np.float64)
            moving = np.asarray(evidence.state)[tracked] == "moving"
            for box in boxes[boxes["cuboids.sensor_id"] != 1].to_dict("records"):
                if box["label"].startswith("Pedestrian"):
                    kind = "pedestrian"
                    truth = box["attributes.pedestrian_behavior"] == "Walking"
                elif isinstance(box["attributes.object_motion"], str):
                    kind = "vehicle"
                    truth = box["attributes.object_motion"] == "Moving"
                else:
                    continue
                inside = _inside(points, box)
                if inside.sum() >= report["minimum_points_per_box"]:
                    called = moving[inside].mean() > 0.5
                    counts[kind][int(truth), int(called)] += 1
        report["sequences"][sequence] = {
            kind: {
                "moving_boxes": int(table[1].sum()),
                "still_boxes": int(table[0].sum()),
                "recall": round(table[1, 1] / max(table[1].sum(), 1), 4),
                "precision": round(table[1, 1] / max(table[:, 1].sum(), 1), 4),
                "still_called_moving": round(table[0, 1] / max(table[0].sum(), 1), 4),
            }
            for kind, table in counts.items()
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("task", choices=("semantics", "motion"))
    parser.add_argument("--sequences", nargs="+", required=True)
    parser.add_argument("--root", type=Path, default=Path("data/raw/pandaset/veyra"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw/pandaset/raw"))
    parser.add_argument("--stride", type=int, default=4, help="semantics: every Nth")
    parser.add_argument(
        "--warmup", type=int, default=12, help="motion: frames unscored"
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=Path("data/cache/models/scalr-plus-panda64/ckpt_last.pth"),
    )
    parser.add_argument("--device", default="auto")
    parser.add_argument(
        "--spacing",
        type=float,
        default=POINT_SPACING_M,
        help="semantics: metres below which points are merged",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.task == "semantics":
        report = measure_semantics(
            args.root,
            args.sequences,
            args.stride,
            args.checkpoint,
            args.device,
            args.spacing,
        )
    else:
        report = measure_motion(args.root, args.raw_root, args.sequences, args.warmup)
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
