"""PandaSet network: preprocessing, sparse convolutions, wiring and fetching."""

import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from perception.pipeline import PerceptionConfigurationError, PerceptionPipeline
from perception.semantic import waffleiron
from runtime.datasets import neural_status
from scripts.fetch_semantic_model import fetch
from scripts.measure_pandaset import RAW_TO_NETWORK, summarize

try:
    import torch
except ImportError:
    torch = None

REPO = Path(__file__).resolve().parents[1]
CHECKPOINT = REPO / "data/cache/models/scalr-plus-panda64/ckpt_last.pth"
SCENE = REPO / "data/raw/pandaset/veyra/090"


def scan(count=4000, seed=0):
    rng = np.random.default_rng(seed)
    xyz = rng.uniform((-20, -20, -2), (20, 20, 2), (count, 3))
    return np.column_stack([xyz, rng.uniform(0, 255, count)]).astype(np.float32)


class PreprocessingTests(unittest.TestCase):
    def test_features_are_normalised_in_the_training_frame(self):
        points = scan()
        features, neighbours, planes, upsample = waffleiron.prepare(points)
        self.assertEqual(neighbours.shape, (len(features), waffleiron.NEIGHBOURS))
        self.assertEqual(len(upsample), len(points))
        self.assertEqual([len(cell) for cell, *_ in planes], [len(features)] * 3)
        # A point far from the others is its own nearest network point.
        lone = np.vstack([points, [[60, 60, 1, 100]]]).astype(np.float32)
        features, _, _, upsample = waffleiron.prepare(lone)
        expected = [(100 - 18.23640649) / 25.86983417, 60, 60, 1 + waffleiron.Z_SHIFT_M]
        np.testing.assert_allclose(features[upsample[-1]][:4], expected, rtol=1e-5)

    def test_one_point_is_kept_per_voxel(self):
        points = scan(500)
        doubled = np.vstack([points, points])
        self.assertEqual(
            len(waffleiron.prepare(doubled)[0]), len(waffleiron.prepare(points)[0])
        )

    def test_wider_spacing_leaves_fewer_points_and_still_labels_all(self):
        points = scan()
        fine, coarse = (waffleiron.prepare(points, spacing) for spacing in (0.1, 2.0))
        self.assertLess(len(coarse[0]), len(fine[0]))
        self.assertEqual(len(coarse[3]), len(points))

    def test_too_few_points_are_unusable(self):
        self.assertIsNone(waffleiron.prepare(scan(5)))

    @unittest.skipIf(torch is None, "torch is optional")
    def test_sparse_plane_equals_two_dense_convolutions(self):
        rows, columns = 9, 7
        rng = np.random.default_rng(1)
        # Includes the corners, where the dense convolution pads with zeros.
        index = np.concatenate([[0, rows * columns - 1], rng.integers(0, 63, 12)])
        values = rng.normal(size=len(index))
        first, second = rng.normal(size=(2, 9))
        cell, count, stencil1, stencil2 = waffleiron.sparse_plane(index, rows, columns)
        grid = np.append(np.bincount(cell, values) / count, 0.0)
        middle = np.append(np.tanh(grid[stencil1] @ first + 0.3), 0.0)
        sparse = (middle[stencil2] @ second)[cell]

        dense = np.zeros(rows * columns)
        dense[np.unique(index)] = grid[:-1]

        def convolve(image, kernel):
            return torch.nn.functional.conv2d(
                torch.as_tensor(image).reshape(1, 1, rows, columns),
                torch.as_tensor(kernel).reshape(1, 1, 3, 3),
                padding=1,
            ).numpy()

        middle = np.tanh(convolve(dense, first) + 0.3)
        expected = convolve(middle, second).reshape(-1)[index]
        np.testing.assert_allclose(sparse, expected, atol=1e-12)


class WiringTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "semantic": {"mode": "waffleiron"},
            "ground": {"enabled": False},
            "terrain": {"enabled": False},
            "temporal": {"enabled": False},
        }

    def test_missing_model_fails_closed_and_says_how_to_install_it(self):
        config = {
            **self.config,
            "semantic": {"mode": "waffleiron", "checkpoint": "/nonexistent.pth"},
        }
        with self.assertRaisesRegex(
            PerceptionConfigurationError, "fetch_semantic_model"
        ):
            PerceptionPipeline.from_config(config)

    def test_other_datasets_are_refused(self):
        provider = mock.Mock(
            supported_datasets=waffleiron.WaffleIronSemanticProvider.supported_datasets,
            checkpoint_path=Path("ckpt_last.pth"),
        )
        with mock.patch.object(
            PerceptionPipeline, "_waffleiron_provider", return_value=provider
        ):
            pipeline = PerceptionPipeline.from_config(self.config)
        frame = mock.Mock(dataset="semantickitti")
        with self.assertRaisesRegex(PerceptionConfigurationError, "only pandaset"):
            pipeline.process(frame)
        provider.infer.assert_not_called()

    def test_availability_is_reported_with_the_reason_before_opening(self):
        self.assertIn("PandaSet", neural_status("semanticposs")["reason"])
        with mock.patch("importlib.util.find_spec", return_value=None):
            self.assertIn("PyTorch", neural_status("pandaset")["reason"])
        missing = Path("/nonexistent/model.pth")
        with (
            mock.patch("importlib.util.find_spec", return_value=object()),
            mock.patch.object(waffleiron, "installed_checkpoint", return_value=missing),
        ):
            status = neural_status("pandaset")
            self.assertFalse(status["available"])
            self.assertIn("fetch_semantic_model.py", status["reason"])
        with (
            mock.patch("importlib.util.find_spec", return_value=object()),
            mock.patch.object(
                waffleiron, "installed_checkpoint", return_value=Path(__file__)
            ),
        ):
            status = neural_status("pandaset")
        self.assertTrue(status["available"])
        self.assertIn("097", status["unseen"])

    def test_every_network_class_maps_to_a_veyra_class_or_unknown(self):
        self.assertEqual(len(waffleiron.CLASS_TO_VEYRA), len(waffleiron.CLASS_NAMES))
        unknown = np.flatnonzero(waffleiron.CLASS_TO_VEYRA == 0)
        self.assertEqual([waffleiron.CLASS_NAMES[i] for i in unknown], ["traffic cone"])
        self.assertEqual(set(RAW_TO_NETWORK), set(range(-1, 17)))

    def test_summary_scores_missing_predictions_as_errors(self):
        # Two classes; the third column holds points without a prediction.
        result = summarize(np.array([[6, 2, 2], [0, 10, 0]]), ("a", "b"))
        self.assertEqual(result["accuracy"], 0.8)
        self.assertEqual(result["iou"], {"a": 0.6, "b": 0.8333})

    def test_tar_models_are_checked_and_installed_under_their_own_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "model.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                member = tarfile.TarInfo("logs/deep/ckpt.pth")
                member.size = 7
                tar.addfile(member, io.BytesIO(b"weights"))
            manifest = {
                "url": archive.as_uri(),
                "size_bytes": archive.stat().st_size,
                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                "model": "net/ckpt.pth",
                "files": {"net/ckpt.pth": hashlib.sha256(b"weights").hexdigest()},
                "members": {"net/ckpt.pth": "logs/deep/ckpt.pth"},
            }
            path = root / "manifest.json"
            path.write_text(json.dumps(manifest))
            installed = fetch(root / "out", path)
            self.assertEqual(installed, root / "out/net/ckpt.pth")
            self.assertEqual(installed.read_bytes(), b"weights")


@unittest.skipUnless(
    torch is not None and CHECKPOINT.is_file() and SCENE.is_dir(),
    "needs torch, the published checkpoint and PandaSet scene 090",
)
class PublishedCheckpointTests(unittest.TestCase):
    def test_unseen_frame_is_segmented_correctly(self):
        points = np.load(SCENE / "40.xyzi.npy")
        truth = RAW_TO_NETWORK[np.load(SCENE / "40.labels.npy")]
        near = np.hypot(points[:, 0], points[:, 1])
        kept = (near > 2) & (near < 20)
        provider = waffleiron.WaffleIronSemanticProvider(CHECKPOINT)
        best, confidence = provider.infer_raw(points[kept])
        scored = truth[kept] >= 0
        self.assertGreater(np.mean(best[scored] == truth[kept][scored]), 0.85)
        self.assertTrue(np.all((confidence > 0) & (confidence <= 1.001)))

    def test_half_precision_keeps_distant_coordinates(self):
        provider = waffleiron.WaffleIronSemanticProvider(CHECKPOINT)
        if provider.execution_device == "cpu":
            self.skipTest("the CPU runs in full precision")
        points = np.load(SCENE / "40.xyzi.npy")
        far = np.hypot(points[:, 0], points[:, 1]) > 40
        half, _ = provider.infer_raw(points[far])
        exact = waffleiron.WaffleIronSemanticProvider(CHECKPOINT, device="cpu")
        full, _ = exact.infer_raw(points[far])
        self.assertGreater(np.mean(half == full), 0.995)


if __name__ == "__main__":
    unittest.main()
