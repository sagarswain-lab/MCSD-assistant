"""Interactive terminal shell."""
from __future__ import annotations

import logging
from typing import Any

from rich.console import Console

from config import Config
from database.db import Database
from database.search import SearchEngine
from engine.arm_runner import ArmRunner
from engine.llm import LLMEngine
from engine.verifier import Verifier
from importer.service import ImportService
from interface.commands import CommandProcessor
from interface.formatter import Formatter


def configure_logging(config: Config) -> None:
    config.logs_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=str(config.log_path),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def build_services(config: Config, console: Console | None = None) -> dict[str, Any]:
    console = console or Console()
    db = Database(config)
    search = SearchEngine(config, db)
    llm = LLMEngine(config)
    verifier = Verifier(config)
    importer = ImportService(config, db)
    formatter = Formatter(console)
    return {
        "console": console,
        "db": db,
        "search": search,
        "llm": llm,
        "verifier": verifier,
        "importer": importer,
        "formatter": formatter,
    }


class TerminalApp:
    def __init__(self, config: Config, services: dict[str, Any] | None = None):
        self.config = config
        self.services = services or build_services(config)
        self.console: Console = self.services["console"]
        self.formatter: Formatter = self.services["formatter"]
        self.processor = CommandProcessor(
            config=config,
            db=self.services["db"],
            search=self.services["search"],
            llm=self.services["llm"],
            verifier=self.services["verifier"],
            importer=self.services["importer"],
            formatter=self.formatter,
            console=self.console,
        )

    def run(self) -> int:
        configure_logging(self.config)
        db = self.services["db"]
        stats = db.stats()
        show_banner = bool(self.config.get("ui.show_banner", True))
        if show_banner:
            self.formatter.banner(
                model_name=str(self.config.get("model.name", "Qwen2.5-1.5B-Instruct")),
                backend=str(self.config.get("model.backend", "llama.cpp")),
                knowledge_ready=stats["documents"] > 0,
                python_ready=bool(self.config.python_executable),
                arm_tools=bool(ArmRunner(self.config).status()["available"]),
            )
        if stats["documents"] == 0:
            self.console.print(
                "\n[yellow]No lab documents are indexed yet.[/yellow]\n"
                "Import them from another terminal with:\n"
                "  [cyan]mcsd import \"/path/to/MCSD_Lab_1-6_Documents.zip\"[/cyan]\n"
                "or use the shell command [cyan]/help[/cyan] for other options."
            )
        else:
            self.console.print(
                f"\n[dim]{stats['documents']} document(s) · {stats['questions']} indexed "
                f"question(s) · data stays on this machine[/dim]"
            )
        while True:
            try:
                line = self.console.input("[bold cyan]mcsd >[/bold cyan] ").strip()
            except (EOFError, KeyboardInterrupt):
                self.console.print()
                break
            if not self.processor.handle(line):
                break
        self.processor.close()
        return 0
