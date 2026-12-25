"""The localhost server: same runtime, and nothing for other sites to reach."""

import http.client
import json
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from runtime import web
from tests.test_benchmark_cache import write_tiny_generic_dataset


class WebServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        page = root / "dist"
        page.mkdir()
        (page / "index.html").write_text("<title>Veyra</title>", encoding="utf-8")
        (page / "app.js").write_text("1", encoding="utf-8")
        (page / "map.webp").write_bytes(b"RIFF")
        (root / "secret.txt").write_text("no", encoding="utf-8")
        (root / "folder").mkdir()
        (root / ".hidden").mkdir()
        cls.root = root
        with mock.patch.object(web, "mapper_path", return_value=root / "mapper"):
            cls.server = web.create_server(Path.cwd(), page, "127.0.0.1", 0)
        cls.bridge = cls.server.RequestHandlerClass.bridge
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.bridge.close()
        cls.directory.cleanup()

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(
            method, path, body, {k.replace("_", "-"): v for k, v in headers.items()}
        )
        response = connection.getresponse()
        return response, response.read()

    def command(self, name, args=None, **headers):
        body = json.dumps({"command": name, "args": args or {}})
        headers.setdefault("Content_Type", "application/json")
        response, data = self.request("POST", "/api/command", body, **headers)
        return response.status, json.loads(data)

    def test_serves_the_page_and_nothing_outside_it(self):
        response, data = self.request("GET", "/")
        self.assertEqual((response.status, data), (200, b"<title>Veyra</title>"))
        response, _ = self.request("GET", "/app.js")
        self.assertEqual(response.getheader("Content-Type"), "text/javascript")
        response, _ = self.request("GET", "/map.webp")
        self.assertEqual(response.getheader("Content-Type"), "image/webp")
        for path in ("/../secret.txt", "/..%2fsecret.txt", "/missing", "/api/x"):
            self.assertEqual(self.request("GET", path)[0].status, 404, path)

    def test_commands_reach_the_runtime(self):
        status, reply = self.command("status")
        self.assertEqual((status, reply["ok"]), (200, True))
        self.assertEqual(reply["status"]["state"], "unconfigured")
        status, reply = self.command("no-such-command")
        self.assertEqual((status, reply["ok"]), (200, False))

    def test_a_page_cannot_choose_the_mapper_or_stop_the_server(self):
        with mock.patch.object(self.bridge.runtime, "submit") as submit:
            submit.side_effect = lambda request: self.bridge._pending[
                request["id"]
            ].put({"ok": True})
            self.command("configure", {"config": {"map": {"executable": "/bin/sh"}}})
        sent = submit.call_args.args[0]["args"]["config"]["map"]["executable"]
        self.assertEqual(sent, str(self.root / "mapper"))
        self.assertEqual(self.command("shutdown")[0], 400)

    def test_other_sites_are_refused(self):
        self.assertEqual(self.command("status", Host="evil.example")[0], 403)
        self.assertEqual(self.command("status", Origin="http://evil.example")[0], 403)
        self.assertEqual(self.command("status", Origin="null")[0], 403)
        self.assertEqual(self.command("status", Content_Type="text/plain")[0], 415)
        response, _ = self.request("GET", "/api/folders", Host="evil.example")
        self.assertEqual(response.status, 403)
        origin = f"http://localhost:{self.port}"
        self.assertEqual(self.command("status", Origin=origin)[0], 200)

    def test_malformed_requests_are_answered(self):
        for body in ("{", "[]", '{"command": "status", "args": 3}'):
            response, _ = self.request(
                "POST", "/api/command", body, Content_Type="application/json"
            )
            self.assertEqual(response.status, 400, body)
        response, _ = self.request("POST", "/api/command", "x" * (web.MAX_BODY + 1))
        self.assertEqual(response.status, 413)

    def test_folders_list_one_level_without_hidden_ones(self):
        _, data = self.request("GET", f"/api/folders?path={self.root}")
        listing = json.loads(data)
        self.assertEqual(listing["folders"], ["dist", "folder"])
        self.assertEqual(listing["parent"], str(self.root.resolve().parent))
        response, _ = self.request("GET", "/api/folders?path=/no/such/folder")
        self.assertEqual(response.status, 400)

    def test_events_start_with_the_status_and_announce_frames(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request("GET", "/api/events")
        stream = connection.getresponse()
        first = json.loads(stream.readline().removeprefix(b"data: "))
        self.assertEqual(first["type"], "status")
        payload = struct.pack("<2f", 1.5, 2.5)
        self.bridge.runtime.outbox.publish(
            {"type": "visualization", "index": 3}, payload
        )
        seen = []
        while "frame" not in seen:
            line = stream.readline()
            if line.startswith(b"data: "):
                seen.append(json.loads(line.removeprefix(b"data: "))["type"])
        _, packet = self.request("GET", "/api/frame")
        magic, _, _, head, size = struct.unpack_from("<4sHHII", packet)
        self.assertEqual((magic, size), (b"VYRA", len(payload)))
        self.assertEqual((16 + head) % 4, 0, "floats must be aligned for the page")
        self.assertEqual(json.loads(packet[16 : 16 + head])["index"], 3)
        self.assertEqual(packet[16 + head :], payload)

    def test_saved_scans_need_a_finished_map_and_a_position(self):
        for path in ("/api/replay?position=0", "/api/replay?position=x", "/api/replay"):
            response, body = self.request("GET", path)
            self.assertEqual(response.status, 400, path)
            self.assertIn("error", json.loads(body))

    def test_only_the_announced_report_is_readable(self):
        self.assertEqual(self.request("GET", "/api/report")[0].status, 400)
        report = self.root / "report.json"
        report.write_text('{"schema_version": 2}', encoding="utf-8")
        with mock.patch.object(self.bridge, "_report", str(report)):
            _, data = self.request("GET", "/api/report?path=/etc/hosts")
        self.assertEqual(json.loads(data), {"schema_version": 2})


REPO = Path(__file__).resolve().parents[1]


def built_mapper():
    try:
        return web.mapper_path(REPO)
    except FileNotFoundError:
        return None


@unittest.skipUnless(built_mapper(), "build veyra_runtime to run the whole flow")
class WholeFlowTests(unittest.TestCase):
    """Open, build, play and seek a recording with the real mapper."""

    def test_a_recording_becomes_a_map_that_plays(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            root = Path(directory)
            (root / "index.html").write_text("page", encoding="utf-8")
            data = root / "recording"
            data.mkdir()
            write_tiny_generic_dataset(data, frames=6)
            home = {"HOME": directory, "USERPROFILE": directory}
            with mock.patch.dict("os.environ", home):
                server = web.create_server(REPO, root, "127.0.0.1", 0)
                bridge = server.RequestHandlerClass.bridge
                try:
                    self.walk(bridge, data)
                finally:
                    bridge.command("reset", {})
                    bridge.close()
                    server.server_close()

    def ask(self, bridge, name, **args):
        reply = bridge.command(name, args)
        self.assertTrue(reply["ok"], reply)
        return reply

    def wait(self, bridge, done, what):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            status = bridge.runtime.status()
            if done(status):
                return status
            time.sleep(0.05)
        self.fail(f"{what} did not happen: {status}")

    def frame(self, bridge):
        packet = bridge.latest_frame()
        head = struct.unpack_from("<4sHHII", packet)[3]
        return json.loads(packet[16 : 16 + head]), packet

    def walk(self, bridge, data):
        found = self.ask(bridge, "datasets", dataset="auto", root=str(data))["result"]
        self.assertEqual(found["sequences"][0]["frames"], 6)
        self.assertFalse(found["neural"]["available"])
        self.ask(
            bridge,
            "configure",
            config={
                "preset": "Balanced",
                "dataset": found["dataset"],
                "dataset_root": found["root"],
                "sequence": "s",
                "pipeline": {"semantic": {"mode": "ground_truth"}},
                "map": {"policy": "distance_lod"},
                "playback": {"fps": 10, "speed": 1, "full_sequence": True},
            },
        )
        self.ask(bridge, "step")
        built = self.wait(
            bridge,
            lambda s: s["auto_replay"]["state"] in ("ready", "failed"),
            "the build",
        )
        self.assertEqual(built["auto_replay"]["state"], "ready", built)
        # The page reads the finished map scan by scan, in any order.
        for index in (5, 0, 3):
            packet = bridge.replay_frame(index)
            head = struct.unpack_from("<4sHHII", packet)[3]
            self.assertEqual((16 + head) % 4, 0)
            self.assertEqual(json.loads(packet[16 : 16 + head])["index"], index)
        with self.assertRaisesRegex(ValueError, "out of range"):
            bridge.replay_frame(6)
        self.ask(bridge, "replay_open", path=built["auto_replay"]["path"], fps=10)
        self.ask(bridge, "start")
        self.wait(bridge, lambda s: s["index"] == 5, "playing to the last frame")
        self.ask(bridge, "pause")
        self.ask(bridge, "seek", index=3)
        deadline = time.monotonic() + 10
        while self.frame(bridge)[0]["index"] != 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        metadata, packet = self.frame(bridge)
        self.assertEqual(metadata["index"], 3)
        self.assertGreater(metadata["cells"]["count"], 100)
        self.assertGreater(len(packet), 10_000)
        self.ask(bridge, "replay_close")


class MapperPathTests(unittest.TestCase):
    def test_finds_unix_windows_and_packaged_builds(self):
        cases = (
            ("linux", "build/apps/runtime/veyra_runtime"),
            ("win32", "build/apps/runtime/Release/veyra_runtime.exe"),
            ("win32", "bin/veyra_runtime.exe"),
        )
        for platform, name in cases:
            with (
                self.subTest(name),
                tempfile.TemporaryDirectory() as directory,
                mock.patch.object(web.sys, "platform", platform),
            ):
                target = Path(directory) / name
                target.parent.mkdir(parents=True)
                target.touch()
                self.assertEqual(web.mapper_path(Path(directory)), target)

    def test_a_missing_build_says_how_to_make_it(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            self.assertRaisesRegex(FileNotFoundError, "cmake --build"),
        ):
            web.mapper_path(Path(directory))


if __name__ == "__main__":
    unittest.main()
