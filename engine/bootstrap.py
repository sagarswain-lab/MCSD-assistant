"""Online setup helpers: model and llama.cpp CPU runtime downloads."""
from __future__ import annotations

import os
import platform
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Callable

from config import Config


class SetupError(RuntimeError):
    pass


LLAMA_RELEASE = "b13361"
LLAMA_URL = (
    "https://github.com/ggml-org/llama.cpp/releases/download/"
    f"{LLAMA_RELEASE}/llama-{LLAMA_RELEASE}-bin-ubuntu-x64.tar.gz"
)


def download_llama_runtime(config: Config,
                           progress: Callable[[int, int], None] | None = None) -> Path:
    """Download a pinned llama.cpp Ubuntu x64 CPU release into the data dir.

    The binaries and shared libraries are kept outside the AppImage so the
    application can replace or update llama.cpp independently.
    """
    if platform.system().lower() != "linux":
        raise SetupError("Automatic llama.cpp runtime installation is supported on Linux only.")
    machine = platform.machine().lower()
    if machine not in {"x86_64", "amd64"}:
        raise SetupError(f"Pinned runtime is x86_64; detected {machine}. Install llama.cpp manually.")
    config.runtime_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mcsd_llama_") as temp:
        archive = Path(temp) / "llama.tar.gz"
        _download(LLAMA_URL, archive, progress)
        extract_root = Path(temp) / "extract"
        extract_root.mkdir()
        with tarfile.open(archive, "r:gz") as tar:
            _safe_extract(tar, extract_root)
        # Copy all binaries/shared libraries to runtime/ without nesting the
        # release directory, so config.llama_server can find llama-server.
        copied = 0
        for path in extract_root.rglob("*"):
            if not path.is_file():
                continue
            if path.name.startswith("llama-") or path.suffix in {".so", ".so.0"} or ".so." in path.name:
                target = config.runtime_dir / path.name
                shutil.copy2(path, target)
                if path.name in {"llama-server", "llama-cli"}:
                    os.chmod(target, 0o755)
                copied += 1
        if not (config.runtime_dir / "llama-server").exists():
            raise SetupError("llama-server was not found in the downloaded archive.")
    return config.runtime_dir / "llama-server"


def _download(url: str, target: Path, progress: Callable[[int, int], None] | None) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "MCSD-Assistant/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response, target.open("wb") as handle:
            total = int(response.headers.get("Content-Length", "0"))
            downloaded = 0
            while True:
                chunk = response.read(1024 * 512)
                if not chunk:
                    break
                handle.write(chunk)
                downloaded += len(chunk)
                if progress:
                    progress(downloaded, total)
    except Exception as exc:
        raise SetupError(f"Download failed: {exc}") from exc


def _safe_extract(tar: tarfile.TarFile, destination: Path) -> None:
    root = destination.resolve()
    safe_members: list[tarfile.TarInfo] = []
    total = 0
    max_bytes = 2 * 1024 * 1024 * 1024
    for member in tar.getmembers():
        target = (destination / member.name).resolve()
        if not str(target).startswith(str(root) + os.sep) and target != root:
            raise SetupError(f"Unsafe path in archive: {member.name}")
        if member.issym() or member.islnk():
            # Not needed for this runtime archive and could escape the target.
            continue
        if member.isdir():
            safe_members.append(member)
            continue
        if not member.isfile():
            continue
        total += max(0, member.size)
        if total > max_bytes:
            raise SetupError("The llama.cpp archive is unexpectedly large.")
        safe_members.append(member)
    tar.extractall(destination, members=safe_members)
