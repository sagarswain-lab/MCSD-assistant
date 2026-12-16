"""High-level import service shared by CLI, ZIP and folder imports."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from config import Config
from database.db import Database, DuplicateDocument
from importer.document_parser import (
    ParsedDocument,
    extract_docx,
    extract_pdf,
    parse_text_document,
)

SUPPORTED_EXTENSIONS = {
    ".docx", ".pdf", ".txt", ".md", ".py", ".c", ".cpp", ".h", ".hpp",
    ".s", ".asm", ".inc", ".json", ".csv",
}
ARCHIVE_EXTENSIONS = {".zip"}
MAX_FILE_BYTES = 200 * 1024 * 1024
MAX_ZIP_MEMBER_BYTES = 100 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 500 * 1024 * 1024


@dataclass
class ImportResult:
    path: str
    status: str
    doc_type: str = ""
    lab_number: int | None = None
    document_id: int | None = None
    questions: int = 0
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    title: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "imported"

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "status": self.status,
            "doc_type": self.doc_type,
            "lab_number": self.lab_number,
            "document_id": self.document_id,
            "questions": self.questions,
            "warnings": self.warnings,
            "error": self.error,
            "title": self.title,
        }


@dataclass
class ImportReport:
    results: list[ImportResult] = field(default_factory=list)
    archive_warnings: list[str] = field(default_factory=list)

    @property
    def imported(self) -> int:
        return sum(1 for r in self.results if r.status == "imported")

    @property
    def duplicates(self) -> int:
        return sum(1 for r in self.results if r.status == "duplicate")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status == "failed")

    def as_dict(self) -> dict[str, Any]:
        return {
            "imported": self.imported,
            "duplicates": self.duplicates,
            "failed": self.failed,
            "results": [r.as_dict() for r in self.results],
            "archive_warnings": self.archive_warnings,
        }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_filename(name: str, fallback: str = "document") -> str:
    name = Path(name).name
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip(" ._")
    return name or fallback


class ImportService:
    def __init__(self, config: Config, db: Database):
        self.config = config
        self.db = db

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def import_paths(self, paths: Iterable[str | Path]) -> ImportReport:
        report = ImportReport()
        for raw in paths:
            path = Path(raw).expanduser()
            if not path.exists():
                report.results.append(ImportResult(
                    path=str(path), status="failed", error="Path does not exist."
                ))
                continue
            if path.is_dir():
                report.results.extend(self._import_directory(path))
            elif path.suffix.lower() in ARCHIVE_EXTENSIONS:
                report = self._merge_report(report, self.import_zip(path))
            else:
                report.results.append(self.import_file(path))
        return report

    def import_file(self, path: str | Path, lab_number: int | None = None) -> ImportResult:
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            return ImportResult(
                path=str(path), status="failed",
                error=f"Unsupported file type: {suffix or '(none)'}",
            )
        try:
            size = path.stat().st_size
        except OSError as exc:
            return ImportResult(path=str(path), status="failed", error=f"Cannot read file: {exc}")
        if size > MAX_FILE_BYTES:
            return ImportResult(
                path=str(path), status="failed",
                error=(
                    f"File is {size / 1024 / 1024:.1f} MB; the import limit is "
                    f"{MAX_FILE_BYTES / 1024 / 1024:.0f} MB."
                ),
            )
        try:
            digest = sha256_file(path)
        except OSError as exc:
            return ImportResult(path=str(path), status="failed", error=f"Cannot read file: {exc}")
        existing = self.db.document_by_hash(digest)
        if existing:
            return ImportResult(
                path=str(path), status="duplicate", doc_type=existing["doc_type"],
                lab_number=existing["lab_number"], document_id=existing["id"],
                questions=existing["questions_count"],
                error=f"Already imported as {existing['filename']}",
                title=existing["title"] or "",
            )
        try:
            parsed = self._parse(path, lab_number)
            stored = self._store_original(path, digest)
            document = {
                "sha256": digest,
                "filename": path.name,
                "stored_path": stored,
                "lab_number": parsed.lab_number,
                "title": parsed.title,
                "doc_type": suffix.lstrip("."),
                "warnings": parsed.warnings,
                "metadata": parsed.metadata,
            }
            doc_id = self.db.add_document(document, parsed.block_dicts(), parsed.questions)
            return ImportResult(
                path=str(path), status="imported", doc_type=suffix.lstrip("."),
                lab_number=parsed.lab_number, document_id=doc_id,
                questions=len(parsed.questions), warnings=parsed.warnings,
                title=parsed.title,
            )
        except DuplicateDocument as exc:
            return ImportResult(
                path=str(path), status="duplicate", doc_type=exc.document.get("doc_type", ""),
                lab_number=exc.document.get("lab_number"),
                document_id=exc.document.get("id"),
                error="Duplicate SHA-256; original was kept unchanged.",
                title=exc.document.get("title") or "",
            )
        except Exception as exc:
            return ImportResult(path=str(path), status="failed", error=str(exc))

    def import_zip(self, path: str | Path) -> ImportReport:
        path = Path(path)
        report = ImportReport()
        if not zipfile.is_zipfile(path):
            report.results.append(ImportResult(
                path=str(path), status="failed", error="Not a valid ZIP archive."
            ))
            return report
        try:
            digest = sha256_file(path)
            self._store_original(path, digest)
        except OSError as exc:
            report.results.append(ImportResult(
                path=str(path), status="failed", error=f"Cannot read archive: {exc}"
            ))
            return report
        with tempfile.TemporaryDirectory(prefix="mcsd_zip_") as temp_dir:
            temp_root = Path(temp_dir)
            try:
                with zipfile.ZipFile(path) as archive:
                    members = [i for i in archive.infolist() if not i.is_dir()]
                    total_uncompressed = 0
                    for info in members:
                        name = info.filename
                        if name.startswith("__MACOSX/") or "/__MACOSX/" in name:
                            continue
                        target = (temp_root / name).resolve()
                        try:
                            target.relative_to(temp_root.resolve())
                        except ValueError:
                            report.archive_warnings.append(
                                f"Skipped unsafe ZIP path: {name}"
                            )
                            continue
                        suffix = Path(name).suffix.lower()
                        if suffix not in SUPPORTED_EXTENSIONS:
                            report.archive_warnings.append(
                                f"Skipped unsupported ZIP member: {name}"
                            )
                            continue
                        if info.file_size > MAX_ZIP_MEMBER_BYTES:
                            report.archive_warnings.append(
                                f"Skipped oversized ZIP member: {name} "
                                f"({info.file_size / 1024 / 1024:.1f} MB)"
                            )
                            continue
                        total_uncompressed += info.file_size
                        if total_uncompressed > MAX_ZIP_TOTAL_BYTES:
                            report.archive_warnings.append(
                                "Stopped extracting the archive after the total "
                                f"{MAX_ZIP_TOTAL_BYTES / 1024 / 1024:.0f} MB limit."
                            )
                            break
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(info) as source, target.open("wb") as dest:
                            shutil.copyfileobj(source, dest)
                        result = self.import_file(target)
                        # Report the original archive member name, not the
                        # temporary extraction path.
                        result.path = f"{path.name}::{name}"
                        report.results.append(result)
            except (zipfile.BadZipFile, OSError) as exc:
                report.results.append(ImportResult(
                    path=str(path), status="failed", error=f"ZIP import failed: {exc}"
                ))
        return report

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _parse(self, path: Path, lab_number: int | None = None) -> ParsedDocument:
        suffix = path.suffix.lower()
        if suffix == ".docx":
            parsed = extract_docx(path)
        elif suffix == ".pdf":
            parsed = extract_pdf(path, lab_number=lab_number)
        else:
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                text = path.read_text(encoding="latin-1")
            parsed = parse_text_document(path, text, lab_number=lab_number, doc_type=suffix.lstrip("."))
        if lab_number is not None:
            parsed.lab_number = lab_number
            for question in parsed.questions:
                question["lab_number"] = lab_number
        return parsed

    def _store_original(self, path: Path, digest: str) -> str:
        """Copy, never move or overwrite, the uploaded source file."""
        self.config.original_dir.mkdir(parents=True, exist_ok=True)
        name = safe_filename(path.name)
        destination = self.config.original_dir / f"{digest[:12]}_{name}"
        if destination.exists():
            if sha256_file(destination) == digest:
                return str(destination.relative_to(self.config.home))
        destination = self.config.original_dir / f"{digest[:12]}_{name}"
        if destination.exists():
            # Extremely unlikely hash-prefix/filename collision with different
            # content; keep both rather than overwrite a user's original.
            destination = self.config.original_dir / f"{digest}_{name}"
        if not destination.exists():
            shutil.copy2(path, destination)
        try:
            return str(destination.relative_to(self.config.home))
        except ValueError:
            return str(destination)

    def _import_directory(self, directory: Path) -> list[ImportResult]:
        results: list[ImportResult] = []
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix.lower() not in SUPPORTED_EXTENSIONS | ARCHIVE_EXTENSIONS:
                continue
            if path.suffix.lower() in ARCHIVE_EXTENSIONS:
                report = self.import_zip(path)
                results.extend(report.results)
            else:
                results.append(self.import_file(path))
        return results

    @staticmethod
    def _merge_report(left: ImportReport, right: ImportReport) -> ImportReport:
        left.results.extend(right.results)
        left.archive_warnings.extend(right.archive_warnings)
        return left
