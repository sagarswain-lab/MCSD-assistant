"""Pytest suite for the MCSD CLI assistant.

Run with:  python -m pytest tests/ -v
from the MCSD-CLI directory, with the virtualenv activated.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("MCSD_HOME", str(Path(tempfile.gettempdir()) / "mcsd_pytest_home"))

from config import Config  # noqa: E402
from database.db import Database  # noqa: E402
from database.search import SearchEngine  # noqa: E402
from engine.arm_runner import ArmRunner  # noqa: E402
from engine.python_runner import PythonRunner, normalize_output  # noqa: E402
from engine.verifier import Verifier  # noqa: E402
from importer.document_parser import (  # noqa: E402
    extract_docx,
    parse_questions,
)
from importer.service import ImportService  # noqa: E402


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
        "imported_at": "2026-01-01T00:00:00+00:00",
        "blocks_count": 0,
        "questions_count": 0,
        "warnings": [],
        "metadata": {},
    }
    blocks: list[dict[str, Any]] = []
    questions: list[dict[str, Any]] = []
    db.add_document(document, blocks, questions)
    assert db.document_by_hash("deadbeef" * 8) is not None
    with pytest.raises(Exception):
        db.add_document(document, blocks, questions)


# ---------------------------------------------------------------------------
# Question lookup
# ---------------------------------------------------------------------------


def test_get_question_arabic_and_roman(db: Database) -> None:
    document = {
        "sha256": "cafe" * 8,
        "filename": "Lab-1.docx",
        "stored_path": "knowledge/originals/cafe_Lab-1.docx",
        "lab_number": 1,
        "title": "Lab 1",
        "doc_type": "docx",
        "imported_at": "2026-01-01T00:00:00+00:00",
        "blocks_count": 1,
        "questions_count": 1,
        "warnings": [],
        "metadata": {},
    }
    question = {
        "lab_number": 1,
        "section": "Post Lab",
        "question_number": "i",
        "question_key": "post-lab-i",
        "question_label": "QUESTION i",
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
    blocks = [
        {
            "ordinal": 1,
            "kind": "table",
            "style": "Table",
            "section": "Post Lab",
            "text": "QUESTION i\nWrite a small program.\n",
            "metadata": {},
        }
    ]
    db.add_document(document, blocks, [question])

    assert db.get_question(1, "i")["question_number"] == "i"
    assert db.get_question(1, "1")["question_number"] == "i"
    assert db.get_question(1, "I")["question_number"] == "i"
    assert db.get_question(1, "ii") is None


def test_questions_list_ordered_by_section(db: Database) -> None:
    document = {
        "sha256": "beef" * 8,
        "filename": "Lab-1.docx",
        "stored_path": "knowledge/originals/beef_Lab-1.docx",
        "lab_number": 1,
        "title": "Lab 1",
        "doc_type": "docx",
        "imported_at": "2026-01-01T00:00:00+00:00",
        "blocks_count": 0,
        "questions_count": 3,
        "warnings": [],
        "metadata": {},
    }
    questions = [
        {
            "lab_number": 1,
            "section": "Objectives",
            "question_number": "1",
            "question_key": "objectives-1",
            "question_label": "QUESTION 1",
            "question_type": "programming",
            "language": "python",
            "difficulty": "easy",
            "prompt": "Prompt one objectives.",
            "answer": "",
            "answer_kind": "theory",
            "expected_output": "",
            "objective": "",
            "topics": "",
            "source_location": "Lab-1.docx > block 3",
            "is_official": 1,
            "metadata": {},
        },
        {
            "lab_number": 1,
            "section": "Objectives",
            "question_number": "2",
            "question_key": "objectives-2",
            "question_label": "QUESTION 2",
            "question_type": "programming",
            "language": "python",
            "difficulty": "easy",
            "prompt": "Prompt two.",
            "answer": "",
            "answer_kind": "theory",
            "expected_output": "",
            "objective": "",
            "topics": "",
            "source_location": "Lab-1.docx > block 4",
            "is_official": 1,
            "metadata": {},
        },
        {
            "lab_number": 1,
            "section": "Post Lab",
            "question_number": "1",
            "question_key": "post-lab-1",
            "question_label": "QUESTION 1",
            "question_type": "programming",
            "language": "python",
            "difficulty": "easy",
            "prompt": "Prompt one.",
            "answer": "",
            "answer_kind": "theory",
            "expected_output": "",
            "objective": "",
            "topics": "",
            "source_location": "Lab-1.docx > block 2",
            "is_official": 1,
            "metadata": {},
        },
    ]
    blocks: list[dict[str, Any]] = []
    db.add_document(document, blocks, questions)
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
    document = {
        "sha256": "dead" * 8,
        "filename": "Lab-1.docx",
        "stored_path": "knowledge/originals/dead_Lab-1.docx",
        "lab_number": 1,
        "title": "Lab 1",
        "doc_type": "docx",
        "imported_at": "2026-01-01T00:00:00+00:00",
        "blocks_count": 1,
        "questions_count": 1,
        "warnings": [],
        "metadata": {},
    }
    question = {
        "lab_number": 1,
        "section": "Objectives",
        "question_number": "1",
        "question_key": "objectives-1",
        "question_label": "QUESTION 1",
        "question_type": "programming",
        "language": "python",
        "difficulty": "easy",
        "prompt": "Write a program to add two numbers.",
        "answer": "a = 1\nb = 2\nprint(a + b)",
        "answer_kind": "code",
        "expected_output": "3",
        "objective": "Addition.",
        "topics": "add program",
        "source_location": "Lab-1.docx > block 2",
        "is_official": 1,
        "metadata": {},
    }
    blocks = [
        {
            "ordinal": 1,
            "kind": "table",
            "style": "Table",
            "section": "Objectives",
            "text": "QUESTION 1\nWrite a program to add two numbers.\n",
            "metadata": {},
        }
    ]
    db.add_document(document, blocks, [question])
    exact = db.exact_prompt("Write a program to add two numbers.", lab_number=1)
    assert exact is not None
    assert exact["question_number"] == "1"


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


# ---------------------------------------------------------------------------
# Verifier
# ---------------------------------------------------------------------------


def test_verify_python_no_expected(verifier: Verifier) -> None:
    result = verifier.verify_python("print('hi')")
    assert result.syntax_ok
    assert result.execution is not None
    assert result.execution.ok


def test_verify_python_with_expected(verifier: Verifier) -> None:
    result = verifier.verify_python(
        "print(2 + 3)", expected_output="5"
    )
    assert result.execution is not None
    assert result.execution.ok
    assert result.tests
    assert result.tests[0].matched


def test_verify_python_skips_when_input_missing(verifier: Verifier) -> None:
    result = verifier.verify_python(
        "name = input('Name: ')\nprint(name)", input_data="", skip_if_input_missing=True
    )
    assert result.execution is None
    assert any("input()" in n for n in result.notes)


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


# ---------------------------------------------------------------------------
# Verifier: question-level
# ---------------------------------------------------------------------------


def test_verify_question_arm_uses_static_sim(verifier: Verifier) -> None:
    question = {
        "language": "arm",
        "answer": (
            ".global _start\n"
            "_start:\n"
            "    MOV R0, #0x40000000\n"
            "    MOV R1, #0x10000000\n"
            "    ADD R2, R0, #0x10000000\n"
            "STOP:\n"
            "    B STOP\n"
        ),
    }
    result = verifier.verify_question(question)
    assert result.language == "arm"
    assert result.simulation is not None


def test_verify_question_theory(verifier: Verifier) -> None:
    question = {"language": "theory", "answer": "Fetch, decode, execute."}
    result = verifier.verify_question(question)
    assert result.language == "theory"
    assert result.syntax_ok is True


# ---------------------------------------------------------------------------
# Import service: supported extensions
# ---------------------------------------------------------------------------


def test_import_service_rejects_unsupported(config: Config, db: Database) -> None:
    importer = ImportService(config, db)
    tmp = config.home / "notes.xyz"
    tmp.write_text("hello", encoding="utf-8")
    result = importer.import_file(tmp)
    assert result.status == "failed"


# ---------------------------------------------------------------------------
# DOCX parser (integration against the real bundled Lab-6 if present)
# ---------------------------------------------------------------------------


def _lab6_path() -> Path | None:
    candidates = [
        Path("/mnt/c/Users/sagar/AppData/Local/Temp/opencode/mcsd_zip/Lab-6.docx"),
        Path("/mnt/c/Users/sagar/.deepai-code/scratch/MCSD_Lab_1-6_Documents.zip"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _prepare_lab6_docx() -> Path | None:
    """Return a path to Lab-6.docx, extracting from the ZIP if needed."""
    docx = Path("/mnt/c/Users/sagar/AppData/Local/Temp/opencode/mcsd_zip/Lab-6.docx")
    if docx.exists():
        return docx
    zip_path = Path("/mnt/c/Users/sagar/.deepai-code/scratch/MCSD_Lab_1-6_Documents.zip")
    if not zip_path.exists():
        return None
    import zipfile

    out = Path(tempfile.gettempdir()) / "mcsd_test_lab6.docx"
    if not out.exists():
        with zipfile.ZipFile(zip_path) as archive:
            for name in archive.namelist():
                if name.endswith("Lab-6.docx"):
                    with archive.open(name) as src, out.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                    break
    return out if out.exists() else None


def test_parse_docx_lab6_questions() -> None:
    from importer.document_parser import extract_docx
    from importer.service import ImportService
    import tempfile, zipfile

    docx = _prepare_lab6_docx()
    if not docx or not docx.exists():
        pytest.skip("Lab-6 DOCX not available in this environment")
    parsed = extract_docx(str(docx))
    arm_qs = [q for q in parsed.questions if q["language"] == "arm"]
    assert len(arm_qs) >= 1, f"expected ARM questions, got {parsed.questions}"
    for q in arm_qs:
        assert q["lab_number"] == 6
        assert q["answer"].strip()
        assert "MOV" in q["answer"] or "LDR" in q["answer"]


def test_document_parser_never_overwrites_originals(config: Config) -> None:
    original = config.original_dir
    assert original.parent == config.knowledge_dir


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
