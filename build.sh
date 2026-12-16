#!/usr/bin/env bash
# Build script for the MCSD CLI.
#
# Outputs (under ./dist):
#   dist/mcsd/mcsd                          PyInstaller frozen executable (onedir)
#   dist/mcsd-assistant_<version>_<arch>.deb  Debian package (when dpkg-deb is available)
#   dist/MCSD-Assistant.AppImage            Portable AppImage (when appimagetool is available)
#
# The local Qwen model and llama.cpp runtime are NOT bundled; they are installed
# per user by `mcsd model install` / install.sh into ~/.local/share/mcsd-assistant.
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

VERSION="${MCSD_VERSION:-1.0.0}"
DIST_DIR="${DIST_DIR:-$APP_DIR/dist}"
BUILD_DIR="${BUILD_DIR:-$APP_DIR/.build}"
VENV_DIR="${MCSD_BUILD_VENV:-$APP_DIR/.venv}"

echo "=== Building MCSD Offline AI Assistant $VERSION ==="
if [ "$(uname -s)" != "Linux" ]; then
    echo "ERROR: Linux is required to build the Linux executable." >&2
    exit 1
fi

# Build virtual environment with runtime + build dependencies.
if [ ! -x "$VENV_DIR/bin/python" ] || ! "$VENV_DIR/bin/python" -c "import PyInstaller, rich, docx, pypdf" >/dev/null 2>&1; then
    echo "Creating build virtual environment at $VENV_DIR ..."
    rm -rf "$VENV_DIR"
    if ! python3 -m venv "$VENV_DIR" >/dev/null 2>&1; then
        echo "python3-venv is unavailable; using a pip-free venv and bootstrapping pip."
        python3 -m venv --without-pip "$VENV_DIR"
    fi
fi
PY="$VENV_DIR/bin/python"
if ! "$PY" -c "import PyInstaller, rich, docx, pypdf" >/dev/null 2>&1; then
    mkdir -p "$BUILD_DIR"
    if ! "$PY" -m pip --version >/dev/null 2>&1; then
        PIP_URL="https://bootstrap.pypa.io/get-pip.py"
        GET_PIP="$BUILD_DIR/get-pip.py"
        rm -f "$GET_PIP"
        if curl -fsSL "$PIP_URL" -o "$GET_PIP" 2>/dev/null || wget -q "$PIP_URL" -O "$GET_PIP" 2>/dev/null; then
            "$PY" "$GET_PIP" --quiet >/dev/null 2>&1 || true
        fi
        rm -f "$GET_PIP"
    fi
    if ! "$PY" -m pip --version >/dev/null 2>&1; then
        echo "ERROR: pip is unavailable in the build venv. Install python3-venv and retry." >&2
        exit 1
    fi
    "$PY" -m pip install --quiet --upgrade pip
    "$PY" -m pip install --quiet -r "$APP_DIR/requirements-dev.txt"
fi

# 1. Frozen executable (onedir).  mcsd.spec bundles database/schema.sql and config.json.
echo "Building PyInstaller executable..."
rm -rf "$BUILD_DIR/pyinstaller" "$DIST_DIR/mcsd"
mkdir -p "$DIST_DIR"
"$PY" -m PyInstaller --noconfirm --clean \
    --workpath "$BUILD_DIR/pyinstaller" \
    --distpath "$DIST_DIR" \
    "$APP_DIR/mcsd.spec"

BIN="$DIST_DIR/mcsd/mcsd"
if [ ! -x "$BIN" ]; then
    echo "ERROR: PyInstaller did not produce $BIN" >&2
    exit 1
fi
"$BIN" --version
echo "Frozen executable: $BIN"

# 2. Debian package (valid control file, launcher in /usr/bin/mcsd, desktop entry).
if command -v dpkg-deb >/dev/null 2>&1; then
    echo "Building .deb package..."
    bash "$APP_DIR/packaging/build_deb.sh" "$DIST_DIR" "$VERSION"
else
    echo "dpkg-deb not found; skipping .deb package."
fi

# 3. Optional portable AppImage.
if command -v appimagetool >/dev/null 2>&1; then
    echo "Building AppImage..."
    bash "$APP_DIR/packaging/build_appimage.sh" "$DIST_DIR" "$VERSION"
else
    echo "appimagetool not found; skipping AppImage (optional)."
    echo "  To enable it, install appimagetool and re-run ./build.sh."
fi

echo ""
echo "=== Build complete ==="
echo "Outputs are in: $DIST_DIR"
ls -la "$DIST_DIR"
