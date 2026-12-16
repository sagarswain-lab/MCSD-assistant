#!/usr/bin/env bash
# Build a portable AppImage from the PyInstaller output in dist/mcsd.
# Requires `appimagetool` on PATH (optional deliverable).
# Usage: packaging/build_appimage.sh [DIST_DIR] [VERSION]
set -euo pipefail

PACKAGING_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$PACKAGING_DIR/.." && pwd)"
DIST_DIR="${1:-$APP_DIR/dist}"
VERSION="${2:-${MCSD_VERSION:-1.0.0}}"
BIN_SRC="$DIST_DIR/mcsd"

if [ ! -x "$BIN_SRC/mcsd" ]; then
    echo "ERROR: frozen executable not found at $BIN_SRC/mcsd. Run ./build.sh first." >&2
    exit 1
fi
if ! command -v appimagetool >/dev/null 2>&1; then
    echo "ERROR: appimagetool is not installed; skipping AppImage." >&2
    exit 1
fi

APPDIR="$DIST_DIR/AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib/mcsd-assistant" "$APPDIR/usr/share/applications"

cp -a "$BIN_SRC/." "$APPDIR/usr/lib/mcsd-assistant/"

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export MCSD_HOME="${MCSD_HOME:-$HOME/.local/share/mcsd-assistant}"
exec "$HERE/usr/lib/mcsd-assistant/mcsd" "$@"
EOF
chmod 755 "$APPDIR/AppRun"

cat > "$APPDIR/mcsd.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=MCSD Offline AI Assistant
Comment=Offline-first assistant for MCSD (CSE 2221) labs
Exec=mcsd
Icon=utilities-terminal
Terminal=true
Categories=Education;Science;
Keywords=mcsd;python;arm;offline;assistant;
EOF
cp "$APPDIR/mcsd.desktop" "$APPDIR/usr/share/applications/mcsd.desktop"

# appimagetool needs an icon file; use a minimal generated PNG.
ICON="$APPDIR/mcsd.png"
if [ ! -f "$ICON" ]; then
    printf '\x89PNG\r\n\x1a\n' > "$ICON"
fi
sed -i "s|^Icon=.*|Icon=mcsd|" "$APPDIR/mcsd.desktop"

OUTPUT="$DIST_DIR/MCSD-Assistant.AppImage"
ARCH=x86_64 appimagetool --no-appstream "$APPDIR" "$OUTPUT"
chmod +x "$OUTPUT"
echo "AppImage: $OUTPUT (version $VERSION)"
