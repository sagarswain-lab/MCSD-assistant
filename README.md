# MCSD Offline AI Assistant

# 1. Clone the repo
git clone https://github.com/sagarswain-lab/MCSD-assistant.git
cd MCSD-assistant

## One-Command Installation

### Option 1: Run the install script (recommended)

```bash
# From the project directory
chmod +x install.sh
./install.sh
```

Then:

```bash
mcsd
```

That's it! The script handles:
- Virtual environment creation
- Dependency installation (Rich, python-docx, pypdf, pytest, PyInstaller)
- Qwen model download (1.1 GB) or skip if already present
- llama.cpp runtime download and extraction
- Data directory setup at `~/.local/share/mcsd-assistant/`
- Database initialization
- Global `mcsd` command setup

### Option 2: .deb package (double-click install)

```bash
# Download or copy the .deb from USB/pendrive
sudo dpkg -i MCSD-Assistant_1.0.0_amd64.deb

# Launch
mcsd
```

The .deb installer handles everything automatically, including creating the `mcsd` global command and desktop entry.

### Option 3: Minimal - just the command

If you already have the environment set up:

```bash
# Quick start (requires model + runtime already present)
export MCSD_HOME=$HOME/.local/share/mcsd-assistant
mcsd
```

## What Each Method Does

| Method | What It Sets Up |
|---|---|
| `./install.sh` | venv, deps, model, runtime, DB, global mcsd command |
| `sudo dpkg -i .deb` | PyInstaller binary, desktop entry, global mcsd command |
| Quick start | Assumes model/runtime already at `MCSD_HOME` |

## File Distribution

Users can get the software three ways:

1. **Copy the .deb from USB/pendrive** — Just `sudo dpkg -i MCSD-Assistant_1.0.0_amd64.deb`
2. **Run the install script** — `git clone`, then `./install.sh`
3. **From GitHub** — `git clone https://github.com/sagarswain-lab/MCSD-assistant.git` then `./install.sh`

## Post-Installation

After installation, launch:

```bash
mcsd
```

Type `/help` to see commands:
- `/ask "Lab 1 Q1"` — Retrieve official answer or ask AI
- `/search "fetch decode"` — Full-text search
- `/lab 6` — List Lab 6 ARM questions
- `/test "Lab 1 Q1"` — Verify answer
- `/practice` — Practice mode
- `/documents` — List imported materials
- `/status` — Show model/knowledge status
- `/exit` — Quit

## Offline Behavior

After setup, MCSD works entirely offline:
- No external APIs or telemetry
- llama.cpp on loopback 127.0.0.1 only
- All inference and retrieval are local
- Internet only needed for first model/runtime download

## License

MIT License - see LICENSE file in repository.

## GitHub

https://github.com/sagarswain-lab/MCSD-assistant