"""Full-text retrieval with exact-question-first semantics."""
from __future__ import annotations

import re
import sqlite3
from typing import Any

from config import Config
from database.db import Database, normalize_text

COMMAND_WORDS = {
    "show", "explain", "please", "give", "tell", "write", "solve", "display",
    "retrieve", "find", "get", "what", "how", "why", "with", "from", "using",
    "question", "answer", "lab", "python", "program", "code", "the", "and",
    "for", "about", "does", "this", "that", "are", "can", "you", "me",
}
SECTION_LABELS = {
    "objectives": "Objectives",
    "objective": "Objectives",
    "pre lab": "Pre-Lab",
    "pre-lab": "Pre-Lab",
    "post lab": "Post Lab",
    "post-lab": "Post Lab",
}


def parse_lab_question(query: str) -> tuple[int | None, str | None, str | None]:
    lab_match = re.search(r"\blab\s*[-#]?\s*(\d{1,2})\b", query, re.I)
    if not lab_match:
        # Also accept "Lab-IV" / "Lab IV".
        roman = re.search(r"\blab\s*[-#]?\s*([IVX]{1,4})\b", query, re.I)
        if roman:
            mapping = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6}
            lab = mapping.get(roman.group(1).upper())
        else:
            lab = None
    else:
        lab = int(lab_match.group(1))
    q_match = re.search(
        r"\b(?:question|q)\s*[-#]?\s*([0-9]{1,3}|[ivx]{1,4})\b", query, re.I
    )
    if not q_match:
        # Also accept "Lab 1 post lab 2" / "Lab 1 pre-lab ii" without the
        # word "question".
        q_match = re.search(
            r"\b(?:pre[\s-]?lab|post[\s-]?lab)\s*[-#:]?\s*"
            r"([0-9]{1,3}|[ivx]{1,4})\b",
            query, re.I,
        )
    qnum = q_match.group(1) if q_match else None
    section = None
    if re.search(r"\bpre[\s-]?lab\b", query, re.I):
        section = "Pre-Lab"
    elif re.search(r"\bpost[\s-]?lab\b", query, re.I):
        section = "Post Lab"
    return lab, qnum, section


def fts_tokens(query: str) -> list[str]:
    words = re.findall(r"[A-Za-z0-9_+#]{2,}", query)
    result: list[str] = []
    seen: set[str] = set()
    for word in words:
        lowered = word.lower()
        if lowered in COMMAND_WORDS or lowered in seen:
            continue
        seen.add(lowered)
        result.append(word)
    return result[:16]


class SearchEngine:
    def __init__(self, config: Config, db: Database):
        self.config = config
        self.db = db

    def direct_lookup(self, query: str) -> dict[str, Any] | None:
        lab, number, section = parse_lab_question(query)
        if lab is not None and number is not None:
            return self.db.get_question(lab, number, section=section)
        return None

    def search(self, query: str, lab: int | None = None,
               limit: int | None = None, language: str | None = None) -> dict[str, Any]:
        limit = limit or int(self.config.get("retrieval.limit", 5))
        lab = lab if lab is not None else parse_lab_question(query)[0]
        direct = self.direct_lookup(query)
        if direct:
            return {
                "query": query,
                "exact": direct,
                "questions": [direct],
                "blocks": [],
                "mode": "exact-question",
            }
        exact = self.db.exact_prompt(query, lab_number=lab)
        if exact:
            return {
                "query": query,
                "exact": exact,
                "questions": [exact],
                "blocks": [],
                "mode": "exact-question",
            }
        questions = self.search_questions(query, lab=lab, limit=limit, language=language)
        blocks = self.search_blocks(query, lab=lab, limit=max(2, limit // 2))
        return {
            "query": query,
            "exact": None,
            "questions": questions,
            "blocks": blocks,
            "mode": "ranker" if questions else "no-result",
        }

    def search_questions(self, query: str, lab: int | None = None,
                         limit: int = 5, language: str | None = None) -> list[dict[str, Any]]:
        tokens = fts_tokens(query)
        results: list[dict[str, Any]] = []
        if tokens:
            fts = " OR ".join(f'"{t}"' for t in tokens)
            clauses = ["questions_fts MATCH ?"]
            args: list[Any] = [fts]
            if lab is not None:
                clauses.append("q.lab_number = ?")
                args.append(lab)
            if language:
                clauses.append("q.language = ?")
                args.append(language)
            sql = (
                "SELECT q.*, bm25(questions_fts, 5.0, 1.0, 2.0) AS rank "
                "FROM questions_fts JOIN questions q ON q.id = questions_fts.rowid "
                "WHERE " + " AND ".join(clauses) +
                " ORDER BY rank LIMIT ?"
            )
            args.append(limit * 3)
            try:
                with self.db.connection() as conn:
                    rows = conn.execute(sql, args).fetchall()
                results = [self.db._decode_question(dict(r)) for r in rows]
            except sqlite3.Error:
                results = []
        if not results:
            # LIKE fallback is deliberately simple and robust for punctuation
            # and for SQLite builds without FTS5.
            like = "%" + query + "%"
            clauses = ["(prompt LIKE ? OR answer LIKE ? OR topics LIKE ?)"]
            args = [like, like, like]
            if lab is not None:
                clauses.append("lab_number = ?")
                args.append(lab)
            if language:
                clauses.append("language = ?")
                args.append(language)
            with self.db.connection() as conn:
                rows = conn.execute(
                    "SELECT * FROM questions WHERE " + " AND ".join(clauses) +
                    " ORDER BY id LIMIT ?", args + [limit]
                ).fetchall()
            results = [self.db._decode_question(dict(r)) for r in rows]
        results = self._rerank(query, results)[:limit]
        return results

    def _rerank(self, query: str, questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        q_norm = normalize_text(query)
        q_words = set(re.findall(r"\w+", q_norm))

        def score(question: dict[str, Any]) -> tuple[float, int]:
            prompt = normalize_text(question.get("prompt", ""))
            topics = normalize_text(question.get("topics", ""))
            value = 0.0
            if q_norm and q_norm in prompt:
                value += 10
            overlap = len(q_words & set(prompt.split()))
            value += overlap * 0.4
            value += len(q_words & set(topics.split())) * 0.2
            if question.get("language") == "arm" and "arm" in q_words:
                value += 1
            return (-value, int(question.get("id", 0)))

        return sorted(questions, key=score)

    def search_blocks(self, query: str, lab: int | None = None,
                      limit: int = 3) -> list[dict[str, Any]]:
        tokens = fts_tokens(query)
        if not tokens:
            return []
        fts = " OR ".join(f'"{t}"' for t in tokens)
        sql = (
            "SELECT b.*, d.filename, d.lab_number, d.title, "
            "bm25(blocks_fts) AS rank FROM blocks_fts "
            "JOIN blocks b ON b.id = blocks_fts.rowid "
            "JOIN documents d ON d.id = b.document_id "
            "WHERE blocks_fts MATCH ? "
        )
        args: list[Any] = [fts]
        if lab is not None:
            sql += "AND d.lab_number = ? "
            args.append(lab)
        sql += "ORDER BY rank LIMIT ?"
        args.append(limit)
        try:
            with self.db.connection() as conn:
                rows = conn.execute(sql, args).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []

    def context(self, query: str, max_chars: int = 7000) -> tuple[str, list[dict[str, Any]]]:
        """Build compact, source-labelled context for the local model."""
        result = self.search(query)
        sources: list[dict[str, Any]] = []
        chunks: list[str] = []
        used = 0
        for q in result["questions"]:
            header = (
                f"[LAB {q.get('lab_number')} / {q.get('section')} / "
                f"Question {q.get('question_number')} / {q.get('source_location')}]"
            )
            body = f"Question:\n{q.get('prompt', '')}\n\nOfficial answer:\n{q.get('answer', '')}"
            chunk = header + "\n" + body
            if used + len(chunk) > max_chars:
                chunk = chunk[: max(0, max_chars - used)]
            if chunk.strip():
                chunks.append(chunk)
                used += len(chunk)
                sources.append(q)
            if used >= max_chars:
                break
        if used < max_chars:
            for block in result["blocks"]:
                text = block.get("text", "").strip()
                if not text:
                    continue
                chunk = (
                    f"[Source excerpt: {block.get('filename')} block "
                    f"{block.get('ordinal')}]\n{text}"
                )
                if used + len(chunk) > max_chars:
                    chunk = chunk[: max(0, max_chars - used)]
                if chunk.strip():
                    chunks.append(chunk)
                    used += len(chunk)
                if used >= max_chars:
                    break
        return "\n\n---\n\n".join(chunks), sources

    def exact_sources(self, query: str) -> list[dict[str, Any]]:
        result = self.search(query)
        return result["questions"]
