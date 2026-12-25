"""Engine service regression suite."""

import io
import json
import os
import queue
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from runtime.config import validate_config
from viewer.runtime import PersistentMapEngine

# Engine service

"""Dedicated mapper service lifecycle and bounded long-run reports."""


REPO_ROOT = Path(__file__).resolve().parent.parent


def built_binary(variable, relative):
    """Resolve a compiled helper, preferring an explicit environment override.

    Relative defaults are anchored to the repository root so the tests do not
    depend on the working directory they are discovered from.
    """
    override = os.environ.get(variable) or ""
    if override.strip():
        return Path(override.strip()).expanduser().resolve()
    return (REPO_ROOT / relative).resolve()


def require_binary(case, variable, relative):
    """Skip when the compiled helper has not been built.

    The C++ apps are built by the product workflow; the Python-only CI job does
    not build them, and an unbuilt binary is a missing prerequisite rather than
    a product defect.
    """
    binary = built_binary(variable, relative)
    if not binary.is_file():
        case.skipTest(
            f"{binary} is not built: configure with -DVEYRA_BUILD_APPS=ON and "
            f"build, or set {variable} to an existing executable"
        )
    return binary


RUNTIME_RELATIVE = "build/apps/runtime/veyra_runtime"


class EngineServiceTests(unittest.TestCase):
    def setUp(self):
        self.binary = require_binary(self, "VEYRA_RUNTIME_BINARY", RUNTIME_RELATIVE)

    def test_frame_reports_active_policy_descriptor(self):
        import numpy as np

        from tests.test_layered_end_to_end import _frame
        from viewer.runtime import PersistentMapEngine

        frame = _frame(
            np.array([[0.5, 0.01, 0.5]], dtype=np.float32),
            np.ones(1, dtype=bool),
            np.zeros(1, dtype=np.float32),
        )
        for policy in ("distance_lod", "uniform5", "utility_lod"):
            engine = PersistentMapEngine(self.binary, policy=policy)
            try:
                descriptor = engine.process_frame(frame)["policy_descriptor"]
                self.assertEqual(descriptor["name"], policy)
                self.assertEqual(
                    [entry["resolution_m"] for entry in descriptor["levels"]],
                    [0.05, 0.10, 0.20, 0.40],
                )
                self.assertEqual(descriptor["distance_boundaries_m"], [10, 30, 60])
                self.assertGreater(descriptor["window_radius_m"], 60)
                self.assertIn("near_field_radius_m", descriptor)
            finally:
                engine.close()

    def test_cells_are_read_on_demand_and_unchecked_invariant_is_null(self):
        import numpy as np

        from tests.test_layered_end_to_end import _frame

        frame = _frame(
            np.array([[x, 0.01, 0.0] for x in (0.5, 1.5, 2.5)], dtype=np.float32),
            np.ones(3, dtype=bool),
            np.zeros(3, dtype=np.float32),
        )
        engine = PersistentMapEngine(self.binary, policy="distance_lod")
        try:
            snapshot = engine.process_frame(frame)["snapshot"]
            # Nobody read the leaves, so exclusivity was not checked this frame.
            self.assertIsNone(snapshot["invariant_no_parent_descendant_overlap"])
            cells = engine.map_cells_binary(budget=1)
            self.assertEqual(cells["cell_count"], 1)
            self.assertEqual(cells["total_leaves"], 3)
        finally:
            engine.close()

    def test_sampled_physical_layers_keep_the_same_cell_order(self):
        import numpy as np

        from tests.test_layered_end_to_end import _frame
        from viewer.runtime import PersistentMapEngine

        frame = _frame(
            np.array(
                [[0.01, 0.01, 0.0], [0.01, 0.01, 0.3], [0.01, 0.01, 3.0]],
                dtype=np.float32,
            ),
            np.array([True, False, False]),
            np.array([0.0, 0.3, 3.0], dtype=np.float32),
        )
        engine = PersistentMapEngine(self.binary, policy="uniform5")
        try:
            self.assertEqual(engine.process_frame(frame)["status"], "available")
            cells = engine.map_cells_binary(budget=1)
            self.assertIn("physical_layers_binary", cells)
            self.assertEqual(cells["cell_count"], 1)
            self.assertEqual(len(cells["cells_binary"]), 68)
            layers = np.frombuffer(cells["physical_layers_binary"], dtype="<f4")
            np.testing.assert_allclose(
                layers, [1, 0, 0, 0, 0, 1, 0.3, 0.3, 0.3, 0, 1, 3, 3, 3, 0]
            )
        finally:
            engine.close()

    def test_sampled_layers_match_json_for_multiple_cells(self):
        import numpy as np

        from tests.test_layered_end_to_end import _frame
        from viewer.runtime import PersistentMapEngine

        frame = _frame(
            np.array(
                [[x, 0.01, x] for x in (0.01, 1.01, 2.01, 3.01)], dtype=np.float32
            ),
            np.ones(4, dtype=bool),
            np.zeros(4, dtype=np.float32),
        )
        engine = PersistentMapEngine(self.binary, policy="uniform5")
        try:
            self.assertEqual(engine.process_frame(frame)["status"], "available")
            for budget in (1, 2, 4):
                binary = engine.map_cells_binary(budget=budget)
                rows = engine.map_cells(budget=budget)["cells"]
                cells = np.frombuffer(binary["cells_binary"], dtype="<f4").reshape(
                    -1, 17
                )
                layers = np.frombuffer(
                    binary["physical_layers_binary"], dtype="<f4"
                ).reshape(-1, 15)
                self.assertEqual(len(rows), len(cells))
                for index, row in enumerate(rows):
                    expected = [
                        float("nan") if value is None else value
                        for value in row["physical_layers"]
                    ]
                    np.testing.assert_allclose(layers[index], expected, equal_nan=True)
                    self.assertAlmostEqual(
                        float(cells[index, 2]), float(layers[index, 1]), places=5
                    )
        finally:
            engine.close()

    def test_manual_governor_override_is_reported_and_validated(self):
        binary = self.binary
        result = subprocess.run(
            [str(binary), "--engine", "--policy", "utility_lod"],
            input="VEYRA_ENGINE 2\nG disabled\nS\nG automatic\nS\nC\n",
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        messages = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(messages[1]["governor"]["state"], "disabled")
        self.assertTrue(messages[1]["governor"]["allow_optional_splits"])
        self.assertGreater(messages[1]["governor"]["budget"]["max_active_cells"], 0)
        self.assertGreater(messages[1]["governor"]["budget"]["target_frame_time_ms"], 0)
        self.assertEqual(messages[3]["governor"]["state"], "normal")

    def test_binary_observation_transport_matches_text_map_and_evidence(self):
        from benchmarks.protocol import binary_frame_bytes, frame_records
        from benchmarks.test_runtime import frame as make_frame

        frame = make_frame()
        binary = self.binary
        reports = []
        for payload, handshake in (
            ("".join(frame_records(frame)).encode(), b"VEYRA_ENGINE 4\n"),
            (binary_frame_bytes(frame), b"VEYRA_ENGINE 4\n"),
        ):
            result = subprocess.run(
                [str(binary), "--engine", "--policy", "uniform5"],
                input=handshake + payload + b"M 100\nC\n",
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            messages = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(messages[1]["status"], "available", messages)
            self.assertIn("u", messages[2]["cells"][0])
            self.assertGreaterEqual(messages[2]["cells"][0]["u"], 0)
            self.assertLessEqual(messages[2]["cells"][0]["u"], 1)
            reports.append((messages[1]["input"], messages[1]["snapshot"], messages[2]))
        self.assertEqual(reports[0], reports[1])

    def test_batch_binary_stream_preserves_full_report_contract(self):
        from benchmarks.protocol import binary_stream_file
        from benchmarks.test_runtime import frame as make_frame

        with (
            self.subTest("native batch path"),
            tempfile.TemporaryDirectory(prefix="veyra-binary-batch-") as directory,
        ):
            stream_path = Path(directory) / "observations.stream"
            digest = binary_stream_file(
                (make_frame(frame_id=f"{index:06d}") for index in range(2)),
                stream_path,
            )
            with stream_path.open("rb") as stream_input:
                result = subprocess.run(
                    [str(self.binary), "--binary-input", "--policy", "uniform5"],
                    stdin=stream_input,
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            report = json.loads(result.stdout)
            self.assertEqual(report["stream_digest"], digest)
            self.assertEqual(report["input_frames"], 2)
            self.assertEqual(report["metrics"]["frame_count"], 2)
            self.assertEqual(len(report["frame_metrics"]), 2)

    def test_utility_text_and_binary_share_complete_frame_support(self):
        from dataclasses import replace

        import numpy as np

        from benchmarks.protocol import binary_frame_bytes, frame_records
        from benchmarks.test_runtime import frame as make_frame

        frames = []
        for index in range(3):
            frames.append(
                replace(
                    make_frame(timestamp=1.0 + index, frame_id=f"{index:06d}"),
                    points=np.array(
                        [[45.05, 0.05, 1, 0.5], [45.15, 0.05, 1, 0.5]], dtype=np.float32
                    ),
                    semantic_class=np.array([6, 9]),
                    semantic_confidence=np.ones(2),
                    ground=np.zeros(2, dtype=bool),
                    drivable=np.array(["unknown", "unknown"]),
                    height_complexity=np.zeros(2),
                    terrain_confidence=np.zeros(2),
                    motion_probability=np.zeros(2),
                    velocity_xy=np.zeros((2, 2)),
                    observation_quality=np.ones(2),
                )
            )
        reports = []
        for encode in (
            lambda f: "".join(frame_records(f)).encode(),
            binary_frame_bytes,
        ):
            result = subprocess.run(
                [str(self.binary), "--engine", "--policy", "utility_lod"],
                input=b"VEYRA_ENGINE 4\nG disabled\n"
                + b"".join(encode(f) for f in frames)
                + b"M 100\nC\n",
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            messages = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(messages[-3]["snapshot"]["point_count"], 6)
            self.assertTrue(
                messages[-3]["frame_metrics"][-1]["point_conservation"]["holds"]
            )
            cells = messages[-2]["cells"]
            person = [
                c for c in cells if c["l"] == 1 and c["ix"] == 450 and c["iy"] == 0
            ]
            self.assertEqual(len(person), 1, cells)
            self.assertEqual(person[0]["c"], 6)
            reports.append(cells)
        self.assertEqual(reports[0], reports[1])

    def test_batch_binary_stream_reports_frame_scoped_conservation_after_eviction(self):
        from benchmarks.protocol import binary_stream_file
        from benchmarks.test_runtime import frame as make_frame

        with tempfile.TemporaryDirectory(
            prefix="veyra-window-conservation-"
        ) as directory:
            stream_path = Path(directory) / "observations.stream"
            binary_stream_file(
                (
                    make_frame(
                        frame_id=f"{index:06d}",
                        pose_x=index * 250.0,
                        world_points_follow_pose=True,
                    )
                    for index in range(2)
                ),
                stream_path,
            )
            with stream_path.open("rb") as stream_input:
                result = subprocess.run(
                    [str(self.binary), "--binary-input", "--policy", "uniform5"],
                    stdin=stream_input,
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            report = json.loads(result.stdout)
            conservation = report["frame_metrics"][-1]["point_conservation"]
            self.assertTrue(conservation["holds"])
            self.assertEqual(conservation["scope"], "active_window_after_frame")

    def test_dedicated_engine_retains_bounded_history_across_1000_frames(self):
        binary = self.binary
        frame = "F 1 1 1 1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1 0\nE\n"
        result = subprocess.run(
            [str(binary), "--engine", "--policy", "distance_lod"],
            input="VEYRA_ENGINE 2\n" + frame * 1001 + "S\nR\nS\nC\n",
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        messages = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(messages[0]["status"], "ready")
        report = messages[-4]
        self.assertEqual(report["metrics"]["frame_count"], 1001)
        self.assertLessEqual(len(report["frame_metrics"]), 1)
        self.assertLess(len(json.dumps(report)), 16000)
        self.assertEqual(messages[-2]["metrics"]["frame_count"], 0)
        self.assertEqual(messages[-1]["status"], "closed")


# Clearing config

"""Visibility clearing must survive the shared product configuration boundary."""


class ClearingConfigTests(unittest.TestCase):
    def test_shared_service_forwards_clearing_to_the_persistent_mapper(self):
        from runtime.service import ProductRuntime
        from tests.test_engine_service import RUNTIME_RELATIVE, require_binary
        from tests.test_runtime_player import _write_frame

        # The Python-only CI job does not build the C++ mapper; an unbuilt
        # binary is a missing prerequisite, not a product defect.
        require_binary(self, "VEYRA_RUNTIME_BINARY", RUNTIME_RELATIVE)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _write_frame(root, "00000", "000000", 0)
            config = validate_config(
                {
                    "dataset": "rellis3d",
                    "dataset_root": str(root),
                    "sequence": "00000",
                    "map": {"clear_free_space": True},
                },
                Path.cwd(),
                check_paths=False,
            )
            runtime = ProductRuntime(Path.cwd())
            session = runtime._create_session(config)
            try:
                self.assertTrue(session.map_runner.clear_free_space)
            finally:
                session.close()
                runtime.close()

    def test_clearing_traces_beams_from_the_lidar_pose(self):
        engine = PersistentMapEngine(__file__, clear_free_space=True)
        with mock.patch("viewer.runtime.subprocess.Popen", side_effect=OSError) as run:
            engine._start()
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--sensor-height") + 1], "0")

    def test_clearing_defaults_on_and_bad_types_are_rejected(self):
        base = {"dataset": "generic", "dataset_root": "/tmp", "sequence": "00"}
        for enabled in (False, True):
            config = validate_config(
                {**base, "map": {"clear_free_space": enabled}},
                Path.cwd(),
                check_paths=False,
            )
            self.assertIs(config["map"]["clear_free_space"], enabled)
        self.assertTrue(
            validate_config(base, Path.cwd(), check_paths=False)["map"][
                "clear_free_space"
            ]
        )
        for invalid in ("false", 1, None):
            with self.assertRaisesRegex(TypeError, "boolean"):
                validate_config(
                    {**base, "map": {"clear_free_space": invalid}},
                    Path.cwd(),
                    check_paths=False,
                )


# Map pipe buffering


class MapPipeBufferingTests(unittest.TestCase):
    def test_large_response_is_read_in_chunks_without_losing_records(self):
        class CountingPipe(io.RawIOBase):
            def __init__(self, data):
                self.data = io.BytesIO(data)
                self.calls = 0

            def readable(self):
                return True

            def readinto(self, buffer):
                self.calls += 1
                return self.data.readinto(buffer)

        expected = {"status": "ok", "payload": "x" * 200_000}
        pipe = CountingPipe((json.dumps(expected) + '\n{"status":"next"}\n').encode())
        responses = queue.Queue()
        process = SimpleNamespace(stdout=pipe, poll=lambda: 0)
        PersistentMapEngine._read_stdout(None, process, responses)
        self.assertEqual(responses.get_nowait(), expected)
        self.assertEqual(responses.get_nowait(), {"status": "next"})
        self.assertEqual(responses.get_nowait()["status"], "unavailable")
        self.assertLess(pipe.calls, 20, "pipe must not issue a read per byte")


if __name__ == "__main__":
    unittest.main()
