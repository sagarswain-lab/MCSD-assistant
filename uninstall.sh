#!/usr/bin/env bash
# Uninstall the user-level MCSD Offline AI Assistant installation.
# By default the knowledge base, database, downloaded model and settings in
# ~/.local/share/mcsd-assistant are KEPT.  Pass --purge to delete them too.
set -u

MCSD_HOME="${MCSD_HOME:-$HOME/.local/share/mcsd-assistant}"
PURGE=0
for arg in "$@"; do
    case "$arg" in
        --purge) PURGE=1 ;;
        -h|--help)
            echo "Usage: ./uninstall.sh [--purge]"
            echo "  --purge   Also delete $MCSD_HOME (knowledge base, model, settings)."
            exit 0
            ;;
        *)
            echo "Unknown option: $arg (try --help)" >&2
            exit 2
            ;;
    esac
done

echo "=== MCSD Offline AI Assistant - Uninstaller ==="

LAUNCHER="$HOME/.local/bin/mcsd"
if [ -f "$LAUNCHER" ]; then
    rm -f "$LAUNCHER" && echo "Removed launcher: $LAUNCHER"
fi

DESKTOP_FILE="$HOME/.local/share/applications/mcsd.desktop"
if [ -f "$DESKTOP_FILE" ]; then
    rm -f "$DESKTOP_FILE" && echo "Removed desktop entry: $DESKTOP_FILE"
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
    fi
fi

# Legacy system-wide launcher from older builds (only if removable by this user).
if [ -f /usr/local/bin/mcsd ] && [ -w /usr/local/bin/mcsd ]; then
    rm -f /usr/local/bin/mcsd && echo "Removed legacy /usr/local/bin/mcsd"
fi

if [ -d "$MCSD_HOME" ]; then
    if [ "$PURGE" -eq 1 ]; then
        rm -rf "$MCSD_HOME"
        echo "Removed $MCSD_HOME (including user data)."
    else
        rm -rf "$MCSD_HOME/app" "$MCSD_HOME/venv"
        echo "Removed application files and virtual environment from $MCSD_HOME."
        echo "Kept user data (knowledge/, database/, models/, runtime/, config/, logs/)."
        echo "To remove everything: $0 --purge"
    fi
else
    echo "Data directory not found: $MCSD_HOME"
fi

echo ""
echo "=== Uninstall complete ==="
