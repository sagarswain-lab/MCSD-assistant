"""ARM syntax analysis and a clearly-labelled register/memory simulator.

The simulator is intentionally small.  It executes the subset used by the MCSD
Lab 6 exercises (MOV, arithmetic, logical, LDR/STR and simple branches).  It is
not a substitute for a real ARM assembler/emulator, and the UI never calls its
output "actual execution".
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from config import Config

MASK32 = 0xFFFFFFFF
REGISTER_RE = re.compile(r"\bR(\d{1,2})\b", re.I)
KNOWN = {
    "MOV", "MVN", "ADD", "ADC", "SUB", "SBC", "RSB", "MUL", "MLA",
    "AND", "ORR", "EOR", "BIC", "CMP", "CMN", "TST", "TEQ",
    "LDR", "STR", "LDRB", "STRB", "LDRH", "STRH", "B", "BEQ", "BNE",
    "BLT", "BGT", "BLE", "BGE", "BLS", "BHI", "BL", "BX", "NOP", "HALT",
}


@dataclass
class ArmInstruction:
    address: int
    line: int
    raw: str
    label: str = ""
    mnemonic: str = ""
    operands: list[str] = field(default_factory=list)
    comment: str = ""


@dataclass
class SimulationResult:
    ok: bool
    registers: dict[str, int]
    memory: dict[int, int]
    labels: dict[str, int]
    trace: list[dict[str, Any]]
    warnings: list[str]
    halted: bool
    self_loop: bool
    steps: int
    actual_execution: bool = False
    note: str = ""

    def register_rows(self) -> list[tuple[str, str]]:
        return [(f"R{i}", f"0x{self.registers.get(f'R{i}', 0):08X}") for i in range(16)]

    def memory_rows(self) -> list[tuple[str, str]]:
        reverse = {v: k for k, v in self.labels.items()}
        rows = []
        for address in sorted(self.memory):
            name = reverse.get(address, "")
            rows.append((f"0x{address:08X}" + (f" ({name})" if name else ""),
                         f"0x{self.memory[address] & MASK32:08X}"))
        return rows


class ArmRunner:
    def __init__(self, config: Config):
        self.config = config
        self.timeout = float(config.get("execution.arm_timeout_seconds", 10))

    # ------------------------------------------------------------------
    # Toolchain detection
    # ------------------------------------------------------------------
    def tools(self) -> dict[str, str | None]:
        names = {
            "assembler": ["arm-none-eabi-as", "arm-linux-gnueabihf-as", "aarch64-linux-gnu-as"],
            "linker": ["arm-none-eabi-ld", "arm-linux-gnueabihf-ld", "aarch64-linux-gnu-ld"],
            "emulator": ["qemu-arm", "qemu-aarch64"],
            "debugger": ["gdb-multiarch", "arm-none-eabi-gdb"],
        }
        result: dict[str, str | None] = {}
        for key, candidates in names.items():
            result[key] = next((shutil.which(c) for c in candidates if shutil.which(c)), None)
        return result

    def status(self) -> dict[str, Any]:
        tools = self.tools()
        available = bool(tools["assembler"] or tools["emulator"])
        return {
            "available": available,
            "assembler": tools["assembler"],
            "linker": tools["linker"],
            "emulator": tools["emulator"],
            "debugger": tools["debugger"],
            "mode": "assembler/emulator available" if available else "static simulation only",
        }

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------
    def parse(self, code: str) -> tuple[list[ArmInstruction], dict[str, int], dict[int, int], list[str]]:
        warnings: list[str] = []
        instructions: list[ArmInstruction] = []
        labels: dict[str, int] = {}
        memory: dict[int, int] = {}
        address = 0x1000
        for line_number, raw in enumerate(code.splitlines(), start=1):
            line = raw
            comment = ""
            for marker in ("@", ";"):
                if marker in line:
                    line, comment = line.split(marker, 1)
                    comment = marker + comment
                    break
            stripped = line.strip()
            if not stripped:
                continue
            # One or more labels may precede an instruction/directive.
            label_names: list[str] = []
            while True:
                match = re.match(r"^([A-Za-z_.$][\w.$]*):\s*(.*)$", stripped)
                if not match:
                    break
                label_names.append(match.group(1))
                stripped = match.group(2).strip()
            for label in label_names:
                labels.setdefault(label, address)
            if not stripped:
                continue
            parts = stripped.split(None, 1)
            mnemonic = parts[0].upper()
            operand_text = parts[1].strip() if len(parts) > 1 else ""
            operands = self._split_operands(operand_text)
            if mnemonic in {".GLOBAL", ".TEXT", ".DATA", ".SECTION", ".TYPE", ".SIZE", ".ALIGN", ".ARM"}:
                continue
            if mnemonic in {".WORD", ".BYTE", ".HWORD", ".SHORT"}:
                values = self._parse_word_values(operand_text)
                width = 1 if mnemonic == ".BYTE" else 2 if mnemonic in {".HWORD", ".SHORT"} else 4
                for value in values:
                    memory[address] = value & MASK32
                    address += width
                continue
            if mnemonic in {".EQU", ".SET"}:
                continue
            instructions.append(ArmInstruction(
                address=address, line=line_number, raw=raw.strip(),
                label=label_names[0] if label_names else "", mnemonic=mnemonic,
                operands=operands, comment=comment,
            ))
            address += 4
        return instructions, labels, memory, warnings

    @staticmethod
    def _split_operands(text: str) -> list[str]:
        if not text:
            return []
        result: list[str] = []
        depth = 0
        current = []
        for char in text:
            if char == "[":
                depth += 1
            elif char == "]":
                depth = max(0, depth - 1)
            if char == "," and depth == 0:
                result.append("".join(current).strip())
                current = []
            else:
                current.append(char)
        result.append("".join(current).strip())
        return [part for part in result if part]

    @staticmethod
    def _parse_word_values(text: str) -> list[int]:
        values: list[int] = []
        for part in text.replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                values.append(parse_immediate(part))
            except ValueError:
                continue
        return values

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    def validate(self, code: str) -> dict[str, Any]:
        tools = self.tools()
        issues: list[str] = []
        parsed, labels, _, warnings = self.parse(code)
        if not parsed:
            issues.append("No ARM instructions were found.")
        for instruction in parsed:
            mnemonic = instruction.mnemonic
            if mnemonic not in KNOWN:
                issues.append(f"Line {instruction.line}: unknown mnemonic {mnemonic}.")
            if re.search(r"\bR\d+\.R\d+\b", instruction.raw, re.I):
                issues.append(
                    f"Line {instruction.line}: registers must be separated by a comma, "
                    "e.g. MOV R7, R2 (not MOV R7.R2)."
                )
            for reg in REGISTER_RE.findall(instruction.raw):
                if int(reg) > 15:
                    issues.append(f"Line {instruction.line}: invalid register R{reg}.")
            if mnemonic in {"ADD", "SUB", "MUL", "AND", "ORR", "EOR", "MOV", "MVN"}:
                expected = 2 if mnemonic in {"MOV", "MVN"} else 3
                if len(instruction.operands) < expected:
                    issues.append(
                        f"Line {instruction.line}: {mnemonic} needs at least {expected} operands."
                    )
            if mnemonic in {"LDR", "STR"} and len(instruction.operands) < 2:
                issues.append(f"Line {instruction.line}: {mnemonic} needs a register and an address.")
            if mnemonic in {"B", "BEQ", "BNE", "BLT", "BGT", "BLE", "BGE", "BL"}:
                if not instruction.operands:
                    issues.append(f"Line {instruction.line}: branch requires a target.")
                elif instruction.operands[0] not in labels and not is_immediate(instruction.operands[0]):
                    issues.append(
                        f"Line {instruction.line}: branch target '{instruction.operands[0]}' is not defined."
                    )
        assembler_ok: bool | None = None
        if tools["assembler"]:
            assembler_ok, assembler_message = self._assemble_syntax(code, tools["assembler"])
            if assembler_ok is False:
                issues.append("Assembler syntax validation failed: " + assembler_message)
        return {
            "ok": not issues,
            "issues": issues,
            "instructions": [i.__dict__ for i in parsed],
            "labels": labels,
            "warnings": warnings,
            "toolchain": tools,
            "assembler_checked": assembler_ok,
            "mode": "assembler syntax check" if assembler_ok is not None else "static syntax review",
        }

    def _assemble_syntax(self, code: str, assembler: str) -> tuple[bool, str]:
        with tempfile.TemporaryDirectory(prefix="mcsd_arm_") as temp:
            source = Path(temp) / "program.s"
            source.write_text(code, encoding="utf-8")
            output = Path(temp) / "program.o"
            try:
                result = subprocess.run(
                    [assembler, "-o", str(output), str(source)],
                    capture_output=True, text=True, timeout=self.timeout,
                    encoding="utf-8", errors="replace",
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                return False, str(exc)
            if result.returncode != 0:
                return False, (result.stderr or result.stdout).strip()
            return True, ""

    # ------------------------------------------------------------------
    # Simulation
    # ------------------------------------------------------------------
    def simulate(self, code: str, max_steps: int = 5000) -> SimulationResult:
        instructions, labels, memory, warnings = self.parse(code)
        registers = {f"R{i}": 0 for i in range(16)}
        if not instructions:
            return SimulationResult(
                False, registers, memory, labels, [], warnings + ["No instructions found."],
                False, False, 0, note="Static simulation only; no ARM emulator was used.",
            )
        by_address = {instruction.address: instruction for instruction in instructions}
        start = labels.get("_start", instructions[0].address)
        pc = start
        trace: list[dict[str, Any]] = []
        halted = False
        self_loop = False
        steps = 0
        while pc in by_address and steps < max_steps:
            instruction = by_address[pc]
            before = dict(registers)
            next_pc = pc + 4
            try:
                next_pc = self._execute(instruction, registers, memory, labels, pc, next_pc)
            except Exception as exc:  # malformed source should be reported
                warnings.append(f"Line {instruction.line}: simulation stopped: {exc}")
                break
            steps += 1
            trace.append({
                "line": instruction.line,
                "pc": f"0x{pc:08X}",
                "instruction": instruction.raw,
                "mnemonic": instruction.mnemonic,
                "before": {k: f"0x{v & MASK32:08X}" for k, v in before.items() if v},
                "after": {k: f"0x{registers[k] & MASK32:08X}" for k in registers
                          if registers[k] != before[k]},
            })
            if instruction.mnemonic == "HALT":
                halted = True
                break
            if next_pc == pc:
                self_loop = True
                halted = True
                break
            pc = next_pc
        if steps >= max_steps and not halted:
            warnings.append(f"Execution stopped after {max_steps} simulated steps (possible infinite loop).")
        # Show label contents even if the program did not write them.
        for label, address in labels.items():
            if address in memory and address not in registers:
                pass
        return SimulationResult(
            ok=bool(trace),
            registers=registers,
            memory=memory,
            labels=labels,
            trace=trace,
            warnings=warnings,
            halted=halted,
            self_loop=self_loop,
            steps=steps,
            note="Register/memory values are from the built-in static simulator, "
                 "not from a physical ARM CPU.",
        )

    def _execute(self, instruction: ArmInstruction, registers: dict[str, int],
                 memory: dict[int, int], labels: dict[str, int], pc: int,
                 next_pc: int) -> int:
        op = instruction.mnemonic
        args = instruction.operands
        if op in {"NOP"}:
            return next_pc
        if op in {"HALT"}:
            return next_pc
        if op in {"B", "BEQ", "BNE", "BLT", "BGT", "BLE", "BGE"}:
            target = self._target(args[0] if args else "", labels, pc)
            take = True
            if op == "BEQ":
                take = bool(registers.get("Z", 0))
            elif op == "BNE":
                take = not bool(registers.get("Z", 0))
            elif op == "BLT":
                take = registers.get("N", 0) != registers.get("V", 0)
            elif op == "BGT":
                take = not registers.get("Z", 1) and (registers.get("N", 0) == registers.get("V", 0))
            elif op == "BLE":
                take = registers.get("Z", 1) or (registers.get("N", 0) != registers.get("V", 0))
            elif op == "BGE":
                take = registers.get("N", 0) == registers.get("V", 0)
            return target if take else next_pc
        if op == "MOV":
            self._set(registers, args[0], self._value(args[1], registers, labels))
            return next_pc
        if op == "MVN":
            self._set(registers, args[0], ~self._value(args[1], registers, labels))
            return next_pc
        if op in {"ADD", "ADC", "SUB", "SBC", "RSB", "AND", "ORR", "EOR", "BIC", "MUL"}:
            if len(args) < 3:
                raise ValueError(f"{op} needs three operands")
            left = self._value(args[1], registers, labels)
            right = self._value(args[2], registers, labels)
            if op == "ADD":
                value = left + right
            elif op == "ADC":
                value = left + right + registers.get("C", 0)
            elif op == "SUB":
                value = left - right
            elif op == "SBC":
                value = left - right - (1 - registers.get("C", 1))
            elif op == "RSB":
                value = right - left
            elif op == "AND":
                value = left & right
            elif op == "ORR":
                value = left | right
            elif op == "EOR":
                value = left ^ right
            elif op == "BIC":
                value = left & ~right
            else:
                value = left * right
            self._set(registers, args[0], value)
            return next_pc
        if op in {"CMP", "CMN", "TST", "TEQ"}:
            left = self._value(args[0], registers, labels)
            right = self._value(args[1], registers, labels)
            if op == "CMP":
                value = left - right
            elif op == "CMN":
                value = left + right
            elif op == "TST":
                value = left & right
            else:
                value = left ^ right
            value &= MASK32
            registers["Z"] = 1 if value == 0 else 0
            registers["N"] = 1 if value & 0x80000000 else 0
            return next_pc
        if op in {"LDR", "STR"}:
            if len(args) < 2:
                raise ValueError(f"{op} needs two operands")
            destination = args[0]
            address_expr = args[1]
            if op == "LDR" and address_expr.startswith("="):
                symbol = address_expr[1:].strip()
                value = labels.get(symbol)
                if value is None:
                    try:
                        value = parse_immediate(symbol)
                    except ValueError:
                        raise ValueError(f"undefined label {symbol}")
                self._set(registers, destination, value)
                return next_pc
            address = self._address(address_expr, registers, labels)
            if op == "LDR":
                self._set(registers, destination, memory.get(address, 0))
            else:
                memory[address] = self._value(destination, registers, labels) & MASK32
            return next_pc
        raise ValueError(f"unsupported instruction {op}")

    def _set(self, registers: dict[str, int], register: str, value: int) -> None:
        match = REGISTER_RE.search(register)
        if not match:
            raise ValueError(f"invalid destination register {register}")
        number = int(match.group(1))
        if number > 15:
            raise ValueError(f"invalid register R{number}")
        registers[f"R{number}"] = value & MASK32

    def _value(self, token: str, registers: dict[str, int], labels: dict[str, int]) -> int:
        token = token.strip()
        if token.startswith("#"):
            return parse_immediate(token[1:])
        if is_immediate(token):
            return parse_immediate(token)
        match = re.fullmatch(r"R(\d{1,2})", token, re.I)
        if match:
            return registers.get(f"R{int(match.group(1))}", 0) & MASK32
        if token in labels:
            return labels[token]
        raise ValueError(f"cannot evaluate operand {token!r}")

    def _address(self, expression: str, registers: dict[str, int],
                 labels: dict[str, int]) -> int:
        match = re.match(r"\[\s*(R\d{1,2})\s*(?:,\s*(#[^]]+))?\s*\]", expression, re.I)
        if not match:
            if expression.startswith("="):
                return labels.get(expression[1:], 0)
            raise ValueError(f"unsupported address {expression!r}")
        base = registers.get(match.group(1).upper(), 0)
        offset = parse_immediate(match.group(2)[1:]) if match.group(2) else 0
        return (base + offset) & MASK32

    @staticmethod
    def _target(token: str, labels: dict[str, int], pc: int) -> int:
        token = token.strip()
        if token in labels:
            return labels[token]
        try:
            return parse_immediate(token)
        except ValueError:
            # A label may be a local/forward branch; unresolved branch is
            # reported by validation rather than silently looping.
            return pc + 4

    # ------------------------------------------------------------------
    # Explanations
    # ------------------------------------------------------------------
    def explain_instructions(self, code: str) -> list[tuple[str, str]]:
        instructions, labels, _, _ = self.parse(code)
        result: list[tuple[str, str]] = []
        for instruction in instructions:
            result.append((
                f"Line {instruction.line}: {instruction.raw}",
                self._explain(instruction),
            ))
        return result

    def _explain(self, instruction: ArmInstruction) -> str:
        op = instruction.mnemonic
        args = instruction.operands
        try:
            if op == "MOV":
                return f"Move {'immediate' if args and args[1].startswith('#') else 'register'} value into {args[0]}."
            if op == "MVN":
                return f"Store the bitwise NOT of {args[1]} in {args[0]} (32-bit result)."
            if op in {"ADD", "SUB", "MUL", "AND", "ORR", "EOR"}:
                names = {
                    "ADD": "Add", "SUB": "Subtract", "MUL": "Multiply",
                    "AND": "Bitwise AND", "ORR": "Bitwise OR", "EOR": "Bitwise XOR",
                }
                return f"{names[op]} {args[1]} and {args[2]}; write the 32-bit result to {args[0]}."
            if op == "LDR":
                if len(args) > 1 and args[1].startswith("="):
                    return f"Load the address of {args[1][1:]} into {args[0]} (assembler pseudo-instruction)."
                return f"Load a 32-bit word from memory using {args[1]} into {args[0]}."
            if op == "STR":
                return f"Store the 32-bit value from {args[0]} into memory at {args[1]}."
            if op == "B":
                return f"Branch unconditionally to {args[0] if args else '?'}."
            if op.startswith("B"):
                return f"Conditional branch ({op}) to {args[0] if args else '?'}; the PC changes only when the condition is true."
            if op == "CMP":
                return "Compare two values by subtraction; update the condition flags (no destination register)."
        except IndexError:
            pass
        return "ARM instruction from the lab program."


def is_immediate(token: str) -> bool:
    token = token.strip().lstrip("#")
    return bool(re.fullmatch(r"-?(?:0[xX][0-9A-Fa-f]+|\d+)", token))


def parse_immediate(token: str) -> int:
    token = token.strip().lstrip("#")
    if token.lower().startswith("-0x"):
        return -int(token[3:], 16)
    if token.lower().startswith("0x"):
        return int(token, 16)
    return int(token, 10)
