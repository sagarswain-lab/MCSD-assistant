"""Interactive practice workflow."""
from __future__ import annotations

from typing import Any

from rich.console import Console

from interface.formatter import Formatter
from practice.evaluator import Evaluator
from practice.question_engine import QuestionEngine


class PracticeSession:
    def __init__(self, engine: QuestionEngine, evaluator: Evaluator,
                 formatter: Formatter, console: Console,
                 llm: Any | None = None):
        self.engine = engine
        self.evaluator = evaluator
        self.formatter = formatter
        self.console = console
        self.llm = llm

    def run(self, lab: int | None = None, topic: str | None = None,
            difficulty: str | None = None) -> None:
        self.formatter.rule("PRACTICE MODE")
        self.console.print(
            "Choose answers without looking at the official solution first. "
            "Type [cyan]hint[/cyan], [cyan]answer[/cyan], [cyan]skip[/cyan], or "
            "[cyan]quit[/cyan] when prompted."
        )
        if lab is None:
            lab = self._ask_int("Lab number (1-6, Enter for all): ", 1, 6)
        if difficulty is None:
            difficulty = self._ask_choice(
                "Difficulty (easy/medium/hard/all, Enter for all): ",
                ["easy", "medium", "hard", "all"], "all",
            )
        if topic is None:
            answer = self.console.input("Topic filter (Enter for all): ").strip()
            topic = answer or None
        seen: set[int] = set()
        score = attempted = 0
        while True:
            question = self.engine.random_question(lab, topic, difficulty, exclude=seen)
            if not question:
                self.console.print("[yellow]No more practice questions match those filters.[/yellow]")
                break
            seen.add(question["id"])
            attempted += 1
            result = self._practice_one(question)
            if result:
                score += 1
            command = self.console.input(
                "\n[cyan]Enter[/cyan] next question, [cyan]q[/cyan] quit: "
            ).strip().lower()
            if command in {"q", "quit", "exit"}:
                break
        self.console.print(
            f"\n[bold]Practice summary:[/bold] {score}/{attempted} attempts matched "
            "or were accepted. Practice feedback is not a formal grade."
        )

    def _ask_int(self, prompt: str, minimum: int, maximum: int) -> int | None:
        value = self.console.input(prompt).strip()
        if not value:
            return None
        try:
            number = int(value)
        except ValueError:
            return None
        return number if minimum <= number <= maximum else None

    def _ask_choice(self, prompt: str, choices: list[str], default: str) -> str:
        value = self.console.input(prompt).strip().lower()
        return value if value in choices else default

    def _practice_one(self, question: dict[str, Any]) -> bool:
        self.formatter.rule(
            f"LAB {question.get('lab_number')} · {question.get('section')} · "
            f"QUESTION {question.get('question_number')}"
        )
        self.console.print("[bold]Question:[/bold]")
        self.console.print(question.get("prompt", ""))
        self.console.print(
            f"[dim]Difficulty: {question.get('difficulty')} · Language: {question.get('language')} "
            "· Official lab question[/dim]"
        )
        if question.get("language") == "python" and question.get("answer"):
            return self._python_attempt(question)
        if question.get("language") == "arm" and question.get("answer"):
            return self._arm_attempt(question)
        return self._theory_attempt(question)

    def _python_attempt(self, question: dict[str, Any]) -> bool:
        self.console.print(
            "\nEnter your Python attempt, finishing with a line containing [cyan]END[/cyan]. "
            "Type [cyan]hint[/cyan] or [cyan]answer[/cyan] on its own for help."
        )
        lines: list[str] = []
        while True:
            line = self.console.input("... ")
            if line.strip().upper() == "END":
                break
            if line.strip().lower() in {"hint", "answer", "skip", "quit"}:
                command = line.strip().lower()
                if command == "hint":
                    self.console.print(self._hint(question))
                    continue
                if command == "answer":
                    self._reveal(question)
                    return False
                if command == "skip":
                    return False
                if command == "quit":
                    raise KeyboardInterrupt
            lines.append(line)
        attempt = "\n".join(lines).strip()
        if not attempt:
            self.console.print("[yellow]No code entered.[/yellow]")
            return False
        input_data = self.console.input(
            "Program input (optional; use \\n for newlines): "
        )
        input_data = input_data.replace("\\n", "\n")
        self.console.print("[dim]Executing your attempt and the official lab answer explicitly...[/dim]")
        feedback = self.evaluator.evaluate_python(
            attempt, question.get("answer", ""), input_data=input_data
        )
        self._show_feedback(feedback)
        reveal = self.console.input("Show the official answer now? [y/N]: ").strip().lower()
        if reveal == "y":
            self._reveal(question)
        return feedback.passed

    def _arm_attempt(self, question: dict[str, Any]) -> bool:
        self.console.print(
            "\nEnter your ARM attempt, finishing with a line containing [cyan]END[/cyan]. "
            "Static review only; no physical ARM execution is claimed."
        )
        lines: list[str] = []
        while True:
            line = self.console.input("... ")
            if line.strip().upper() == "END":
                break
            if line.strip().lower() in {"hint", "answer", "skip", "quit"}:
                if line.strip().lower() == "hint":
                    self.console.print(
                        "Use correct comma-separated operands, load addresses with LDR "
                        "pseudo-instructions, and keep 32-bit results in registers or memory."
                    )
                    continue
                if line.strip().lower() == "answer":
                    self._reveal(question)
                    return False
                if line.strip().lower() == "skip":
                    return False
                raise KeyboardInterrupt
            lines.append(line)
        feedback = self.evaluator.evaluate_arm("\n".join(lines))
        self._show_feedback(feedback)
        reveal = self.console.input("Show the official answer now? [y/N]: ").strip().lower()
        if reveal == "y":
            self._reveal(question)
        return feedback.passed

    def _theory_attempt(self, question: dict[str, Any]) -> bool:
        attempt = self.console.input(
            "\nYour answer (or hint/answer/skip): "
        ).strip()
        if attempt.lower() == "hint":
            self.console.print(self._hint(question))
            return False
        if attempt.lower() == "answer":
            self._reveal(question)
            return False
        if attempt.lower() in {"skip", "quit"}:
            return False
        feedback = self.evaluator.evaluate_theory(attempt, question.get("answer", ""))
        self._show_feedback(feedback)
        reveal = self.console.input("Show the official answer now? [y/N]: ").strip().lower()
        if reveal == "y":
            self._reveal(question)
        return feedback.passed

    def _show_feedback(self, feedback: Any) -> None:
        style = "green" if feedback.passed else "yellow"
        self.console.print(f"[{style}]{feedback.summary}[/{style}]")
        if feedback.details:
            self.console.print(feedback.details)

    def _hint(self, question: dict[str, Any]) -> str:
        language = question.get("language")
        if language == "arm":
            return (
                "Hint: identify the input registers, the operation (ADD/SUB/MUL/AND/ORR/"
                "EOR/MVN), and where the result is stored. Remember 32-bit wrapping."
            )
        if language == "python":
            return "Hint: read the inputs, choose the right data structure, and handle edge cases."
        return "Hint: focus on definitions, the role of the PC/IR, and the sequence of events."

    def _reveal(self, question: dict[str, Any]) -> None:
        self.console.print("\n[bold green]Official lab answer[/bold green]")
        if question.get("language") == "python":
            self.formatter.code(question.get("answer", ""), "python")
        elif question.get("language") == "arm":
            self.formatter.code(question.get("answer", ""), "arm")
        else:
            self.console.print(question.get("answer", "") or "(no answer stored)")
