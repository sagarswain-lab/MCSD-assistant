"""Self-contained pytest suite for the MCSD CLI assistant.

Run with:  python -m pytest tests/ -v
from the MCSD-CLI directory (inside the virtual environment).

All fixtures (DOCX/ZIP/TXT files) are generated on the fly in pytest's
temporary directory, so the tests do not depend on any external files or
machine-specific paths.
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

os.environ.setdefault("MCSD_HOME", str(Path(tempfile.gettempdir()) / "mcsd_pytest_home"))

from config import Config  # noqa: E402
from database.db import Database  # noqa: E402
from database.search import SearchEngine, is_relevant, parse_lab_question  # noqa: E402
from engine.arm_runner import ArmRunner  # noqa: E402
from engine.python_runner import PythonRunner, normalize_output  # noqa: E402
from engine.verifier import Verifier  # noqa: E402
from importer.document_parser import extract_docx, parse_questions, parse_text_document  # noqa: E402
from importer.service import ImportService  # noqa: E402
from practice.evaluator import Evaluator  # noqa: E402
from practice.question_engine import QuestionEngine  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_home(tmp_path: Path) -> Path:
    home = tmp_path / "mcsd_home"
    home.mkdir(parents=True, exist_ok=True)
    return home


@pytest.fixture
def config(tmp_home: Path) -> Config:
    return Config(home=tmp_home)


@pytest.fixture
def db(config: Config) -> Database:
    return Database(config)


@pytest.fixture
def search(db: Database) -> SearchEngine:
    return SearchEngine(db.config, db)


@pytest.fixture
def verifier(config: Config) -> Verifier:
    return Verifier(config)


@pytest.fixture
def python_runner(config: Config) -> PythonRunner:
    return PythonRunner(config)


@pytest.fixture
def arm_runner(config: Config) -> ArmRunner:
    return ArmRunner(config)


# ---------------------------------------------------------------------------
# Synthetic DOCX helpers
# ---------------------------------------------------------------------------


def _add_code_table(document: Any, code: str) -> None:
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = code


def _add_question(document: Any, label: str, prompt: str) -> None:
    table = document.add_table(rows=1, cols=1)
    cell = table.cell(0, 0)
    cell.text = f"{label}\n{prompt}"
    # Use separate paragraphs inside the cell, as in the real lab documents.
    cell.text = label
    cell.add_paragraph(prompt)


def make_lab_docx(path: Path, lab: int = 1) -> Path:
    """Create a small lab DOCX with questions in tables, prose and code."""
    from docx import Document

    document = Document()
    document.add_paragraph(f"LAB I" if lab == 1 else f"LAB {lab}")
    document.add_paragraph("Python Fundamentals test document")
    document.add_paragraph("I. OBJECTIVES")
    document.add_paragraph("Objective one text.")
    document.add_paragraph("Post Lab")

    # Question 1: Python program with an Expected Output block.
    _add_question(
        document, "QUESTION 1",
        "Write a Python program to add two numbers and print the sum.",
    )
    document.add_paragraph("Answer")
    _add_code_table(document, "a = 4\nb = 6\nprint(a + b)")
    document.add_paragraph("Expected Output:")
    document.add_paragraph("10")

    # Question 2: program requiring input.
    _add_question(
        document, "QUESTION 2",
        "Write a Python program that reads your name and prints a greeting.",
    )
    document.add_paragraph("Answer (Code)")
    _add_code_table(document, "name = input('Name: ')\nprint('Hello', name)")

    # Question 3: theory with sub-questions preserved in the prompt.
    _add_question(
        document, "QUESTION 3",
        "Explain the fetch-decode-execute cycle.",
    )
    _add_question(document, "SUBQUESTION a", "What does the PC hold?")
    document.add_paragraph("Answer")
    document.add_paragraph(
        "The CPU fetches the instruction at the address in the program counter, "
        "decodes it, and executes it; the PC then points to the next instruction."
    )

    # Question 4: ARM program.
    _add_question(
        document, "QUESTION 4",
        "Write an ARM program that adds 5 and 7 into R0.",
    )
    document.add_paragraph("Answer")
    _add_code_table(
        document,
        ".global _start\n_start:\n    MOV R0, #5\n    MOV R1, #7\n"
        "    ADD R0, R0, R1\nSTOP:\n    B STOP\n",
    )

    # Question 5: theory without code.
    _add_question(document, "QUESTION 5", "Define a register in a CPU.")
    document.add_paragraph("Answer")
    document.add_paragraph(
        "A register is a small, fast storage location inside the CPU used to hold "
        "an instruction, an address, or data during processing."
    )
    document.save(str(path))
    return path


@pytest.fixture
def sample_docx(tmp_path: Path) -> Path:
    return make_lab_docx(tmp_path / "Lab-1-Test.docx", lab=1)


@pytest.fixture
def imported(config: Config, db: Database, sample_docx: Path) -> ImportService:
    importer = ImportService(config, db)
    report = importer.import_paths([sample_docx])
    assert report.failed == 0, report.as_dict()
    assert report.imported == 1
    return importer


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def test_config_defaults(config: Config) -> None:
    assert config.get("model.name") == "Qwen2.5-1.5B-Instruct"
    assert config.get("model.context_size") == 4096
    assert config.python_executable is not None


def test_config_get_set(config: Config) -> None:
    assert config.get("ui.show_banner") is True
    config.set("ui.show_banner", False)
    assert config.get("ui.show_banner") is False
    config.set("custom.key", "value")
    assert config.get("custom.key") == "value"


def test_config_data_dir_layout(config: Config) -> None:
    assert config.original_dir == config.knowledge_dir / "originals"
    assert config.exports_dir == config.knowledge_dir / "exports"
    assert config.db_path == config.database_dir / "mcsd.sqlite3"
    assert config.config_file == config.home / "config" / "config.json"
    assert config.config_file.exists()


def test_model_ready_false_for_missing_or_small_file(config: Config) -> None:
    assert config.model_ready is False
    config.model_path.parent.mkdir(parents=True, exist_ok=True)
    config.model_path.write_bytes(b"0" * 1024)
    assert config.model_ready is False


# ---------------------------------------------------------------------------
# Database schema / FTS
# ---------------------------------------------------------------------------


def test_fts5_available(db: Database) -> None:
    assert db.fts5_available() is True


def test_integrity_check(db: Database) -> None:
    with db.connection() as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_stats_empty(db: Database) -> None:
    stats = db.stats()
    assert stats["documents"] == 0
    assert stats["questions"] == 0


def test_schema_found_beside_database_module() -> None:
    """The schema used by Database.initialize lives next to db.py."""
    from config import bundled_path

    assert bundled_path("database", "schema.sql").exists()
    assert (Path(__file__).resolve().parent.parent / "database" / "schema.sql").exists()


# ---------------------------------------------------------------------------
# Duplicate detection
# ---------------------------------------------------------------------------


def test_duplicate_document_is_rejected(db: Database) -> None:
    document = {
        "sha256": "deadbeef" * 8,
        "filename": "Lab-1.docx",
        "stored_path": "knowledge/originals/deadbeef_Lab-1.docx",
        "lab_number": 1,
        "title": "Lab 1",
        "doc_type": "docx",
        "blocks_count": 0,
        "questions_count": 0,
        "warnings": [],
        "metadata": {},
    }
    db.add_document(document, [], [])
    assert db.document_by_hash("deadbeef" * 8) is not None
    with pytest.raises(Exception):
        db.add_document(document, [], [])


def test_file_level_duplicate_import_is_detected(
    config: Config, db: Database, sample_docx: Path, tmp_path: Path
) -> None:
    importer = ImportService(config, db)
    first = importer.import_file(sample_docx)
    assert first.status == "imported"
    copy_path = tmp_path / "copy_of_lab.docx"
    copy_path.write_bytes(sample_docx.read_bytes())
    second = importer.import_file(copy_path)
    assert second.status == "duplicate"
    assert second.error
    assert db.stats()["documents"] == 1


# ---------------------------------------------------------------------------
# Question lookup
# ---------------------------------------------------------------------------


def _doc(sha: str, filename: str, lab: int) -> dict[str, Any]:
    return {
        "sha256": sha,
        "filename": filename,
        "stored_path": f"knowledge/originals/{filename}",
        "lab_number": lab,
        "title": f"Lab {lab}",
        "doc_type": "docx",
        "blocks_count": 0,
        "questions_count": 1,
        "warnings": [],
        "metadata": {},
    }


def _question(lab: int = 1, **overrides: Any) -> dict[str, Any]:
    base = {
        "lab_number": lab,
        "section": "Post Lab",
        "question_number": "1",
        "question_key": "post-lab-1",
        "question_label": "QUESTION 1",
        "question_type": "programming",
        "language": "python",
        "difficulty": "easy",
        "prompt": "Write a small program.",
        "answer": "print('hello')",
        "answer_kind": "code",
        "expected_output": "",
        "objective": "Practice Python.",
        "topics": "python program",
        "source_location": "Lab-1.docx > block 2",
        "is_official": 1,
        "metadata": {},
    }
    base.update(overrides)
    return base


def test_get_question_arabic_and_roman(db: Database) -> None:
    question = _question(question_number="i", question_key="post-lab-i", question_label="QUESTION i")
    db.add_document(_doc("cafe" * 16, "Lab-1.docx", 1), [], [question])
    assert db.get_question(1, "i")["question_number"] == "i"
    assert db.get_question(1, "1")["question_number"] == "i"
    assert db.get_question(1, "I")["question_number"] == "i"
    assert db.get_question(1, "ii") is None


def test_get_question_returns_none_for_missing_number(db: Database) -> None:
    questions = [
        _question(lab=6, section="Objectives", question_number="1", question_key="objectives-1"),
        _question(lab=6, section="Post Lab", question_number="2", question_key="post-lab-2"),
    ]
    db.add_document(_doc("f00d" * 16, "Lab-6.docx", 6), [], questions)
    assert db.get_question(6, "2")["question_key"] == "post-lab-2"
    assert db.get_question(6, "4") is None
    assert db.get_question(6, "1", section="Post Lab") is None
    assert db.get_question(6, "1", section="Objectives")["question_key"] == "objectives-1"


def test_questions_list_ordered_by_section(db: Database) -> None:
    questions = [
        _question(section="Objectives", question_number="1", question_key="objectives-1"),
        _question(section="Objectives", question_number="2", question_key="objectives-2"),
        _question(section="Post Lab", question_number="1", question_key="post-lab-1"),
    ]
    db.add_document(_doc("beef" * 16, "Lab-1.docx", 1), [], questions)
    rows = db.questions(lab_number=1)
    assert [q["question_number"] for q in rows if q["section"] == "Objectives"] == ["1", "2"]
    assert [q["question_number"] for q in rows if q["section"] == "Post Lab"] == ["1"]


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def test_search_returns_no_result_for_empty_db(search: SearchEngine) -> None:
    result = search.search("fetch decode execute")
    assert result["questions"] == []
    assert result["blocks"] == []


def test_exact_prompt_normalization(db: Database) -> None:
    question = _question(prompt="Write a program to add two numbers.")
    db.add_document(_doc("dead" * 16, "Lab-1.docx", 1), [], [question])
    exact = db.exact_prompt("Write a program to add two numbers.", lab_number=1)
    assert exact is not None
    assert exact["question_number"] == "1"


def test_parse_lab_question_variants() -> None:
    assert parse_lab_question("Show Lab 6 Question 2")[0:2] == (6, "2")
    assert parse_lab_question("Lab 4 post lab 3")[0:2] == (4, "3")
    assert parse_lab_question("lab-IV q2")[0:2] == (4, "2")
    assert parse_lab_question("Explain fetch decode")[0] is None


def test_relevance_filter_rejects_unrelated_question() -> None:
    query = "What does the program counter hold during the fetch cycle?"
    unrelated = "Read two numbers from the user and print their sum."
    related = "Explain what the program counter holds during instruction fetch."
    assert is_relevant(query, related)
    assert not is_relevant(query, unrelated)


def test_search_does_not_return_unrelated_questions(imported: ImportService, search: SearchEngine) -> None:
    query = "What does the program counter hold during the fetch cycle?"
    result = search.search(query)
    assert all(
        "counter" in q["prompt"].lower() or "fetch" in q["prompt"].lower()
        for q in result["questions"]
    )


def test_search_exact_lab_question_lookup(imported: ImportService, search: SearchEngine) -> None:
    result = search.search("Lab 1 Question 1")
    assert result["exact"] is not None
    assert result["mode"] == "exact-question"
    assert "add two numbers" in result["exact"]["prompt"]


def test_search_ranker_finds_relevant_question(imported: ImportService, search: SearchEngine) -> None:
    result = search.search("fetch decode execute cycle program counter")
    assert result["exact"] is None
    assert result["questions"]
    assert "fetch" in result["questions"][0]["prompt"].lower()


# ---------------------------------------------------------------------------
# DOCX parsing / import
# ---------------------------------------------------------------------------


def test_docx_parser_orders_blocks_and_extracts_questions(sample_docx: Path) -> None:
    parsed = extract_docx(sample_docx)
    assert parsed.lab_number == 1
    kinds = [b.kind for b in parsed.blocks]
    assert "paragraph" in kinds and "table" in kinds
    ordinals = [b.ordinal for b in parsed.blocks]
    assert ordinals == sorted(ordinals)
    assert len(parsed.questions) >= 4


def test_docx_parser_expected_output_is_extracted(sample_docx: Path) -> None:
    parsed = extract_docx(sample_docx)
    q1 = next(q for q in parsed.questions if q["question_number"] == "1")
    assert q1["expected_output"].strip() == "10"
    assert "Expected Output" not in q1["answer"]
    assert "print(a + b)" in q1["answer"]
    assert q1["answer_kind"] == "code"
    assert q1["language"] == "python"


def test_docx_parser_subquestions_kept_in_prompt(sample_docx: Path) -> None:
    parsed = extract_docx(sample_docx)
    q3 = next(q for q in parsed.questions if q["question_number"] == "3")
    assert "SUBQUESTION a" in q3["prompt"] or "What does the PC hold?" in q3["prompt"]


def test_docx_parser_arm_question_detected(sample_docx: Path) -> None:
    parsed = extract_docx(sample_docx)
    q4 = next(q for q in parsed.questions if q["question_number"] == "4")
    assert q4["language"] == "arm"
    assert "MOV R0, #5" in q4["answer"]


def test_docx_parser_theory_question(sample_docx: Path) -> None:
    parsed = extract_docx(sample_docx)
    q5 = next(q for q in parsed.questions if q["question_number"] == "5")
    assert q5["language"] == "theory"
    assert "register" in q5["answer"].lower()


def test_parse_text_document_numbered_questions() -> None:
    text = "1. What is a register?\nA small storage location inside the CPU.\n2. What is the PC?\nHolds the address of the next instruction.\n"
    parsed = parse_text_document(Path("notes.txt"), text)
    assert [q["question_number"] for q in parsed.questions] == ["1", "2"]
    assert "small storage" in parsed.questions[0]["answer"]


def test_text_import_and_search(config: Config, db: Database, tmp_path: Path, search: SearchEngine) -> None:
    notes = tmp_path / "notes.md"
    notes.write_text("1. What is a register?\nA fast CPU storage location.\n", encoding="utf-8")
    importer = ImportService(config, db)
    result = importer.import_file(notes)
    assert result.status == "imported"
    found = search.search("register fast CPU storage")
    assert found["questions"]


def test_import_service_rejects_unsupported(config: Config, db: Database) -> None:
    importer = ImportService(config, db)
    tmp = config.home / "notes.xyz"
    tmp.write_text("hello", encoding="utf-8")
    result = importer.import_file(tmp)
    assert result.status == "failed"


def test_import_never_modifies_original(config: Config, db: Database, sample_docx: Path) -> None:
    original_bytes = sample_docx.read_bytes()
    importer = ImportService(config, db)
    result = importer.import_file(sample_docx)
    assert result.status == "imported"
    assert sample_docx.read_bytes() == original_bytes
    stored = config.original_dir / f"{result.document_id and ''}"  # ensure dir exists
    assert config.original_dir.exists()
    stored_files = list(config.original_dir.iterdir())
    assert len(stored_files) == 1
    assert stored_files[0].read_bytes() == original_bytes
    assert stored_files[0] != sample_docx


def test_import_zip_and_duplicate_member(config: Config, db: Database, tmp_path: Path) -> None:
    docx = make_lab_docx(tmp_path / "Lab-1.docx", lab=1)
    archive_path = tmp_path / "labs.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.write(docx, "Lab-1.docx")
        archive.write(docx, "duplicate/Lab-1-copy.docx")
        archive.writestr("notes.txt", "1. What is RAM?\nRandom access memory.\n")
        archive.writestr("__MACOSX/._Lab-1.docx", "junk")
        archive.writestr("bad/../../evil.txt", "unsafe")
    importer = ImportService(config, db)
    report = importer.import_zip(archive_path)
    by_path = {r.path: r for r in report.results}
    assert by_path["labs.zip::Lab-1.docx"].status == "imported"
    assert by_path["labs.zip::duplicate/Lab-1-copy.docx"].status == "duplicate"
    assert by_path["labs.zip::notes.txt"].status == "imported"
    assert any("unsafe" in warning for warning in report.archive_warnings)
    assert db.stats()["documents"] == 2


def test_import_directory(config: Config, db: Database, tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    make_lab_docx(folder / "Lab-1.docx", lab=1)
    (folder / "hello.py").write_text("print('hello')\n", encoding="utf-8")
    importer = ImportService(config, db)
    report = importer.import_paths([folder])
    assert report.imported == 2


# ---------------------------------------------------------------------------
# Python runner
# ---------------------------------------------------------------------------


def test_python_runner_simple(python_runner: PythonRunner) -> None:
    result = python_runner.run("print(2 + 2)")
    assert result.ok
    assert "4" in result.stdout


def test_python_runner_syntax_error(python_runner: PythonRunner) -> None:
    result = python_runner.run("print(")
    assert not result.ok
    assert result.syntax_error


def test_python_runner_timeout(python_runner: PythonRunner) -> None:
    result = python_runner.run("while True: pass", timeout=1)
    assert result.timed_out
    assert not result.ok


def test_python_runner_with_input(python_runner: PythonRunner) -> None:
    result = python_runner.run("name = input('Name: ')\nprint('Hi', name)", input_data="Ada\n")
    assert result.ok
    assert "Hi Ada" in result.stdout


def test_normalize_output() -> None:
    assert normalize_output("a\nb\n") == "a\nb"
    assert normalize_output("a  \nb  \n") == "a\nb"


def test_input_prompts() -> None:
    from engine.python_runner import input_prompts, needs_input

    code = 'name = input("Name: ")\nprint(name)'
    prompts = input_prompts(code)
    assert [p.strip() for p in prompts] == ["Name:"]
    assert needs_input(code) is True
    assert needs_input("print('hi')") is False


# ---------------------------------------------------------------------------
# ARM runner
# ---------------------------------------------------------------------------


def test_arm_static_simulation_add_sub(arm_runner: ArmRunner) -> None:
    code = (
        ".global _start\n"
        "_start:\n"
        "    MOV R0, #0x40000000\n"
        "    MOV R1, #0x10000000\n"
        "    ADD R2, R0, #0x10000000\n"
        "    SUB R3, R0, #0x10000000\n"
        "STOP:\n"
        "    B STOP\n"
    )
    sim = arm_runner.simulate(code)
    assert sim.ok
    assert sim.registers["R2"] == 0x50000000
    assert sim.registers["R3"] == 0x30000000


def test_arm_static_simulation_logical(arm_runner: ArmRunner) -> None:
    code = (
        "MOV R0, #0xF0F0F0F0\n"
        "MOV R1, #0x0FF00FF0\n"
        "AND R2, R0, R1\n"
        "ORR R3, R0, R1\n"
        "EOR R4, R0, R1\n"
        "MVN R5, R1\n"
    )
    sim = arm_runner.simulate(code)
    assert sim.registers["R2"] == 0x00F000F0
    assert sim.registers["R3"] == 0xFFF0FFF0
    assert sim.registers["R4"] == 0xFF00FF00
    assert sim.registers["R5"] == 0xF00FF00F


def test_arm_simulator_label_is_not_execution(arm_runner: ArmRunner) -> None:
    sim = arm_runner.simulate("MOV R0, #1")
    assert sim.note and "simulator" in sim.note.lower()


def test_arm_validate_issues(arm_runner: ArmRunner) -> None:
    validation = arm_runner.validate("MOV R7.R2")
    assert not validation["ok"]
    assert any("comma" in issue.lower() for issue in validation["issues"])


def test_arm_validate_unknown_mnemonic(arm_runner: ArmRunner) -> None:
    validation = arm_runner.validate("XYZ R0, R1")
    assert not validation["ok"]


def test_arm_status_reports_static_only(arm_runner: ArmRunner) -> None:
    status = arm_runner.status()
    assert "mode" in status


def test_arm_never_converts_to_python(arm_runner: ArmRunner) -> None:
    """ARM answers stay ARM; no Python conversion is produced anywhere."""
    code = "MOV R0, #5\nADD R0, R0, #3\nHALT\n"
    sim = arm_runner.simulate(code)
    assert sim.registers["R0"] == 8
    assert "python" not in (sim.note or "").lower() or "not" in (sim.note or "").lower()


# ---------------------------------------------------------------------------
# Verifier
# ---------------------------------------------------------------------------


def test_verify_python_no_expected(verifier: Verifier) -> None:
    result = verifier.verify_python("print('hi')")
    assert result.syntax_ok
    assert result.execution is not None
    assert result.execution.ok


def test_verify_python_with_expected(verifier: Verifier) -> None:
    result = verifier.verify_python("print(2 + 3)", expected_output="5")
    assert result.execution is not None
    assert result.execution.ok
    assert result.tests
    assert result.tests[0].matched


def test_verify_python_expected_mismatch(verifier: Verifier) -> None:
    result = verifier.verify_python("print(2 + 3)", expected_output="6")
    assert result.tests and not result.tests[0].matched


def test_verify_python_skips_when_input_missing(verifier: Verifier) -> None:
    result = verifier.verify_python(
        "name = input('Name: ')\nprint(name)", input_data="", skip_if_input_missing=True
    )
    assert result.execution is None
    assert any("input()" in n for n in result.notes)


def test_verify_python_with_input_runs(verifier: Verifier) -> None:
    result = verifier.verify_python(
        "name = input('Name: ')\nprint(name)", input_data="Ada\n"
    )
    assert result.execution is not None and result.execution.ok
    assert "Ada" in result.execution.stdout


def test_verify_arm_code(verifier: Verifier) -> None:
    code = (
        ".global _start\n"
        "_start:\n"
        "    MOV R0, #0x40000000\n"
        "    MOV R1, #0x10000000\n"
        "    ADD R2, R0, #0x10000000\n"
        "STOP:\n"
        "    B STOP\n"
    )
    result = verifier.verify_arm(code)
    assert result.language == "arm"
    assert result.syntax_ok is True
    assert result.simulation is not None
    assert result.simulation.registers["R2"] == 0x50000000
    assert result.formal_proof is False


def test_verify_question_arm_uses_static_sim(verifier: Verifier) -> None:
    question = {
        "language": "arm",
        "answer": (
            ".global _start\n_start:\n    MOV R0, #0x40000000\n"
            "    MOV R1, #0x10000000\n    ADD R2, R0, #0x10000000\n"
            "STOP:\n    B STOP\n"
        ),
    }
    result = verifier.verify_question(question)
    assert result.language == "arm"
    assert result.simulation is not None


def test_verify_question_uses_stored_expected_output(verifier: Verifier) -> None:
    question = {
        "language": "python",
        "answer": "print(2 + 3)",
        "expected_output": "5",
    }
    result = verifier.verify_question(question)
    assert result.tests and result.tests[0].matched


def test_verify_question_theory(verifier: Verifier) -> None:
    question = {"language": "theory", "answer": "Fetch, decode, execute."}
    result = verifier.verify_question(question)
    assert result.language == "theory"
    assert result.syntax_ok is True


# ---------------------------------------------------------------------------
# Practice evaluation
# ---------------------------------------------------------------------------


def test_practice_python_match_and_mismatch(config: Config) -> None:
    evaluator = Evaluator(PythonRunner(config), ArmRunner(config))
    official = "a = 4\nb = 6\nprint(a + b)"
    good = evaluator.evaluate_python("print(4 + 6)", official)
    assert good.passed is True
    bad = evaluator.evaluate_python("print(4 + 7)", official)
    assert bad.passed is False


def test_practice_python_missing_input_not_passed(config: Config) -> None:
    evaluator = Evaluator(PythonRunner(config), ArmRunner(config))
    official = "name = input('Name: ')\nprint(name)"
    feedback = evaluator.evaluate_python(official, official)
    assert feedback.passed is False
    feedback2 = evaluator.evaluate_python(official, official, input_data="Ada\n")
    assert feedback2.passed is True


def test_practice_arm_compare_final_state(config: Config) -> None:
    evaluator = Evaluator(PythonRunner(config), ArmRunner(config))
    official = "MOV R0, #5\nMOV R1, #7\nADD R0, R0, R1\nHALT\n"
    good = evaluator.evaluate_arm("MOV R0, #12\nHALT\n", official)
    assert good.passed is True
    bad = evaluator.evaluate_arm("MOV R0, #13\nHALT\n", official)
    assert bad.passed is False
    assert "R0" in bad.details


def test_practice_question_engine_filters(db: Database) -> None:
    questions = [
        _question(section="Post Lab", question_number="1", question_key="post-lab-1",
                  difficulty="easy", topics="python loops", prompt="Write a loop."),
        _question(section="Post Lab", question_number="2", question_key="post-lab-2",
                  difficulty="hard", topics="python files", prompt="Read a file."),
    ]
    db.add_document(_doc("abcd" * 16, "Lab-1.docx", 1), [], questions)
    engine = QuestionEngine(db)
    assert len(engine.select(lab=1)) == 2
    assert len(engine.select(lab=1, difficulty="hard")) == 1
    assert len(engine.select(lab=1, topic="loops")) == 1
    assert engine.random_question(lab=1, difficulty="easy")["question_number"] == "1"


# ---------------------------------------------------------------------------
# CLI (subprocess, real entry points)
# ---------------------------------------------------------------------------


def _run_cli(home: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["MCSD_HOME"] = str(home)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "mcsd.py"), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, input=stdin, cwd=str(REPO_ROOT), timeout=120,
    )


def test_cli_status_import_and_search(tmp_path: Path, sample_docx: Path) -> None:
    home = tmp_path / "cli_home"
    status = _run_cli(home, "status")
    assert status.returncode == 0, status.stdout + status.stderr
    assert "Status" in status.stdout or "Knowledge" in status.stdout
    assert "Error:" not in status.stdout
    imp = _run_cli(home, "import", str(sample_docx))
    assert imp.returncode == 0, imp.stdout + imp.stderr
    assert "Imported" in imp.stdout or "imported" in imp.stdout
    docs = _run_cli(home, "documents")
    assert docs.returncode == 0
    assert "Lab-1-Test.docx" in docs.stdout
    found = _run_cli(home, "search", "fetch decode execute")
    assert found.returncode == 0
    assert "fetch" in found.stdout.lower()
    lab = _run_cli(home, "lab", "1")
    assert lab.returncode == 0
    assert "Lab 1 questions" in lab.stdout
    assert "add two numbers" in lab.stdout.lower()
    ask = _run_cli(home, "ask", "Show Lab 1 Question 1")
    assert ask.returncode == 0
    assert "add two numbers" in ask.stdout.lower()


def test_cli_test_command_and_continue_without_model(tmp_path: Path, sample_docx: Path) -> None:
    home = tmp_path / "cli_home2"
    _run_cli(home, "import", str(sample_docx))
    verify = _run_cli(home, "test", "Lab 1 Question 1")
    assert verify.returncode == 0
    assert "5" in verify.stdout or "10" in verify.stdout
    assert "not proof" in verify.stdout.lower() or "not a formal proof" in verify.stdout.lower()
    # Ask an unknown question without a model: no crash, clear message.
    resp = _run_cli(home, "ask", "Explain quantum entanglement in CPUs")
    assert resp.returncode == 0
    assert "not installed" in resp.stdout.lower()


def test_looks_like_arm_does_not_misread_question_references() -> None:
    from interface.commands import CommandProcessor

    assert CommandProcessor._looks_like_arm("Lab 6 Question 4") is False
    assert CommandProcessor._looks_like_arm("Q4") is False
    assert CommandProcessor._looks_like_arm("MOV R0, #1\nADD R0, R0, #2") is True
    assert CommandProcessor._looks_like_arm("B STOP") is True
    assert CommandProcessor._looks_like_arm(".word 0x12345678") is True


def test_cli_python_and_arm_shell_commands(tmp_path: Path, sample_docx: Path) -> None:
    home = tmp_path / "cli_home3"
    _run_cli(home, "import", str(sample_docx))
    output = _run_cli(
        home,
        stdin=(
            "/python print(6 * 7)\n\n/arm MOV R0, #5\nADD R0, R0, #3\nHALT\nEND\n"
            "/arm Lab 1 Question 4\n/status\n/exit\n"
        ),
    )
    assert output.returncode == 0
    text = output.stdout
    assert "42" in text
    assert "MOV R0, #5" in text
    assert "Error:" not in text


def test_practice_arm_blank_attempt_shows_reference_state(config: Config, db: Database, tmp_path: Path) -> None:
    import io as _io

    from rich.console import Console

    from interface.formatter import Formatter
    from practice.session import PracticeSession

    questions = [
        _question(lab=6, language="arm", answer="MOV R0, #5\nMOV R1, #7\nADD R0, R0, R1\nHALT\n",
                  prompt="Add 5 and 7 into R0.", question_type="arm_programming"),
    ]
    db.add_document(_doc("aaaa" * 16, "Lab-6.docx", 6), [], questions)
    capture = _io.StringIO()
    console = Console(file=capture, force_terminal=False, width=100, markup=False)
    console.input = lambda prompt="": ""  # type: ignore[method-assign]
    session = PracticeSession(QuestionEngine(db), Evaluator(PythonRunner(config), ArmRunner(config)),
                              Formatter(console), console)
    question = db.get_question(6, "1")
    passed = session._arm_attempt(question)
    output = capture.getvalue()
    assert passed is False
    assert "R0 = 0x0000000C" in output
    assert "no physical ARM execution" in output


def test_cli_practice_noninteractive(tmp_path: Path, sample_docx: Path) -> None:
    home = tmp_path / "cli_home4"
    _run_cli(home, "import", str(sample_docx))
    # Answer question 1 correctly, reveal the official answer, then quit.
    stdin = "\n\n\nprint(4 + 6)\n\n\nq\n"
    resp = _run_cli(home, "practice", "--lab", "1", "--difficulty", "easy", stdin=stdin)
    assert resp.returncode == 0, resp.stdout + resp.stderr
    assert "PRACTICE MODE" in resp.stdout
    assert "Error:" not in resp.stdout


# ---------------------------------------------------------------------------
# Model / bootstrap helpers (no network, no large files)
# ---------------------------------------------------------------------------


def test_bootstrap_extracts_runtime_with_symlinks(tmp_path: Path) -> None:
    import tarfile

    from engine.bootstrap import _safe_extract

    archive_path = tmp_path / "llama.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        info = tarfile.TarInfo("llama-b13361/llama-server")
        data = b"#!/bin/sh\necho hi\n"
        info.size = len(data)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(data))
        lib_info = tarfile.TarInfo("llama-b13361/libllama.so.1.1")
        lib_data = b"LIBDATA"
        lib_info.size = len(lib_data)
        lib_info.mode = 0o644
        tar.addfile(lib_info, io.BytesIO(lib_data))
        link = tarfile.TarInfo("llama-b13361/libllama.so.1")
        link.type = tarfile.SYMTYPE
        link.linkname = "libllama.so.1.1"
        tar.addfile(link)
        unsafe = tarfile.TarInfo("../../evil.txt")
        unsafe.size = 4
        tar.addfile(unsafe, io.BytesIO(b"evil"))
        escape_link = tarfile.TarInfo("llama-b13361/escape")
        escape_link.type = tarfile.SYMTYPE
        escape_link.linkname = "/etc/passwd"
        tar.addfile(escape_link)
    root = tmp_path / "out"
    root.mkdir()
    with tarfile.open(archive_path, "r:gz") as tar:
        from engine.bootstrap import SetupError

        with pytest.raises(SetupError):
            _safe_extract(tar, root)
    assert not (tmp_path / "evil.txt").exists()


def test_bootstrap_preserves_relative_symlinks(tmp_path: Path) -> None:
    import tarfile

    from engine.bootstrap import _safe_extract

    archive_path = tmp_path / "good.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        for name, content in (
            ("release/llama-server", b"#!/bin/sh\nexit 0\n"),
            ("release/libllama.so.1.1", b"LIBDATA"),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(content))
        link = tarfile.TarInfo("release/libllama.so.1")
        link.type = tarfile.SYMTYPE
        link.linkname = "libllama.so.1.1"
        tar.addfile(link)
        outside = tarfile.TarInfo("release/badlink")
        outside.type = tarfile.SYMTYPE
        outside.linkname = "/etc/passwd"
        tar.addfile(outside)
    root = tmp_path / "out"
    root.mkdir()
    with tarfile.open(archive_path, "r:gz") as tar:
        _safe_extract(tar, root)
    link_path = root / "release" / "libllama.so.1"
    assert link_path.is_symlink()
    assert os.readlink(link_path) == "libllama.so.1.1"
    assert not (root / "release" / "badlink").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="llama.cpp runtime installer is Linux-only")
def test_runtime_layout_keeps_shared_library_symlinks(tmp_path: Path) -> None:
    """Simulate the runtime copy used by download_llama_runtime."""
    import tarfile

    from engine import bootstrap

    archive_path = tmp_path / "llama.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        for name, content in (
            ("llama-b13361/llama-server", b"#!/bin/sh\nexit 0\n"),
            ("llama-b13361/libllama-common.so.1.1", b"LIB"),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(content))
        link = tarfile.TarInfo("llama-b13361/libllama-common.so.1")
        link.type = tarfile.SYMTYPE
        link.linkname = "libllama-common.so.1.1"
        tar.addfile(link)

    def fake_download(url: str, target: Path, progress: Any) -> None:
        target.write_bytes(archive_path.read_bytes())

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(bootstrap, "_download", fake_download)
    config = Config(home=tmp_path / "home")
    result = bootstrap.download_llama_runtime(config)
    monkeypatch.undo()
    assert result == config.runtime_dir / "llama-server"
    assert (config.runtime_dir / "llama-server").exists()
    assert (config.runtime_dir / "libllama-common.so.1").is_symlink()
    assert os.readlink(config.runtime_dir / "libllama-common.so.1") == "libllama-common.so.1.1"


def test_llm_status_ready_flag_and_fields(config: Config) -> None:
    from engine.llm import LLMEngine

    engine = LLMEngine(config)
    status = engine.status()
    assert status.ready is False
    assert status.server_running is False
    assert status.model_ready is False
    assert "Model file not installed" in status.detail
    # This used to raise AttributeError in /status.
    assert hasattr(status, "server_running")
    assert not hasattr(status, "running")


def test_download_model_resumes_after_read_timeout(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    from engine import llm as llm_module
    from engine.llm import LLMEngine

    monkeypatch.setattr(llm_module.time, "sleep", lambda _seconds: None)
    calls: list[tuple[str | None, float]] = []

    class FakeResponse:
        def __init__(self, chunks: list[Any], headers: dict[str, str], status: int) -> None:
            self._chunks = list(chunks)
            self.headers = headers
            self.status = status
            self.closed = False

        def read(self, _size: int = -1) -> bytes:
            item = self._chunks.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        def close(self) -> None:
            self.closed = True

    def fake_urlopen(request: Any, timeout: float = 0) -> FakeResponse:
        range_header = request.get_header("Range")
        calls.append((range_header, timeout))
        if range_header is None:
            return FakeResponse(
                [b"abc", TimeoutError("The read operation timed out")],
                {"Content-Length": "6"}, 200,
            )
        assert range_header == "bytes=3-"
        return FakeResponse(
            [b"def", b""],
            {"Content-Length": "3", "Content-Range": "bytes 3-5/6"}, 206,
        )

    monkeypatch.setattr(llm_module.urllib.request, "urlopen", fake_urlopen)
    engine = LLMEngine(config)
    path = engine.download_model()
    assert path.read_bytes() == b"abcdef"
    assert not path.with_suffix(path.suffix + ".part").exists()
    assert len(calls) == 2
    assert calls[0][0] is None and calls[1][0] == "bytes=3-"
    assert all(timeout == 120 for _, timeout in calls)


def test_download_model_failure_is_reported_and_partial_kept(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    from engine import llm as llm_module
    from engine.llm import LLMEngine, LLMUnavailable

    monkeypatch.setattr(llm_module.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(llm_module.urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(TimeoutError("timed out")))
    engine = LLMEngine(config)
    with pytest.raises(LLMUnavailable, match="Partial download"):
        engine.download_model()


# ---------------------------------------------------------------------------
# Packaging scripts / docs integrity
# ---------------------------------------------------------------------------


def test_scripts_have_no_hardcoded_user_paths() -> None:
    for name in ("install.sh", "build.sh", "uninstall.sh"):
        content = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "/mnt/c/Users" not in content, name
        assert "OneDrive" not in content, name


def test_spec_bundles_schema_and_config() -> None:
    spec = (REPO_ROOT / "mcsd.spec").read_text(encoding="utf-8")
    assert "schema.sql" in spec
    assert "config.json" in spec


def test_deb_script_has_valid_control_fields() -> None:
    script = (REPO_ROOT / "packaging" / "build_deb.sh").read_text(encoding="utf-8")
    for field in ("Package:", "Version:", "Priority: optional", "Architecture:", "Maintainer:"):
        assert field in script
    assert "/home/" not in script
    assert "/mnt/c" not in script


def test_install_script_creates_user_launcher_and_desktop_entry() -> None:
    script = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
    assert '.local/bin' in script
    assert 'mcsd.desktop' in script
    assert "Terminal=true" in script
    assert "knowledge/originals" in script
    assert "requirements.txt" in script
    assert "MCSD_CONFIG" not in script
    assert "--skip-model" in script
    assert "MCSD_Lab_1-6_Documents.zip" in script
    assert "MCSD_DOCUMENTS" in script


def test_offline_operations_do_not_touch_network(
    config: Config, db: Database, tmp_path: Path, sample_docx: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Import, retrieval, Python execution and ARM analysis are fully offline."""
    import socket
    import urllib.request

    def blocked(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Network access attempted during an offline operation")

    monkeypatch.setattr(urllib.request, "urlopen", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)

    importer = ImportService(config, db)
    report = importer.import_paths([sample_docx])
    assert report.imported == 1
    engine = SearchEngine(config, db)
    assert engine.search("add two numbers")["questions"]
    verifier = Verifier(config)
    checked = verifier.verify_python("print(6 * 7)", expected_output="42")
    assert checked.execution is not None and checked.execution.ok
    assert checked.tests and checked.tests[0].matched
    sim = ArmRunner(config).simulate("MOV R0, #5\nADD R0, R0, #3\nHALT")
    assert sim.registers["R0"] == 8
    from engine.llm import LLMEngine

    assert LLMEngine(config).available is False


def test_shell_scripts_parse_with_bash() -> None:
    import shutil

    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash is not available on this platform")
    for name in (
        "install.sh", "build.sh", "uninstall.sh",
        "packaging/build_deb.sh", "packaging/build_appimage.sh",
    ):
        result = subprocess.run(
            [bash, "-n", str(REPO_ROOT / name)],
            capture_output=True, text=True, timeout=30,
        )
        assert result.returncode == 0, f"{name}: {result.stderr}"


def test_bundled_lab_documents_archive_present() -> None:
    archive = REPO_ROOT / "MCSD_Lab_1-6_Documents.zip"
    assert archive.is_file(), "bundled lab archive must be tracked in the repo"
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
    assert {f"Lab-{i}.docx" for i in range(1, 7)} <= names


def test_license_and_third_party_notices_present() -> None:
    assert "MIT License" in (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    notices = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "Apache" in notices and "Qwen2.5" in notices and "llama.cpp" in notices
    assert (REPO_ROOT / "licenses" / "Qwen2.5-Apache-2.0.txt").exists()
    assert (REPO_ROOT / "licenses" / "llama.cpp.LICENSE").exists()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
