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
                kind="python", passed=False,
                summary=(
                    "Your attempt ran, but the official answer could not be executed "
                    "for comparison (it may need program input). Supply the input and "
                    "try again."
                ),
                details=(
                    f"Your output:\n{attempt_exec.stdout[-3000:]}\n\n"
                    f"Official error:\n{(official_exec.stderr or official_exec.error_summary)[-1500:]}"
                ),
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

    def evaluate_arm(self, attempt: str, official: str = "") -> AttemptFeedback:
        validation = self.arm.validate(attempt)
        if not validation["ok"]:
            return AttemptFeedback(
                kind="arm", passed=False, syntax_ok=False,
                summary="Static ARM syntax review found issues.",
                details="\n".join(validation["issues"]),
            )
        simulation = self.arm.simulate(attempt)
        if not simulation.trace:
            return AttemptFeedback(
                kind="arm", passed=False, syntax_ok=True,
                summary="ARM syntax review passed, but the static simulator produced no trace.",
            )
        if official.strip():
            official_sim = self.arm.simulate(official)
            if official_sim.trace:
                differences = self._arm_differences(simulation, official_sim)
                if differences:
                    return AttemptFeedback(
                        kind="arm", passed=False, syntax_ok=True,
                        summary=(
                            "ARM syntax is valid, but the simulated final state "
                            "differs from the official program."
                        ),
                        details="\n".join(differences)
                        + "\n\nStatic simulation only; not a formal proof of correctness.",
                    )
                return AttemptFeedback(
                    kind="arm", passed=True, syntax_ok=True,
                    summary=(
                        "ARM syntax review passed and simulated registers/memory "
                        "match the official program."
                    ),
                    details=(
                        f"Simulated steps: {simulation.steps}. "
                        "This is not proof of correctness."
                    ),
                )
        return AttemptFeedback(
            kind="arm", passed=True, syntax_ok=True,
            summary="ARM syntax review passed and the static simulator produced a trace.",
            details=(
                f"Simulated steps: {simulation.steps}. This is not proof of correctness."
            ),
        )

    @staticmethod
    def _written_registers(simulation: Any) -> set[str]:
        registers: set[str] = set()
        for step in simulation.trace:
            for reg in step.get("after", {}):
                if reg.startswith("R") and reg[1:].isdigit():
                    registers.add(reg)
        return registers

    @staticmethod
    def _arm_differences(attempt: Any, official: Any) -> list[str]:
        """Compare final state for registers and memory written by a program.

        Registers written by the attempt itself (e.g. ``MOV R0, #12`` instead
        of loading two operands and adding) are compared.  Registers the
        official program uses only as intermediate operands are checked only
        when the attempt also sets them, because a valid shorter attempt may
        never touch them (the ARM simulator starts with all registers at 0).
        """
        differences: list[str] = []
        official_written = Evaluator._written_registers(official)
        attempt_written = Evaluator._written_registers(attempt)
        for reg in sorted(official_written, key=lambda r: int(r[1:])):
            if reg not in attempt_written:
                continue
            expected = official.registers.get(reg, 0) & 0xFFFFFFFF
            actual = attempt.registers.get(reg, 0) & 0xFFFFFFFF
            if expected != actual:
                differences.append(
                    f"{reg}: expected 0x{expected:08X}, got 0x{actual:08X}"
                )
        for address in sorted(official.memory):
            if address not in attempt.memory:
                continue
            expected = official.memory[address] & 0xFFFFFFFF
            actual = attempt.memory.get(address, 0) & 0xFFFFFFFF
            if expected != actual:
                differences.append(
                    f"memory[0x{address:08X}]: expected 0x{expected:08X}, got 0x{actual:08X}"
                )
        return differences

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
