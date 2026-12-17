# MCSD CLI — Modern Computing Systems Design Assistant

An offline-first command-line assistant for the **Modern Computing Systems Design
(CSE 2221)** laboratory course. It imports your lab documents into a local SQLite
FTS5 knowledge base, retrieves the official lab question and answer, executes
Python programs, analyses/simulates a documented subset of ARM assembly, runs a
practice mode, and (once installed) answers with the local
**Qwen2.5-1.5B-Instruct (Q4_K_M)** model through **llama.cpp** — CPU-only, with
no external AI API and no telemetry.

Target platform: Ubuntu 22.04 / 24.04, CPU-only, 8 GB RAM.

> **Honesty notes**
> - Python answers are **actually executed** in a subprocess to verify their output
>   (unless they need interactive input, in which case verification is skipped).
> - ARM answers are reviewed by a **static parser and simulator** for a documented
>   subset of instructions. This is *not* real ARM execution, and the tool never
>   converts ARM assembly into Python.
> - Answers are labelled as either official imported lab material or AI-generated
>   explanation; AI output is never presented as official lab material.
> - The model and llama.cpp runtime are downloaded separately during setup.
>   They are not included in the git repository.

## Features

- **Document import** — DOCX (paragraph/table order preserved), PDF (text layer
  via `pypdf`), TXT/Markdown, Python/C/C++/assembly source, and ZIP archives.
  Originals are copied into the knowledge directory and never overwritten or
  modified; duplicates are detected by SHA-256.
- **Retrieval** — exact "Lab 4 Question 2" lookups, exact prompt matching, and
  FTS5/BM25 ranking with a relevance check so unrelated questions are not
  returned as official matches. Weak/absent matches fall through to a clearly
  labelled general-knowledge answer from the local model.
- **Local AI** — Qwen2.5-1.5B-Instruct Q4_K_M GGUF served by `llama-server` on
  `127.0.0.1` with `--offline`. Retrieved lab material is passed as context.
  Without the model, all non-AI features still work.
- **Python execution** — runs code in an isolated subprocess (`python -I`) with
  timeout, output limits, optional stdin input, and syntax/exception reporting.
- **ARM analysis** — parses, validates and *simulates* a subset of ARM
  instructions (data processing, LDR/STR, branches, CMP/CMN/TST/TEQ, HALT,
  `.word`/`.byte`), showing register/memory/branch traces. Optional cross
  assembler/qtoolchain detection is used only for syntax checks when present.
- **Practice mode** — random or filtered questions by lab/topic/difficulty;
  Python attempts are executed and compared with the official program, ARM
  attempts are statically simulated and compared with the official final state,
  and attempts are clearly marked as not a formal grade.
- **Doctor** — checks OS, RAM, bundled Python, disk, data directory, model,
  llama.cpp runtime, AI backend, SQLite/FTS5, Python execution, ARM toolchain
  and connectivity.

## Requirements

- Ubuntu 22.04 or 24.04 (x86_64 for the pinned llama.cpp runtime)
- Python 3.9+ (`python3-venv` recommended: `sudo apt install python3 python3-venv`;
  `install.sh` also has a pip bootstrap fallback if `python3-venv` is missing)
- ~1.2 GB free disk for the model plus ~30 MB for the llama.cpp runtime
- Internet access **once** to download the model/runtime (afterwards fully
  offline); the app itself can be installed with `--skip-model` and used
  without a model for retrieval/execution/ARM analysis.

**Lab documents are not in this repository.** The Lab 1–6 DOCX/PDF/ZIP files
are course material and are intentionally not uploaded to GitHub. Each user
must supply their own copy on the PC. To avoid a separate import step, put
`MCSD_Lab_1-6_Documents.zip` next to `install.sh` before installing (or in
`~/Downloads`): `install.sh` imports it automatically. You can also place a
`documents/` folder next to `install.sh`, or import manually later with
`mcsd import <path>`.

## Quick start on another Ubuntu PC

Clone the repository and run the user-level installer (no administrator rights
required; the virtual environment is created and used automatically):

```bash
# 1. Clone the repository
git clone https://github.com/sagarswain-lab/MCSD-assistant.git
cd MCSD-assistant

# 2. Put YOUR OWN Lab 1-6 documents here so they are imported automatically
#    during install (optional; the repo does not contain academic files).
#    The installer also auto-detects ~/Downloads/MCSD_Lab_1-6_Documents.zip.
cp /path/to/MCSD_Lab_1-6_Documents.zip .

# 3. Install the app, Python dependencies, local model and llama.cpp runtime
#    (around 1.2 GB download once; no sudo needed; resumable if interrupted)
./install.sh

# 4. Make `mcsd` available in the current shell (new terminals pick it up
#    automatically; this works in both zsh and bash)
export PATH="$HOME/.local/bin:$PATH"

# 5. Verify the setup and start using the assistant
mcsd doctor
mcsd
```

If you did not copy the documents before installing, import them afterwards:

```bash
mcsd import /path/to/MCSD_Lab_1-6_Documents.zip
mcsd documents
```

If `./install.sh` says permission denied (for example if the executable bit was
lost while copying), run it as `bash install.sh`. To install without
downloading the model yet (retrieval, Python execution and ARM analysis still
work), use `./install.sh --skip-model` and later run `mcsd model install`
(a partial model download is resumed automatically).
Then inside the interactive shell try:

```text
mcsd > /lab 1
mcsd > /ask Show Lab 6 Question 2
mcsd > /python print(0xF0F0F0F0 & 0x0FF00FF0)
mcsd > /exit
```

## Installation (user-level, no administrator rights)

```bash
cd MCSD-assistant
./install.sh
```

`install.sh`:

1. Copies the application into `~/.local/share/mcsd-assistant/app` and creates a
   virtual environment in `~/.local/share/mcsd-assistant/venv` (the user never
   has to activate it manually).
2. Installs the Python dependencies from `requirements.txt`.
3. Initialises the SQLite knowledge base (`~/.local/share/mcsd-assistant/database`)
   and auto-imports `MCSD_Lab_1-6_Documents.zip` if it is present in the cloned
   repository folder, a `documents/` folder, or `~/Downloads`, or if
   `MCSD_DOCUMENTS` points to it.
4. Creates the launcher `~/.local/bin/mcsd`, adds `~/.local/bin` to `PATH` in
   your shell startup files if needed, and installs a desktop entry
   (`~/.local/share/applications/mcsd.desktop`, `Terminal=true`).
5. Downloads the local model and the pinned llama.cpp runtime
   (`b13361`, Ubuntu x64 CPU) via `mcsd model install`.

Options:

```bash
./install.sh --skip-model   # install the app only; run `mcsd model install` later
./uninstall.sh              # remove app + launcher, keep user data
./uninstall.sh --purge      # also delete ~/.local/share/mcsd-assistant
```

The data directory is preserved across reinstalls/upgrades:
`~/.local/share/mcsd-assistant/{app,venv,models,database,knowledge/{originals,exports},logs,runtime,config}`.
Set `MCSD_HOME` to use a different location.

### Manual/source run (development)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python mcsd.py status
```

## Using MCSD

```bash
# 1. Import lab documents (ZIP, DOCX, PDF, TXT, code files or folders)
mcsd import ~/Downloads/MCSD_Lab_1-6_Documents.zip

# 2. Check everything is wired up
mcsd doctor

# 3. Launch the interactive shell (or run subcommands directly)
mcsd
```

### Subcommands

| Command | Purpose |
|---|---|
| `mcsd import <path...>` | Import documents, ZIP archives or directories (deduped by SHA-256; originals copied, never modified) |
| `mcsd documents` | List imported documents |
| `mcsd reindex` | Rebuild the SQLite FTS5 index from imported documents |
| `mcsd search <query>` | Search official questions/answers |
| `mcsd ask <query>` | Official answer first; falls back to the local model (if installed) with a clearly labelled AI response |
| `mcsd lab <number>` | Show a lab's questions |
| `mcsd explain <query>` | Official context + local-model explanation |
| `mcsd test <query>` | Run/verify a stored Python answer or simulate an ARM answer |
| `mcsd practice` | Interactive practice mode (`--lab`, `--topic`, `--difficulty`) |
| `mcsd model status\|install\|download\|install-runtime\|path` | Manage the local model and llama.cpp runtime |
| `mcsd status` | Show paths, model/runtime/server status and database counts |
| `mcsd doctor` | Environment and dependency diagnostics |

### Interactive shell (`mcsd`)

Commands: `/ask`, `/search`, `/lab`, `/explain`, `/code`, `/debug`, `/python`,
`/arm`, `/memory`, `/registers`, `/instruction-cycle`, `/practice`, `/test`,
`/documents`, `/status`, `/settings`, `/help`, `/exit`.

Examples in the shell:

```text
mcsd > /lab 4
mcsd > /ask Show Lab 6 Question 2
mcsd > /python print(0xF0F0F0F0 & 0x0FF00FF0)
mcsd > /arm MOV R0, #5
        ADD R0, R0, #3
        HALT
mcsd > /explain Explain the fetch and decode cycles
mcsd > Calculate the result of 0xF0F0F0F0 AND 0x0FF00FF0.
```

## Offline operation and privacy

- After setup, importing, searching, Python execution, ARM analysis, practice and
  local AI inference require **no network**.
- `llama-server` is started with `--offline` and bound to `127.0.0.1` only.
- No external AI APIs, no telemetry, no upload of documents or questions.
- Imported originals are copied to `knowledge/originals/` and never modified;
  uploaded code is never executed automatically (only explicit `/python`,
  `/test` or practice verification runs code).

## Local model and runtime

- Model: `qwen2.5-1.5b-instruct-q4_k_m.gguf` (Qwen2.5-1.5B-Instruct, ~1.1 GB)
  downloaded resumably from Hugging Face to `~/.local/share/mcsd-assistant/models/`.
- Runtime: pinned llama.cpp release `b13361` (`llama-server` and shared
  libraries, including required `.so` symlinks) extracted to
  `~/.local/share/mcsd-assistant/runtime/`.
- License notices: see `THIRD_PARTY_NOTICES.md` and `licenses/`.

## Building Linux deliverables

```bash
./build.sh
```

`build.sh` creates a build virtual environment (`./.venv`), installs
`requirements-dev.txt`, and runs PyInstaller using `mcsd.spec` (which bundles
`database/schema.sql` and `config.json`). Outputs:

- `dist/mcsd/mcsd` — frozen onedir executable (Linux x64)
- `dist/mcsd-assistant_<version>_<arch>.deb` — built when `dpkg-deb` is
  available (valid control file, `/usr/bin/mcsd` wrapper, desktop entry,
  per-user data under `~/.local/share/mcsd-assistant`, no hardcoded user paths)
- `dist/MCSD-Assistant.AppImage` — only built when `appimagetool` is installed
  (optional; skipped with a message otherwise)

The model and llama.cpp runtime are **not** bundled in these packages; they are
installed per user with `mcsd model install`.

## Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

The test suite is self-contained (it generates its own DOCX/ZIP fixtures in a
temporary directory) and exercises parsing, import/dedupe, retrieval and
relevance filtering, Python execution/verification, ARM parsing/simulation,
practice evaluation, CLI commands, offline behaviour and packaging scripts.

## Limitations

- PDF import only extracts an existing text layer; scanned/image PDFs require
  OCR and are reported as warnings.
- The ARM simulator covers the instruction subset used in the labs (see
  `engine/arm_runner.py`); it is a static analysis tool, not an ARM emulator,
  and does not claim real ARM execution. No ARM cross-toolchain/qemu is
  required.
- Local model answers can be wrong; they are always labelled AI-generated and
  should be checked against the official lab material.

## License

MIT — see `LICENSE`. Third-party notices: `THIRD_PARTY_NOTICES.md` and
`licenses/`.
