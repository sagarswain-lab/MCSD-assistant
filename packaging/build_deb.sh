#!/usr/bin/env bash
# Build a Debian/Ubuntu package from the PyInstaller output in dist/mcsd.
# Usage: packaging/build_deb.sh [DIST_DIR] [VERSION]
set -euo pipefail

PACKAGING_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$PACKAGING_DIR/.." && pwd)"
DIST_DIR="${1:-$APP_DIR/dist}"
VERSION="${2:-${MCSD_VERSION:-1.0.0}}"
ARCH="$(dpkg --print-architecture)"
PACKAGE="mcsd-assistant"
BIN_SRC="$DIST_DIR/mcsd"

if [ ! -x "$BIN_SRC/mcsd" ]; then
    echo "ERROR: frozen executable not found at $BIN_SRC/mcsd. Run ./build.sh first." >&2
    exit 1
fi

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$STAGE/DEBIAN" \
         "$STAGE/usr/lib/mcsd-assistant" \
         "$STAGE/usr/bin" \
         "$STAGE/usr/share/applications"

cp -a "$BIN_SRC/." "$STAGE/usr/lib/mcsd-assistant/"

cat > "$STAGE/usr/bin/mcsd" <<'EOF'
#!/bin/sh
export MCSD_HOME="${MCSD_HOME:-$HOME/.local/share/mcsd-assistant}"
exec /usr/lib/mcsd-assistant/mcsd "$@"
EOF
chmod 755 "$STAGE/usr/bin/mcsd"

cat > "$STAGE/usr/share/applications/mcsd.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=MCSD Offline AI Assistant
Comment=Offline-first assistant for MCSD (CSE 2221) labs
Exec=/usr/bin/mcsd
Icon=utilities-terminal
Terminal=true
Categories=Education;Science;
Keywords=mcsd;python;arm;offline;assistant;
EOF
chmod 644 "$STAGE/usr/share/applications/mcsd.desktop"

INSTALLED_SIZE="$(du -sk "$STAGE/usr/lib/mcsd-assistant" | cut -f1)"
cat > "$STAGE/DEBIAN/control" <<EOF
Package: $PACKAGE
Version: $VERSION
Section: education
Priority: optional
Architecture: $ARCH
Maintainer: MCSD Assistant <mcsd@example.com>
Installed-Size: $INSTALLED_SIZE
Depends: python3 (>= 3.9)
Recommends: libc6
Description: Offline-first MCSD laboratory assistant (CSE 2221)
 Modern Computing Systems Design laboratory retrieval with SQLite FTS5,
 local Qwen2.5-1.5B-Instruct inference via llama.cpp, Python execution and
 ARM assembly analysis. The model and llama.cpp runtime are installed per
 user with "mcsd model install" into ~/.local/share/mcsd-assistant.
EOF

cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
exit 0
EOF
cat > "$STAGE/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 755 "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/postrm"

OUTPUT="$DIST_DIR/${PACKAGE}_${VERSION}_${ARCH}.deb"
dpkg-deb --build --root-owner-group "$STAGE" "$OUTPUT" >/dev/null
echo "Debian package: $OUTPUT"
