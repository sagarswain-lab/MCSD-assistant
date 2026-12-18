"""Interactive command processor and natural-language dispatch."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from config import Config
from database.db import Database
from database.search import SearchEngine, parse_lab_question
from engine.arm_runner import ArmRunner
from engine.llm import LLMEngine, LLMUnavailable
from engine.python_runner import PythonRunner, needs_input
from engine.verifier import Verifier
from importer.service import ImportService
from interface.formatter import Formatter
from practice.evaluator import Evaluator
from practice.question_engine import QuestionEngine
from practice.session import PracticeSession

HELP_ROWS = [
    ("/help", "Show this command list"),
    ("/ask <question>", "Retrieve an official answer or ask the local model"),
    ("/search <keyword>", "Full-text search across imported material"),
    ("/lab <number>", "List a lab's indexed questions"),
    ("/explain <question>", "Retrieve and explain the official answer"),
    ("/code <question>", "Show or generate code for a programming question"),
    ("/debug", "Enter code, run it, and diagnose errors"),
    ("/python", "Enter and run Python code in a temporary directory"),
    ("/arm", "Enter ARM code or query an ARM lab question"),
    ("/memory", "Memory-simulation quick reference"),
    ("/registers", "ARM register quick reference"),
    ("/instruction-cycle", "Fetch/decode/execute quick reference"),
    ("/practice", "Interactive lab-wise or topic-wise practice"),
    ("/test [question]", "Run answer verification for a question"),
    ("/documents", "List imported documents"),
    ("/status", "Model, database and toolchain status"),
    ("/settings", "Show or change settings"),
    ("/exit", "Exit the assistant"),
]

MEMORY_TEXT = """\
**Memory simulation (Lab 3)**

- A memory is a list or dictionary of storage cells. An address is the index used to read or write a cell.
- A stack uses a stack pointer (`sp`). Push increments `sp`, then writes; pop reads, clears and decrements.
- Named variables can be represented with a dictionary (`{"a": 10, "b": 20}`).
- A symbolic instruction such as `ADD c a b` reads `a`, `b`, computes, and stores in `c`.

Original lab programs are available through `/lab 3` and `/ask`; use `/python` to run code
explicitly. Imported code is never executed automatically.
"""

REGISTER_TEXT = """\
**ARM registers (32-bit ARM, application-level view)**

| Register | Conventional role |
|---|---|
| R0–R3 | Argument/result and scratch registers |
| R4–R11 | General-purpose variable registers |
| R12 (IP) | Intra-procedure scratch |
| R13 (SP) | Stack pointer |
| R14 (LR) | Link register (return address) |
| R15 (PC) | Program counter |
| CPSR | Condition flags (N, Z, C, V) and mode bits |

`MOV`, `ADD`, `SUB`, `MUL`, `AND`, `ORR`, `EOR`, `MVN`, `LDR` and `STR` are the operations used
in Lab 6. `MVN` performs a bitwise NOT. Values shown by `/arm` come from the static simulator unless
a real ARM toolchain was explicitly used.
"""

CYCLE_TEXT = """\
**Instruction cycle**

1. **Fetch** — copy the instruction at the address in the Program Counter (PC) into the
   Instruction Register (IR); normally increment the PC.
2. **Decode** — the control unit interprets the opcode, addressing mode and operands.
3. **Execute** — the ALU or data-transfer unit performs the operation, updates registers or memory,
   and may change the PC for a branch.

A branch instruction modifies the PC directly, changing which instruction is fetched next. `JMP`
is unconditional; `BEQ`/`BNE`/`JNZ` transfer control only when their condition is true.
"""


class CommandProcessor:
    def __init__(self, config: Config, db: Database, search: SearchEngine,
                 llm: LLMEngine, verifier: Verifier, importer: ImportService,
                 formatter: Formatter, console: Console):
        self.config = config
        self.db = db
        self.search = search
        self.llm = llm
        self.verifier = verifier
        self.importer = importer
        self.formatter = formatter
        self.console = console
        self.python = verifier.python
        self.arm = verifier.arm
        self.logger = logging.getLogger("mcsd.commands")
        self.running = True
        self.practice_engine = QuestionEngine(db)
        self.practice_evaluator = Evaluator(self.python, self.arm)

    # ------------------------------------------------------------------
    # Main dispatch
    # ------------------------------------------------------------------
    def handle(self, line: str) -> bool:
        line = line.strip()
        if not line:
            return True
        try:
            if line.startswith("/"):
                parts = line[1:].split(None, 1)
                command = parts[0].lower() if parts else ""
                argument = parts[1].strip() if len(parts) > 1 else ""
                return self._command(command, argument)
            return self._natural(line)
        except KeyboardInterrupt:
            self.console.print("\n[dim]Cancelled.[/dim]")
            return True
        except Exception as exc:
            self.logger.exception("Command failed: %s", line)
            self.console.print(f"[red]Error:[/red] {exc}")
            return True

    def _command(self, command: str, argument: str) -> bool:
        if command in {"exit", "quit", "q"}:
            self.formatter.print("[cyan]Goodbye. All knowledge and settings stay on this machine.[/cyan]")
            return False
        if command in {"help", "h", "?"}:
            self._help()
        elif command == "ask":
            self._ask(argument)
        elif command == "search":
            self._search(argument)
        elif command == "lab":
            self._lab(argument)
        elif command == "explain":
            self._explain(argument)
        elif command == "code":
            self._code(argument)
        elif command == "debug":
            self._debug(argument)
        elif command == "python":
            self._python(argument)
        elif command == "arm":
            self._arm(argument)
        elif command == "memory":
            self.formatter.markdown(MEMORY_TEXT)
        elif command == "registers":
            self.formatter.markdown(REGISTER_TEXT)
        elif command in {"instruction-cycle", "cycle"}:
            self.formatter.markdown(CYCLE_TEXT)
        elif command == "practice":
            self._practice(argument)
        elif command == "test":
            self._test(argument)
        elif command == "documents":
            self.formatter.documents(self.db.documents())
        elif command == "status":
            self._status()
        elif command == "settings":
            self._settings(argument)
        else:
            self.console.print(f"[yellow]Unknown command /{command}. Try /help.[/yellow]")
        return True

    def _help(self) -> None:
        table = Table(title="MCSD commands", header_style="bold cyan")
        table.add_column("Command", style="cyan", no_wrap=True)
        table.add_column("Purpose")
        for command, purpose in HELP_ROWS:
            table.add_row(command, purpose)
        self.console.print(table)
        self.console.print(
            "\nYou can also type ordinary questions, for example:\n"
            "  [green]Show Lab 3 Question 4.[/green]\n"
            "  [green]Explain LDR and STR with examples.[/green]\n"
            "  [green]Calculate 0xF0F0F0F0 AND 0x0FF00FF0.[/green]"
        )

    # ------------------------------------------------------------------
    # Retrieval commands
    # ------------------------------------------------------------------
    def _ask(self, argument: str) -> None:
        if not argument:
            argument = self.console.input("Question: ").strip()
        if not argument:
            return
        if self._try_bitwise(argument):
            return
        result = self.search.search(argument)
        question = result.get("exact") or (result["questions"][0] if result["questions"] else None)
        if question:
            if result.get("exact") is None:
                self.console.print(
                    "[dim]No exact wording match; showing the closest official question.[/dim]"
                )
            self._render_question(question, explain=self._wants_explanation(argument))
            return
        self._generated_answer(argument)

    def _search(self, argument: str) -> None:
        if not argument:
            argument = self.console.input("Search terms: ").strip()
        if not argument:
            return
        result = self.search.search(argument)
        self.formatter.search_results(result)

    def _lab(self, argument: str) -> None:
        if not argument:
            argument = self.console.input("Lab number (1-6): ").strip()
        if not argument:
            return
        parsed_query = argument if re.search(r"\blab\b", argument, re.I) else "lab " + argument
        lab, number, section = parse_lab_question(parsed_query)
        if lab is not None and number is not None:
            question = self.db.get_question(lab, number, section=section)
            if question:
                self._render_question(question, explain=False)
                return
        try:
            lab = int(argument.split()[0])
        except ValueError:
            self.console.print("[yellow]Please give a lab number, e.g. /lab 4 or /lab 6 2.[/yellow]")
            return
        questions = self.db.questions(lab_number=lab)
        if not questions:
            self.console.print(f"[yellow]Lab {lab} has no indexed questions.[/yellow]")
            return
        table = Table(title=f"Lab {lab} questions", header_style="bold cyan")
        table.add_column("#", justify="right")
        table.add_column("Section")
        table.add_column("Question")
        table.add_column("Type")
        for question in questions:
            prompt = re.sub(r"\s+", " ", question.get("prompt", "")).strip()
            table.add_row(
                str(question.get("question_number")), question.get("section", ""),
                prompt[:140], question.get("question_type", ""),
            )
        self.console.print(table)
        self.console.print(
            f"[dim]Use /ask Lab {lab} Question <n> or /explain Lab {lab} Question <n>.[/dim]"
        )

    def _explain(self, argument: str) -> None:
        if not argument:
            argument = self.console.input("Question to explain: ").strip()
        if not argument:
            return
        result = self.search.search(argument)
        question = result.get("exact") or (result["questions"][0] if result["questions"] else None)
        if not question:
            self.console.print("[yellow]No official question matched. The answer will be general knowledge.[/yellow]")
            self._generated_answer(argument, mode="explain")
            return
        self._render_question(question, explain=True)

    def _code(self, argument: str) -> None:
        if not argument:
            argument = self.console.input("Programming question: ").strip()
        if not argument:
            return
        result = self.search.search(argument)
        question = result.get("exact") or (result["questions"][0] if result["questions"] else None)
        if question and question.get("language") == "arm":
            self.formatter.question(question, verifier=self.verifier)
            self.console.print(
                "[yellow]This is an ARM Assembly question; it was not converted to Python. "
                "Use /arm for instruction analysis.[/yellow]"
            )
            return
        if question and question.get("answer"):
            self._render_question(question, explain=self._wants_explanation(argument))
            return
        if not self.llm.available:
            self.console.print(
                "[yellow]No official code match and the local model is not installed. "
                "Import the labs or run `mcsd model install` + install llama.cpp.[/yellow]"
            )
            self.formatter.search_results(result)
            return
        context, _ = self.search.context(argument)
        prompt = (
            f"Write a complete Python 3 program for this MCSD exercise:\n{argument}\n"
            "Use beginner-friendly syntax. Include sample input and output."
        )
        self._with_model(lambda: self.llm.generate(prompt, context=context, mode="code"))

    def _render_question(self, question: dict[str, Any], explain: bool = False) -> None:
        ai_text = None
        if explain:
            ai_text = self._explain_with_model(question)
        self.formatter.question(question, verifier=self.verifier, ai_explanation=ai_text)

    def _explain_with_model(self, question: dict[str, Any]) -> str | None:
        if not self.llm.available:
            self.console.print(
                "[yellow]The local model is not installed, so only the official lab material is shown. "
                "Use `mcsd model install` while online to enable generated explanations.[/yellow]"
            )
            return None
        context = (
            f"Original question:\n{question.get('prompt', '')}\n\n"
            f"Official lab answer:\n{question.get('answer', '')}"
        )
        try:
            return self._with_model(lambda: self.llm.generate(
                question.get("prompt", ""), context=context, mode="explain"
            ))
        except LLMUnavailable as exc:
            self.console.print(f"[yellow]Local AI unavailable: {exc}[/yellow]")
            return None
        except Exception as exc:
            self.logger.exception("AI explanation failed")
            self.console.print(f"[yellow]Local AI error: {exc}[/yellow]")
            return None

    def _generated_answer(self, argument: str, mode: str = "answer") -> None:
        result = self.search.search(argument)
        if result["questions"]:
            self.formatter.search_results(result)
        if not self.llm.available:
            self.console.print(
                "[yellow]No exact official answer was found, and the local model is not installed.[/yellow]\n"
                "Import the lab documents or install the model/llama.cpp to get a generated answer."
            )
            return
        context, _ = self.search.context(argument)
        try:
            answer = self._with_model(lambda: self.llm.generate(argument, context=context, mode=mode))
            self.formatter.ai_panel(answer)
            if not context.strip():
                self.console.print(
                    "[dim]General knowledge response: no official lab source was retrieved.[/dim]"
                )
        except LLMUnavailable as exc:
            self.console.print(f"[yellow]Local AI unavailable: {exc}[/yellow]")
        except Exception as exc:
            self.logger.exception("Generated answer failed")
            self.console.print(f"[yellow]Local AI error: {exc}[/yellow]")

    def _with_model(self, callback: Any) -> Any:
        with self.console.status(
            "[cyan]Running local Qwen model (CPU; the first load can take a minute)...[/cyan]",
            spinner="dots",
        ):
            return callback()

    def _try_bitwise(self, text: str) -> bool:
        match = re.search(
            r"(0x[0-9a-fA-F]+|\b\d+\b)\s*(AND|OR|XOR|NOT|&|\||\^|~)\s*(0x[0-9a-fA-F]+|\b\d+\b)?",
            text,
        )
        if not match:
            return False
        op = match.group(2).upper()
        a = int(match.group(1), 0)
        b = int(match.group(3), 0) if match.group(3) else None
        if op in {"NOT", "~"}:
            if b is not None:
                return False
            result = ~a
            self.formatter.hex_calculation("NOT", a, None, result)
            return True
        if b is None:
            return False
        if op in {"AND", "&"}:
            result = a & b
        elif op in {"OR", "|"}:
            result = a | b
        else:
            result = a ^ b
        self.formatter.hex_calculation(op, a, b, result)
        if self.llm.available and self._wants_explanation(text):
            try:
                answer = self._with_model(lambda: self.llm.generate(
                    text, mode="explain",
                    extra_instruction="The deterministic 32-bit result above is authoritative.",
                ))
                self.formatter.ai_panel(answer)
            except Exception:
                pass
        return True

    @staticmethod
    def _wants_explanation(text: str) -> bool:
        return bool(re.search(
            r"\b(?:explain|how does|how do|why|line[- ]by[- ]line|describe|teach)\b",
            text, re.I,
        ))

    # ------------------------------------------------------------------
    # Code execution commands
    # ------------------------------------------------------------------
    def _read_code(self, language: str = "Python") -> str:
        self.console.print(
            f"Enter {language} code; finish with a line containing [cyan]END[/cyan]."
        )
        lines: list[str] = []
        while True:
            line = self.console.input("... ")
            if line.strip().upper() == "END":
                break
            lines.append(line)
        return "\n".join(lines)

    def _python(self, argument: str) -> None:
        code = argument or self._read_code("Python")
        if not code.strip():
            return
        self.console.print(
            "[yellow]Security note:[/yellow] this executes code you supplied in a temporary "
            "directory with a timeout. Do not run untrusted code."
        )
        input_data = self.console.input("Program input (optional; use \\n for newlines): ")
        input_data = input_data.replace("\\n", "\n")
        result = self.python.run(code, input_data=input_data)
        self._show_execution(result)
        if not result.ok and result.stderr and self.llm.available:
            self._debug_with_model(code, result.stderr)

    def _show_execution(self, result: Any) -> None:
        if result.syntax_error:
            self.console.print(f"[red]Syntax error:[/red] {result.syntax_error}")
            return
        if result.stdout:
            self.console.print("[bold]Output[/bold]")
            self.formatter.code(result.stdout, "text")
        if result.stderr:
            self.console.print("[bold red]Errors[/bold red]")
            self.formatter.code(result.stderr, "text")
        if result.timed_out:
            self.console.print("[red]Execution timed out.[/red]")
        self.console.print(
            f"[dim]exit={result.returncode} · {result.duration_seconds:.2f}s · "
            f"temporary sandbox directory removed[/dim]"
        )

    def _debug(self, argument: str) -> None:
        code = argument or self._read_code("Python")
        if not code.strip():
            return
        self.console.print(
            "[yellow]Security note:[/yellow] debug execution uses a temporary directory and timeout."
        )
        input_data = self.console.input("Program input for debugging (optional): ").replace("\\n", "\n")
        result = self.python.run(code, input_data=input_data)
        self._show_execution(result)
        if result.syntax_error:
            if self.llm.available:
                self._debug_with_model(code, result.syntax_error)
            else:
                self.console.print("[dim]Install the local model for generated debugging advice.[/dim]")
        elif not result.ok and result.stderr:
            if self.llm.available:
                self._debug_with_model(code, result.stderr)
        else:
            self.console.print("[green]The code executed successfully.[/green]")

    def _debug_with_model(self, code: str, error: str) -> None:
        try:
            answer = self._with_model(lambda: self.llm.generate(
                f"Debug this Python code:\n```python\n{code}\n```\n\nError/output:\n{error}",
                mode="debug",
            ))
            self.formatter.ai_panel(answer)
        except Exception as exc:
            self.console.print(f"[yellow]AI debug advice unavailable: {exc}[/yellow]")

    def _arm(self, argument: str) -> None:
        code = argument
        if not code:
            choice = self.console.input(
                "ARM question text, or press Enter to paste assembly code: "
            ).strip()
            if not choice:
                code = self._read_code("ARM assembly")
                self._arm_code(code)
                return
            argument = choice
        if self._looks_like_arm(argument):
            self._arm_code(argument)
            return
        result = self.search.search(argument)
        question = result.get("exact") or (result["questions"][0] if result["questions"] else None)
        if question:
            self._render_question(question, explain=self._wants_explanation(argument))
        elif self.llm.available:
            self._generated_answer(argument, mode="answer")
        else:
            self.console.print("[yellow]No ARM lab match found. Use /lab 6 to list ARM questions.[/yellow]")

    @staticmethod
    def _looks_like_arm(text: str) -> bool:
        # A reference such as "Lab 6 Question 4" must go to retrieval, not be
        # mistaken for assembly because the question word happens to be "Q".
        is_reference = bool(re.match(r"^\s*(?:show\s+|ask\s+|lab\s+\d+\s+)?"
                                     r"(?:question|q)\s*\d+\b", text, re.I))
        if is_reference:
            return False
        return bool(re.search(
            r"(?im)^\s*(?:(?:\.global|\.text|\.word|_start:)(?:\s|$)|"
            r"(?:MOV|LDR|STR|ADD|SUB|MUL|AND|ORR|EOR|MVN|B)\b)",
            text,
        )) or "@" in text

    def _arm_code(self, code: str) -> None:
        if not code.strip():
            return
        self.formatter.rule("ARM ASSEMBLY ANALYSIS")
        validation = self.arm.validate(code)
        self.console.print(
            f"Validation mode: [cyan]{validation.get('mode')}[/cyan]"
        )
        if validation["issues"]:
            self.console.print("[yellow]Static review issues:[/yellow]")
            for issue in validation["issues"]:
                self.console.print(f"  • {issue}")
        elif validation["ok"]:
            self.console.print("[green]Static syntax review passed.[/green]")
        for title, explanation in self.arm.explain_instructions(code):
            self.console.print(f"[cyan]{title}[/cyan]")
            self.console.print(f"  {explanation}")
        simulation = self.arm.simulate(code)
        if simulation.trace:
            self.console.print("\n[bold]Static simulation registers[/bold]")
            self._arm_register_table(simulation)
            self.console.print("\n[bold]Memory[/bold]")
            self._arm_memory_table(simulation)
            self.console.print(
                "\n[dim]Simulator result only; a physical ARM processor was not used. "
                "This is not a formal correctness proof.[/dim]"
            )
        if not self.arm.status()["available"]:
            self.console.print(
                "[yellow]No ARM assembler/emulator is installed. "
                "This analysis is static simulation only.[/yellow]"
            )

    def _arm_register_table(self, simulation: Any) -> None:
        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("Register")
        table.add_column("Value")
        for reg, value in simulation.register_rows():
            if value != "0x00000000" or reg in {"R0", "R1", "R2", "R3", "R4", "R5", "R6", "R7"}:
                table.add_row(reg, value)
        self.console.print(table)

    def _arm_memory_table(self, simulation: Any) -> None:
        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("Address / label")
        table.add_column("Value")
        for address, value in simulation.memory_rows():
            table.add_row(address, value)
        self.console.print(table)

    # ------------------------------------------------------------------
    # Practice, tests, status
    # ------------------------------------------------------------------
    def _practice(self, argument: str) -> None:
        lab = difficulty = topic = None
        if argument:
            lab_match = re.search(r"\b(?:lab\s*)?([1-6])\b", argument)
            if lab_match:
                lab = int(lab_match.group(1))
            for level in ("easy", "medium", "hard", "all"):
                if re.search(rf"\b{level}\b", argument, re.I):
                    difficulty = level
                    break
            if "topic" in argument.lower():
                topic = re.sub(r"(?i)^.*?topic\s*[:=]?\s*", "", argument).strip() or None
        session = PracticeSession(
            self.practice_engine, self.practice_evaluator, self.formatter,
            self.console, llm=self.llm,
        )
        session.run(lab=lab, topic=topic, difficulty=difficulty)

    def _test(self, argument: str, input_data: str = "",
              expected_output: str = "", interactive: bool = True) -> None:
        if not argument:
            self.console.print(
                "Give a question, e.g. [cyan]/test Lab 3 Question 1[/cyan]. "
                "Running environment diagnostics instead."
            )
            from interface.doctor import run_doctor
            run_doctor(self.config, self.db, self.console)
            return
        result = self.search.search(argument)
        question = result.get("exact") or (result["questions"][0] if result["questions"] else None)
        if not question:
            self.console.print("[yellow]No matching question to verify.[/yellow]")
            return
        self.formatter.rule(f"VERIFY LAB {question.get('lab_number')} Q{question.get('question_number')}")
        if (interactive and not input_data and question.get("language") == "python"
                and needs_input(question.get("answer", ""))):
            self.console.print(
                "[dim]This program reads input. Leave blank to check syntax only.[/dim]"
            )
            entered = self.console.input(
                "Program input (use \\n for newlines): "
            )
            input_data = entered.replace("\\n", "\n")
        verification = self.verifier.verify_question(
            question, input_data=input_data, expected_output=expected_output,
            skip_if_input_missing=True,
        )
        self.console.print(f"Language: [cyan]{verification.language}[/cyan]")
        if verification.language == "python":
            if verification.execution:
                self._show_execution(verification.execution)
            else:
                self.console.print(
                    "[yellow]The official answer passed the syntax check, but it was "
                    "not executed in this run.[/yellow]"
                )
            for test in verification.tests:
                style = "green" if test.matched else "yellow"
                self.console.print(f"[{style}]{test.detail}[/{style}]")
        elif verification.language == "arm":
            if verification.arm_validation:
                if verification.arm_validation["issues"]:
                    for issue in verification.arm_validation["issues"]:
                        self.console.print(f"[yellow]• {issue}[/yellow]")
                else:
                    self.console.print("[green]Static ARM syntax review passed.[/green]")
            if verification.simulation:
                self._arm_register_table(verification.simulation)
                self._arm_memory_table(verification.simulation)
                self.console.print(
                    "[dim]Static simulator output only; no physical ARM execution was claimed.[/dim]"
                )
        else:
            self.console.print(
                "[green]Theory answer present.[/green] There is no executable output to verify."
            )
        for note in verification.notes:
            self.console.print(f"[dim]{note}[/dim]")
        self.console.print(
            "\n[dim]Compilation/execution success is a practical check, not formal proof of correctness.[/dim]"
        )

    def _status(self) -> None:
        llm_status = self.llm.status()
        stats = self.db.stats()
        self.formatter.status(
            self.config, stats, llm_status, bool(self.config.python_executable),
            self.arm.status(),
        )
        if llm_status.server_running:
            self.console.print("[green]Model server: running[/green]")
        if llm_status.log_tail and not llm_status.server_running:
            self.console.print("[dim]llama-server log tail:[/dim]")
            self.console.print(llm_status.log_tail)

    def _settings(self, argument: str) -> None:
        if not argument:
            table = Table(title="Settings", header_style="bold cyan")
            table.add_column("Key")
            table.add_column("Value")
            for key, value in _flatten(self.config.data):
                table.add_row(key, json.dumps(value))
            self.console.print(table)
            self.console.print(f"[dim]Config file: {self.config.config_file}[/dim]")
            return
        parts = argument.split(None, 2)
        if parts[0].lower() != "set" or len(parts) < 3:
            self.console.print("Use [cyan]/settings[/cyan] or [cyan]/settings set <key> <value>[/cyan].")
            return
        key, raw = parts[1], parts[2]
        value: Any = raw
        if raw.lower() in {"true", "false"}:
            value = raw.lower() == "true"
        else:
            try:
                value = int(raw)
            except ValueError:
                try:
                    value = float(raw)
                except ValueError:
                    pass
        self.config.set(key, value)
        self.console.print(f"[green]Updated {key}.[/green] Some changes take effect on restart.")

    # ------------------------------------------------------------------
    # Natural language
    # ------------------------------------------------------------------
    def _natural(self, line: str) -> bool:
        if self._try_bitwise(line):
            return True
        lab, number, section = parse_lab_question(line)
        if lab is not None and re.match(r"^\s*lab\s", line, re.I):
            # Keep the full line when a question number is present so that
            # "lab 3 2" and "lab 3 question 2" open question 2, not the lab list.
            self._lab(line if number is not None else str(lab))
            return True
        result = self.search.search(line)
        question = result.get("exact")
        if question is None and result["questions"]:
            question = result["questions"][0]
        if question:
            if result.get("exact") is None:
                self.console.print(
                    "[dim]No exact wording match; showing the closest official lab question.[/dim]"
                )
            self._render_question(
                question,
                explain=self._wants_explanation(line) or (
                    result.get("exact") is None and bool(result["questions"])
                    and self._wants_explanation(line)
                ),
            )
            return True
        if self.llm.available:
            self._generated_answer(line)
        else:
            self.console.print(
                "[yellow]No official match was found. The local Qwen model is not installed, "
                "so a generated answer is unavailable.[/yellow]"
            )
            if result["blocks"]:
                self.formatter.search_results(result)
        return True

    def close(self) -> None:
        self.llm.close()


def _flatten(value: Any, prefix: str = "") -> list[tuple[str, Any]]:
    rows: list[tuple[str, Any]] = []
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else key
            rows.extend(_flatten(child, path))
    else:
        rows.append((prefix, value))
    return rows
