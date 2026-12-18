"""Full-text retrieval with exact-question-first semantics."""
from __future__ import annotations

import math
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
    "is", "was", "were", "be", "been", "being", "of", "to", "in", "on", "by",
    "as", "or", "at", "it", "if", "do", "did", "its", "their", "there", "here",
    "then", "than", "so", "such", "not", "no", "yes", "i", "we", "my", "our",
    "your", "they", "them", "he", "she", "his", "her", "will", "would", "could",
    "should", "may", "might", "must", "have", "has", "had", "into", "over",
    "under", "after", "before", "between", "during", "without", "within",
    "also", "just", "only", "more", "most", "some", "any", "each", "every",
    "other", "another", "same", "own", "both", "all", "very", "too", "out",
    "up", "down", "off", "again", "further", "once", "example", "examples",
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
    if not q_match and lab is not None:
        # Shorthand: "Lab 6 2" means "Lab 6 Question 2".
        q_match = re.search(
            r"\blab\s*[-#]?\s*" + str(lab) + r"\s+([0-9]{1,3}|[ivx]{1,4})\b",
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
        if len(lowered) < 2:
            continue
        seen.add(lowered)
        result.append(word)
    return result[:16]


def _singular(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _word_set(text: str) -> set[str]:
    return {word.lower() for word in re.findall(r"[A-Za-z0-9_+#]+", text)}


def _token_matches(token: str, words: set[str]) -> bool:
    """Loose word match: handles plurals and simple prefix variants."""
    lowered = token.lower()
    if lowered in words:
        return True
    singular = _singular(lowered)
    if singular in words:
        return True
    if len(lowered) < 4:
        return False
    for word in words:
        if len(word) < 4:
            continue
        if word.startswith(lowered) or lowered.startswith(word):
            return True
    return False


def _token_matches_answer(token: str, words: set[str]) -> bool:
    """Answer text is noisy; require a direct or singular word match only."""
    lowered = token.lower()
    return lowered in words or _singular(lowered) in words


def required_matches(tokens: list[str]) -> int:
    """How many informative query tokens a candidate must contain to count."""
    total = len(tokens)
    if total == 0:
        return 1
    if total <= 2:
        return total
    return max(2, math.ceil(total * 0.6))


def matched_token_count(query: str, text: str) -> tuple[int, int]:
    tokens = fts_tokens(query)
    if not tokens:
        return 0, 0
    words = _word_set(text)
    matched = sum(1 for token in tokens if _token_matches(token, words))
    return matched, len(tokens)


def is_relevant(query: str, text: str) -> bool:
    tokens = fts_tokens(query)
    if not tokens or not text.strip():
        return False
    matched, _ = matched_token_count(query, text)
    return matched >= required_matches(tokens)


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
        if not tokens:
            return []
        results: list[dict[str, Any]] = []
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
        args.append(max(limit * 8, 40))
        try:
            with self.db.connection() as conn:
                rows = conn.execute(sql, args).fetchall()
            results = [self.db._decode_question(dict(r)) for r in rows]
        except sqlite3.Error:
            results = []
        if not results:
            # LIKE fallback is deliberately simple and robust for punctuation
            # and for SQLite builds without FTS5.
            like = "%" + query.strip() + "%"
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
                    " ORDER BY id LIMIT ?", args + [max(limit * 8, 40)]
                ).fetchall()
            results = [self.db._decode_question(dict(r)) for r in rows]
        results = [q for q in self._rerank(query, results) if self._is_relevant_question(query, q)]
        return results[:limit]

    @staticmethod
    def _is_relevant_question(query: str, question: dict[str, Any]) -> bool:
        text = " ".join(
            str(question.get(key, "") or "")
            for key in ("prompt", "topics", "question_label")
        )
        if is_relevant(query, text):
            return True
        # Answers are often in a different vocabulary from the question
        # (e.g. "register" in the prompt, "CPU storage" in the answer).  Allow
        # a direct (non-fuzzy) overlap with the answer to count as well.
        tokens = fts_tokens(query)
        if not tokens:
            return False
        answer_words = _word_set(str(question.get("answer") or ""))
        matched = sum(1 for token in tokens if _token_matches_answer(token, answer_words))
        return matched >= required_matches(tokens)

    @staticmethod
    def _question_score(query: str, question: dict[str, Any]) -> float:
        prompt = normalize_text(question.get("prompt", ""))
        topics = normalize_text(question.get("topics", ""))
        q_norm = normalize_text(query)
        q_words = set(re.findall(r"\w+", q_norm))
        text = " ".join(
            str(question.get(key, "") or "")
            for key in ("prompt", "topics", "question_label")
        )
        matched, total = matched_token_count(query, text)
        value = 0.0
        if q_norm and q_norm in prompt:
            value += 10
        value += (matched / total * 8) if total else 0.0
        value += len(q_words & set(prompt.split())) * 0.4
        value += len(q_words & set(topics.split())) * 0.2
        if question.get("language") == "arm" and "arm" in q_words:
            value += 1
        # Direct word overlap with the official answer is a weak tie-breaker;
        # it never pulls in an otherwise unrelated question because the
        # relevance filter runs before ranking.
        answer_words = _word_set(str(question.get("answer") or ""))
        value += len(q_words & answer_words) * 0.15
        return value

    def _rerank(self, query: str, questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # Stable sort keeps the FTS/BM25 order as a tie-breaker.
        indexed = list(enumerate(questions))
        indexed.sort(key=lambda pair: (-self._question_score(query, pair[1]), pair[0]))
        return [question for _, question in indexed]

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
        args.append(max(limit * 8, 25))
        try:
            with self.db.connection() as conn:
                rows = conn.execute(sql, args).fetchall()
            blocks = [dict(r) for r in rows]
        except sqlite3.Error:
            return []
        return [block for block in blocks if is_relevant(query, block.get("text", ""))][:limit]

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
