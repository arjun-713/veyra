"""Serve the Veyra app in a browser: ``python -m runtime.web``.

The page is the same build the desktop app embeds, and the commands reach the
same ``ProductRuntime``. Only the transport differs: JSON over HTTP, a
server-sent event stream, and one endpoint returning the newest map frame.

This service reads local files for whoever can reach it, so it binds to the
loopback interface and refuses requests addressed to any other host name (DNS
rebinding) or sent by another site's page.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import queue
import sys
import threading
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .protocol import encode_head
from .replay_cache import ReplayReader
from .service import ProductRuntime

MAX_BODY = 65536
# Loading the network and its GPU kernels can take most of a minute.
COMMAND_TIMEOUT_S = 600
KEEPALIVE_S = 15
EVENT_BACKLOG = 256
DATASET_COMMANDS = ("configure", "config_validate")

MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript",
    ".css": "text/css",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


def mapper_path(repo: Path) -> Path:
    """The mapper of a packaged backend, else of a development build."""
    name = "veyra_runtime.exe" if sys.platform == "win32" else "veyra_runtime"
    build = repo / "build/apps/runtime"
    candidates = (repo / "bin" / name, build / name, build / "Release" / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "the C++ mapper is not built. Run: cmake -S . -B build "
        "-DCMAKE_BUILD_TYPE=Release -DVEYRA_BUILD_APPS=ON, then "
        "cmake --build build --config Release"
    )


def list_folders(raw: str | None) -> dict:
    """One level of folders for the page's folder picker."""
    folder = Path(raw).expanduser() if raw else Path.home()
    folder = folder.resolve()
    if not folder.is_dir():
        raise ValueError(f"not a folder: {folder}")
    names = []
    for entry in os.scandir(folder):
        try:
            if entry.is_dir() and not entry.name.startswith((".", "$")):
                names.append(entry.name)
        except OSError:
            continue
    parent = str(folder.parent) if folder.parent != folder else None
    return {
        "path": str(folder),
        "parent": parent,
        "folders": sorted(names, key=str.casefold),
        "separator": os.sep,
    }


class Bridge:
    """One runtime shared by every open tab."""

    def __init__(self, repo: Path):
        self.repo = repo
        self.mapper = mapper_path(repo)
        self.runtime = ProductRuntime(repo)
        self._pending: dict[str, queue.Queue] = {}
        self._listeners: set[queue.Queue] = set()
        self._lock = threading.Lock()
        self._frame = b""
        self._report: str | None = None
        for target in (self.runtime.run, self._dispatch):
            threading.Thread(target=target, daemon=True).start()

    def _dispatch(self) -> None:
        while True:
            item = self.runtime.outbox.take()
            if item is None:
                if self.runtime.outbox.closed:
                    return
                continue
            metadata, payload = item
            kind = metadata.get("type")
            if kind == "response":
                with self._lock:
                    waiting = self._pending.pop(metadata.get("id"), None)
                if waiting is not None:
                    waiting.put(metadata)
                continue
            if kind == "visualization":
                self._frame = _aligned_packet(metadata, payload)
                metadata = {"type": "frame"}
            elif kind == "benchmark" and isinstance(metadata.get("artifact"), str):
                self._report = metadata["artifact"]
            self._broadcast(metadata)

    def _broadcast(self, event: dict) -> None:
        with self._lock:
            for listener in self._listeners:
                try:
                    listener.put_nowait(event)
                except queue.Full:
                    # A stalled tab loses events; the next status restores it.
                    pass

    def subscribe(self) -> queue.Queue:
        listener: queue.Queue = queue.Queue(maxsize=EVENT_BACKLOG)
        listener.put({"type": "status", **self.runtime.status()})
        if self._frame:
            listener.put({"type": "frame"})
        with self._lock:
            self._listeners.add(listener)
        return listener

    def unsubscribe(self, listener: queue.Queue) -> None:
        with self._lock:
            self._listeners.discard(listener)

    def latest_frame(self) -> bytes:
        return self._frame

    def replay_frame(self, position: int) -> bytes:
        """One scan of the map the runtime last finished, and of no other file."""
        ready = self.runtime.status()["auto_replay"]
        if ready.get("state") != "ready" or not ready.get("path"):
            raise ValueError("no finished map is open")
        with ReplayReader(ready["path"]) as reader:
            return _aligned_packet(*reader.read_frame(position))

    def report(self) -> dict:
        """The benchmark report the runtime last announced, and no other file."""
        if self._report is None:
            raise ValueError("no measurement has finished in this session")
        return json.loads(Path(self._report).read_text(encoding="utf-8"))

    def command(self, name: str, args: dict) -> dict:
        if name == "shutdown":
            raise ValueError("stop the server from its terminal")
        if name in DATASET_COMMANDS and isinstance(args.get("config"), dict):
            config = dict(args["config"])
            config["map"] = {
                **(config.get("map") or {}),
                "executable": str(self.mapper),
            }
            args = {**args, "config": config}
        request_id = uuid.uuid4().hex
        reply: queue.Queue = queue.Queue(maxsize=1)
        with self._lock:
            self._pending[request_id] = reply
        self.runtime.submit({"id": request_id, "command": name, "args": args})
        try:
            return reply.get(timeout=COMMAND_TIMEOUT_S)
        except queue.Empty:
            with self._lock:
                self._pending.pop(request_id, None)
            raise TimeoutError(f"{name} did not finish in time") from None

    def close(self) -> None:
        self.runtime.stopping.set()


def _aligned_packet(metadata: dict, payload: bytes) -> bytes:
    """A VYRA message whose float sections start on a four-byte boundary."""
    head = encode_head(metadata, payload)
    padding = -len(head) % 4
    if padding:
        # JSON ignores trailing spaces; the header length must count them.
        head = (
            head[:8]
            + (len(head) - 16 + padding).to_bytes(4, "little")
            + head[12:]
            + b" " * padding
        )
    return head + bytes(payload)


class Handler(http.server.BaseHTTPRequestHandler):
    bridge: Bridge
    page: Path
    hosts: frozenset[str]
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value, status: int = 200) -> None:
        self._send(status, json.dumps(value).encode(), "application/json")

    def _allowed(self) -> bool:
        if self.headers.get("Host", "").lower() not in self.hosts:
            self._json({"error": "unknown host"}, 403)
            return False
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc.lower() not in self.hosts:
            self._json({"error": "cross-site request refused"}, 403)
            return False
        return True

    def do_GET(self):
        if not self._allowed():
            return
        url = urlsplit(self.path)
        try:
            if url.path == "/api/events":
                self._events()
            elif url.path == "/api/frame":
                self._send(200, self.bridge.latest_frame(), "application/octet-stream")
            elif url.path == "/api/replay":
                position = int(parse_qs(url.query).get("position", [""])[0])
                packet = self.bridge.replay_frame(position)
                self._send(200, packet, "application/octet-stream")
            elif url.path == "/api/folders":
                requested = parse_qs(url.query).get("path", [None])[0]
                self._json(list_folders(requested))
            elif url.path == "/api/report":
                self._json(self.bridge.report())
            elif url.path.startswith("/api/"):
                self._json({"error": "not found"}, 404)
            else:
                self._static(url.path)
        except (BrokenPipeError, ConnectionError):
            self.close_connection = True
        except (ValueError, OSError) as error:
            self._json({"error": str(error)}, 400)

    def do_POST(self):
        # The body is read first: a kept-alive connection must not start its
        # next request in the middle of this one.
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            self._json({"error": "request too large"}, 413)
            return
        body = self.rfile.read(length)
        if not self._allowed():
            return
        # A cross-site form cannot send this type without a CORS preflight.
        if self.headers.get_content_type() != "application/json":
            self._json({"error": "expected JSON"}, 415)
            return
        try:
            request = json.loads(body)
            if urlsplit(self.path).path != "/api/command":
                self._json({"error": "not found"}, 404)
                return
            if not isinstance(request, dict) or not isinstance(
                request.get("args", {}), dict
            ):
                raise TypeError("expected {command, args}")
            self._json(
                self.bridge.command(
                    str(request.get("command")), request.get("args", {})
                )
            )
        except (TypeError, ValueError, TimeoutError) as error:
            self._json({"error": str(error)}, 400)

    def _events(self) -> None:
        listener = self.bridge.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            while not self.bridge.runtime.stopping.is_set():
                try:
                    event = listener.get(timeout=KEEPALIVE_S)
                    self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        finally:
            self.bridge.unsubscribe(listener)

    def _static(self, path: str) -> None:
        target = (self.page / path.lstrip("/")).resolve()
        if target == self.page:
            target = self.page / "index.html"
        if not target.is_relative_to(self.page) or not target.is_file():
            self._json({"error": "not found"}, 404)
            return
        # Fixed types: Windows reads them from the registry, which can call .js
        # text/plain, and Python before 3.13 does not know .webp.
        kind = MEDIA_TYPES.get(target.suffix)
        self._send(200, target.read_bytes(), kind or "application/octet-stream")


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


def create_server(repo: Path, page: Path, host: str, port: int) -> Server:
    page = page.resolve()
    if not (page / "index.html").is_file():
        raise FileNotFoundError(
            f"the interface is not built ({page} is missing). "
            "Run: npm ci && npm run build, in apps/desktop"
        )
    bridge = Bridge(repo)
    handler = type("BoundHandler", (Handler,), {"bridge": bridge, "page": page})
    try:
        server = Server((host, port), handler)
    except OSError:
        bridge.close()
        raise
    bound = server.server_address[1]
    handler.hosts = frozenset(
        f"{name}:{bound}" for name in ("127.0.0.1", "localhost", "[::1]")
    )
    return server


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Run Veyra in a web browser")
    parser.add_argument("--repo", type=Path, default=root)
    parser.add_argument("--page", type=Path, default=None, help="built interface")
    parser.add_argument("--port", type=int, default=8760)
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="interface to bind; requests must still be addressed to localhost",
    )
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    try:
        server = create_server(
            repo, args.page or repo / "apps/desktop/dist", args.host, args.port
        )
    except OSError as error:
        print(f"Veyra could not start: {error}", file=sys.stderr)
        return 1
    address = f"http://localhost:{server.server_address[1]}/"
    print(f"Veyra is running at {address}  (Ctrl+C stops it)", flush=True)
    if not args.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.RequestHandlerClass.bridge.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
