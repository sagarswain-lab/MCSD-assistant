"""ZIP archive importer facade."""
from __future__ import annotations

from pathlib import Path

from importer.service import ImportReport, ImportService


class ZipImporter:
    def __init__(self, service: ImportService):
        self.service = service

    def import_archive(self, path: str | Path) -> ImportReport:
        return self.service.import_zip(path)
