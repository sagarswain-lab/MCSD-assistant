"""Configuration and filesystem layout for the MCSD offline assistant.

All mutable data lives outside the application bundle.  The only environment
variable needed for testing or custom installs is ``MCSD_HOME`` (or the
``--home`` command line option).
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Iterable

APP_NAME = "mcsd-assistant"
APP_VERSION = "1.0.0"
DEFAULT_DATA_DIR = Path.home() / ".local" / "share" / APP_NAME


def project_root() -> Path:
    """Return the source/bundle root, including when frozen by PyInstaller."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def bundled_path(*parts: str) -> Path:
    return project_root().joinpath(*parts)


def default_config() -> dict[str, Any]:
    return {
        "app": {
            "name": "MCSD Offline AI Assistant",
            "version": APP_VERSION,
            "course": "Modern Computing Systems Design (CSE 2221)",
        },
        "model": {
            "name": "Qwen2.5-1.5B-Instruct",
            "backend": "llama.cpp",
            "filename": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
            "download_url": (
                "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/"
                "resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
            ),
            "llama_server": "",
            "context_size": 4096,
            "threads": 4,
            "max_tokens": 512,
            "temperature": 0.25,
            "startup_timeout_seconds": 150,
            "request_timeout_seconds": 240,
        },
        "execution": {
            "python": "python3",
            "timeout_seconds": 10,
            "arm_timeout_seconds": 10,
            "max_output_chars": 20000,
        },
        "retrieval": {"limit": 5},
        "ui": {"show_banner": True},
    }


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class Config:
    """Resolved application configuration and paths."""

    def __init__(self, home: str | os.PathLike[str] | None = None,
                 config_file: str | os.PathLike[str] | None = None,
                 data: dict[str, Any] | None = None):
        raw_home = home or os.environ.get("MCSD_HOME") or DEFAULT_DATA_DIR
        self.home = Path(raw_home).expanduser().resolve()
        self.config_file = (
            Path(config_file).expanduser().resolve()
            if config_file else self.home / "config" / "config.json"
        )
        self.models_dir = self.home / "models"
        self.database_dir = self.home / "database"
        self.knowledge_dir = self.home / "knowledge"
        self.logs_dir = self.home / "logs"
        self.runtime_dir = self.home / "runtime"
        self.original_dir = self.knowledge_dir / "originals"
        self.exports_dir = self.knowledge_dir / "exports"
        self.db_path = self.database_dir / "mcsd.sqlite3"
        self.log_path = self.logs_dir / "mcsd.log"
        self.data: dict[str, Any] = data or default_config()
        self.load()

    # ------------------------------------------------------------------
    # Loading and persistence
    # ------------------------------------------------------------------
    def ensure_dirs(self) -> None:
        for path in (
            self.home, self.models_dir, self.database_dir, self.knowledge_dir,
            self.logs_dir, self.runtime_dir, self.original_dir, self.exports_dir,
            self.config_file.parent,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def load(self) -> None:
        self.ensure_dirs()
        merged = default_config()
        shipped = bundled_path("config.json")
        if shipped.exists() and shipped.resolve() != self.config_file.resolve():
            try:
                merged = _deep_merge(merged, json.loads(shipped.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                pass
        if self.config_file.exists():
            try:
                user = json.loads(self.config_file.read_text(encoding="utf-8"))
                if isinstance(user, dict):
                    merged = _deep_merge(merged, user)
            except (OSError, json.JSONDecodeError):
                # A corrupt config must not stop the assistant from opening.
                pass
        else:
            self.data = merged
            self.save()
        self.data = merged

    def save(self) -> None:
        self.ensure_dirs()
        tmp = self.config_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.config_file)

    def get(self, dotted: str, default: Any = None) -> Any:
        value: Any = self.data
        for part in dotted.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
        self.save()

    # ------------------------------------------------------------------
    # Executable/model discovery
    # ------------------------------------------------------------------
    @property
    def model_filename(self) -> str:
        return str(self.get("model.filename", "qwen2.5-1.5b-instruct-q4_k_m.gguf"))

    @property
    def model_path(self) -> Path:
        env_path = os.environ.get("MCSD_MODEL")
        if env_path:
            return Path(env_path).expanduser().resolve()
        configured = self.get("model.path", "")
        if configured:
            p = Path(configured).expanduser()
            return p if p.is_absolute() else (self.home / p).resolve()
        return self.models_dir / self.model_filename

    @property
    def model_ready(self) -> bool:
        path = self.model_path
        return path.is_file() and path.stat().st_size > 50 * 1024 * 1024

    @property
    def llama_server(self) -> str | None:
        configured = str(self.get("model.llama_server", "") or "").strip()
        candidates: list[str] = []
        if configured:
            candidates.append(configured)
        candidates += [
            str(self.runtime_dir / "llama-server"),
            shutil.which("llama-server") or "",
            str(bundled_path("runtime", "llama-server")),
        ]
        for candidate in candidates:
            if not candidate:
                continue
            p = Path(candidate).expanduser()
            if not p.is_absolute():
                found = shutil.which(candidate)
                if found:
                    return found
                continue
            if p.is_file():
                return str(p)
        return None

    @property
    def llama_cli(self) -> str | None:
        configured = str(self.get("model.llama_cli", "") or "").strip()
        candidates: list[str] = []
        if configured:
            candidates.append(configured)
        candidates += [
            str(self.runtime_dir / "llama-cli"),
            shutil.which("llama-cli") or "",
            str(bundled_path("runtime", "llama-cli")),
        ]
        for candidate in candidates:
            if not candidate:
                continue
            p = Path(candidate).expanduser()
            if not p.is_absolute():
                found = shutil.which(candidate)
                if found:
                    return found
                continue
            if p.is_file():
                return str(p)
        return None

    @property
    def python_executable(self) -> str | None:
        configured = str(self.get("execution.python", "python3"))
        if configured:
            found = shutil.which(configured)
            # On Windows, "python3" may resolve to the Microsoft Store
            # placeholder stub; ignore it and fall back to the running venv.
            if found and "WindowsApps" not in found:
                return found
            p = Path(configured).expanduser()
            if p.is_file():
                return str(p)
        # The running interpreter is a safe fallback for source installs.
        if not getattr(sys, "frozen", False):
            return sys.executable
        return None

    def summary(self) -> dict[str, Any]:
        return {
            "home": str(self.home),
            "database": str(self.db_path),
            "model": str(self.model_path),
            "model_ready": self.model_ready,
            "llama_server": self.llama_server,
            "python": self.python_executable,
            "config": str(self.config_file),
        }
