"""Semantic provider regression suite."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np

from perception.semantic.cenet import (
    CENET_IMAGE_HEIGHT,
    CENET_IMAGE_WIDTH,
    CENET_YAW_COL_OFFSET,
    CENetSemanticProvider,
    render_cenet_image,
)
from perception.semantic.pandora import (
    GROUP_INDEX,
    GROUP_NAMES,
    GROUP_OF_NATIVE,
    PANDORA_BEAM_ELEVATIONS_DEG,
    PANDORA_IMAGE_HEIGHT,
    PANDORA_IMAGE_WIDTH,
    POSS_NATIVE_KNOWN_IDS,
    PandoraNativeSemanticProvider,
    extract_features,
    fold_to_native,
    mlp_predict_proba,
    native_to_group_ids,
    project_pandora_beams,
    project_pandora_scan,
)
from perception.semantic.salsanext import (
    _FOV_DOWN_DEGREES,
    _FOV_UP_DEGREES,
    _IMAGE_HEIGHT,
    _IMAGE_WIDTH,
    _LEARNING_CLASSES,
    SalsaNextSemanticProvider,
    model_contract,
    project_scan,
    unproject_scores,
)
from perception.semantic.semantic_provider import (
    GroundTruthSemanticProvider,
    OnnxSemanticProvider,
    SemanticProviderConfigurationError,
    SemanticResult,
)
from scripts import measure_cenet_poss

# Semantic provider


class SemanticProviderTests(unittest.TestCase):
    def test_dataset_specific_providers_declare_supported_sources(self):
        for provider, supported in (
            (CENetSemanticProvider, "semanticposs"),
            (PandoraNativeSemanticProvider, "semanticposs"),
            (SalsaNextSemanticProvider, "semantickitti"),
        ):
            with self.subTest(provider=provider.__name__):
                self.assertEqual(provider.supported_datasets, frozenset({supported}))

    def test_onnx_reports_verified_session_providers(self):
        provider = OnnxSemanticProvider.__new__(OnnxSemanticProvider)

        class CudaSession:
            def get_providers(self):
                return ["CUDAExecutionProvider", "CPUExecutionProvider"]

        provider._session = CudaSession()
        self.assertEqual(
            provider.execution_device, "CUDAExecutionProvider+CPUExecutionProvider"
        )

        class NoProvidersSession:
            pass

        provider._session = NoProvidersSession()
        self.assertEqual(provider.execution_device, "unavailable")

    def test_rejects_invalid_classes_before_integer_conversion(self):
        for value in (-1, 1.5, np.nan, np.inf, 2**32):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    SemanticResult(np.array([value]), np.ones(1), "model")
                with self.assertRaises(ValueError):
                    GroundTruthSemanticProvider().infer(np.array([value]))

    def test_unknown_confidence_normalization_cannot_hide_invalid_probability(self):
        for value in (np.nan, np.inf, -0.1, 1.1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                SemanticResult(np.array([0]), np.array([value]), "model")

    def test_onnx_inference_rejects_invalid_point_and_output_contracts(self):
        cases = (
            (
                "fractional class",
                _Session(
                    input_shape=[None, 4],
                    output_shapes=[[1], [1]],
                    outputs=([7.5], [0.9]),
                ),
                np.zeros((1, 4), np.float32),
            ),
            (
                "point count",
                _Session(
                    input_shape=[None, 4],
                    output_shapes=[[2], [2]],
                    outputs=([1, 1], [1.0, 1.0]),
                ),
                np.zeros((3, 4), np.float32),
            ),
            (
                "nonfinite point",
                _Session(input_shape=[None, 4], output_shapes=[[1], [1]]),
                np.array([[np.nan, 0, 0, 0]], np.float32),
            ),
        )
        for name, session, points in cases:
            with self.subTest(case=name), self.assertRaises(ValueError):
                OnnxSemanticProvider(session=session, mapping={1: 11, 7: 3}).infer(
                    points
                )

    def test_ground_truth_labels_preserve_order_and_unknown_confidence(self):
        provider = GroundTruthSemanticProvider()
        for labels, confidence in (([0, 9], [0.0, 1.0]), ([7, 2, 7], [1.0, 1.0, 1.0])):
            with self.subTest(labels=labels):
                result = provider.infer(np.array(labels, dtype=np.int32))
                np.testing.assert_array_equal(result.semantic_class, labels)
                np.testing.assert_array_equal(result.semantic_confidence, confidence)
                self.assertEqual(result.mode, "ground_truth")
        with self.assertRaises(ValueError):
            provider.infer(np.zeros((2, 2), dtype=np.int32))

    def test_onnx_requires_explicit_session(self):
        with self.assertRaises(SemanticProviderConfigurationError):
            OnnxSemanticProvider(mapping={1: 11})

    def test_onnx_model_path_requires_the_installed_runtime_without_downloading(self):
        with self.assertRaises(SemanticProviderConfigurationError):
            OnnxSemanticProvider.from_model_path("missing-model.onnx", mapping={1: 11})

    def test_onnx_rejects_static_input_that_is_not_xyzi(self):
        session = _Session(input_shape=[1, 3], output_shapes=[[1], [1]])

        with self.assertRaises(SemanticProviderConfigurationError):
            OnnxSemanticProvider(session=session, mapping={1: 11})

    def test_onnx_maps_a_real_session_result_without_using_ground_truth_labels(self):
        session = _Session(
            input_shape=[None, 4],
            output_shapes=[[None], [None]],
            outputs=([7, 99], [0.75, 0.25]),
        )
        provider = OnnxSemanticProvider(session=session, mapping={7: 3})

        result = provider.infer(
            np.zeros((2, 4), dtype=np.float32), labels=np.array([1, 1])
        )

        np.testing.assert_array_equal(result.semantic_class, [3, 0])
        np.testing.assert_allclose(result.semantic_confidence, [0.75, 0.0])
        self.assertEqual(result.mode, "model")

    def test_unknown_maps_to_zero_confidence_while_known_passes_through(self):
        # Failure-safe contract the SalsaNext path relies on: class 0 is
        # absence of evidence, never a confident prediction, even when the
        # backend reports high confidence for it.
        session = _Session(
            input_shape=[None, 4],
            output_shapes=[[None], [None]],
            outputs=([1, 2, 99], [0.8, 0.99, 0.6]),
        )
        provider = OnnxSemanticProvider(session=session, mapping={1: 9})
        result = provider.infer(np.zeros((3, 4), dtype=np.float32))
        np.testing.assert_array_equal(result.semantic_class, [9, 0, 0])
        np.testing.assert_allclose(result.semantic_confidence, [0.8, 0.0, 0.0])
        self.assertEqual(result.mode, "model")

    def test_semantic_result_zeroes_unknown_confidence_despite_backend_value(self):
        result = SemanticResult(np.array([0, 9]), np.array([0.99, 0.7]), "model")
        np.testing.assert_array_equal(result.semantic_class, [0, 9])
        np.testing.assert_allclose(result.semantic_confidence, [0.0, 0.7])


class _ValueInfo:
    def __init__(self, shape):
        self.name = "tensor"
        self.shape = shape


def _tiny_pandora_checkpoint(
    path: Path, *, temperature: float = 1.0, classes: np.ndarray | None = None
) -> Path:
    """Write a deterministic 6 -> 4 -> 3 MLP archive for provider tests."""
    rng = np.random.RandomState(0)
    coef_0 = rng.normal(size=(6, 4))
    intercept_0 = rng.normal(size=4)
    coef_1 = rng.normal(size=(4, 3))
    intercept_1 = rng.normal(size=3)
    np.savez(
        path,
        scaler_mean=np.zeros(6),
        scaler_scale=np.ones(6),
        n_layers=np.array(2, dtype=np.int64),
        coef_0=coef_0,
        intercept_0=intercept_0,
        coef_1=coef_1,
        intercept_1=intercept_1,
        # Native IDs 22 (ground -> Veyra 12), 7 (car -> Veyra 1), 0 (unknown).
        classes=(np.array([22, 7, 0], dtype=np.int32) if classes is None else classes),
        temperature=np.array(temperature, dtype=np.float64),
    )
    return path


class PandoraProjectionTests(unittest.TestCase):
    def test_rejects_nonfinite_and_misshaped_input(self):
        with self.assertRaises(ValueError):
            project_pandora_scan(np.zeros((4, 3), dtype=np.float32))
        with self.assertRaises(ValueError):
            project_pandora_scan(np.zeros(4, dtype=np.float32))
        bad = np.zeros((2, 4), dtype=np.float32)
        bad[0, 0] = np.nan
        with self.assertRaises(ValueError):
            project_pandora_scan(bad)

    def test_rows_cols_bounded_and_deterministic(self):
        rng = np.random.RandomState(1)
        points = rng.uniform(-60, 60, size=(500, 4)).astype(np.float32)
        points[:, 3] = rng.uniform(0, 255, size=500).astype(np.float32)
        rows, cols, valid = project_pandora_scan(points)
        self.assertEqual(rows.shape, (500,))
        self.assertTrue(bool(((rows >= 0) & (rows < PANDORA_IMAGE_HEIGHT)).all()))
        self.assertTrue(bool(((cols >= 0) & (cols < PANDORA_IMAGE_WIDTH)).all()))
        rows2, cols2, valid2 = project_pandora_scan(points)
        np.testing.assert_array_equal(rows, rows2)
        np.testing.assert_array_equal(cols, cols2)
        np.testing.assert_array_equal(valid, valid2)

    def test_vertical_fov_edges_match_pandora_contract(self):
        # pitch = +7 deg -> row 0, pitch = -16 deg -> bottom row, both valid.
        up = np.deg2rad(7.0)
        down = np.deg2rad(-16.0)
        r = 20.0
        top = np.array([[r * np.cos(up), 0.0, r * np.sin(up), 100.0]], np.float32)
        bottom = np.array(
            [[r * np.cos(down), 0.0, r * np.sin(down), 100.0]], np.float32
        )
        rows, _, valid = project_pandora_scan(top)
        self.assertEqual(int(rows[0]), 0)
        self.assertTrue(bool(valid[0]))
        rows, _, valid = project_pandora_scan(bottom)
        self.assertEqual(int(rows[0]), PANDORA_IMAGE_HEIGHT - 1)
        self.assertTrue(bool(valid[0]))
        # Above (+10 deg) and below (-20 deg) the band are invalid.
        for deg in (10.0, -20.0):
            pitch = np.deg2rad(deg)
            point = np.array(
                [[r * np.cos(pitch), 0.0, r * np.sin(pitch), 100.0]], np.float32
            )
            _, _, valid = project_pandora_scan(point)
            self.assertFalse(bool(valid[0]))

    def test_yaw_wraps_full_circle(self):
        points = np.array(
            [
                [10.0, 0.0, -1.0, 50.0],
                [-10.0, 0.0, -1.0, 50.0],
                [0.0, 10.0, -1.0, 50.0],
                [0.0, -10.0, -1.0, 50.0],
            ],
            np.float32,
        )
        _, cols, valid = project_pandora_scan(points)
        self.assertTrue(bool(valid.all()))
        self.assertEqual(len({int(c) for c in cols}), 4)

    def test_real_pandora_frame_near_full_coverage(self):
        root = Path(
            os.environ.get(
                "VEYRA_SEMANTICPOSS_ROOT",
                Path(__file__).resolve().parents[1] / "data/raw/semanticposs/dataset",
            )
        )
        frame = root / "sequences/00/velodyne/000000.bin"
        if not frame.is_file():
            self.skipTest(f"SemanticPOSS data absent: {frame}")
        points = np.fromfile(frame, dtype=np.float32).reshape(-1, 4)
        _, _, valid = project_pandora_scan(points)
        # Native FOV covers all but the measured +7.0..+7.3 deg above-horizon
        # tail (SalsaNext covers only ~90.5%). Out-of-contract returns stay
        # invalid/unknown rather than inheriting an edge-row prediction.
        self.assertGreater(float(valid.mean()), 0.975)
        depth = np.linalg.norm(points[:, :3], axis=1)
        pitch = np.degrees(
            np.arcsin(np.clip(points[:, 2] / np.maximum(depth, 1e-9), -1, 1))
        )
        self.assertTrue(bool((pitch[~valid] > 7.0).all()))


class PandoraTaxonomyTests(unittest.TestCase):
    def test_known_ids_pass_through_unmapped_fold_to_unknown(self):
        raw = np.array([0, 4, 7, 22, 18, 19, 20, 99, 255], dtype=np.int64)
        np.testing.assert_array_equal(fold_to_native(raw), [0, 4, 7, 22, 0, 0, 0, 0, 0])

    def test_groups_cover_every_native_label_exactly_once(self):
        covered = dict(GROUP_OF_NATIVE)
        self.assertEqual(covered[0], "unknown")
        for raw in POSS_NATIVE_KNOWN_IDS:
            self.assertIn(raw, covered)
        self.assertEqual(set(covered.values()), set(GROUP_NAMES))

    def test_native_to_group_ids_matches_table(self):
        native = np.array([22, 14, 15, 13, 7, 4, 9, 0], dtype=np.int32)
        expected = [
            GROUP_INDEX[name]
            for name in (
                "drivable",
                "non-drivable",
                "static",
                "pole",
                "vehicle",
                "pedestrian",
                "vegetation",
                "unknown",
            )
        ]
        np.testing.assert_array_equal(native_to_group_ids(native), expected)

    def test_extract_features_contract(self):
        points = np.array([[3.0, 4.0, -1.5, 255.0]], np.float32)
        feats = extract_features(points)
        self.assertEqual(feats.shape, (1, 6))
        self.assertAlmostEqual(float(feats[0, 3]), 1.0)
        self.assertAlmostEqual(float(feats[0, 4]), np.sqrt(9 + 16 + 2.25), places=4)
        with self.assertRaises(ValueError):
            extract_features(np.zeros((1, 3), dtype=np.float32))


class PandoraNativeProviderTests(unittest.TestCase):
    def _provider(self, directory: str, **kwargs) -> PandoraNativeSemanticProvider:
        return PandoraNativeSemanticProvider(
            _tiny_pandora_checkpoint(Path(directory) / "tiny.npz", **kwargs)
        )

    def test_infer_returns_aligned_veyra_classes_and_confidence(self):
        with tempfile.TemporaryDirectory() as directory:
            provider = self._provider(directory)
            points = np.array(
                [
                    [10.0, 0.0, -1.0, 50.0],
                    [20.0, 5.0, 2.0, 200.0],
                    [5.0, -3.0, 0.5, 10.0],
                ],
                np.float32,
            )
            result = provider.infer(points)
            self.assertEqual(result.mode, "model")
            self.assertEqual(result.semantic_class.shape, (3,))
            self.assertEqual(result.semantic_confidence.shape, (3,))
            # Tiny head predicts native {22, 7, 0} -> Veyra {12, 1, 0}.
            self.assertTrue({int(c) for c in result.semantic_class} <= {12, 1, 0})
            self.assertTrue(
                bool(
                    (
                        (result.semantic_confidence >= 0.0)
                        & (result.semantic_confidence <= 1.0)
                    ).all()
                )
            )
            unknown = result.semantic_class == 0
            np.testing.assert_array_equal(
                result.semantic_confidence[unknown],
                np.zeros(int(unknown.sum()), dtype=np.float32),
            )

    def test_infer_preserves_point_order(self):
        with tempfile.TemporaryDirectory() as directory:
            provider = self._provider(directory)
            rng = np.random.RandomState(2)
            points = rng.uniform(-30, 30, size=(50, 4)).astype(np.float32)
            points[:, 3] = rng.uniform(0, 255, size=50).astype(np.float32)
            batched = provider.infer(points)
            for index in range(50):
                single = provider.infer(points[index : index + 1])
                self.assertEqual(
                    int(batched.semantic_class[index]), int(single.semantic_class[0])
                )
                self.assertAlmostEqual(
                    float(batched.semantic_confidence[index]),
                    float(single.semantic_confidence[0]),
                    places=6,
                )

    def test_infer_native_matches_veyra_projection(self):
        from datasets.common.taxonomy import SEMANTIC_POSS_LABELS

        with tempfile.TemporaryDirectory() as directory:
            provider = self._provider(directory)
            points = np.array([[8.0, 1.0, -0.5, 80.0]], np.float32)
            native, proba = provider.infer_native(points)
            self.assertEqual(proba.shape, (1, 3))
            self.assertAlmostEqual(float(proba.sum()), 1.0, places=5)
            result = provider.infer(points)
            self.assertEqual(
                int(result.semantic_class[0]),
                SEMANTIC_POSS_LABELS.get(int(native[0]), 0),
            )

    def test_temperature_flattens_confidence(self):
        points = np.array([[8.0, 1.0, -0.5, 80.0]], np.float32)
        with tempfile.TemporaryDirectory() as directory:
            cold = self._provider(directory, temperature=0.2).infer(points)
            hot = self._provider(directory, temperature=5.0).infer(points)
            self.assertGreaterEqual(
                float(cold.semantic_confidence[0]), float(hot.semantic_confidence[0])
            )

    def test_empty_input_returns_empty_result(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self._provider(directory).infer(np.zeros((0, 4), np.float32))
            self.assertEqual(result.semantic_class.shape, (0,))
            self.assertEqual(result.mode, "model")

    def test_rejects_missing_corrupt_and_nonfinite(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "absent.npz"
            with self.assertRaises(ValueError):
                PandoraNativeSemanticProvider(missing)
            corrupt = Path(directory) / "corrupt.npz"
            corrupt.write_bytes(b"not a checkpoint")
            with self.assertRaises(ValueError):
                PandoraNativeSemanticProvider(corrupt)
            provider = self._provider(directory)
            bad = np.zeros((1, 4), dtype=np.float32)
            bad[0, 2] = np.inf
            with self.assertRaises(ValueError):
                provider.infer(bad)
            with self.assertRaises(ValueError):
                provider.infer(np.zeros((1, 3), dtype=np.float32))

    def test_rejects_native_checkpoint_with_unknown_class_contract(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            self.assertRaisesRegex(ValueError, "class IDs"),
        ):
            self._provider(
                directory,
                classes=np.array([0, 99, 22], dtype=np.int32),
            )

    def test_numpy_forward_matches_sklearn(self):
        sklearn_mlp = pytest_importorskip("sklearn.neural_network")
        scaler_cls = pytest_importorskip("sklearn.preprocessing").StandardScaler
        rng = np.random.RandomState(3)
        X = rng.normal(size=(60, 6))
        y = rng.randint(0, 3, size=60)
        scaler = scaler_cls()
        Xs = scaler.fit_transform(X)
        clf = sklearn_mlp.MLPClassifier(
            hidden_layer_sizes=(4,), max_iter=5, random_state=0
        ).fit(Xs, y)
        expected = clf.predict_proba(Xs)
        got = mlp_predict_proba(
            Xs,
            np.zeros(6),
            np.ones(6),
            [c.astype(np.float64) for c in clf.coefs_],
            [b.astype(np.float64) for b in clf.intercepts_],
        )
        np.testing.assert_allclose(got, expected, rtol=1e-5, atol=1e-6)


def pytest_importorskip(name: str):
    import importlib

    try:
        return importlib.import_module(name)
    except ImportError:
        raise unittest.SkipTest(f"optional dependency absent: {name}")


def _cenet_checkpoint() -> Path:
    here = Path(__file__).resolve().parents[1]
    candidates = [
        Path(
            os.environ.get(
                "VEYRA_CENET_CHECKPOINT",
                here / "data/cache/models/cenet-poss/SENet_valid_best",
            )
        ),
        Path(
            "/home/arjun/Captain/SIH/Lidar/data/cache/models/cenet-poss/"
            "SENet_valid_best"
        ),
        Path(
            "/home/arjun/Captain/SIH/Lidar/data/cache/cenet-work/model/SENet_valid_best"
        ),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise unittest.SkipTest(f"CENet checkpoint absent: {candidates[0]}")


def _poss_frame(frame_id: str = "000000") -> tuple[np.ndarray, np.ndarray]:
    root = Path(
        os.environ.get(
            "VEYRA_SEMANTICPOSS_ROOT",
            Path(__file__).resolve().parents[1] / "data/raw/semanticposs/dataset",
        )
    )
    scan = root / f"sequences/00/velodyne/{frame_id}.bin"
    label = root / f"sequences/00/labels/{frame_id}.label"
    if not scan.is_file() or not label.is_file():
        raise unittest.SkipTest(f"SemanticPOSS data absent: {scan}")
    points = np.fromfile(scan, dtype=np.float32).reshape(-1, 4)
    raw = np.fromfile(label, dtype=np.uint32) & 0xFFFF
    return points, raw.astype(np.int64)


class CENetRenderTests(unittest.TestCase):
    def test_render_contract_and_determinism(self):
        rng = np.random.RandomState(5)
        points = rng.uniform(-40, 40, size=(200, 4)).astype(np.float32)
        points[:, 3] = rng.uniform(0, 255, size=200).astype(np.float32)
        image, rows, cols, valid = render_cenet_image(points)
        self.assertEqual(image.shape, (1, 5, CENET_IMAGE_HEIGHT, CENET_IMAGE_WIDTH))
        self.assertEqual(rows.shape, (200,))
        # Empty pixels are exactly zero (masked after normalization).
        occupied = np.zeros((CENET_IMAGE_HEIGHT, CENET_IMAGE_WIDTH), bool)
        occupied[rows[valid], cols[valid]] = True
        self.assertTrue(bool((image[0, :, ~occupied] == 0.0).all()))
        image2, rows2, _, _ = render_cenet_image(points)
        np.testing.assert_array_equal(image, image2)
        np.testing.assert_array_equal(rows, rows2)

    def test_render_applies_yaw_column_offset(self):
        # yaw = 0 (+x axis) -> analytic col 900 -> shifted col.
        points = np.array([[10.0, 0.0, -1.0, 50.0]], np.float32)
        _, _, cols, valid = render_cenet_image(points)
        self.assertTrue(bool(valid[0]))
        self.assertEqual(int(cols[0]), (900 + CENET_YAW_COL_OFFSET) % CENET_IMAGE_WIDTH)

    def test_render_uses_raw_byte_remission(self):
        # Channel 4 must carry the raw byte value, not intensity/255:
        # reverse the normalization on an occupied pixel.
        from perception.semantic.cenet import CENET_MEANS, CENET_STDS

        points = np.array([[10.0, 0.0, -1.0, 200.0]], np.float32)
        image, rows, cols, _ = render_cenet_image(points)
        raw = float(image[0, 4, rows[0], cols[0]]) * CENET_STDS[4] + CENET_MEANS[4]
        self.assertAlmostEqual(raw, 200.0, places=3)

    def test_render_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            render_cenet_image(np.zeros((4, 3), dtype=np.float32))
        bad = np.zeros((2, 4), dtype=np.float32)
        bad[0, 0] = np.inf
        with self.assertRaises(ValueError):
            render_cenet_image(bad)

    def test_beam_rows_reproduce_dataset_tags(self):
        points, _ = _poss_frame()
        root = Path(
            os.environ.get(
                "VEYRA_SEMANTICPOSS_ROOT",
                Path(__file__).resolve().parents[1] / "data/raw/semanticposs/dataset",
            )
        )
        tags = np.fromfile(root / "sequences/00/tag/000000.tag", dtype=bool)
        tagidx = np.flatnonzero(tags)
        rows, _, _ = project_pandora_beams(points)
        # Beam rows reproduce the tag layout exactly for every return.
        np.testing.assert_array_equal(rows, tagidx // 1800)
        self.assertEqual(len(PANDORA_BEAM_ELEVATIONS_DEG), 40)


class CENetProviderTests(unittest.TestCase):
    def test_rejects_missing_and_incompatible_checkpoints(self):
        pytest_importorskip("torch")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                CENetSemanticProvider(Path(directory) / "absent.bin")
            corrupt = Path(directory) / "corrupt.bin"
            corrupt.write_bytes(b"not a checkpoint")
            with self.assertRaises(ValueError):
                CENetSemanticProvider(corrupt)
            import torch

            incompatible = Path(directory) / "incompatible.bin"
            torch.save({"state_dict": {"wrong_name": torch.zeros(1)}}, incompatible)
            with self.assertRaises(ValueError):
                CENetSemanticProvider(incompatible)

    def test_rejects_nonfinite_and_empty_handling(self):
        checkpoint = _cenet_checkpoint()
        pytest_importorskip("torch")
        provider = CENetSemanticProvider(checkpoint, threads=1)
        bad = np.zeros((1, 4), dtype=np.float32)
        bad[0, 0] = np.nan
        with self.assertRaises(ValueError):
            provider.infer(bad)
        with self.assertRaises(ValueError):
            provider.infer(np.zeros((1, 3), dtype=np.float32))
        empty = provider.infer(np.zeros((0, 4), dtype=np.float32))
        self.assertEqual(empty.semantic_class.shape, (0,))
        self.assertEqual(empty.mode, "model")

    def test_real_checkpoint_output_is_probabilistic_and_ordered(self):
        checkpoint = _cenet_checkpoint()
        pytest_importorskip("torch")
        provider = CENetSemanticProvider(checkpoint, threads=1)
        points, _ = _poss_frame()
        sample = points[:2000]
        first = provider.infer(sample)
        second = provider.infer(sample)
        np.testing.assert_array_equal(first.semantic_class, second.semantic_class)
        self.assertEqual(first.mode, "model")
        # Per-point inference preserves order.
        single = provider.infer(sample[7:8])
        self.assertEqual(int(first.semantic_class[7]), int(single.semantic_class[0]))
        # Unknown stays failure-safe at zero confidence.
        unknown = first.semantic_class == 0
        np.testing.assert_array_equal(
            first.semantic_confidence[unknown],
            np.zeros(int(unknown.sum()), dtype=np.float32),
        )
        self.assertTrue(
            bool(
                (
                    (first.semantic_confidence >= 0.0)
                    & (first.semantic_confidence <= 1.0)
                ).all()
            )
        )

    def test_real_checkpoint_frame_accuracy_smoke(self):
        from datasets.common.taxonomy import SEMANTIC_POSS_LABELS, map_dataset_labels

        checkpoint = _cenet_checkpoint()
        pytest_importorskip("torch")
        provider = CENetSemanticProvider(checkpoint, threads=2)
        points, raw = _poss_frame()
        result = provider.infer(points)
        gt = map_dataset_labels(raw, SEMANTIC_POSS_LABELS)
        labelled = gt != 0
        accuracy = float(np.mean(result.semantic_class[labelled] == gt[labelled]))
        # Frame 000000 is the checkpoint author's training data; this pins
        # the integration (projection + weights + taxonomy), not generalization.
        # Held-out quality is measured in reports/closure/semantic-finetune/.
        self.assertGreater(accuracy, 0.80)


def _random_cenet_checkpoint(directory: str) -> Path:
    """Contract-valid CENet state dict with seeded random weights (no data)."""
    torch = pytest_importorskip("torch")
    from perception.semantic.cenet import (
        CENET_N_LEARNING_CLASSES,
        _network_types,
        _swap_leaky_relu_to_hardswish,
    )

    torch.manual_seed(7)
    _, _, net_type = _network_types()
    model = net_type(CENET_N_LEARNING_CLASSES, True)
    _swap_leaky_relu_to_hardswish(model, torch.nn)
    path = Path(directory) / "random-cenet.pt"
    torch.save({"state_dict": model.state_dict()}, path)
    return path


def _mps_available() -> bool:
    try:
        import torch
    except ImportError:
        return False
    backend = getattr(torch.backends, "mps", None)
    return bool(backend is not None and backend.is_available())


class CENetDeviceTests(unittest.TestCase):
    """``device: auto|cpu|mps`` selection, parity probe and visible fallback."""

    def test_rejects_unknown_device(self):
        pytest_importorskip("torch")
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = _random_cenet_checkpoint(directory)
            for device in ("cuda", "", None, "MPS"):
                with self.assertRaisesRegex(ValueError, "device"):
                    CENetSemanticProvider(checkpoint, threads=1, device=device)

    def test_cpu_default_records_no_fallback(self):
        pytest_importorskip("torch")
        with tempfile.TemporaryDirectory() as directory:
            provider = CENetSemanticProvider(
                _random_cenet_checkpoint(directory), threads=1
            )
        self.assertEqual(provider.requested_device, "cpu")
        self.assertEqual(provider.execution_device, "cpu")
        self.assertIsNone(provider.device_fallback_reason)

    def test_auto_without_mps_runs_cpu_with_visible_reason(self):
        from unittest import mock

        torch = pytest_importorskip("torch")
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = _random_cenet_checkpoint(directory)
            with mock.patch.object(
                torch.backends.mps, "is_available", return_value=False
            ):
                provider = CENetSemanticProvider(checkpoint, threads=1, device="auto")
                with self.assertRaisesRegex(ValueError, "mps.*unavailable"):
                    CENetSemanticProvider(checkpoint, threads=1, device="mps")
        self.assertEqual(provider.execution_device, "cpu")
        self.assertIn("MPS backend unavailable", provider.device_fallback_reason)
        self.assertIn("running on cpu", provider.device_fallback_reason)
        points = np.array([[5.0, 0.0, 0.0, 10.0], [8.0, 1.0, -0.5, 30.0]], np.float32)
        self.assertEqual(provider.infer(points).mode, "model")

    @unittest.skipUnless(_mps_available(), "torch MPS backend absent")
    def test_failed_parity_probe_falls_back_or_fails_closed(self):
        from unittest import mock

        from perception.semantic import cenet

        with tempfile.TemporaryDirectory() as directory:
            checkpoint = _random_cenet_checkpoint(directory)
            with mock.patch.object(cenet, "CENET_PROBE_MAX_ABS_DIFF", -1.0):
                provider = CENetSemanticProvider(checkpoint, threads=1, device="auto")
                with self.assertRaisesRegex(ValueError, "parity probe failed"):
                    CENetSemanticProvider(checkpoint, threads=1, device="mps")
        self.assertEqual(provider.execution_device, "cpu")
        self.assertIn("parity probe failed", provider.device_fallback_reason)

    @unittest.skipUnless(_mps_available(), "torch MPS backend absent")
    def test_auto_runtime_failure_degrades_to_cpu_once(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as directory:
            provider = CENetSemanticProvider(
                _random_cenet_checkpoint(directory), threads=1, device="auto"
            )
        self.assertTrue(provider.execution_device.startswith("mps"))
        self.assertIsNone(provider.device_fallback_reason)
        self.assertLessEqual(provider.probe_max_abs_diff, 1e-3)
        real_forward = provider._forward
        calls = []

        def flaky(tensor):
            calls.append(provider.execution_device)
            if len(calls) == 1:
                raise RuntimeError("simulated MPS kernel failure")
            return real_forward(tensor)

        points = np.array([[5.0, 0.0, 0.0, 10.0]], np.float32)
        with mock.patch.object(provider, "_forward", side_effect=flaky):
            result = provider.infer(points)
        self.assertEqual(result.mode, "model")
        self.assertEqual(provider.execution_device, "cpu")
        self.assertEqual(calls[1], "cpu")
        self.assertIn("simulated MPS kernel failure", provider.device_fallback_reason)

    @unittest.skipUnless(_mps_available(), "torch MPS backend absent")
    def test_explicit_mps_runtime_failure_is_not_swallowed(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as directory:
            provider = CENetSemanticProvider(
                _random_cenet_checkpoint(directory), threads=1, device="mps"
            )
        points = np.array([[5.0, 0.0, 0.0, 10.0]], np.float32)
        with (
            mock.patch.object(provider, "_forward", side_effect=RuntimeError("boom")),
            self.assertRaisesRegex(RuntimeError, "boom"),
        ):
            provider.infer(points)

    @unittest.skipUnless(_mps_available(), "torch MPS backend absent")
    def test_real_checkpoint_mps_matches_cpu_on_poss_frame(self):
        checkpoint = _cenet_checkpoint()
        points, _ = _poss_frame()
        cpu = CENetSemanticProvider(checkpoint, threads=2, device="cpu")
        mps = CENetSemanticProvider(checkpoint, threads=2, device="mps")
        self.assertTrue(mps.execution_device.startswith("mps"))
        cpu_raw, cpu_conf, _ = cpu.infer_raw(points)
        mps_raw, mps_conf, _ = mps.infer_raw(points)
        # Measured: 0 of 3.17M points differ over 48 seq-00 frames (fp32).
        agreement = float(np.mean(cpu_raw == mps_raw))
        self.assertGreaterEqual(agreement, 0.9999)
        np.testing.assert_allclose(mps_conf, cpu_conf, atol=1e-3)


class _Session:
    def __init__(self, input_shape, output_shapes, outputs=None):
        self._input = _ValueInfo(input_shape)
        self._outputs = [_ValueInfo(shape) for shape in output_shapes]
        self._values = outputs

    def get_inputs(self):
        return [self._input]

    def get_outputs(self):
        return self._outputs

    def run(self, output_names, feed):
        return self._values or ([1], [1.0])


# Salsanext

_REPO = Path(__file__).parents[1]
_DEFAULT_MODEL = _REPO / "data/cache/models/salsanext-onnx-float/salsanext.onnx"
_REAL_MODEL = Path(os.environ.get("VEYRA_SALSANEXT_MODEL", _DEFAULT_MODEL))
_REAL_SEMANTICPOSS = Path(
    os.environ.get("VEYRA_SEMANTICPOSS_ROOT", _REPO / "data/raw/semanticposs/dataset")
)


class SalsaNextTests(unittest.TestCase):
    def test_projection_uses_nearest_return_and_keeps_first_point(self):
        points = np.array(
            [[10, 0, 0, 0.2], [20, 0, 0, 0.8], [0, 10, 0, 0.4]], np.float32
        )
        tensor, rows, cols, valid = project_scan(points)
        self.assertEqual(tensor.shape, (1, 5, 64, 2048))
        np.testing.assert_array_equal(cols, [1024, 1024, 512])
        np.testing.assert_array_equal(rows, [6, 6, 6])
        self.assertTrue(valid.all())
        self.assertAlmostEqual(
            float(tensor[0, 0, 6, 1024]), (10 - 12.12) / 12.32, places=6
        )
        self.assertAlmostEqual(
            float(tensor[0, 4, 6, 1024]), (0.2 - 0.21) / 0.16, places=6
        )
        self.assertTrue(np.all(tensor[:, :, 0, 0] == 0))

    def test_out_of_fov_and_zero_returns_are_unknown(self):
        points = np.array([[0, 0, 0, 0], [1, 0, 2, 0.5], [10, 0, -1, 0.5]], np.float32)
        _, rows, cols, valid = project_scan(points)
        np.testing.assert_array_equal(valid, [False, False, True])
        scores = np.zeros((1, 20, 64, 2048), np.float32)
        scores[:, 6] = 0.75
        scores[:, 9] = 0.25
        result = unproject_scores(scores, rows, cols, valid)
        np.testing.assert_array_equal(result.semantic_class, [0, 0, 6])
        np.testing.assert_allclose(result.semantic_confidence, [0, 0, 0.75])

    def test_unprojection_preserves_order_and_probabilities_without_second_softmax(
        self,
    ):
        scores = np.zeros((1, 20, 64, 2048), np.float32)
        scores[:, 0] = 1
        scores[0, 0, 1, 2] = 0
        scores[0, 7, 1, 2] = 0.9
        scores[0, 9, 1, 2] = 0.1
        result = unproject_scores(
            scores, np.array([1, 0, 1]), np.array([2, 0, 2]), np.ones(3, bool)
        )
        np.testing.assert_array_equal(result.semantic_class, [7, 0, 7])
        np.testing.assert_allclose(result.semantic_confidence, [0.9, 0, 0.9])

    def test_invalid_probability_outputs_fail(self):
        for value in (np.nan, np.inf, -1.0, 2.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                unproject_scores(
                    np.full((1, 20, 64, 2048), value, np.float32),
                    np.array([0]),
                    np.array([0]),
                    np.array([True]),
                )

    def test_invalid_scan_fails_before_inference(self):
        for points in (np.zeros((3, 3)), np.array([[np.nan, 0, 0, 1]])):
            with self.assertRaises(ValueError):
                project_scan(points)

    def test_intensity_scale_is_explicit_and_normalized(self):
        points = np.array([[10, 0, 0, 51]], np.float32)
        with self.assertRaises(ValueError):
            project_scan(points)
        tensor, rows, cols, _ = project_scan(points, intensity_scale=255)
        self.assertAlmostEqual(
            float(tensor[0, 4, rows[0], cols[0]]), (0.2 - 0.21) / 0.16, places=6
        )

    def test_invalid_model_is_rejected_by_real_runtime(self):
        if importlib.util.find_spec("onnxruntime") is None:
            self.skipTest("requires onnxruntime for ONNX model validation")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.onnx"
            path.write_bytes(b"not an onnx model")
            with self.assertRaises(ValueError):
                SalsaNextSemanticProvider(path)

    # --- Geometry/taxonomy verification (closure: semantic correctness) ---

    @staticmethod
    def _upstream_pixel(points):
        """Independent transcription of TiagoCortinhal/SalsaNext
        ``train/common/laserscan.py::do_range_projection`` (MIT).

        Returns clamped (row, col) per point without any validity mask;
        upstream clamps out-of-FOV points to edge rows instead of rejecting
        them, and assigns pixels far-to-near so the nearest return wins.
        """
        fov_up = np.deg2rad(_FOV_UP_DEGREES)
        fov_down = np.deg2rad(_FOV_DOWN_DEGREES)
        fov = abs(fov_up) + abs(fov_down)
        depth = np.linalg.norm(points[:, :3], axis=1)
        yaw = -np.arctan2(points[:, 1], points[:, 0])
        with np.errstate(invalid="ignore", divide="ignore"):
            pitch = np.arcsin(np.clip(points[:, 2] / np.maximum(depth, 1e-12), -1, 1))
        cols = np.clip(
            np.floor(0.5 * (yaw / np.pi + 1.0) * _IMAGE_WIDTH), 0, _IMAGE_WIDTH - 1
        ).astype(np.intp)
        rows = np.clip(
            np.floor((1.0 - (pitch + abs(fov_down)) / fov) * _IMAGE_HEIGHT),
            0,
            _IMAGE_HEIGHT - 1,
        ).astype(np.intp)
        return rows, cols, depth

    def test_projection_matches_upstream_salsanext_formulas(self):
        rng = np.random.default_rng(26053)
        radius = rng.uniform(2, 60, size=500)
        yaw = rng.uniform(-np.pi, np.pi, size=500)
        pitch = rng.uniform(
            np.deg2rad(_FOV_DOWN_DEGREES + 0.05),
            np.deg2rad(_FOV_UP_DEGREES - 0.05),
            size=500,
        )
        points = np.column_stack(
            [
                radius * np.cos(pitch) * np.cos(yaw),
                -radius * np.cos(pitch) * np.sin(yaw),
                radius * np.sin(pitch),
                rng.uniform(0, 1, size=500),
            ]
        ).astype(np.float32)
        tensor, rows, cols, valid = project_scan(points)
        expected_rows, expected_cols, depth = self._upstream_pixel(points)
        self.assertTrue(valid.all())
        np.testing.assert_array_equal(rows, expected_rows)
        np.testing.assert_array_equal(cols, expected_cols)
        # Nearest return wins each pixel, matching upstream far-to-near order.
        order = np.argsort(depth, kind="stable")
        seen = set()
        for index in order:
            key = (int(rows[index]), int(cols[index]))
            if key in seen:
                continue
            seen.add(key)
            raw = np.array([depth[index], *points[index]], dtype=np.float32)
            means = np.array([12.12, 10.88, 0.23, -1.04, 0.21], dtype=np.float32)
            stds = np.array([12.32, 11.47, 6.91, 0.86, 0.16], dtype=np.float32)
            np.testing.assert_allclose(
                tensor[0, :, key[0], key[1]], (raw - means) / stds, rtol=1e-5
            )

    def test_projection_is_deterministic_including_ties(self):
        points = np.array(
            [[10, 0, 0, 0.2], [10, 0, 0, 0.9], [0, 10, 0, 0.4]], np.float32
        )
        first = project_scan(points)
        repeat = project_scan(points.copy())
        for former, latter in zip(first, repeat):
            np.testing.assert_array_equal(former, latter)
        # Exact ties keep the first input return's full channel values in
        # each ordering: deterministic, but order-dependent by design.
        reversed_scan = project_scan(points[::-1].copy())
        self.assertAlmostEqual(
            float(first[0][0, 4, 6, 1024]), (0.2 - 0.21) / 0.16, places=6
        )
        self.assertAlmostEqual(
            float(reversed_scan[0][0, 4, 6, 1024]), (0.9 - 0.21) / 0.16, places=6
        )
        np.testing.assert_array_equal(first[1], reversed_scan[1][::-1])
        np.testing.assert_array_equal(first[2], reversed_scan[2][::-1])
        np.testing.assert_array_equal(first[3], reversed_scan[3][::-1])

    def test_round_trip_preserves_point_order_through_unprojection(self):
        rng = np.random.default_rng(7)
        radius = rng.uniform(3, 40, size=64)
        yaw = rng.uniform(-np.pi, np.pi, size=64)
        pitch = rng.uniform(-0.3, 0.03, size=64)
        points = np.column_stack(
            [
                radius * np.cos(pitch) * np.cos(yaw),
                -radius * np.cos(pitch) * np.sin(yaw),
                radius * np.sin(pitch),
                rng.uniform(0, 1, size=64),
            ]
        ).astype(np.float32)
        permutation = rng.permutation(len(points))
        shuffled = points[permutation]
        _, rows, cols, valid = project_scan(shuffled)
        self.assertTrue(valid.all())
        scores = np.zeros((1, 20, 64, 2048), np.float32)
        scores[:, 0] = 1.0
        target = (np.arange(len(shuffled)) % 19) + 1
        for position, cls in enumerate(target):
            scores[0, :, rows[position], cols[position]] = 0.0
            scores[0, cls, rows[position], cols[position]] = 0.8
            scores[0, 0, rows[position], cols[position]] = 0.2
        result = unproject_scores(scores, rows, cols, valid)
        # Pixels shared by colliding returns carry the last-written class;
        # every point must still read its own pixel in input order.
        # (Advanced indexing yields (N, C): one row per point, in order.)
        expected = scores[0, :, rows, cols].argmax(axis=1)
        np.testing.assert_array_equal(result.semantic_class, expected)
        np.testing.assert_allclose(
            result.semantic_confidence, scores[0, :, rows, cols].max(axis=1)
        )
        self.assertEqual(result.mode, "model")

    def test_colliding_returns_share_nearest_prediction(self):
        points = np.array(
            [[30, 0, 0, 0.5], [10, 0, 0, 0.5], [0, 10, 0, 0.5]], np.float32
        )
        tensor, rows, cols, valid = project_scan(points)
        self.assertEqual((rows[0], cols[0]), (rows[1], cols[1]))
        means = np.array([12.12, 10.88, 0.23, -1.04, 0.21], np.float32)
        stds = np.array([12.32, 11.47, 6.91, 0.86, 0.16], np.float32)
        self.assertAlmostEqual(
            float(tensor[0, 0, rows[0], cols[0]]), (10 - means[0]) / stds[0]
        )
        scores = np.zeros((1, 20, 64, 2048), np.float32)
        scores[:, 0] = 1.0
        scores[0, :, rows[0], cols[0]] = 0.0
        scores[0, 13, rows[0], cols[0]] = 0.7
        scores[0, 9, rows[0], cols[0]] = 0.3
        result = unproject_scores(scores, rows, cols, valid)
        np.testing.assert_array_equal(result.semantic_class, [13, 13, 0])
        np.testing.assert_allclose(result.semantic_confidence, [0.7, 0.7, 0.0])

    def test_tensor_channel_layout_and_masked_normalization(self):
        contract = model_contract()
        self.assertEqual(contract["channels"], ("range", "x", "y", "z", "remission"))
        points = np.array([[10, 0, 0, 0.2]], np.float32)
        tensor, rows, cols, valid = project_scan(points)
        self.assertTrue(valid.all())
        means = np.asarray(contract["normalization_means"], np.float32)
        stds = np.asarray(contract["normalization_stds"], np.float32)
        raw = np.array([10, 10, 0, 0, 0.2], np.float32)
        np.testing.assert_allclose(
            tensor[0, :, rows[0], cols[0]], (raw - means) / stds, rtol=1e-6
        )
        occupied = np.zeros((64, 2048), bool)
        occupied[rows, cols] = True
        self.assertTrue((tensor[0, :, ~occupied] == 0).all())

    def test_learning_ids_match_upstream_semantic_kitti_map(self):
        # Upstream TiagoCortinhal/SalsaNext
        # train/tasks/semantic/config/labels/semantic-kitti.yaml `learning_map`.
        upstream_learning_map = {
            0: 0,
            1: 0,
            10: 1,
            11: 2,
            13: 5,
            15: 3,
            16: 5,
            18: 4,
            20: 5,
            30: 6,
            31: 7,
            32: 8,
            40: 9,
            44: 10,
            48: 11,
            49: 12,
            50: 13,
            51: 14,
            52: 0,
            60: 9,
            70: 15,
            71: 16,
            72: 17,
            80: 18,
            81: 19,
            99: 0,
            252: 1,
            253: 7,
            254: 6,
            255: 8,
            256: 5,
            257: 5,
            258: 4,
            259: 5,
        }
        from datasets.common.taxonomy import SEMANTICKITTI_LABELS

        self.assertEqual(dict(SEMANTICKITTI_LABELS), upstream_learning_map)
        # learning_map_inv order defines the 20 output channels.
        expected_names = (
            "unlabeled",
            "car",
            "bicycle",
            "motorcycle",
            "truck",
            "other-vehicle",
            "person",
            "bicyclist",
            "motorcyclist",
            "road",
            "parking",
            "sidewalk",
            "other-ground",
            "building",
            "fence",
            "vegetation",
            "trunk",
            "terrain",
            "pole",
            "traffic-sign",
        )
        self.assertEqual(_LEARNING_CLASSES, expected_names)
        # Training ignores class 0; the provider must report it at zero
        # confidence rather than as usable evidence.
        scores = np.zeros((1, 20, 64, 2048), np.float32)
        scores[:, 0] = 1.0
        result = unproject_scores(
            scores, np.array([3]), np.array([5]), np.array([True])
        )
        self.assertEqual(int(result.semantic_class[0]), 0)
        self.assertEqual(float(result.semantic_confidence[0]), 0.0)

    def test_fov_boundaries_are_explicit_unknown(self):
        def point_at_pitch(degrees):
            pitch = np.deg2rad(degrees)
            return [10 * np.cos(pitch), 0, 10 * np.sin(pitch), 0.5]

        points = np.array(
            [
                point_at_pitch(_FOV_UP_DEGREES),
                point_at_pitch(_FOV_DOWN_DEGREES),
                point_at_pitch(_FOV_UP_DEGREES + 0.1),
                point_at_pitch(_FOV_DOWN_DEGREES - 0.1),
                [0, 0, 0, 0.5],
            ],
            np.float32,
        )
        _, rows, cols, valid = project_scan(points)
        np.testing.assert_array_equal(valid, [True, True, False, False, False])
        scores = np.zeros((1, 20, 64, 2048), np.float32)
        scores[:, 0] = 1.0
        result = unproject_scores(scores, rows, cols, valid)
        np.testing.assert_array_equal(result.semantic_class, [0, 0, 0, 0, 0])
        np.testing.assert_array_equal(result.semantic_confidence, [0, 0, 0, 0, 0])

    def test_onnx_export_matches_contract_when_model_present(self):
        if not _REAL_MODEL.is_file():
            self.skipTest(f"SalsaNext ONNX asset absent: {_REAL_MODEL}")
        provider = SalsaNextSemanticProvider(_REAL_MODEL, threads=1)
        self.assertEqual(provider.input_name is not None, True)
        points = np.array(
            [[10, 0, 0, 0.2], [0, 10, -1, 0.4], [1, 0, 2, 0.5]], np.float32
        )
        result = provider.infer(points)
        self.assertEqual(result.mode, "model")
        self.assertEqual(result.semantic_class.shape, (3,))
        self.assertEqual(result.semantic_confidence.shape, (3,))
        # The out-of-FOV return stays failure-safe unknown at zero confidence.
        self.assertEqual(int(result.semantic_class[2]), 0)
        self.assertEqual(float(result.semantic_confidence[2]), 0.0)
        self.assertTrue(
            bool(((result.semantic_class >= 0) & (result.semantic_class < 20)).all())
        )

    def test_real_poss_frame_pins_sensor_mismatch_when_available(self):
        frame = _REAL_SEMANTICPOSS / "sequences/00/velodyne/000000.bin"
        label = _REAL_SEMANTICPOSS / "sequences/00/labels/000000.label"
        if not (frame.is_file() and label.is_file()):
            self.skipTest(f"SemanticPOSS data absent: {frame}")
        points = np.fromfile(frame, dtype=np.float32).reshape(-1, 4)
        # Pandora byte-valued intensity, not KITTI float remission.
        self.assertGreaterEqual(float(points[:, 3].min()), 1.0)
        self.assertLessEqual(float(points[:, 3].max()), 255.0)
        depth = np.linalg.norm(points[:, :3], axis=1)
        pitch = np.degrees(
            np.arcsin(np.clip(points[:, 2] / np.maximum(depth, 1e-9), -1, 1))
        )
        # Pandora nominal vertical FOV is [-16, +7] degrees (CENet poss.yml);
        # the KITTI-trained checkpoint only covers [-25, +3].
        self.assertGreaterEqual(float(pitch.min()), -16.5)
        self.assertLessEqual(float(pitch.max()), 7.5)
        _, rows, _, valid = project_scan(points, intensity_scale=255)
        self.assertGreater(float(valid.mean()), 0.85)
        self.assertLess(float(valid.mean()), 0.95)
        # A 40-beam Pandora scan cannot fill the 64-row KITTI range image.
        self.assertLessEqual(int(np.unique(rows[valid]).size), 40)


# Measure cenet poss


class CENetMeasurementTests(unittest.TestCase):
    def test_rss_units_match_the_platform(self):
        for system, raw in (("Darwin", 4 * 1024**3), ("Linux", 4 * 1024**2)):
            with self.subTest(system=system):
                self.assertEqual(
                    measure_cenet_poss._rss_to_mib(raw, system=system), 4096.0
                )


if __name__ == "__main__":
    unittest.main()
