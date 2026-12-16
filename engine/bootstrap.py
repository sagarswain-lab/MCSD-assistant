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
LLAMA_BINARIES = {"llama-server", "llama-cli", "llama"}


def download_llama_runtime(config: Config,
                           progress: Callable[[int, int], None] | None = None) -> Path:
    """Download a pinned llama.cpp Ubuntu x64 CPU release into the data dir.

    The binaries and shared libraries (including the ``.so`` symlinks they
    depend on) are kept outside the AppImage so the application can replace or
    update llama.cpp independently.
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
        for path in sorted(extract_root.rglob("*")):
            target = config.runtime_dir / path.name
            if path.is_symlink():
                # Shared libraries are referenced through SONAME symlinks
                # (libllama.so.1 -> libllama.so.1.1.1); they must be preserved
                # or the dynamic loader cannot start llama-server.
                link_name = os.readlink(path)
                if target.exists() or target.is_symlink():
                    target.unlink()
                os.symlink(link_name, target)
                copied += 1
            elif path.is_file():
                if target.is_symlink():
                    target.unlink()
                shutil.copy2(path, target)
                if path.name in LLAMA_BINARIES:
                    os.chmod(target, 0o755)
                copied += 1
        if copied == 0:
            raise SetupError("The downloaded llama.cpp archive did not contain any files.")
        if not (config.runtime_dir / "llama-server").exists():
            raise SetupError("llama-server was not found in the downloaded archive.")
        if not os.access(config.runtime_dir / "llama-server", os.X_OK):
            os.chmod(config.runtime_dir / "llama-server", 0o755)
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
    """Extract an archive while blocking path traversal.

    Regular files, directories and symlinks/hardlinks whose target stays
    inside ``destination`` are kept (llama.cpp ships shared-library symlinks
    that are required at runtime).
    """
    root = destination.resolve()
    safe_members: list[tarfile.TarInfo] = []
    total = 0
    max_bytes = 2 * 1024 * 1024 * 1024

    def within(candidate: Path) -> bool:
        try:
            candidate.relative_to(root)
            return True
        except ValueError:
            return False

    for member in tar.getmembers():
        target = (destination / member.name).resolve()
        if not within(target) and target != root:
            raise SetupError(f"Unsafe path in archive: {member.name}")
        if member.isdir():
            safe_members.append(member)
            continue
        if member.issym():
            link_target = (target.parent / member.linkname).resolve()
            if not within(link_target):
                # A link pointing outside the extraction root is not needed
                # for the runtime and could escape the target directory.
                continue
            safe_members.append(member)
            continue
        if member.islnk():
            link_target = (destination / member.linkname).resolve()
            if not within(link_target):
                continue
            safe_members.append(member)
            continue
        if not member.isfile():
            continue
        total += max(0, member.size)
        if total > max_bytes:
            raise SetupError("The llama.cpp archive is unexpectedly large.")
        safe_members.append(member)
    try:
        tar.extractall(destination, members=safe_members, filter="fully_trusted")
    except TypeError:  # Python without extraction filters
        tar.extractall(destination, members=safe_members)
