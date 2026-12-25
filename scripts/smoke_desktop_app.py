"""Launch the built desktop app and make it map a tiny recording.

    python scripts/smoke_desktop_app.py <veyra executable> <veyra-cli executable>

Drives the running app through its own local control service, so it covers what
unit tests cannot: the release binary, its bundled Python and its mapper.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_benchmark_cache import write_tiny_generic_dataset

IDENTIFIER = "com.veyra.desktop"


def config_directory(home: Path) -> Path:
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / IDENTIFIER
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / IDENTIFIER
    return home / ".config" / IDENTIFIER


def wait(what: str, check, app: subprocess.Popen, seconds: float = 90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if app.poll() is not None:
            raise SystemExit(f"the app exited with {app.returncode} before {what}")
        value = check()
        if value:
            return value
        time.sleep(0.25)
    raise SystemExit(f"timed out waiting for {what}")


def smoke(app_path: Path, cli_path: Path, home: Path, linger: float) -> None:
    data = home / "recording"
    data.mkdir()
    write_tiny_generic_dataset(data, frames=6)
    env = dict(os.environ)
    if sys.platform != "win32":  # Windows ignores HOME for application data.
        env["HOME"] = str(home)
        env.pop("XDG_CONFIG_HOME", None)
    record = config_directory(home) / "control.json"
    if record.exists():
        raise SystemExit(f"Veyra already runs, or did not close cleanly: {record}")

    app = subprocess.Popen([str(app_path)], env=env)
    try:
        wait("its control service", record.is_file, app)
        # The record is written just after it appears.
        time.sleep(0.5)
        control = json.loads(record.read_text(encoding="utf-8"))
        client = env | {
            "VEYRA_CONTROL_ENDPOINT": control["endpoint"],
            "VEYRA_CONTROL_TOKEN_FILE": control["token_file"],
        }

        def ask(*command: str) -> dict:
            result = subprocess.run(
                [str(cli_path), *command],
                env=client,
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            reply = json.loads(result.stdout)
            if not reply["ok"]:
                raise SystemExit(f"{' '.join(command)}: {reply}")
            return reply["result"]

        settings = home / "settings.json"
        settings.write_text(
            json.dumps(
                {
                    "preset": "Balanced",
                    "dataset": "generic",
                    "dataset_root": str(data),
                    "sequence": "s",
                    "pipeline": {"semantic": {"mode": "ground_truth"}},
                    "map": {"policy": "distance_lod"},
                    "playback": {"fps": 10, "speed": 1, "full_sequence": True},
                }
            ),
            encoding="utf-8",
        )
        ask("configure", str(settings))
        ask("playback", "step")

        def built():
            status = ask("status")
            text = json.dumps(status)
            if '"state": "failed"' in text:
                raise SystemExit(f"the map was not built: {text}")
            replay = find(status, "auto_replay") or {}
            return status if replay.get("state") == "ready" else None

        wait("the map", built, app)
        print("the app started, ran its bundled engine and built a map")
        time.sleep(linger)
    finally:
        app.terminate()
        app.wait(timeout=20)
        for name in ("control.json", "control.token"):
            (record.parent / name).unlink(missing_ok=True)


def find(value, key):
    if isinstance(value, dict):
        if key in value:
            return value[key]
        value = list(value.values())
    if isinstance(value, list):
        return next((hit for item in value if (hit := find(item, key))), None)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="the desktop app's executable")
    parser.add_argument("cli", type=Path, help="the veyra-cli executable")
    parser.add_argument(
        "--linger", type=float, default=0, help="keep the window open this long"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        smoke(args.app.resolve(), args.cli.resolve(), Path(home).resolve(), args.linger)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
