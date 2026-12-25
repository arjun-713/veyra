"""Fetch a pinned, checksum-verified public model into ignored data.

Run from repository root: python -m scripts.fetch_semantic_model [manifest]
[destination]. The default manifest is SalsaNext; configs/waffleiron-model.json is
the PandaSet network. Use ~/.cache/veyra/models as the destination for the
packaged app. No archive code is executed and only manifest-listed files are extracted.
"""

import hashlib
import json
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path


def fetch(destination: Path, manifest_path: Path) -> Path:
    manifest = json.loads(manifest_path.read_text())
    destination.mkdir(parents=True, exist_ok=True)
    files = manifest["files"]
    if all(
        (destination / name).is_file()
        and hashlib.sha256((destination / name).read_bytes()).hexdigest() == digest
        for name, digest in files.items()
    ):
        return destination / manifest["model"]
    with tempfile.TemporaryDirectory(prefix="veyra-model-") as directory:
        archive = Path(directory) / "model.zip"
        with (
            urllib.request.urlopen(manifest["url"], timeout=60) as response,
            archive.open("wb") as output,
        ):
            size = 0
            while block := response.read(1024 * 1024):
                size += len(block)
                if size > manifest["size_bytes"]:
                    raise ValueError("model exceeds declared download size")
                output.write(block)
        if (
            size != manifest["size_bytes"]
            or hashlib.sha256(archive.read_bytes()).hexdigest() != manifest["sha256"]
        ):
            raise ValueError("model archive checksum/size mismatch")
        # ``members`` names the archive entry of a file installed elsewhere.
        members = manifest.get("members", {})
        limit = manifest.get("member_limit_bytes", 64 * 1024 * 1024)
        is_tar = tarfile.is_tarfile(archive)
        with tarfile.open(archive) if is_tar else zipfile.ZipFile(archive) as source:
            verified = {}
            for name, digest in files.items():
                target = destination / name
                if not target.resolve().is_relative_to(destination.resolve()):
                    raise ValueError("unsafe model member path")
                member = members.get(name, name)
                info = source.getmember(member) if is_tar else source.getinfo(member)
                if (info.size if is_tar else info.file_size) > limit:
                    raise ValueError("model member exceeds size limit")
                stream = source.extractfile(info) if is_tar else source.open(info)
                if stream is None:
                    raise ValueError(f"model member is not a file: {name}")
                with stream:
                    content = stream.read()
                if hashlib.sha256(content).hexdigest() != digest:
                    raise ValueError(f"model member checksum mismatch: {name}")
                verified[target] = content
            for target, content in verified.items():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
    return destination / manifest["model"]


if __name__ == "__main__":
    repo = Path(__file__).resolve().parents[1]
    manifest = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    destination = Path(sys.argv[2]).expanduser() if len(sys.argv) > 2 else None
    print(
        fetch(
            destination or repo / "data/cache/models",
            manifest or repo / "configs/salsanext-model.json",
        )
    )
