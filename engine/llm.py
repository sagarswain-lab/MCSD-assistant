"""Local llama.cpp server integration for Qwen2.5-1.5B-Instruct.

The server is started lazily on the first AI request and kept alive for the
session, so only one 1.5B model is resident at a time.  No network service is
used; llama-server binds to loopback and ``--offline`` is passed.
"""
from __future__ import annotations

import atexit
import http.client
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from config import Config


class LLMUnavailable(RuntimeError):
    pass


@dataclass
class LLMStatus:
    model_ready: bool
    server_available: bool
    server_running: bool
    model_name: str
    model_path: str
    backend: str
    detail: str = ""
    log_tail: str = ""

    @property
    def ready(self) -> bool:
        return self.model_ready and self.server_available


class LLMEngine:
    def __init__(self, config: Config):
        self.config = config
        self._process: subprocess.Popen | None = None
        self._port: int | None = None
        self._log_handle = None
        self._lock = threading.Lock()
        self._last_error = ""
        atexit.register(self.close)

    # ------------------------------------------------------------------
    # Status/lifecycle
    # ------------------------------------------------------------------
    def status(self) -> LLMStatus:
        model = self.config.model_path
        server = self.config.llama_server
        running = bool(self._process and self._process.poll() is None)
        detail = ""
        if not model.exists():
            detail = "Model file not installed. Run `mcsd model install` or install.sh."
        elif model.stat().st_size < 50 * 1024 * 1024:
            detail = "Model file is incomplete."
        elif not server:
            detail = "llama-server was not found. Run install.sh or set model.llama_server."
        elif running:
            detail = f"llama.cpp server running on 127.0.0.1:{self._port}."
        else:
            detail = "llama.cpp server will start on the first AI request."
        return LLMStatus(
            model_ready=self.config.model_ready,
            server_available=bool(server),
            server_running=running,
            model_name=str(self.config.get("model.name", "Qwen2.5-1.5B-Instruct")),
            model_path=str(model),
            backend=str(self.config.get("model.backend", "llama.cpp")),
            detail=detail,
            log_tail=self._log_tail(),
        )

    @property
    def available(self) -> bool:
        return bool(self.config.model_ready and self.config.llama_server)

    def close(self) -> None:
        proc = self._process
        self._process = None
        self._port = None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
            except OSError:
                pass
        if self._log_handle:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None

    def _log_tail(self, lines: int = 12) -> str:
        path = self.config.logs_dir / "llama-server.log"
        if not path.exists():
            return ""
        try:
            content = path.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(content[-lines:])
        except OSError:
            return ""

    # ------------------------------------------------------------------
    # Server startup / HTTP
    # ------------------------------------------------------------------
    @staticmethod
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    def _ensure_server(self) -> None:
        if self._process and self._process.poll() is None:
            return
        if not self.config.model_ready:
            raise LLMUnavailable(
                "The Qwen model is not installed. Run `mcsd model install` "
                "while online, or use the Full Offline package."
            )
        server = self.config.llama_server
        if not server:
            raise LLMUnavailable(
                "llama-server is not installed. Run install.sh or place "
                "llama-server in ~/.local/share/mcsd-assistant/runtime/."
            )
        self.close()
        self._port = self._free_port()
        log_path = self.config.logs_dir / "llama-server.log"
        self._log_handle = log_path.open("a", encoding="utf-8")
        self._log_handle.write(
            f"\n--- starting llama-server {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n"
        )
        self._log_handle.flush()
        command = [
            server,
            "-m", str(self.config.model_path),
            "-c", str(self.config.get("model.context_size", 4096)),
            "-t", str(self.config.get("model.threads", 4)),
            "--host", "127.0.0.1",
            "--port", str(self._port),
            "--no-webui",
            "--offline",
            "-np", "1",
            "--alias", str(self.config.get("model.name", "qwen2.5")),
        ]
        env = os.environ.copy()
        env["LLAMA_ARG_LOG_COLORS"] = "off"
        try:
            self._process = subprocess.Popen(
                command,
                stdout=self._log_handle,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                start_new_session=(os.name != "nt"),
            )
        except OSError as exc:
            raise LLMUnavailable(f"Could not start llama-server: {exc}") from exc
        timeout = float(self.config.get("model.startup_timeout_seconds", 150))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                raise LLMUnavailable(
                    "llama-server exited during startup. Last log lines:\n" +
                    self._log_tail(20)
                )
            if self._health():
                return
            time.sleep(0.5)
        self.close()
        raise LLMUnavailable(
            f"llama-server did not become ready within {timeout:.0f} seconds. "
            "Try reducing model.threads or freeing RAM.\n" + self._log_tail(20)
        )

    def _health(self) -> bool:
        if not self._port:
            return False
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self._port}/health", timeout=2
            ) as response:
                return response.status == 200
        except (urllib.error.URLError, OSError, TimeoutError):
            return False

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self._port:
            raise LLMUnavailable("llama-server is not running.")
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self._port}/v1/chat/completions",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        timeout = float(self.config.get("model.request_timeout_seconds", 240))
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise LLMUnavailable(f"llama-server HTTP error {exc.code}: {body[:1000]}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise LLMUnavailable(f"llama-server request failed: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise LLMUnavailable("llama-server returned an invalid response.") from exc

    # ------------------------------------------------------------------
    # Public generation API
    # ------------------------------------------------------------------
    def generate_messages(self, messages: list[dict[str, str]],
                          max_tokens: int | None = None,
                          temperature: float | None = None) -> str:
        with self._lock:
            self._ensure_server()
            payload = {
                "messages": messages,
                "max_tokens": int(max_tokens or self.config.get("model.max_tokens", 512)),
                "temperature": float(
                    self.config.get("model.temperature", 0.25)
                    if temperature is None else temperature
                ),
                "stream": False,
                "stop": ["</s>", "<|im_end|>"],
            }
            response = self._post(payload)
        try:
            content = response["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMUnavailable(
                "llama-server response did not contain a message."
            ) from exc
        return str(content).strip()

    def generate(self, question: str, context: str = "",
                 mode: str = "answer", max_tokens: int | None = None,
                 extra_instruction: str = "") -> str:
        system = (
            "You are the MCSD Offline AI Assistant for the Modern Computing Systems "
            "Design course (CSE 2221). Help students understand Python, memory "
            "simulation, instruction cycles, a simple CPU interpreter, and ARM "
            "assembly. Be accurate, concise and beginner-friendly. Use provided "
            "official lab excerpts as the primary reference. If an excerpt does not "
            "contain the answer, say clearly that you are using general knowledge. "
            "Never invent official lab questions, question numbers, answers or "
            "expected tool output. When code was not actually run, do not claim that "
            "it was. Clearly distinguish quoted official material from your own "
            "explanation. For ARM use correct ARM syntax (AND, ORR, EOR, MVN, LDR, "
            "STR) and mark register/memory values as analysis rather than hardware "
            "execution. Python code must be Python 3, beginner-friendly and "
            "self-contained."
        )
        context_block = (
            f"\n\nOfficial retrieved context (quote only when relevant; do not alter "
            f"the original wording):\n{context}" if context.strip()
            else "\n\nNo official source was retrieved for this question."
        )
        instructions = {
            "answer": "Answer the student's question. If official context is present, "
                      "use it and mention the source. Add a short generated explanation "
                      "where useful.",
            "explain": "Explain the official answer and the reasoning, line by line for "
                       "code. Preserve the original answer; do not replace it.",
            "code": "Write a complete, runnable Python 3 solution with a brief approach, "
                    "sample input and expected output. If the question is ARM assembly, "
                    "do not convert it to Python.",
            "debug": "Diagnose the code/error. Give the corrected code and explain the cause.",
            "practice": "Give constructive feedback on the student's attempt without "
                        "revealing a complete official answer unless asked.",
        }.get(mode, "Answer accurately.")
        if extra_instruction:
            instructions += " " + extra_instruction
        user = (
            f"Student question:\n{question}{context_block}\n\n"
            f"Instruction: {instructions}"
        )
        return self.generate_messages(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_tokens=max_tokens,
        )

    # ------------------------------------------------------------------
    # Model download
    # ------------------------------------------------------------------
    def download_model(self, progress: Callable[[int, int], None] | None = None) -> Path:
        """Download the configured GGUF, resuming and retrying after disconnects.

        Large downloads from Hugging Face can stall mid-stream.  Each attempt
        keeps the bytes already written to ``<model>.part`` and sends a Range
        request to continue where the previous attempt stopped.
        """
        url = str(self.config.get("model.download_url", ""))
        if not url:
            raise LLMUnavailable("No model.download_url is configured.")
        destination = self.config.model_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_suffix(destination.suffix + ".part")
        attempts = 10
        last_error: Exception | None = None

        for attempt in range(attempts):
            existing = partial.stat().st_size if partial.exists() else 0
            headers = {"Range": f"bytes={existing}-"} if existing else {}
            request = urllib.request.Request(url, headers=headers)
            try:
                response = urllib.request.urlopen(request, timeout=120)
            except urllib.error.HTTPError as exc:
                if exc.code == 416 and existing:
                    # The partial file may already be the complete model (or
                    # an invalid range); check Content-Range before restarting.
                    content_range = ""
                    if exc.headers is not None:
                        content_range = exc.headers.get("Content-Range", "") or ""
                    match = re.search(r"/(\d+)\s*$", content_range)
                    if match and existing >= int(match.group(1)):
                        partial.replace(destination)
                        return destination
                    partial.unlink(missing_ok=True)
                    last_error = exc
                    continue
                if 400 <= exc.code < 500 and exc.code not in (408, 429):
                    raise LLMUnavailable(
                        f"Could not download model: HTTP {exc.code} {exc.reason}"
                    ) from exc
                last_error = exc
            except (urllib.error.URLError, OSError) as exc:
                last_error = exc
            else:
                try:
                    if existing and getattr(response, "status", 200) == 200:
                        # Server ignored the range request; restart cleanly.
                        existing = 0
                        partial.unlink(missing_ok=True)
                    content_length = int(response.headers.get("Content-Length", "0") or 0)
                    total = content_length + existing
                    downloaded = existing
                    with partial.open("ab" if existing else "wb") as handle:
                        while True:
                            chunk = response.read(1024 * 1024)
                            if not chunk:
                                break
                            handle.write(chunk)
                            downloaded += len(chunk)
                            if progress:
                                progress(downloaded, total)
                    partial.replace(destination)
                    return destination
                except (OSError, http.client.HTTPException) as exc:
                    last_error = exc
                finally:
                    try:
                        response.close()
                    except Exception:
                        pass
            if attempt < attempts - 1:
                time.sleep(min(2 ** min(attempt, 4), 10))

        size = partial.stat().st_size if partial.exists() else 0
        raise LLMUnavailable(
            f"Could not download model after {attempts} attempts: {last_error}. "
            f"Partial download ({size} bytes) was kept; run 'mcsd model install' "
            "again to resume."
        )

    def warmup(self) -> None:
        with self._lock:
            self._ensure_server()
