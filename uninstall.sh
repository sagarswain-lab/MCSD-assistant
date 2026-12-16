#!/bin/bash
set -e
# Uninstall script for MCSD CLI on WSL Ubuntu 24.04
# Removes the application, data directory, and optional global launcher.

echo "=== MCSD Uninstaller ==="

# Remove global launcher if present
if command -v mcsd &>/dev/null; then
    rm -f /usr/local/bin/mcsd
    echo "Removed global launcher at /usr/local/bin/mcsd"
fi

# Remove desktop entry
rm -f "$HOME/.local/share/applications/mcsd.desktop"
echo "Removed desktop entry at $HOME/.local/share/applications/mcsd.desktop"

# Remove application directory
APP_DIR="/mnt/c/Users/sagar/OneDrive/Documents/Default Project/MCSD-CLI"
if [ -d "$APP_DIR" ]; then
    echo "Application directory exists at $APP_DIR (kept; source files are preserved)"
fi

# Remove data directory
DATA_DIR="${MCSD_HOME:-$HOME/.local/share/mcsd-assistant}"
if [ -d "$DATA_DIR" ]; then
    read -p "Remove data directory $DATA_DIR? (y/N) " choice
    case "$choice" in
        y|Y ) rm -rf "$DATA_DIR"; echo "Removed data directory." ;;
        * ) echo "Kept data directory." ;;
    esac
else
    echo "Data directory not found: $DATA_DIR"
fi

# Remove AppImage if in /tmp
rm -rf /tmp/appimage 2>/dev/null || true
rm -rf /tmp/pyinstaller_work /tmp/pyinstaller_dist 2>/dev/null || true
echo "Removed temporary build artifacts."

echo ""
echo "=== Uninstall complete ==="
echo "Source files in $APP_DIR are preserved."
echo "User data in $DATA_DIR has been optionally removed."
