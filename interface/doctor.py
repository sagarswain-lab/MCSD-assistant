"""Environment and installation diagnostics (`mcsd doctor`)."""
from __future__ import annotations

import os
import platform
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

from config import Config
from database.db import Database
from engine.arm_runner import ArmRunner
from engine.llm import LLMEngine
from engine.python_runner import PythonRunner

CHECK_STYLES = {"ok": "green", "warn": "yellow", "fail": "red", "info": "cyan"}


def _os_release() -> tuple[str, str]:
    path = Path("/etc/os-release")
    if not path.exists():
        return platform.system(), platform.release()
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value.strip().strip('"')
    name = values.get("PRETTY_NAME", platform.platform())
    version = values.get("VERSION_ID", "")
    return name, version


def _ram_gb() -> float | None:
    try:
        if os.name != "nt":
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 ** 3)
        import ctypes
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        stat = MemoryStatus()
        stat.dwLength = ctypes.sizeof(MemoryStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return stat.ullTotalPhys / (1024 ** 3)
    except Exception:
        return None


def run_doctor(config: Config, db: Database, console: Console | None = None) -> tuple[bool, list[dict[str, str]]]:
    console = console or Console()
    checks: list[dict[str, str]] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"name": name, "status": status, "detail": detail})

    os_name, version = _os_release()
    if os_name.lower().startswith("ubuntu"):
        major = version.split(".")[0] if version else ""
        if major in {"22", "24", "26"}:
            add("Ubuntu", "ok", f"{os_name} ({version})")
        else:
            add("Ubuntu", "warn", f"{os_name} ({version}); 22.04/24.04 are the tested targets")
    else:
        add("Operating system", "warn", f"{os_name}; Linux/Ubuntu is the supported target")
    ram = _ram_gb()
    if ram is None:
        add("RAM", "info", "Could not determine")
    elif ram >= 7.0:
        add("RAM", "ok", f"{ram:.1f} GB available (8 GB target)")
    elif ram >= 4.0:
        add("RAM", "warn", f"{ram:.1f} GB; model may be slow")
    else:
        add("RAM", "fail", f"{ram:.1f} GB; 8 GB recommended")

    if sys.version_info >= (3, 9):
        add("Application Python", "ok", platform.python_version())
    else:
        add("Application Python", "fail", platform.python_version())

    try:
        usage = shutil.disk_usage(str(config.home))
        free_gb = usage.free / (1024 ** 3)
        add("Disk space", "ok" if free_gb > 2 else "warn", f"{free_gb:.1f} GB free")
    except OSError as exc:
        add("Disk space", "warn", str(exc))

    writable = True
    try:
        test_file = config.home / ".doctor_write_test"
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink()
    except OSError:
        writable = False
    add("Data directory", "ok" if writable else "fail", str(config.home))

    model = config.model_path
    if config.model_ready:
        size_gb = model.stat().st_size / (1024 ** 3)
        add("Qwen model", "ok", f"{model.name} ({size_gb:.2f} GB)")
    elif model.exists():
        add("Qwen model", "warn", f"{model} exists but is too small/incomplete")
    else:
        add("Qwen model", "warn", f"Not installed at {model}")

    llm = LLMEngine(config)
    llm_status = llm.status()
    if config.llama_server:
        add("llama.cpp", "ok", config.llama_server)
    else:
        add("llama.cpp", "warn", "llama-server not found (retrieval/execution still work)")
    add("AI backend", "ok" if llm_status.ready else "warn", llm_status.detail)

    try:
        with db.connection() as conn:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        stats = db.stats()
        fts = db.fts5_available()
        add(
            "SQLite/FTS5", "ok" if integrity == "ok" and fts else "warn",
            f"integrity={integrity}; FTS5={'yes' if fts else 'no'}; "
            f"{stats['documents']} docs, {stats['questions']} questions",
        )
    except sqlite3.Error as exc:
        add("SQLite/FTS5", "fail", str(exc))

    python_runner = PythonRunner(config)
    if config.python_executable:
        result = python_runner.run("print('mcsd-python-ok')")
        if result.ok and "mcsd-python-ok" in result.stdout:
            add("Python execution", "ok", config.python_executable)
        else:
            add("Python execution", "fail", result.stderr or result.syntax_error or "failed")
    else:
        add("Python execution", "fail", "No python3 interpreter found")

    arm = ArmRunner(config)
    arm_status = arm.status()
    if arm_status["available"]:
        add(
            "ARM toolchain", "ok",
            f"assembler={arm_status['assembler']}; emulator={arm_status['emulator']}",
        )
    else:
        add(
            "ARM toolchain", "warn",
            "Not installed; ARM syntax review and static simulation remain available",
        )
    add(
        "Internet", "info",
        "Not required for startup, retrieval, practice, Python execution, or local inference",
    )

    table = Table(title="MCSD Doctor", header_style="bold cyan")
    table.add_column("Check", style="cyan")
    table.add_column("Result")
    table.add_column("Detail", overflow="fold")
    for check in checks:
        style = CHECK_STYLES.get(check["status"], "white")
        table.add_row(check["name"], f"[{style}]{check['status']}[/{style}]", check["detail"])
    console.print(table)
    failures = sum(1 for c in checks if c["status"] == "fail")
    warnings = sum(1 for c in checks if c["status"] == "warn")
    console.print(
        f"\n[bold]{'PASS' if failures == 0 else 'ATTENTION'}[/bold]: "
        f"{failures} failure(s), {warnings} warning(s)."
    )
    return failures == 0, checks
