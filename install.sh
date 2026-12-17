#!/usr/bin/env bash
# User-level installer for the MCSD Offline AI Assistant (Ubuntu 22.04/24.04).
#
# Installs into ~/.local/share/mcsd-assistant (application copy + venv + data),
# creates the `mcsd` launcher in ~/.local/bin, adds a desktop entry and sets up
# the local Qwen model and llama.cpp CPU runtime.  No administrator rights are
# needed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

SKIP_MODEL=0
for arg in "$@"; do
    case "$arg" in
        --skip-model) SKIP_MODEL=1 ;;
        -h|--help)
            echo "Usage: ./install.sh [--skip-model]"
            echo "  --skip-model   Install the app only; run 'mcsd model install' later."
            exit 0
            ;;
        *)
            echo "Unknown option: $arg (try --help)" >&2
            exit 2
            ;;
    esac
done

echo "=========================================="
echo "  MCSD Offline AI Assistant - Installer"
echo "=========================================="

# ---------------------------------------------------------------------------
# 1. Platform checks
# ---------------------------------------------------------------------------
if [ "$(uname -s)" != "Linux" ]; then
    echo "ERROR: This installer supports Linux (Ubuntu 22.04/24.04) only." >&2
    exit 1
fi
if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    echo "System: ${PRETTY_NAME:-Linux}"
    case "${VERSION_ID:-}" in
        22.04|24.04) ;;
        *) echo "Note: tested on Ubuntu 22.04 and 24.04; continuing on ${PRETTY_NAME:-this system}." ;;
    esac
fi

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "ERROR: python3 is required for installation (sudo apt install python3 python3-venv)." >&2
    exit 1
fi
if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'; then
    echo "ERROR: Python 3.9 or newer is required (found: $("$PYTHON" --version 2>&1))." >&2
    exit 1
fi
echo "Python: $("$PYTHON" --version 2>&1)"

# ---------------------------------------------------------------------------
# 2. Data directory layout (user data is preserved across upgrades)
# ---------------------------------------------------------------------------
MCSD_HOME="${MCSD_HOME:-$HOME/.local/share/mcsd-assistant}"
export MCSD_HOME
mkdir -p "$MCSD_HOME"/models "$MCSD_HOME"/database "$MCSD_HOME"/knowledge/originals \
         "$MCSD_HOME"/knowledge/exports "$MCSD_HOME"/logs "$MCSD_HOME"/runtime \
         "$MCSD_HOME"/config "$MCSD_HOME"/app
echo "Data directory: $MCSD_HOME"

# ---------------------------------------------------------------------------
# 3. Copy the application into the data directory (so the launcher works from
#    any directory and independently of where the repo was cloned)
# ---------------------------------------------------------------------------
APP_DIR="$MCSD_HOME/app"
rm -rf "$APP_DIR/engine" "$APP_DIR/importer" "$APP_DIR/database" \
       "$APP_DIR/interface" "$APP_DIR/practice" "$APP_DIR/licenses"
cp "$SCRIPT_DIR/mcsd.py" "$SCRIPT_DIR/config.py" "$SCRIPT_DIR/config.json" "$APP_DIR/"
cp "$SCRIPT_DIR/LICENSE" "$SCRIPT_DIR/THIRD_PARTY_NOTICES.md" "$APP_DIR/" 2>/dev/null || true
for folder in engine importer database interface practice licenses; do
    cp -R "$SCRIPT_DIR/$folder" "$APP_DIR/$folder"
done
find "$APP_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
echo "Application files installed to: $APP_DIR"

# ---------------------------------------------------------------------------
# 4. Python virtual environment + dependencies
# ---------------------------------------------------------------------------
VENV_DIR="$MCSD_HOME/venv"
MODULES_OK="import rich, docx, pypdf"
# If `python3 -m venv` fails because ensurepip/python3-venv is missing, fall
# back to `--without-pip` and bootstrap pip (e.g. via get-pip.py), or finally
# to the system Python with user-site packages.  No sudo is required.
venv_usable() {
    [ -x "$VENV_DIR/bin/python" ] && "$VENV_DIR/bin/python" -c "$MODULES_OK" >/dev/null 2>&1
}
if venv_usable; then
    echo "Virtual environment already has the required packages: $VENV_DIR"
    VENV_PY="$VENV_DIR/bin/python"
else
    rm -rf "$VENV_DIR"
    echo "Creating virtual environment..."
    if ! "$PYTHON" -m venv "$VENV_DIR" >/dev/null 2>&1; then
        echo "python3-venv is not available; creating a pip-free virtual environment."
        "$PYTHON" -m venv --without-pip "$VENV_DIR" || {
            echo "ERROR: could not create a virtual environment." >&2
            exit 1
        }
    fi
    VENV_PY="$VENV_DIR/bin/python"
    if ! "$VENV_PY" -m pip --version >/dev/null 2>&1; then
        echo "Bootstrapping pip inside the virtual environment..."
        PIP_URL="https://bootstrap.pypa.io/get-pip.py"
        if curl -fsSL "$PIP_URL" -o "$MCSD_HOME/get-pip.py" 2>/dev/null || wget -q "$PIP_URL" -O "$MCSD_HOME/get-pip.py" 2>/dev/null; then
            "$VENV_PY" "$MCSD_HOME/get-pip.py" --quiet >/dev/null 2>&1 || true
            rm -f "$MCSD_HOME/get-pip.py"
        fi
    fi
    if "$VENV_PY" -m pip --version >/dev/null 2>&1; then
        "$VENV_PY" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true
        "$VENV_PY" -m pip install --quiet -r "$SCRIPT_DIR/requirements.txt" || {
            echo "ERROR: installing Python dependencies failed (internet needed once)." >&2
            exit 1
        }
    else
        echo "pip could not be bootstrapped; installing dependencies for the current user instead."
        rm -rf "$VENV_DIR"
        "$PYTHON" -m pip install --user --quiet -r "$SCRIPT_DIR/requirements.txt" 2>/dev/null || \
            "$PYTHON" -m pip install --user --break-system-packages --quiet -r "$SCRIPT_DIR/requirements.txt" || {
                echo "ERROR: pip is not available. Install python3-pip / python3-venv and retry." >&2
                exit 1
            }
        VENV_PY="$PYTHON"
    fi
fi
"$VENV_PY" -c "$MODULES_OK" || {
    echo "ERROR: required Python modules (rich, python-docx, pypdf) are not importable." >&2
    exit 1
}
echo "Dependencies installed (Rich, python-docx, pypdf)."

# ---------------------------------------------------------------------------
# 5. Initialize the SQLite knowledge database
# ---------------------------------------------------------------------------
"$VENV_PY" "$APP_DIR/mcsd.py" reindex >/dev/null
echo "Knowledge database ready: $MCSD_HOME/database/mcsd.sqlite3"

# Auto-import lab documents if the user placed them locally (they are not
# distributed in the git repository).
IMPORT_SOURCE=""
if [ -n "${MCSD_DOCUMENTS:-}" ]; then
    IMPORT_SOURCE="$MCSD_DOCUMENTS"
elif [ -f "$SCRIPT_DIR/MCSD_Lab_1-6_Documents.zip" ]; then
    IMPORT_SOURCE="$SCRIPT_DIR/MCSD_Lab_1-6_Documents.zip"
elif [ -d "$SCRIPT_DIR/documents" ]; then
    IMPORT_SOURCE="$SCRIPT_DIR/documents"
elif [ -f "$HOME/Downloads/MCSD_Lab_1-6_Documents.zip" ]; then
    IMPORT_SOURCE="$HOME/Downloads/MCSD_Lab_1-6_Documents.zip"
fi
if [ -n "$IMPORT_SOURCE" ]; then
    echo "Importing lab documents from: $IMPORT_SOURCE"
    if "$VENV_PY" "$APP_DIR/mcsd.py" import "$IMPORT_SOURCE" >/dev/null; then
        echo "Lab documents imported."
    else
        echo "WARNING: document import failed; run 'mcsd import \"$IMPORT_SOURCE\"' after installation."
    fi
else
    echo "Lab documents: none found locally (not included in the repository)."
    echo "  Put MCSD_Lab_1-6_Documents.zip next to install.sh (or in ~/Downloads)"
    echo "  and re-run ./install.sh, or run: mcsd import /path/to/MCSD_Lab_1-6_Documents.zip"
fi

# ---------------------------------------------------------------------------
# 6. Install the per-user `mcsd` launcher and desktop entry
# ---------------------------------------------------------------------------
BIN_DIR="$HOME/.local/bin"
mkdir -p "$BIN_DIR"
LAUNCHER="$BIN_DIR/mcsd"
{
    echo '#!/usr/bin/env bash'
    printf 'export MCSD_HOME="${MCSD_HOME:-%s}"\n' "$MCSD_HOME"
    printf 'exec %q %q "$@"\n' "$VENV_PY" "$APP_DIR/mcsd.py"
} > "$LAUNCHER"
chmod +x "$LAUNCHER"
echo "Launcher installed: $LAUNCHER"

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *)
        for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
            [ -f "$rc" ] || continue
            if ! grep -q 'mcsd: ensure ~/.local/bin is on PATH' "$rc" 2>/dev/null; then
                {
                    echo ''
                    echo '# mcsd: ensure ~/.local/bin is on PATH'
                    echo 'case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac'
                } >> "$rc"
            fi
        done
        echo "Note: added ~/.local/bin to PATH in your shell startup file(s)."
        echo "      Open a new terminal, or reload your shell now:"
        echo "        zsh:  source ~/.zshrc"
        echo "        bash: source ~/.bashrc"
        echo "      Or for the current shell only: export PATH=\"\$HOME/.local/bin:\$PATH\""
        ;;
esac

DESKTOP_DIR="$HOME/.local/share/applications"
mkdir -p "$DESKTOP_DIR"
DESKTOP_FILE="$DESKTOP_DIR/mcsd.desktop"
{
    echo '[Desktop Entry]'
    echo 'Type=Application'
    echo 'Name=MCSD Offline AI Assistant'
    echo 'Comment=Offline-first assistant for MCSD (CSE 2221) labs'
    printf 'Exec="%s"\n' "$LAUNCHER"
    echo 'Icon=utilities-terminal'
    echo 'Terminal=true'
    echo 'Categories=Education;Science;'
    echo 'Keywords=mcsd;python;arm;offline;assistant;'
} > "$DESKTOP_FILE"
chmod +x "$DESKTOP_FILE"
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true
fi
echo "Desktop entry installed: $DESKTOP_FILE"

# ---------------------------------------------------------------------------
# 7. Local model (Qwen2.5-1.5B-Instruct Q4_K_M) and llama.cpp runtime
# ---------------------------------------------------------------------------
if [ "$SKIP_MODEL" -eq 0 ]; then
    echo "Setting up the local Qwen model and llama.cpp runtime (internet needed once)..."
    if ! "$LAUNCHER" model install; then
        echo "WARNING: model/runtime setup did not finish (offline or download failed)."
        echo "         The app is installed and retrieval/execution work; run 'mcsd model install' when online."
    fi
else
    echo "Skipping model/runtime setup (--skip-model). Run 'mcsd model install' when online."
fi

echo ""
echo "=========================================="
echo "  Installation complete"
echo "=========================================="
echo "Reload your shell first:         source ~/.zshrc   (or source ~/.bashrc)"
echo "Launch from any directory with:  mcsd"
echo "Import lab documents if not yet: mcsd import /path/to/MCSD_Lab_1-6_Documents.zip"
echo "Check the installation:          mcsd doctor"
echo "Data directory (preserved):      $MCSD_HOME"
