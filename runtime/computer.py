"""What this computer can do, and the profile that suits it.

Used to preselect a quality profile and to say where the neural network will
run. Nothing here imports PyTorch: opening a recording must stay instant.
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import sys
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

# A 16 GB computer reports a little less; so does an 8 GB one.
QUALITY_MEMORY_GB, SMALL_MEMORY_GB = 15.0, 7.0
SMALL_CORES = 4


def _ask(*command: str) -> str:
    """Output of a system query, or nothing if it is missing or slow."""
    options = (
        {"creationflags": subprocess.CREATE_NO_WINDOW}
        if sys.platform == "win32"
        else {}
    )
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=5, check=False, **options
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def memory_gb() -> float | None:
    if sys.platform == "win32":

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong)
                for name in ("total", "free", "tp", "fp", "tv", "fv", "fe")
            ]

        status = Status(length=ctypes.sizeof(Status))
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return status.total / 2**30
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except (OSError, ValueError):
        return None


def nvidia_name() -> str | None:
    tool = shutil.which("nvidia-smi")
    names = _ask(tool, "--query-gpu=name", "--format=csv,noheader") if tool else ""
    return names.splitlines()[0].strip() if names else None


def torch_has_cuda() -> bool:
    """Whether the installed PyTorch was built for NVIDIA GPUs.

    On Windows, plain ``pip install torch`` gives one that was not.
    """
    spec = find_spec("torch")
    folders = spec.submodule_search_locations if spec else None
    return any(
        (Path(folder) / "lib" / name).is_file()
        for folder in folders or ()
        for name in ("torch_cuda.dll", "libtorch_cuda.so")
    )


def suggest(memory: float | None, cores: int | None, capable_gpu: bool) -> str:
    if (memory is not None and memory < SMALL_MEMORY_GB) or (cores or 8) < SMALL_CORES:
        return "performance"
    if capable_gpu and memory is not None and memory >= QUALITY_MEMORY_GB:
        return "quality"
    return "balanced"


@lru_cache(maxsize=1)
def describe() -> dict:
    """``network`` is where PyTorch would run: ``mps``, ``cuda`` or ``cpu``.

    ``gpu_unused`` names an NVIDIA GPU the installed PyTorch cannot drive.
    """
    memory, cores = memory_gb(), os.cpu_count()
    apple = sys.platform == "darwin" and platform.machine() == "arm64"
    nvidia = None if sys.platform == "darwin" else nvidia_name()
    usable = apple or (nvidia is not None and torch_has_cuda())
    name = (
        (_ask("sysctl", "-n", "machdep.cpu.brand_string") or "Apple silicon")
        if apple
        else nvidia
    )
    return {
        "gpu": f"the {name} GPU" if usable else None,
        "gpu_unused": nvidia if nvidia and not usable else None,
        "network": "mps" if apple else "cuda" if usable else "cpu",
        "memory_gb": round(memory, 1) if memory is not None else None,
        "cores": cores,
        "profile": suggest(memory, cores, apple or nvidia is not None),
    }
