"""Answer verification for Python and ARM lab material."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from config import Config
from engine.arm_runner import ArmRunner, SimulationResult
from engine.python_runner import (
    ExecutionResult,
    PythonRunner,
    TestCase,
    TestResult,
    needs_input,
)


@dataclass
class VerificationResult:
    language: str
    syntax_ok: bool
    execution: ExecutionResult | None = None
    arm_validation: dict[str, Any] | None = None
    simulation: SimulationResult | None = None
    tests: list[TestResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    formal_proof: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "syntax_ok": self.syntax_ok,
            "notes": self.notes,
            "formal_proof": self.formal_proof,
        }


class Verifier:
    def __init__(self, config: Config):
        self.config = config
        self.python = PythonRunner(config)
        self.arm = ArmRunner(config)

    def verify_python(self, code: str, expected_output: str = "",
                      input_data: str = "", run: bool = True,
                      skip_if_input_missing: bool = True) -> VerificationResult:
        result = VerificationResult(
            language="python", syntax_ok=False,
            notes=["Python execution is a practical check, not a formal proof of correctness."],
        )
        valid, message = self.python.syntax_check(code)
        result.syntax_ok = valid
        if not valid:
            result.notes.append(message)
            return result
        if not run:
            result.notes.append("Syntax check completed; execution was not requested.")
            return result
        if skip_if_input_missing and not input_data and needs_input(code):
            result.notes.append(
                "This program calls input() (or reads stdin). It was not executed "
                "because no sample input was supplied. Use --input / the interactive "
                "prompt to run it with real input."
            )
            return result
        execution = self.python.run(code, input_data=input_data)
        result.execution = execution
        if expected_output:
            matched = self.python.compare(execution.stdout, expected_output)
            result.tests = [TestResult(
                TestCase(input_data=input_data, expected_output=expected_output),
                execution, matched,
                "Expected output comparison completed." if matched
                else "The program ran but its output did not match the expected output.",
            )]
            result.notes.append(
                "Output comparison used the expected text supplied in the question or test."
            )
        else:
            result.notes.append(
                "No expected output was stored, so only syntax and execution status were checked."
            )
        if execution.timed_out:
            result.notes.append("The program exceeded the configured timeout.")
        if execution.stderr:
            result.notes.append("The program wrote to stderr; review the error output.")
        return result

    def verify_arm(self, code: str, simulate: bool = True) -> VerificationResult:
        result = VerificationResult(
            language="arm", syntax_ok=False,
            notes=[
                "ARM checks use syntax review and the built-in static simulator. "
                "This is not formal proof of architectural correctness.",
            ],
        )
        validation = self.arm.validate(code)
        result.arm_validation = validation
        result.syntax_ok = bool(validation["ok"])
        result.notes.extend(validation.get("issues", []))
        status = self.arm.status()
        if status["available"]:
            result.notes.append(
                "ARM toolchain detected; optional assembler checks are shown where applicable. "
                "A successful assembly alone does not prove logical correctness."
            )
        else:
            result.notes.append(
                "No ARM assembler/emulator detected. Values below come from static simulation."
            )
        if simulate:
            result.simulation = self.arm.simulate(code)
            if result.simulation.warnings:
                result.notes.extend(result.simulation.warnings)
        return result

    def verify_question(self, question: dict[str, Any], run: bool = True,
                        input_data: str = "", expected_output: str = "",
                        skip_if_input_missing: bool = True) -> VerificationResult:
        code = question.get("answer", "")
        expected = expected_output or question.get("expected_output", "")
        if question.get("language") == "arm":
            return self.verify_arm(code)
        if question.get("language") == "python" and code:
            return self.verify_python(
                code, expected_output=expected, input_data=input_data, run=run,
                skip_if_input_missing=skip_if_input_missing,
            )
        result = VerificationResult(
            language=question.get("language", "theory"), syntax_ok=False,
            notes=["This is a theory question; there is no program output to execute."],
        )
        result.syntax_ok = bool(question.get("answer", "").strip())
        return result

    def run_cases(self, code: str, cases: list[dict[str, str]]) -> list[TestResult]:
        return self.python.run_tests(
            code,
            [TestCase(
                input_data=case.get("input", ""),
                expected_output=case.get("expected", ""),
                name=case.get("name", "test"),
            ) for case in cases],
        )
