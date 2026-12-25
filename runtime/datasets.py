"""Read-only dataset discovery through existing adapters."""

from pathlib import Path

from .computer import describe as describe_computer


def open_adapter(dataset, root):
    from datasets.generic import ManifestDataset
    from datasets.rellis import Rellis3DDataset
    from datasets.semantickitti import SemanticKITTIDataset
    from datasets.semanticposs import SemanticPOSSDataset

    adapters = {
        "generic": ManifestDataset,
        "rellis3d": Rellis3DDataset,
        "semanticposs": SemanticPOSSDataset,
        "semantickitti": SemanticKITTIDataset,
    }
    if dataset not in adapters:
        raise ValueError("unsupported dataset")
    return adapters[dataset](root)


def neural_status(name):
    """Whether the bundled segmentation network can run on this recording.

    The interface asks before offering the network, so a missing package or
    model file is explained up front instead of failing after "open".
    """
    from importlib.util import find_spec

    from perception.semantic.waffleiron import HELD_OUT_SEQUENCES, installed_checkpoint

    if name != "pandaset":
        reason = "Only works with PandaSet's LiDAR"
    elif find_spec("torch") is None:
        reason = "PyTorch is not included in this build"
    elif not installed_checkpoint().is_file():
        reason = "Not downloaded: run scripts/fetch_semantic_model.py"
    else:
        return {
            "available": True,
            "reason": None,
            # Scenes outside the network's training data: the fair test of it.
            "unseen": sorted(HELD_OUT_SEQUENCES),
        }
    return {"available": False, "reason": reason}


def inspect_dataset(root, dataset=None):
    root = Path(root).expanduser().resolve()
    if dataset in (None, "auto"):
        nested = sorted(path.parent for path in root.glob("*/manifest.json"))
        if (root / "manifest.json").is_file():
            dataset = "generic"
        elif len(nested) == 1:
            # The folder above a converted dataset, e.g. pandaset/{raw,veyra}.
            root, dataset = nested[0], "generic"
        elif any(root.glob("*/vel_cloud_node_kitti_bin")):
            dataset = "rellis3d"
        else:
            # KITTI and POSS share a layout; require explicit taxonomy selection.
            shared = any(root.glob("*/velodyne")) or any(
                root.glob("sequences/*/velodyne")
            )
            return {
                "root": str(root),
                "dataset": None,
                "status": "partial",
                "sequences": [],
                "candidates": ["semanticposs", "semantickitti"] if shared else [],
                "diagnostics": [
                    "Could not identify the format. Choose it explicitly: SemanticPOSS and SemanticKITTI share a layout, and other data needs a manifest.json."
                ],
            }
    result = {
        "root": str(root),
        "dataset": dataset,
        "status": "invalid",
        "sequences": [],
        "diagnostics": [],
        "name": dataset,
    }
    try:
        adapter = open_adapter(dataset, root)
        for sequence in adapter.list_sequences():
            refs = adapter.list_frames(sequence)
            labels = sum(
                ref.label_path is not None and ref.label_path.is_file() for ref in refs
            )
            missing = sum(not ref.scan_path.is_file() for ref in refs)
            if missing:
                result["diagnostics"].append(f"{sequence}: {missing} missing scans")
            pose = timestamp = None
            if refs:
                try:
                    frame = adapter.load_frame(sequence, refs[0].frame_id)
                    result["name"] = frame.dataset
                    pose = frame.provenance.coordinate_frame == "world"
                    timestamp = frame.timestamp is not None
                except (ValueError, OSError) as error:
                    result["diagnostics"].append(f"{sequence}: {error}")
            result["sequences"].append(
                {
                    "id": sequence,
                    "frames": len(refs),
                    "labels": labels,
                    "poses": pose,
                    "timestamps": timestamp,
                }
            )
        if any(sequence["frames"] for sequence in result["sequences"]):
            result["status"] = (
                "partial"
                if result["diagnostics"]
                or any(
                    s["labels"] < s["frames"] or not s["poses"] or not s["timestamps"]
                    for s in result["sequences"]
                )
                else "valid"
            )
        else:
            result["diagnostics"].append("No supported frames found")
    except (ValueError, OSError, KeyError) as error:
        result["diagnostics"].append(str(error))
    result["neural"] = neural_status(result["name"])
    result["computer"] = describe_computer()
    return result
