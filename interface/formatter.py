"""Rich terminal output formatting for MCSD answers."""
from __future__ import annotations

import re
from typing import Any, Iterable

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.rule import Rule
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from engine.arm_runner import ArmRunner, SimulationResult
from engine.verifier import VerificationResult


class Formatter:
    def __init__(self, console: Console | None = None):
        self.console = console or Console()

    # ------------------------------------------------------------------
    # Basic helpers
    # ------------------------------------------------------------------
    def print(self, *args: Any, **kwargs: Any) -> None:
        self.console.print(*args, **kwargs)

    def rule(self, title: str) -> None:
        self.console.print(Rule(Text(title, style="bold cyan"), style="cyan dim"))

    def code(self, text: str, language: str = "python", title: str = "") -> None:
        if not text.strip():
            return
        lexer = {
            "python": "python", "arm": "asm", "asm": "asm",
            "text": "text", "json": "json",
        }.get(language, "text")
        self.console.print(Syntax(
            text, lexer, theme="monokai", line_numbers=False, word_wrap=True,
            background_color="default",
        ))
        if title:
            self.console.print(f"[dim]{title}[/dim]")

    def markdown(self, text: str) -> None:
        try:
            self.console.print(Markdown(text))
        except Exception:
            self.console.print(text)

    # ------------------------------------------------------------------
    # Startup/status
    # ------------------------------------------------------------------
    @staticmethod
    def banner_text(model_name: str, backend: str, knowledge_ready: bool,
                    python_ready: bool, arm_tools: bool) -> str:
        return (
            "==========================================\n"
            "   MCSD OFFLINE AI ASSISTANT\n"
            "==========================================\n\n"
            f"Model: {model_name}\n"
            f"Backend: {backend}\n"
            f"Knowledge Base: {'Ready' if knowledge_ready else 'Empty (import a lab document)'}\n"
            f"Python: {'Ready' if python_ready else 'Not Found'}\n"
            f"ARM Tools: {'Detected' if arm_tools else 'Not Installed (static ARM analysis available)'}\n"
            "Internet: Not Required\n\n"
            "Type /help for commands."
        )

    def banner(self, *args: Any, **kwargs: Any) -> None:
        self.console.print(Panel(
            Formatter.banner_text(*args, **kwargs),
            border_style="cyan", title="[bold]MCSD[/bold]", subtitle="CSE 2221",
        ))

    def status(self, config: Any, stats: dict[str, Any], llm_status: Any,
               python_ready: bool, arm_status: dict[str, Any]) -> None:
        table = Table(title="MCSD Assistant Status", show_header=True, header_style="bold cyan")
        table.add_column("Component", style="cyan", no_wrap=True)
        table.add_column("Status")
        table.add_column("Detail")
        table.add_row(
            "Model", "[green]Ready[/green]" if llm_status.model_ready else "[yellow]Not installed[/yellow]",
            llm_status.model_path,
        )
        table.add_row("Backend", "llama.cpp", llm_status.detail)
        table.add_row(
            "Knowledge base",
            f"{stats['documents']} document(s), {stats['questions']} question(s)",
            f"Labs: {', '.join(map(str, stats['labs'])) or 'none'}",
        )
        table.add_row(
            "Python execution", "[green]Ready[/green]" if python_ready else "[red]Not found[/red]",
            str(config.python_executable or config.get("execution.python")),
        )
        table.add_row(
            "ARM analysis",
            "[green]Tools detected[/green]" if arm_status.get("available") else "[yellow]Static only[/yellow]",
            str(arm_status.get("mode", "")),
        )
        table.add_row("Data directory", "-", str(config.home))
        table.add_row("Internet required", "[green]No[/green]", "All inference and retrieval are local")
        self.console.print(table)

    # ------------------------------------------------------------------
    # Questions
    # ------------------------------------------------------------------
    def question(self, question: dict[str, Any], verifier: Any | None = None,
                 ai_explanation: str | None = None,
                 show_official: bool = True) -> None:
        lab = question.get("lab_number") or "?"
        section = question.get("section") or ""
        number = question.get("question_number") or "?"
        self.rule(f"LAB {lab} · {section} · QUESTION {number}")
        self.console.print("[bold]1. Original Question[/bold]")
        self.console.print(question.get("prompt", "").strip() or "(no prompt text)")
        source = question.get("source_location") or ""
        if source:
            self.console.print(f"[dim]Source: {source}  ·  Official lab content[/dim]")
        objective = question.get("objective") or ""
        if objective:
            self.console.print("\n[bold]2. Objective[/bold]")
            self.console.print(objective)
        language = question.get("language", "theory")
        if language == "arm":
            self.arm_question(question, verifier=verifier, ai_explanation=ai_explanation,
                              show_official=show_official)
        elif language == "python" and question.get("answer"):
            self.python_question(question, verifier=verifier,
                                 ai_explanation=ai_explanation,
                                 show_official=show_official)
        else:
            self.theory_question(question, ai_explanation=ai_explanation,
                                 show_official=show_official)
        self.console.print()

    def theory_question(self, question: dict[str, Any],
                        ai_explanation: str | None = None,
                        show_official: bool = True) -> None:
        if show_official and question.get("answer"):
            self.console.print("\n[bold green]Official lab answer[/bold green]")
            self.console.print(question["answer"].strip())
        if ai_explanation:
            self.ai_panel(ai_explanation)
        if not question.get("answer") and not ai_explanation:
            self.console.print(
                "\n[yellow]No answer is stored for this question. "
                "Use /explain to ask the local model for a generated explanation.[/yellow]"
            )

    def python_question(self, question: dict[str, Any], verifier: Any | None = None,
                        ai_explanation: str | None = None,
                        show_official: bool = True) -> None:
        code = question.get("answer", "")
        self.console.print("\n[bold]3. Approach[/bold]")
        if ai_explanation:
            self.console.print("See the AI-generated explanation below; the official lab code is unchanged.")
        else:
            self.console.print(
                "Read the official lab solution below, then execute it explicitly with "
                "sample input using [cyan]/test[/cyan] or [cyan]/python[/cyan]."
            )
        if show_official:
            self.console.print("\n[bold green]4. Python Code (official lab answer)[/bold green]")
            self.code(code, "python")
        self.console.print("\n[bold]5. Sample Input[/bold]")
        prompts = re.findall(r"input\(\s*[\"'](.*?)[\"']\s*\)", code)
        if prompts:
            for i, prompt in enumerate(prompts[:8], start=1):
                self.console.print(f"  {i}. {prompt}")
            if len(prompts) > 8:
                self.console.print(f"  ... and {len(prompts) - 8} more input() call(s)")
        else:
            self.console.print("  No input() calls detected; the program uses its own data or files.")
        self.console.print("\n[bold]6. Output[/bold]")
        expected = question.get("expected_output", "")
        if expected:
            self.console.print("Stored expected output:")
            self.code(expected, "text")
        else:
            self.console.print(
                "Not executed automatically. Run [cyan]/python[/cyan] with the sample input or "
                "[cyan]/test[/cyan] to see real output. Imported answers are not silently executed."
            )
        self.console.print("\n[bold]7. Explanation[/bold]")
        if ai_explanation:
            self.ai_panel(ai_explanation)
        else:
            self.console.print(
                "The code above is the retrieved official lab solution. "
                "For a line-by-line AI explanation, install the local model and use "
                "[cyan]/explain[/cyan]."
            )
        self.console.print("\n[bold]8. Time and Space Complexity[/bold]")
        self.console.print(self._complexity_note(code))

    @staticmethod
    def _complexity_note(code: str) -> str:
        if re.search(r"\bfor\b|\bwhile\b", code):
            return (
                "Depends on the input size and loop bounds; inspect the loops in the "
                "program. This note is a guide, not an automatically proven bound."
            )
        return "The program uses no explicit loops; it is bounded by its fixed operations and input size."

    def arm_question(self, question: dict[str, Any], verifier: Any | None = None,
                     ai_explanation: str | None = None,
                     show_official: bool = True) -> None:
        code = question.get("answer", "")
        if show_official:
            self.console.print("\n[bold green]3. ARM Assembly Code (official lab answer)[/bold green]")
            self.code(code, "arm")
        simulation = None
        validation = None
        if verifier is not None and code:
            try:
                vr: VerificationResult = verifier.verify_arm(code)
                validation = vr.arm_validation
                simulation = vr.simulation
            except Exception as exc:  # formatting must never hide the answer
                self.console.print(f"[yellow]ARM analysis unavailable: {exc}[/yellow]")
        self.console.print("\n[bold]4. Instruction-by-instruction explanation[/bold]")
        if validation and validation.get("issues"):
            self.console.print("[yellow]Static review found issues:[/yellow]")
            for issue in validation["issues"]:
                self.console.print(f"  • {issue}")
        arm = ArmRunner(verifier.config) if verifier is not None else None
        if arm and code:
            for title, explanation in arm.explain_instructions(code):
                self.console.print(f"  [cyan]{title}[/cyan]")
                self.console.print(f"    {explanation}")
        self.console.print("\n[bold]5. Register values[/bold]")
        if simulation and simulation.trace:
            self._register_table(simulation)
            self.console.print(
                "[dim]Static simulator values; no physical ARM CPU executed this program.[/dim]"
            )
        else:
            self.console.print(
                "No simulated run is available. The four operand registers hold the "
                "immediate/loaded 32-bit inputs; the destination registers receive the result."
            )
        self.console.print("\n[bold]6. Memory changes[/bold]")
        if simulation and simulation.trace and simulation.memory:
            self._memory_table(simulation)
            self.console.print(
                "[dim]Memory words defined or updated by the static simulator.[/dim]"
            )
        elif simulation and simulation.trace:
            self.console.print(
                "No memory locations were defined or written in this simulation. "
                "This program uses register/data-processing instructions only."
            )
        else:
            self.console.print(
                "No simulated memory changes are available in this session."
            )
        self.console.print("\n[bold]7. Expected result[/bold]")
        if simulation:
            self._expected_results(simulation)
        else:
            self.console.print("Inspect the destination registers after the operations above.")
        if ai_explanation:
            self.console.print("\n[bold]8. Additional AI explanation[/bold]")
            self.ai_panel(ai_explanation)
        self.console.print("\n[bold]Conclusion[/bold]")
        self.console.print(
            "ARM checks here combine syntax review, a small static simulator, and optional "
            "toolchain validation. Compilation or simulation success is not formal proof of "
            "correctness."
        )

    def _register_table(self, simulation: SimulationResult) -> None:
        table = Table(show_header=True, header_style="bold cyan", box=None)
        table.add_column("Register")
        table.add_column("Value")
        for reg, value in simulation.register_rows():
            if value != "0x00000000" or reg in {"R0", "R1", "R2", "R3", "R4", "R5", "R6", "R7"}:
                table.add_row(reg, value)
        self.console.print(table)

    def _memory_table(self, simulation: SimulationResult) -> None:
        table = Table(show_header=True, header_style="bold cyan", box=None)
        table.add_column("Address / label")
        table.add_column("32-bit value")
        rows = simulation.memory_rows()
        for address, value in rows[-20:]:
            table.add_row(address, value)
        self.console.print(table)

    def _expected_results(self, simulation: SimulationResult) -> None:
        labels_by_address = {v: k for k, v in simulation.labels.items()}
        written_registers: list[str] = []
        for step in simulation.trace:
            for reg in step.get("after", {}):
                if re.fullmatch(r"R\d+", reg) and reg not in written_registers:
                    written_registers.append(reg)
        if written_registers:
            self.console.print("Final register values written by the program:")
            for reg in sorted(written_registers, key=lambda item: int(item[1:])):
                value = simulation.registers.get(reg, 0) & 0xFFFFFFFF
                self.console.print(f"  {reg} = 0x{value:08X}  ({value})")
        if simulation.memory:
            self.console.print("Memory words:")
            for address, value in sorted(simulation.memory.items()):
                name = labels_by_address.get(address, "")
                self.console.print(f"  {name or hex(address)} = 0x{value & 0xFFFFFFFF:08X}")
        if not written_registers and not simulation.memory:
            self.console.print("No register or memory values were changed by the simulated program.")
        if simulation.self_loop:
            self.console.print(
                "[dim]The program ended in its STOP/B self-loop, as expected for these lab programs.[/dim]"
            )

    def ai_panel(self, text: str) -> None:
        self.console.print(Panel(
            Markdown(text) if text.strip() else Text("(empty response)"),
            title="[bold yellow]AI-generated explanation — not official lab material[/bold yellow]",
            border_style="yellow",
        ))

    # ------------------------------------------------------------------
    # Search/import/status output
    # ------------------------------------------------------------------
    def search_results(self, result: dict[str, Any]) -> None:
        exact = result.get("exact")
        if exact:
            self.console.print(
                f"[green]Exact official match:[/green] Lab {exact.get('lab_number')} "
                f"{exact.get('section')} Question {exact.get('question_number')}"
            )
        questions = result.get("questions", [])
        if questions:
            table = Table(title="Retrieved questions", header_style="bold cyan")
            table.add_column("#", justify="right")
            table.add_column("Lab")
            table.add_column("Question")
            table.add_column("Language")
            for index, q in enumerate(questions, start=1):
                prompt = re.sub(r"\s+", " ", q.get("prompt", "")).strip()
                table.add_row(
                    str(index), str(q.get("lab_number") or "?"),
                    f"{q.get('section')} Q{q.get('question_number')}: {prompt[:110]}",
                    str(q.get("language") or "theory"),
                )
            self.console.print(table)
        else:
            self.console.print("[yellow]No matching official questions were found.[/yellow]")
        blocks = result.get("blocks", [])
        if blocks:
            self.console.print("\n[bold]Related source excerpts[/bold]")
            for block in blocks:
                text = re.sub(r"\s+", " ", block.get("text", "")).strip()
                self.console.print(
                    f"[dim]{block.get('filename')} · block {block.get('ordinal')}[/dim] "
                    f"{text[:280]}"
                )

    def import_report(self, report: Any) -> None:
        self.console.print(
            f"[bold]Imported:[/bold] {report.imported}  "
            f"[yellow]Duplicates:[/yellow] {report.duplicates}  "
            f"[red]Failed:[/red] {report.failed}"
        )
        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("File", overflow="fold")
        table.add_column("Status")
        table.add_column("Lab", justify="right")
        table.add_column("Questions", justify="right")
        table.add_column("Detail", overflow="fold")
        for item in report.results:
            status_style = {
                "imported": "green", "duplicate": "yellow", "failed": "red",
            }.get(item.status, "white")
            detail = item.error or "; ".join(item.warnings) or item.title
            table.add_row(
                item.path, f"[{status_style}]{item.status}[/{status_style}]",
                str(item.lab_number or ""), str(item.questions), detail[:180],
            )
        self.console.print(table)
        for warning in report.archive_warnings:
            self.console.print(f"[yellow]Archive note:[/yellow] {warning}")

    def documents(self, documents: list[dict[str, Any]]) -> None:
        if not documents:
            self.console.print(
                "[yellow]No documents imported yet.[/yellow] Try:\n"
                "[cyan]mcsd import \"MCSD_Lab_1-6_Documents.zip\"[/cyan]"
            )
            return
        table = Table(title="Imported documents", header_style="bold cyan")
        table.add_column("ID", justify="right")
        table.add_column("Lab", justify="right")
        table.add_column("File", overflow="fold")
        table.add_column("Questions", justify="right")
        table.add_column("Title", overflow="fold")
        for doc in documents:
            table.add_row(
                str(doc["id"]), str(doc.get("lab_number") or ""), doc["filename"],
                str(doc.get("questions_count", 0)), doc.get("title") or "",
            )
        self.console.print(table)

    def hex_calculation(self, operation: str, a: int, b: int | None,
                        result: int, bits: int = 32) -> None:
        mask = (1 << bits) - 1
        self.rule("32-BIT BITWISE CALCULATION")
        self.console.print(f"Operation: [bold]{operation}[/bold]")
        self.console.print(f"A = 0x{a & mask:08X}  ({a & mask})")
        if b is not None:
            self.console.print(f"B = 0x{b & mask:08X}  ({b & mask})")
        self.console.print(f"[bold green]Result = 0x{result & mask:08X}[/bold green]  ({result & mask})")
        self.console.print(f"Binary result: {result & mask:032b}")
        self.console.print(
            "[dim]Deterministic 32-bit calculation; no language model was used for the value.[/dim]"
        )
