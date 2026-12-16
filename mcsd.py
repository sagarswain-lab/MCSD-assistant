#!/usr/bin/env python3
"""MCSD Offline AI Assistant — Modern Computing Systems Design (CSE 2221)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from config import APP_VERSION, Config
from engine.bootstrap import SetupError, download_llama_runtime
from engine.llm import LLMEngine, LLMUnavailable
from interface.doctor import run_doctor
from interface.terminal import TerminalApp, build_services, configure_logging


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcsd",
        description=(
            "Offline-first MCSD assistant: official lab retrieval, local Qwen "
            "inference, Python execution and ARM analysis."
        ),
    )
    parser.add_argument("--home", help="Use an alternate MCSD data directory")
    parser.add_argument("--config", help="Path to config.json")
    parser.add_argument("--version", action="version", version=f"mcsd {APP_VERSION}")
    sub = parser.add_subparsers(dest="command")

    imp = sub.add_parser("import", help="Import DOCX, PDF, TXT, source files, ZIPs or folders")
    imp.add_argument("paths", nargs="+", help="File, archive or directory paths")

    sub.add_parser("documents", help="List indexed documents")
    sub.add_parser("reindex", help="Rebuild full-text indexes")

    search = sub.add_parser("search", help="Search imported lab material")
    search.add_argument("query", nargs="+")
    search.add_argument("--lab", type=int)
    search.add_argument("--limit", type=int)

    ask = sub.add_parser("ask", help="Ask a question (official retrieval first, then local AI)")
    ask.add_argument("query", nargs="+")

    lab = sub.add_parser("lab", help="List questions for a lab")
    lab.add_argument("number", type=int)

    explain = sub.add_parser("explain", help="Explain a lab question")
    explain.add_argument("query", nargs="+")

    test = sub.add_parser("test", help="Verify an official Python, ARM or theory answer")
    test.add_argument("query", nargs="+")
    test.add_argument("--input", default="",
                      help="Sample stdin for a Python answer (use \\n for newlines)")
    test.add_argument("--expected", default="",
                      help="Expected output to compare against")

    sub.add_parser("status", help="Show model, knowledge and toolchain status")
    sub.add_parser("doctor", help="Check installation and offline readiness")

    practice = sub.add_parser("practice", help="Start interactive practice")
    practice.add_argument("--lab", type=int, choices=range(1, 7))
    practice.add_argument("--topic")
    practice.add_argument("--difficulty", choices=["easy", "medium", "hard", "all"])

    model = sub.add_parser("model", help="Inspect or install the local model and llama.cpp")
    model.add_argument(
        "action", nargs="?", default="status",
        choices=["status", "install", "install-model", "install-runtime", "path"],
    )
    model.add_argument("--force", action="store_true", help="Re-download runtime if present")

    return parser


def _progress_printer(console) -> callable:
    last = {"percent": -1}

    def progress(done: int, total: int) -> None:
        if total <= 0:
            if done % (25 * 1024 * 1024) < 1024 * 1024:
                console.print(f"[dim]Downloaded {done / 1024 / 1024:.0f} MB[/dim]")
            return
        percent = int(done * 100 / total)
        if percent >= last["percent"] + 5 or percent == 100:
            last["percent"] = percent
            console.print(
                f"[cyan]Downloading:[/cyan] {percent:3d}% "
                f"({done / 1024 / 1024:.0f}/{total / 1024 / 1024:.0f} MB)",
                end="\r",
            )
            if percent == 100:
                console.print()

    return progress


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = Config(home=args.home, config_file=args.config)
    except Exception as exc:
        print(f"mcsd: cannot initialize configuration: {exc}", file=sys.stderr)
        return 2
    configure_logging(config)
    services = build_services(config)
    console = services["console"]
    db = services["db"]
    formatter = services["formatter"]
    search = services["search"]
    importer = services["importer"]
    llm: LLMEngine = services["llm"]

    if args.command is None:
        return TerminalApp(config, services).run()

    if args.command == "import":
        report = importer.import_paths(args.paths)
        formatter.import_report(report)
        return 0 if report.failed == 0 else 1

    if args.command == "documents":
        formatter.documents(db.documents())
        return 0

    if args.command == "reindex":
        result = db.reindex()
        console.print(
            f"[green]Reindexed[/green] {result['documents']} document(s), "
            f"{result['questions']} question(s), {result['blocks']} block(s)."
        )
        return 0

    if args.command == "search":
        query = " ".join(args.query)
        result = search.search(query, lab=args.lab, limit=args.limit)
        formatter.search_results(result)
        return 0

    if args.command in {"ask", "explain"}:
        query = " ".join(args.query)
        from interface.commands import CommandProcessor
        processor = CommandProcessor(
            config, db, search, llm, services["verifier"], importer, formatter, console
        )
        try:
            if args.command == "ask":
                processor.handle(f"/ask {query}")
            else:
                processor.handle(f"/explain {query}")
        finally:
            processor.close()
        return 0

    if args.command == "lab":
        from interface.commands import CommandProcessor
        processor = CommandProcessor(
            config, db, search, llm, services["verifier"], importer, formatter, console
        )
        try:
            processor.handle(f"/lab {args.number}")
        finally:
            processor.close()
        return 0

    if args.command == "test":
        from interface.commands import CommandProcessor
        processor = CommandProcessor(
            config, db, search, llm, services["verifier"], importer, formatter, console
        )
        try:
            processor._test(
                " ".join(args.query),
                input_data=args.input.replace("\\n", "\n"),
                expected_output=args.expected,
                interactive=False,
            )
        finally:
            processor.close()
        return 0

    if args.command == "status":
        from interface.commands import CommandProcessor
        processor = CommandProcessor(
            config, db, search, llm, services["verifier"], importer, formatter, console
        )
        try:
            processor.handle("/status")
        finally:
            processor.close()
        return 0

    if args.command == "doctor":
        ok, _ = run_doctor(config, db, console)
        return 0 if ok else 1

    if args.command == "practice":
        from interface.commands import CommandProcessor
        processor = CommandProcessor(
            config, db, search, llm, services["verifier"], importer, formatter, console
        )
        try:
            from practice.session import PracticeSession
            session = PracticeSession(
                processor.practice_engine, processor.practice_evaluator,
                formatter, console, llm=llm,
            )
            session.run(lab=args.lab, topic=args.topic, difficulty=args.difficulty)
        finally:
            processor.close()
        return 0

    if args.command == "model":
        if args.action == "status":
            status = llm.status()
            console.print(f"Model: {status.model_name}")
            console.print(f"Path: {status.model_path}")
            console.print(f"Model ready: {'yes' if status.model_ready else 'no'}")
            console.print(f"llama.cpp: {config.llama_server or 'not found'}")
            console.print(status.detail)
            return 0 if status.ready else 1
        if args.action == "path":
            console.print(str(config.model_path))
            return 0
        if args.action == "install-runtime":
            try:
                path = download_llama_runtime(config, _progress_printer(console))
            except SetupError as exc:
                console.print(f"[red]Runtime installation failed:[/red] {exc}")
                return 1
            console.print(f"[green]llama.cpp installed:[/green] {path}")
            return 0
        if args.action in {"install", "install-model"}:
            if args.action == "install":
                if config.llama_server and not args.force:
                    console.print(f"[green]llama.cpp already present:[/green] {config.llama_server}")
                else:
                    try:
                        path = download_llama_runtime(config, _progress_printer(console))
                        console.print(f"[green]llama.cpp installed:[/green] {path}")
                    except SetupError as exc:
                        console.print(
                            f"[yellow]llama.cpp installation failed:[/yellow] {exc}\n"
                            "The model will still be downloaded; install llama.cpp later."
                        )
            if config.model_ready:
                console.print(f"[green]Model already present:[/green] {config.model_path}")
            else:
                try:
                    path = llm.download_model(_progress_printer(console))
                    console.print(f"[green]Model installed:[/green] {path}")
                except LLMUnavailable as exc:
                    console.print(f"[red]Model installation failed:[/red] {exc}")
                    return 1
            return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.")
        raise SystemExit(130)
