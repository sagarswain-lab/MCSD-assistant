# Delivery Summary — MCSD CLI (Modern Computing Systems Design Assistant)

## What is delivered

An offline-first Python CLI application for Ubuntu 22.04/24.04 (x86_64, CPU-only,
8 GB RAM) with:

- SQLite FTS5 knowledge base imported from DOCX/PDF/TXT/Markdown/code/ZIP files
  (originals copied, never modified, SHA-256 deduplication).
- Exact question lookup ("Lab 4 Question 2"), exact prompt match, BM25/FTS5
  search with relevance filtering, and general-knowledge fallback clearly
  labelled as AI-generated.
- Local Qwen2.5-1.5B-Instruct Q4_K_M inference via `llama-server --offline`
  (no external AI APIs, no telemetry).
- Subprocess Python execution/verification with timeout and output limits.
- Static ARM parser/validator/simulator for the lab instruction subset (not real
  ARM execution; never converts ARM to Python).
- Practice mode, Rich interactive shell and one-shot subcommands.
- `doctor`, `status`, `model` management commands.

## Installation

```bash
./install.sh            # user-level install + model/runtime download
./install.sh --skip-model
./uninstall.sh [--purge]
```

Installs into `~/.local/share/mcsd-assistant` (application copy, venv, data),
launcher `~/.local/bin/mcsd`, and desktop entry. No administrator rights are
required. The model and llama.cpp runtime are downloaded per user by
`mcsd model install`; they are not stored in git.

## Build outputs

`./build.sh` produces:

- `dist/mcsd/mcsd` — PyInstaller frozen executable (onedir), with
  `database/schema.sql` and `config.json` bundled.
- `dist/mcsd-assistant_1.0.0_<arch>.deb` — when `dpkg-deb` is available; valid
  control metadata, `/usr/bin/mcsd` wrapper, desktop entry, per-user data.
- `dist/MCSD-Assistant.AppImage` — only when `appimagetool` is installed
  (optional; the script reports when it is skipped).

## Verification (WSL2 Ubuntu 24.04, Python 3.12.3)

- `pytest tests/` — **76 passed** (self-contained fixtures, no external files);
  on the Windows host **75 passed, 1 skipped** (Linux-only runtime installer test).
- Resumable model download retries after read timeouts and keeps `.part` files
  for continuation; verified with unit tests and installer fallback.
- `./install.sh --skip-model` in a sandbox `HOME` — installed app copy, venv,
  dependencies, SQLite database, `~/.local/bin/mcsd` launcher and desktop entry;
  imported the 6 lab documents (60 questions) and ran status/search/ask.
- `./install.sh` with the model present — downloaded llama.cpp `b13361`
  runtime (including shared-library symlinks), started `llama-server --offline`,
  and produced local Qwen answers (general-knowledge answers explicitly
  labelled; explain mode used the retrieved official fetch/decode answer).
- `./build.sh` — built `dist/mcsd/mcsd` and
  `dist/mcsd-assistant_1.0.0_amd64.deb`. The frozen binary bundled
  `config.json` and `database/schema.sql`, ran from a different working
  directory with a fresh data directory, imported the lab ZIP, searched,
  simulated ARM, ran `doctor`, and used the local model/runtime.
- `.deb` — control metadata verified (`Priority: optional`,
  `Architecture: amd64`, etc.), package extracted and frozen binary executed
  from the extracted tree.
- Offline — frozen binary import/search/ARM verification succeeded inside
  `unshare -n` (network namespace with no connectivity).
- AppImage — not built in this environment because `appimagetool` is not
  installed; the optional build script is included but was not executed.

## Known limitations

- PDF import requires an existing text layer (no OCR).
- ARM support is static analysis/simulation of a documented subset, not an
  emulator.
- AppImage is optional and depends on `appimagetool` being installed.
