"""Ordered DOCX extraction and MCSD question parsing.

The manual's questions and answers live in one-cell tables, interspersed with
normal paragraphs.  This module deliberately walks the WordprocessingML body
in order instead of collecting all paragraphs and then all tables.
"""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

try:  # imported lazily enough to produce a helpful CLI error
    from docx import Document
    from docx.document import Document as _Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table, _Cell
    from docx.text.paragraph import Paragraph
except ImportError as exc:  # pragma: no cover - exercised on broken installs
    Document = None  # type: ignore
    _Document = object  # type: ignore
    Table = object  # type: ignore
    _Cell = object  # type: ignore
    Paragraph = object  # type: ignore
    CT_P = CT_Tbl = object  # type: ignore
    _DOCX_IMPORT_ERROR = exc
else:
    _DOCX_IMPORT_ERROR = None


ROMAN_LABS = {
    "I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6,
    "VII": 7, "VIII": 8, "IX": 9, "X": 10,
}
LAB_TITLES = {
    1: "Python Fundamentals — Mathematics, Functions, Conditionals and Loops",
    2: "Python Fundamentals — Lists, Dictionaries, Tuples, Strings and File Handling",
    3: "Simulating Instructions with Memory in Python",
    4: "Simulating Instruction Cycles using Python",
    5: "Design a Simple CPU Interpreter using Python",
    6: "Arithmetic and Logical Operations on 32-bit Data using ARM",
}
SECTION_ALIASES = {
    "objectives": "Objectives",
    "objective": "Objectives",
    "post lab": "Post Lab",
    "post-lab": "Post Lab",
    "postlab": "Post Lab",
    "pre lab": "Pre-Lab",
    "pre-lab": "Pre-Lab",
    "prelab": "Pre-Lab",
    "conclusion": "Conclusion",
    "iv. conclusion": "Conclusion",
    "v. post lab": "Post Lab",
    "v post lab": "Post Lab",
}
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "using", "write",
    "program", "python", "question", "perform", "following", "given", "into",
    "will", "your", "you", "are", "its", "their", "which", "what", "how",
    "when", "where", "why", "all", "any", "two", "each", "also", "not",
    "can", "should", "has", "have", "use", "used", "its", "a", "an", "of",
    "to", "in", "on", "by", "is", "be", "as", "or", "at", "it", "if",
}


@dataclass
class Block:
    ordinal: int
    kind: str
    text: str
    style: str = ""
    section: str = "Front Matter"
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ordinal": self.ordinal,
            "kind": self.kind,
            "text": self.text,
            "style": self.style,
            "section": self.section,
            "metadata": self.metadata,
        }


@dataclass
class ParsedDocument:
    filename: str
    lab_number: int | None
    title: str
    blocks: list[Block]
    questions: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def block_dicts(self) -> list[dict[str, Any]]:
        return [b.as_dict() for b in self.blocks]


def _require_docx() -> None:
    if Document is None:
        raise RuntimeError(
            "python-docx is required to import DOCX files. "
            "Install requirements.txt with pip."
        ) from _DOCX_IMPORT_ERROR


def iter_block_items(parent: Any) -> Iterator[Any]:
    """Yield top-level Paragraph/Table objects in their original order."""
    _require_docx()
    if isinstance(parent, _Document):
        parent_elm = parent.element.body
    elif isinstance(parent, _Cell):
        parent_elm = parent._tc
    else:
        raise ValueError("Unsupported python-docx parent object")
    for child in parent_elm.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, parent)
        elif isinstance(child, CT_Tbl):
            yield Table(child, parent)


def _cell_text(cell: Any) -> str:
    """Extract cell paragraphs and nested tables in order."""
    lines: list[str] = []
    for child in cell._tc.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, cell)
            lines.append(para.text)
        elif isinstance(child, CT_Tbl):
            nested = Table(child, cell)
            lines.extend(_table_lines(nested))
    # Preserve internal blank lines, but trim outer blank lines.
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _table_lines(table: Any) -> list[str]:
    lines: list[str] = []
    for row in table.rows:
        cell_texts: list[str] = []
        seen: set[int] = set()
        for cell in row.cells:
            marker = id(cell._tc)
            if marker in seen:  # merged cell repeated by python-docx
                continue
            seen.add(marker)
            text = _cell_text(cell)
            if text:
                cell_texts.append(text)
        if cell_texts:
            lines.append(" | ".join(cell_texts))
    return lines


def _canonical_section(text: str) -> tuple[str | None, str | None]:
    """Return (section, objective group) for a heading-like paragraph."""
    cleaned = re.sub(r"\s+", " ", text).strip().strip(":").lower()
    cleaned = re.sub(r"^(?:[ivx]+\.?|[0-9]+\.?)\s*", "", cleaned)
    if not cleaned:
        return None, None
    objective = re.match(r"^objective\s+([0-9ivx]+)$", cleaned)
    if objective:
        return "Objectives", f"Objective {objective.group(1).upper()}"
    for alias, section in SECTION_ALIASES.items():
        if cleaned == alias or cleaned.startswith(alias + " "):
            return section, None
    return None, None


def _lab_number_from_filename(path: Path) -> int | None:
    match = re.search(r"lab[\s_-]*([1-9][0-9]*)", path.stem, re.IGNORECASE)
    if match:
        return int(match.group(1))
    return None


def _lab_number_from_title(title: str) -> int | None:
    match = re.search(r"\bLAB\s+([IVX]+)\b", title, re.IGNORECASE)
    if match:
        return ROMAN_LABS.get(match.group(1).upper())
    return None


def _choose_title(blocks: list[Block], lab: int | None) -> str:
    for index, block in enumerate(blocks):
        if block.kind == "paragraph" and re.search(r"\bLAB\s+[IVX]+\b", block.text, re.I):
            for following in blocks[index + 1:index + 4]:
                if following.kind == "paragraph" and following.text.strip():
                    return following.text.strip()
    return LAB_TITLES.get(lab or 0, "MCSD Laboratory Document")


def extract_docx(path: str | Path) -> ParsedDocument:
    """Read a DOCX into ordered blocks and structured MCSD questions."""
    _require_docx()
    path = Path(path)
    document = Document(str(path))
    warnings: list[str] = []
    media_count = 0
    try:
        with zipfile.ZipFile(path) as archive:
            media = [n for n in archive.namelist() if n.startswith("word/media/")]
        media_count = len(media)
        if media:
            warnings.append(
                f"{len(media)} embedded image(s) found. Images are not OCR-indexed; "
                "inspect them manually if they contain question text."
            )
    except zipfile.BadZipFile:
        warnings.append("The DOCX package could not be inspected for embedded images.")

    blocks: list[Block] = []
    section = "Front Matter"
    objective_group: str | None = None
    for ordinal, item in enumerate(iter_block_items(document), start=1):
        if isinstance(item, Paragraph):
            text = item.text
            style = item.style.name if item.style is not None else ""
            candidate, group = _canonical_section(text)
            if candidate:
                section = candidate
                if group:
                    objective_group = group
            blocks.append(
                Block(
                    ordinal=ordinal,
                    kind="paragraph",
                    text=text,
                    style=style,
                    section=section,
                    metadata={"objective_group": objective_group} if objective_group else {},
                )
            )
        else:
            text = "\n".join(_table_lines(item))
            blocks.append(
                Block(
                    ordinal=ordinal,
                    kind="table",
                    text=text,
                    style="Table",
                    section=section,
                    metadata={
                        "rows": len(item.rows),
                        "columns": len(item.columns),
                        "objective_group": objective_group,
                    },
                )
            )

    lab = _lab_number_from_filename(path) or _lab_number_from_title(
        "\n".join(b.text for b in blocks if b.kind == "paragraph")
    )
    title = _choose_title(blocks, lab)
    questions = parse_questions(blocks, lab, title, path.name)
    if not questions:
        warnings.append(
            "No QUESTION tables were detected. The document text is still searchable."
        )
    metadata = {
        "source": "docx",
        "path": str(path),
        "block_count": len(blocks),
        "has_images": media_count > 0,
        "image_count": media_count,
    }
    return ParsedDocument(
        filename=path.name,
        lab_number=lab,
        title=title,
        blocks=blocks,
        questions=questions,
        warnings=warnings,
        metadata=metadata,
    )


def _question_candidate(block: Block) -> dict[str, Any] | None:
    if block.kind != "table":
        return None
    lines = block.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first_index = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first_index is None:
        return None
    label_line = lines[first_index].strip()
    match = re.match(r"^QUESTION\b\s*(.*)$", label_line, re.IGNORECASE)
    if not match:
        return None
    label_tail = match.group(1).strip()
    prompt_lines = lines[first_index + 1:]
    prompt = "\n".join(prompt_lines).strip()
    # Some generators put the prompt on the same line as the label.
    if not prompt and label_tail and not re.match(
        r"^(?:post\s*lab|pre\s*lab)?\s*[0-9ivx]+$", label_tail, re.I
    ):
        prompt = label_tail
    section = block.section
    if re.search(r"post\s*lab", label_tail, re.I):
        section = "Post Lab"
    elif re.search(r"pre\s*lab", label_tail, re.I):
        section = "Pre-Lab"
    number_part = re.sub(
        r"(?i)^(?:post\s*lab|pre\s*lab)\s*", "", label_tail
    ).strip(" .#:-")
    number_part = number_part or str(len(prompt.split()) or "?")
    return {
        "label": label_line,
        "label_tail": label_tail,
        "prompt": prompt,
        "section": section,
        "number": number_part,
        "block_index": block.ordinal,
        "block": block,
    }


def _code_language(text: str, lab: int | None) -> str:
    if not text.strip():
        return "text"
    arm_markers = re.findall(
        r"(?im)^\s*(?:\.global|\.text|\.word|\.data|MOV|LDR|STR|ADD|SUB|MUL|AND|ORR|EOR|MVN|B|BEQ|BNE|CMP)\b|@",
        text,
    )
    python_markers = re.findall(
        r"(?m)^\s*(?:def|class|import|from|for|while|if|elif|else|print|input|"
        r"with|try|except|return)\b|^\s*[A-Za-z_]\w*\s*=",
        text,
    )
    if arm_markers and (lab == 6 or not python_markers):
        return "arm"
    if python_markers:
        return "python"
    if lab == 6 and re.search(r"\bR[0-9]{1,2}\b", text):
        return "arm"
    return "python" if lab and lab <= 5 else "text"


def _is_theory_answer(text: str) -> bool:
    if not text.strip():
        return True
    if re.search(r"(?m)^\s*(?:def|class|import|from|for|while|if|print|input)\b", text):
        return False
    if re.search(r"(?m)^\s*(?:\.global|MOV|LDR|STR|ADD|SUB|MUL|AND|ORR|EOR|MVN)\b", text):
        return False
    # Short prose answers are theory; long code-like blocks are not.
    return not re.search(r"[;{}]", text)


_OUTPUT_LABEL_RE = re.compile(
    r"^\s*(?:expected\s+(?:output|result)|sample\s+output|program\s+output|output)"
    r"\s*[:\-]?\s*(.*)$",
    re.IGNORECASE,
)


def _split_expected_output(blocks: list[Block]) -> tuple[list[Block], str]:
    """Split a trailing "Expected Output" section off an answer segment.

    Returns ``(remaining_blocks, expected_output_text)``.  Documents without
    an explicit output label are returned unchanged.
    """
    for index, block in enumerate(blocks):
        if block.kind != "paragraph":
            continue
        match = _OUTPUT_LABEL_RE.match(block.text)
        if not match:
            continue
        parts: list[str] = []
        inline = match.group(1).strip()
        if inline:
            parts.append(inline)
        for following in blocks[index + 1:]:
            if following.text.strip():
                parts.append(following.text.strip())
        return blocks[:index], "\n".join(parts).strip()
    return blocks, ""


def _clean_answer_text(paragraphs: Iterable[str]) -> str:
    chunks = []
    for text in paragraphs:
        cleaned = text.strip()
        if not cleaned:
            continue
        if re.match(r"(?i)^(?:pre[ -]?lab|objective\s+\d|answer\b)", cleaned):
            continue
        chunks.append(cleaned)
    return "\n\n".join(chunks).strip()


def _topics(prompt: str, title: str) -> str:
    words = re.findall(r"[A-Za-z][A-Za-z0-9_+#.-]{2,}", f"{title} {prompt}")
    result: list[str] = []
    seen: set[str] = set()
    for word in words:
        key = word.lower().strip(".-")
        if key in seen or key in STOPWORDS:
            continue
        seen.add(key)
        result.append(key)
        if len(result) >= 24:
            break
    return " ".join(result)


def _objective(lab: int | None, language: str, question_type: str) -> str:
    if language == "arm":
        return (
            "Apply ARM data-processing or load/store instructions to evaluate the "
            "requested 32-bit arithmetic or logical operation."
        )
    if language == "python" or question_type in {"programming", "output_prediction"}:
        return (
            f"Apply the Python concepts from Lab {lab or '?'} to solve the stated "
            "problem and understand the resulting program output."
        )
    return (
        "Explain the stated computer-architecture concept accurately and relate it "
        "to instruction execution and CPU organisation."
    )


def _difficulty(lab: int | None, section: str) -> str:
    if lab is None:
        return "medium"
    base = {1: "easy", 2: "easy", 3: "medium", 4: "medium", 5: "hard", 6: "hard"}.get(
        lab, "medium"
    )
    if section == "Post Lab" and base == "easy":
        return "medium"
    return base


def parse_questions(blocks: list[Block], lab_number: int | None,
                    title: str, filename: str) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for block in blocks:
        candidate = _question_candidate(block)
        if candidate:
            candidates.append(candidate)
    questions: list[dict[str, Any]] = []
    used_keys: set[str] = set()
    for pos, candidate in enumerate(candidates):
        next_ordinal = (
            candidates[pos + 1]["block_index"] if pos + 1 < len(candidates)
            else 10**9
        )
        segment = [
            b for b in blocks
            if candidate["block_index"] < b.ordinal < next_ordinal
        ]
        answer_marker = None
        for i, block in enumerate(segment):
            if block.kind == "paragraph" and re.match(r"^\s*answer\b", block.text, re.I):
                answer_marker = i
                break
        answer_text = ""
        answer_kind = "theory"
        expected_output = ""
        if answer_marker is not None:
            after, expected_output = _split_expected_output(segment[answer_marker + 1:])
            code_block = next((b for b in after if b.kind == "table" and b.text.strip()), None)
            if code_block is not None and _looks_like_code(code_block.text):
                answer_text = code_block.text.strip()
                answer_kind = "code"
            else:
                pieces = [
                    b.text for b in after
                    if b.kind in {"paragraph", "table"} and b.text.strip()
                ]
                answer_text = _clean_answer_text(pieces)
                answer_kind = "theory"
        else:
            # A few generated documents put the answer code table directly
            # after the question, without an "Answer" label.
            content_blocks, expected_output = _split_expected_output(segment)
            first_table = next(
                (b for b in content_blocks if b.kind == "table" and b.text.strip()), None
            )
            if first_table is not None and _looks_like_code(first_table.text):
                answer_text = first_table.text.strip()
                answer_kind = "code"

        language = _code_language(answer_text, lab_number) if answer_kind == "code" else "theory"
        prompt_lower = candidate["prompt"].lower()
        if language == "arm":
            qtype = "arm_programming"
        elif language == "python":
            qtype = "output_prediction" if re.search(
                r"\b(?:write|find|predict|show|what is) the output\b|\boutput\b", prompt_lower
            ) else "programming"
        else:
            qtype = "theory"
        section = candidate["section"]
        number = candidate["number"]
        section_slug = re.sub(r"[^a-z0-9]+", "-", section.lower()).strip("-")
        number_slug = re.sub(r"[^a-z0-9]+", "-", number.lower()).strip("-") or "unknown"
        key = f"{section_slug}-{number_slug}"
        if key in used_keys:
            suffix = 2
            while f"{key}-{suffix}" in used_keys:
                suffix += 1
            key = f"{key}-{suffix}"
        used_keys.add(key)
        prompt = candidate["prompt"].strip()
        # Keep sub-questions ((a), (b), SUBQUESTION ..., "i.") that follow the
        # main prompt in the same segment: they are part of the question, not
        # the answer.
        sub_blocks: list[str] = []
        for block in segment:
            block_text = block.text.strip()
            if not block_text:
                continue
            if block.kind == "table":
                first_line = block_text.split("\n", 1)[0]
                if re.match(r"^\s*SUB\s*QUESTION\b", first_line, re.I):
                    sub_blocks.append(block_text)
            elif block.kind == "paragraph" and re.match(
                r"^\s*(?:SUB\s*QUESTION\b|\((?:[a-z]|[ivx]+|\d+)\)|"
                r"(?:[a-z]|[ivx]+|\d+)[.)])\s+\S",
                block_text, re.I,
            ):
                sub_blocks.append(block_text)
        if sub_blocks:
            prompt = prompt + "\n" + "\n".join(sub_blocks)
        questions.append({
            "lab_number": lab_number,
            "section": section,
            "question_number": number,
            "question_key": key,
            "question_label": candidate["label"],
            "question_type": qtype,
            "language": language,
            "difficulty": _difficulty(lab_number, section),
            "prompt": prompt,
            "answer": answer_text,
            "answer_kind": answer_kind,
            "expected_output": expected_output,
            "objective": _objective(lab_number, language, qtype),
            "topics": _topics(prompt, title),
            "source_location": f"{filename} > block {candidate['block_index']}",
            "metadata": {
                "label": candidate["label"],
                "section": section,
                "source_block": candidate["block_index"],
                "objective_group": candidate["block"].metadata.get("objective_group"),
                "filename": filename,
            },
        })
    return questions


def _looks_like_code(text: str) -> bool:
    return bool(re.search(
        r"(?m)^\s*(?:def|class|import|from|for|while|if|print|input|MOV|LDR|STR|"
        r"ADD|SUB|MUL|AND|ORR|EOR|MVN|\.global)\b|@\s|^\s*[A-Za-z_]\w*\s*=",
        text,
    ))


# ----------------------------------------------------------------------
# Text/PDF helpers
# ----------------------------------------------------------------------
def parse_text_document(path: str | Path, text: str, lab_number: int | None = None,
                        doc_type: str = "text") -> ParsedDocument:
    """Index a plain-text/source document and opportunistically find questions."""
    path = Path(path)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[Block] = []
    for index, line in enumerate(lines, start=1):
        blocks.append(Block(index, "paragraph", line, section="Document"))
    questions: list[dict[str, Any]] = []
    # Simple numbered-question heuristic for uploaded notes and source files.
    current: dict[str, Any] | None = None
    answer_lines: list[str] = []
    for index, line in enumerate(lines, start=1):
        match = re.match(r"^\s*(?:Q(?:uestion)?\s*)?(\d{1,3})[.)]\s+(.+)$", line, re.I)
        if match and (len(line) > 8):
            if current:
                current["answer"] = "\n".join(answer_lines).strip()
                questions.append(current)
            current = {
                "lab_number": lab_number,
                "section": "Document",
                "question_number": match.group(1),
                "question_key": f"document-{match.group(1)}",
                "question_label": f"Question {match.group(1)}",
                "question_type": "theory",
                "language": "theory",
                "difficulty": "medium",
                "prompt": match.group(2).strip(),
                "answer": "",
                "answer_kind": "theory",
                "expected_output": "",
                "objective": _objective(lab_number, "theory", "theory"),
                "topics": _topics(match.group(2), path.stem),
                "source_location": f"{path.name} > line {index}",
                "metadata": {"filename": path.name, "line": index},
            }
            answer_lines = []
        elif current:
            answer_lines.append(line)
    if current:
        current["answer"] = "\n".join(answer_lines).strip()
        questions.append(current)
    title = path.stem.replace("_", " ").replace("-", " ").strip().title()
    return ParsedDocument(
        filename=path.name,
        lab_number=lab_number,
        title=title,
        blocks=blocks,
        questions=questions,
        metadata={"source": doc_type, "path": str(path), "block_count": len(blocks)},
    )


def extract_pdf(path: str | Path, lab_number: int | None = None) -> ParsedDocument:
    """Extract PDF text with pypdf and index it as ordered page blocks."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "pypdf is required to import PDF files. Install requirements.txt."
        ) from exc
    path = Path(path)
    reader = PdfReader(str(path))
    texts = []
    for page in reader.pages:
        texts.append(page.extract_text() or "")
    text = "\n\n".join(texts)
    parsed = parse_text_document(path, text, lab_number=lab_number, doc_type="pdf")
    parsed.metadata.update({"pages": len(reader.pages), "source": "pdf"})
    if not text.strip():
        parsed.warnings.append(
            "No selectable text was found in this PDF. It may be a scanned image "
            "and would require local OCR."
        )
    return parsed
