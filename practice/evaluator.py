"""Practice answer evaluation with actual (explicit) code execution."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.arm_runner import ArmRunner
from engine.python_runner import PythonRunner, normalize_output


@dataclass
class AttemptFeedback:
    kind: str
    passed: bool
    summary: str
    details: str = ""
    syntax_ok: bool = True


class Evaluator:
    def __init__(self, python_runner: PythonRunner, arm_runner: ArmRunner):
        self.python = python_runner
        self.arm = arm_runner

    def evaluate_python(self, attempt: str, official: str = "",
                        input_data: str = "") -> AttemptFeedback:
        attempt_exec = self.python.run(attempt, input_data=input_data)
        if not attempt_exec.ok:
            return AttemptFeedback(
                kind="python", passed=False, syntax_ok=not bool(attempt_exec.syntax_error),
                summary=attempt_exec.syntax_error or attempt_exec.error_summary,
                details=(attempt_exec.stderr or attempt_exec.stdout)[-4000:],
            )
        if not official.strip():
            return AttemptFeedback(
                kind="python", passed=True,
                summary="The attempt ran successfully. No official output is stored for comparison.",
                details=attempt_exec.stdout[-4000:],
            )
        official_exec = self.python.run(official, input_data=input_data)
        if not official_exec.ok:
            return AttemptFeedback(
                kind="python", passed=True,
                summary="Your attempt ran. The official answer could not be executed for comparison.",
                details=attempt_exec.stdout[-4000:],
            )
        matched = normalize_output(attempt_exec.stdout) == normalize_output(official_exec.stdout)
        return AttemptFeedback(
            kind="python", passed=matched,
            summary=(
                "Output matches the official program with the same input."
                if matched else
                "The program ran, but its output differs from the official program with the same input."
            ),
            details=(
                f"Your output:\n{attempt_exec.stdout[-3000:]}\n\n"
                f"Official output:\n{official_exec.stdout[-3000:]}"
            ),
        )

    def evaluate_arm(self, attempt: str) -> AttemptFeedback:
        validation = self.arm.validate(attempt)
        if not validation["ok"]:
            return AttemptFeedback(
                kind="arm", passed=False, syntax_ok=False,
                summary="Static ARM syntax review found issues.",
                details="\n".join(validation["issues"]),
            )
        simulation = self.arm.simulate(attempt)
        return AttemptFeedback(
            kind="arm", passed=bool(simulation.trace), syntax_ok=True,
            summary="ARM syntax review passed and the static simulator produced a trace.",
            details=(
                f"Simulated steps: {simulation.steps}. This is not proof of correctness."
            ),
        )

    def evaluate_theory(self, attempt: str, official: str) -> AttemptFeedback:
        attempt_words = set(attempt.lower().split())
        official_words = {
            word for word in official.lower().split() if len(word) > 3
        }
        if not attempt.strip():
            return AttemptFeedback(
                kind="theory", passed=False, summary="No attempt was entered."
            )
        overlap = len(attempt_words & official_words)
        hint = (
            "Your answer addresses several key ideas."
            if overlap >= max(2, len(official_words) // 8)
            else "Your answer can be compared with the official answer for key concepts."
        )
        return AttemptFeedback(
            kind="theory", passed=overlap > 0, summary=hint,
            details="This is qualitative feedback, not a formal grade.",
        )
