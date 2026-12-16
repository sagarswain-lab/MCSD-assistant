"""Safe-ish temporary-directory Python execution and output checking.

This is a convenience runner for study exercises, not a security sandbox.
The terminal warns before running unfamiliar code, applies a timeout, and
never executes imported material automatically.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from config import Config


@dataclass
class ExecutionResult:
    ok: bool
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    timed_out: bool = False
    syntax_error: str = ""
    truncated: bool = False
    command: list[str] = field(default_factory=list)
    cwd: str = ""

    @property
    def error_summary(self) -> str:
        if self.syntax_error:
            return self.syntax_error
        if self.timed_out:
            return "Execution timed out."
        if self.returncode not in (None, 0):
            return f"Process exited with code {self.returncode}."
        return ""


@dataclass
class TestCase:
    input_data: str = ""
    expected_output: str = ""
    name: str = "test"


@dataclass
class TestResult:
    case: TestCase
    execution: ExecutionResult
    matched: bool
    detail: str = ""


def normalize_output(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines).strip()


_INPUT_RE = re.compile(r"(?<![\w.])(?:input|raw_input)\s*\(")


def input_prompts(code: str) -> list[str]:
    """Return literal prompts used by ``input()`` calls, best effort.

    This is intentionally a display aid, not a parser.  It lets the UI warn
    that a program needs input before running it with an empty stdin stream.
    """
    return [
        match.group(2)
        for match in re.finditer(
            r"(?<![\w.])(?:input|raw_input)\s*\(\s*(['\"])(.*?)\1\s*\)",
            code,
            re.DOTALL,
        )
    ]


def needs_input(code: str) -> bool:
    """True when the source contains a call that reads from standard input."""
    return bool(_INPUT_RE.search(code) or re.search(r"sys\.stdin\s*\.", code))


class PythonRunner:
    def __init__(self, config: Config):
        self.config = config
        self.timeout = float(config.get("execution.timeout_seconds", 10))
        self.max_output = int(config.get("execution.max_output_chars", 20000))

    @property
    def python(self) -> str:
        executable = self.config.python_executable
        if not executable:
            # Frozen application on a machine without python3: return a clear
            # error rather than trying to execute the mcsd binary as Python.
            raise RuntimeError(
                "No Python interpreter was found. Install python3 or set "
                "execution.python in the MCSD configuration."
            )
        return executable

    def syntax_check(self, code: str) -> tuple[bool, str]:
        if not code.strip():
            return False, "The code is empty."
        try:
            compile(code, "<mcsd-practice>", "exec")
            return True, ""
        except SyntaxError as exc:
            location = f" (line {exc.lineno}, column {exc.offset})" if exc.lineno else ""
            return False, f"SyntaxError{location}: {exc.msg}"
        except ValueError as exc:
            return False, f"ValueError while compiling: {exc}"

    def run(self, code: str, input_data: str = "", timeout: float | None = None,
            filename: str = "main.py") -> ExecutionResult:
        valid, message = self.syntax_check(code)
        if not valid:
            return ExecutionResult(ok=False, syntax_error=message)
        timeout = timeout or self.timeout
        started = time.monotonic()
        try:
            command = [self.python, "-I", "-u", filename]
        except RuntimeError as exc:
            return ExecutionResult(ok=False, stderr=str(exc))
        with tempfile.TemporaryDirectory(prefix="mcsd_py_") as temp_dir:
            workdir = Path(temp_dir)
            (workdir / filename).write_text(code, encoding="utf-8")
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env.pop("PYTHONPATH", None)
            popen_kwargs: dict[str, Any] = {
                "cwd": str(workdir),
                "stdin": subprocess.PIPE,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "env": env,
            }
            if os.name != "nt":
                popen_kwargs["start_new_session"] = True
            else:
                popen_kwargs["creationflags"] = getattr(
                    subprocess, "CREATE_NEW_PROCESS_GROUP", 0
                )
            try:
                proc = subprocess.Popen(command, **popen_kwargs)
            except OSError as exc:
                return ExecutionResult(ok=False, stderr=str(exc), command=command)
            timed_out = False
            try:
                stdout, stderr = proc.communicate(input=input_data, timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                self._kill(proc)
                try:
                    stdout, stderr = proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    stdout, stderr = "", "Execution timed out and could not be stopped cleanly."
            duration = time.monotonic() - started
            stdout, out_truncated = self._truncate(stdout or "")
            stderr, err_truncated = self._truncate(stderr or "")
            return ExecutionResult(
                ok=(proc.returncode == 0 and not timed_out),
                returncode=proc.returncode,
                stdout=stdout,
                stderr=stderr,
                duration_seconds=round(duration, 3),
                timed_out=timed_out,
                truncated=out_truncated or err_truncated,
                command=command,
                cwd=str(workdir),
            )

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            if os.name != "nt":
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            else:
                proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                pass

    def _truncate(self, text: str) -> tuple[str, bool]:
        if len(text) <= self.max_output:
            return text, False
        return text[:self.max_output] + "\n... [output truncated] ...\n", True

    def compare(self, actual: str, expected: str) -> bool:
        return normalize_output(actual) == normalize_output(expected)

    def run_case(self, code: str, case: TestCase) -> TestResult:
        execution = self.run(code, input_data=case.input_data)
        if not execution.ok:
            return TestResult(
                case, execution, False,
                execution.syntax_error or execution.stderr or execution.error_summary,
            )
        matched = self.compare(execution.stdout, case.expected_output)
        detail = (
            "Output matches the expected output."
            if matched else
            f"Expected:\n{case.expected_output}\nActual:\n{execution.stdout}"
        )
        return TestResult(case, execution, matched, detail)

    def run_tests(self, code: str, cases: list[TestCase]) -> list[TestResult]:
        results = []
        for case in cases:
            result = self.run_case(code, case)
            results.append(result)
            if result.execution.timed_out:
                break
        return results
