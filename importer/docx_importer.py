"""DOCX importer facade."""
from __future__ import annotations

from pathlib import Path

from importer.document_parser import ParsedDocument, extract_docx
from importer.service import ImportResult, ImportService


class DocxImporter:
    def __init__(self, service: ImportService):
        self.service = service

    def parse(self, path: str | Path) -> ParsedDocument:
        return extract_docx(path)

    def import_file(self, path: str | Path) -> ImportResult:
        return self.service.import_file(path)
