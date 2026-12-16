"""SQLite knowledge-base access layer."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from config import Config, bundled_path


class DuplicateDocument(Exception):
    """Raised when a file with the same SHA-256 is already indexed."""

    def __init__(self, document: dict[str, Any]):
        self.document = document
        super().__init__(f"Duplicate document: {document.get('filename')}")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    def __init__(self, config: Config):
        self.config = config
        self.path = config.db_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    # ------------------------------------------------------------------
    # Connection/schema
    # ------------------------------------------------------------------
    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        schema_path = bundled_path("database", "schema.sql")
        if not schema_path.exists():
            # Frozen installs may keep the schema beside the executable.
            schema_path = Path(__file__).resolve().parent / "schema.sql"
        schema = schema_path.read_text(encoding="utf-8")
        with self.connection() as conn:
            conn.executescript(schema)
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', '1') "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            )

    def fts5_available(self) -> bool:
        try:
            with self.connection() as conn:
                conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _fts_probe USING fts5(x)")
                conn.execute("DROP TABLE IF EXISTS _fts_probe")
            return True
        except sqlite3.Error:
            return False

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------
    def document_by_hash(self, sha256: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE sha256 = ?", (sha256,)
            ).fetchone()
        return dict(row) if row else None

    def add_document(self, document: dict[str, Any],
                     blocks: list[dict[str, Any]],
                     questions: list[dict[str, Any]]) -> int:
        """Insert one parsed document atomically.  Never overwrites originals."""
        existing = self.document_by_hash(document["sha256"])
        if existing:
            raise DuplicateDocument(existing)
        with self.connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO documents
                    (sha256, filename, stored_path, lab_number, title, doc_type,
                     imported_at, blocks_count, questions_count, warnings_json,
                     metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document["sha256"],
                    document["filename"],
                    document.get("stored_path"),
                    document.get("lab_number"),
                    document.get("title"),
                    document.get("doc_type", "docx"),
                    document.get("imported_at", utc_now()),
                    len(blocks),
                    len(questions),
                    json.dumps(document.get("warnings", []), ensure_ascii=False),
                    json.dumps(document.get("metadata", {}), ensure_ascii=False),
                ),
            )
            doc_id = int(cur.lastrowid)
            for block in blocks:
                conn.execute(
                    """
                    INSERT INTO blocks
                        (document_id, ordinal, kind, style, section, text,
                         metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doc_id,
                        block["ordinal"],
                        block["kind"],
                        block.get("style"),
                        block.get("section"),
                        block.get("text", ""),
                        json.dumps(block.get("metadata", {}), ensure_ascii=False),
                    ),
                )
            for question in questions:
                conn.execute(
                    """
                    INSERT INTO questions
                        (document_id, lab_number, section, question_number,
                         question_key, question_label, question_type, language,
                         difficulty, prompt, answer, answer_kind, expected_output,
                         objective, topics, source_location, is_official,
                         metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doc_id,
                        question.get("lab_number"),
                        question["section"],
                        str(question["question_number"]),
                        question["question_key"],
                        question.get("question_label", ""),
                        question.get("question_type", "theory"),
                        question.get("language", "theory"),
                        question.get("difficulty", "medium"),
                        question["prompt"],
                        question.get("answer", ""),
                        question.get("answer_kind", "theory"),
                        question.get("expected_output", ""),
                        question.get("objective", ""),
                        question.get("topics", ""),
                        question.get("source_location", ""),
                        1,
                        json.dumps(question.get("metadata", {}), ensure_ascii=False),
                    ),
                )
            self._rebuild_fts(conn)
        return doc_id

    def _rebuild_fts(self, conn: sqlite3.Connection) -> None:
        for table in ("questions_fts", "blocks_fts"):
            try:
                conn.execute(f"INSERT INTO {table}({table}) VALUES('rebuild')")
            except sqlite3.Error:
                # FTS may be unavailable on exotic SQLite builds; normal
                # LIKE search still works.
                pass

    def reindex(self) -> dict[str, int]:
        with self.connection() as conn:
            self._rebuild_fts(conn)
            docs = conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()["n"]
            questions = conn.execute("SELECT COUNT(*) AS n FROM questions").fetchone()["n"]
            blocks = conn.execute("SELECT COUNT(*) AS n FROM blocks").fetchone()["n"]
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('last_reindex', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (utc_now(),),
            )
        return {"documents": docs, "questions": questions, "blocks": blocks}

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------
    def documents(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM documents ORDER BY lab_number, filename"
            ).fetchall()
        return [dict(r) for r in rows]

    def document(self, document_id: int) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
        return dict(row) if row else None

    def blocks(self, document_id: int) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM blocks WHERE document_id = ? ORDER BY ordinal",
                (document_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def questions(self, lab_number: int | None = None,
                  section: str | None = None,
                  language: str | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if lab_number is not None:
            clauses.append("lab_number = ?")
            args.append(lab_number)
        if section:
            clauses.append("section = ? COLLATE NOCASE")
            args.append(section)
        if language:
            clauses.append("language = ? COLLATE NOCASE")
            args.append(language)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM questions" + where +
                " ORDER BY lab_number, CASE section WHEN 'Objectives' THEN 0 "
                "WHEN 'Pre-Lab' THEN 1 WHEN 'Post Lab' THEN 2 ELSE 3 END, id",
                args,
            ).fetchall()
        return [self._decode_question(dict(r)) for r in rows]

    def question(self, question_id: int) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM questions WHERE id = ?", (question_id,)
            ).fetchone()
        return self._decode_question(dict(row)) if row else None

    def get_question(self, lab_number: int, number: str | int,
                     section: str | None = None) -> dict[str, Any] | None:
        number_text = re.sub(
            r"(?i)^\s*(?:question\s*)?(?:post\s*lab|pre\s*lab)?\s*",
            "", str(number),
            count=1,
        ).strip(" .#:-")
        if not number_text:
            return None
        variants = _number_variants(number_text)
        # question_key is "<section-slug>-<number>"; allow lookup by the
        # number or by the full key (e.g. "post-lab-2") regardless of case.
        key_variants = list(variants)
        lower = number_text.lower()
        if re.fullmatch(r"(?:pre-lab|post-lab|objectives|document)-[a-z0-9-]+", lower):
            key_variants.append(lower)
        number_clause = " OR ".join(
            ["question_number = ? COLLATE NOCASE"] * len(variants)
            + ["question_key = ? COLLATE NOCASE"] * len(key_variants)
        )
        section_filter = ""
        args: list[Any] = [int(lab_number), *variants, *key_variants]
        if section:
            section_filter = " AND section = ? COLLATE NOCASE"
            args.append(section)
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM questions WHERE lab_number = ? "
                f"AND ({number_clause})" + section_filter +
                " ORDER BY CASE section WHEN 'Objectives' THEN 0 "
                "WHEN 'Pre-Lab' THEN 1 WHEN 'Post Lab' THEN 2 ELSE 3 END, id",
                args,
            ).fetchall()
        return self._decode_question(dict(rows[0])) if rows else None

    def exact_prompt(self, prompt: str, lab_number: int | None = None) -> dict[str, Any] | None:
        needle = normalize_text(prompt)
        if not needle:
            return None
        clause = " WHERE lab_number = ?" if lab_number is not None else ""
        args: list[Any] = [lab_number] if lab_number is not None else []
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM questions" + clause + " ORDER BY id", args
            ).fetchall()
        for row in rows:
            if normalize_text(row["prompt"]) == needle:
                return self._decode_question(dict(row))
        return None

    def stats(self) -> dict[str, Any]:
        with self.connection() as conn:
            doc_count = conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()["n"]
            q_count = conn.execute("SELECT COUNT(*) AS n FROM questions").fetchone()["n"]
            block_count = conn.execute("SELECT COUNT(*) AS n FROM blocks").fetchone()["n"]
            labs = [
                r["lab_number"] for r in conn.execute(
                    "SELECT DISTINCT lab_number FROM questions "
                    "WHERE lab_number IS NOT NULL ORDER BY lab_number"
                ).fetchall()
            ]
            size = self.path.stat().st_size if self.path.exists() else 0
        return {
            "documents": doc_count,
            "questions": q_count,
            "blocks": block_count,
            "labs": labs,
            "db_bytes": size,
        }

    def _decode_question(self, row: dict[str, Any]) -> dict[str, Any]:
        for key in ("metadata_json",):
            raw = row.get(key)
            if isinstance(raw, str):
                try:
                    row[key] = json.loads(raw)
                except json.JSONDecodeError:
                    row[key] = {}
        return row


ROMAN_NUMERALS = {
    "i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6",
    "vii": "7", "viii": "8", "ix": "9", "x": "10",
    "I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6",
    "VII": "7", "VIII": "8", "IX": "9", "X": "10",
}


def _number_variants(text: str) -> list[str]:
    """Return every equivalent spelling of a question number.

    Lab questions are stored as `"1"`/`"i"` etc.  Searching for `"i"` should
    find `"i"` and `"1"`; searching for `"1"` should find both spellings too.
    """
    text = text.strip()
    variants = [text]
    # _question_candidate stores the raw label tail, which can still carry a
    # trailing period or marker (e.g. "1." from "QUESTION 1.").  Normalise so
    # lookups by "1" always match stored "1.".
    cleaned = text.strip(" .#:-")
    if cleaned and cleaned not in variants:
        variants.append(cleaned)
    base = cleaned or text
    if base.upper() in ROMAN_NUMERALS:
        arabic = ROMAN_NUMERALS[base.upper()]
        if arabic not in variants:
            variants.append(arabic)
    elif base.isdigit() and int(base) <= 10:
        # Add the Roman numeral form for Arabic input.
        for roman, arabic in ROMAN_NUMERALS.items():
            if arabic == base and roman.isupper() and roman not in variants:
                variants.append(roman)
    return variants


def normalize_text(text: str) -> str:
    text = re.sub(r"[^\w\s]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()
