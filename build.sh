#!/bin/bash
set -e
# Build script for MCSD CLI on WSL Ubuntu 24.04
# This script creates a standalone PyInstaller binary and an AppImage.

cd "/mnt/c/Users/sagar/OneDrive/Documents/Default Project/MCSD-CLI"
export MCSD_HOME=/mnt/c/Users/sagar/.local/share/mcsd-assistant
export MCSD_CONFIG=/mnt/c/Users/sagar/.local/share/mcsd-assistant/config.json

# Activate venv
. .venv/bin/activate

# Create data directory structure
mkdir -p "$MCSD_HOME" "$MCSD_HOME/models" "$MCSD_HOME/database" "$MCSD_HOME/knowledge" "$MCSD_HOME/runtime" "$MCSD_HOME/logs" "$MCSD_HOME/originals" "$MCSD_HOME/exports" "$MCSD_HOME/models"

# Check if model is installed
if [ ! -f "$MCSD_HOME/models/qwen2.5-1.5b-instruct-q4_k_m.gguf" ]; then
    echo "Qwen model not found. Downloading..."
    MODEL_DIR="$MCSD_HOME/models"
    MODEL_URL="https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    curl -L --fail --retry 3 -C - -o "$MODEL_DIR/qwen2.5-1.5b-instruct-q4_k_m.gguf.part" "$MODEL_URL" 2>&1 || {
        echo "Model download failed. Please download manually from $MODEL_URL"
        exit 1
    }
    mv "$MODEL_DIR/qwen2.5-1.5b-instruct-q4_k_m.gguf.part" "$MODEL_DIR/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    echo "Model installed."
fi

# Check if llama.cpp runtime is installed
if [ ! -f "$MCSD_HOME/runtime/llama-server" ]; then
    echo "llama.cpp runtime not found. Downloading..."
    RUNTIME_DIR="$MCSD_HOME/runtime"
    curl -L --fail --retry 3 -o /tmp/llama-b13361.tar.gz "https://github.com/ggml-org/llama.cpp/releases/download/b13361/llama-b13361-bin-ubuntu-x64.tar.gz" 2>&1 || {
        echo "Runtime download failed"
        exit 1
    }
    tar xzf /tmp/llama-b13361.tar.gz -C "$RUNTIME_DIR"
    chmod +x "$RUNTIME_DIR/llama-server"
    chmod +x "$RUNTIME_DIR/llama-cli"
    echo "llama.cpp runtime installed."
fi

# Set correct permissions
chmod +x "$MCSD_HOME/runtime/llama-server"
chmod +x "$MCSD_HOME/runtime/llama-cli"

# Build PyInstaller binary
echo "Building PyInstaller binary..."
python3 -m PyInstaller \
    --name "mcsd" \
    --workpath /tmp/pyinstaller_work \
    --distpath /tmp/pyinstaller_dist \
    --noconfirm \
    mcsd.py

echo "PyInstaller binary built at /tmp/pyinstaller_dist/mcsd"

# Create AppImage (if appimage-builder is available)
if command -v appimage-builder &>/dev/null; then
    echo "Building AppImage..."
    # Create AppDir
    mkdir -p /tmp/appimage/AppDir
    cp /tmp/pyinstaller_dist/mcsd /tmp/appimage/AppDir/
    # Copy runtime dependencies
    cp "$MCSD_HOME/runtime/llama-server" /tmp/appimage/AppDir/
    cp "$MCSD_HOME/models/qwen2.5-1.5b-instruct-q4_k_m.gguf" /tmp/appimage/AppDir/
    # Create AppRun
    cat > /tmp/appimage/AppDir/AppRun << 'RUNEOF'
#!/bin/bash
HERE="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
export MCSD_HOME="$HOME/.local/share/mcsd-assistant"
export LD_LIBRARY_PATH="$HERE/usr/lib:$HERE/lib:$LD_LIBRARY_PATH"
exec "$HERE/mcsd" "$@"
RUNEOF
    chmod +x /tmp/appimage/AppDir/AppRun
    # Use appimage-builder to create the final AppImage
    appimage-builder --recipe-file /dev/stdin << 'RECIPEEOF'
custom: outdir: /tmp/appimage
- name: MCSD-CLI
  type: portable
  files:
    - path: /tmp/appimage/AppDir/mcsd
      is_executable: true
    - path: /tmp/appimage/AppDir/llama-server
    - path: /tmp/appimage/AppDir/qwen2.5-1.5b-instruct-q4_k_m.gguf
RECIPEEOF
    echo "AppImage built at /tmp/appimage/AppDir/"
else
    echo "appimage-builder not found; skipping AppImage creation."
fi

# Create a desktop entry
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/mcsd.desktop" << 'DEEOF'
[Desktop Entry]
Name=MCSD Offline AI Assistant
Comment=Modern Computing Systems Design CSE 2221 assistant
Exec=/tmp/pyinstaller_dist/mcsd
Terminal=false
Type=Application
Categories=Education;Science;
Keywords=offline;ai;assistant;python;arm;cpu;
DEEOF
chmod +x "$HOME/.local/share/applications/mcsd.desktop"

# Create a global mcsd launcher in /usr/local/bin if possible
if [ -w /usr/local/bin ]; then
    cat > /usr/local/bin/mcsd << 'LAUNCHEOF'
#!/bin/bash
cd /mnt/c/Users/sagar/OneDrive/Documents/Default\ Project/MCSD-CLI
export MCSD_HOME="${MCSD_HOME:-$HOME/.local/share/mcsd-assistant}"
export MCSD_CONFIG="${MCSD_CONFIG:-$HOME/.local/share/mcsd-assistant/config.json}"
export PATH="/mnt/c/Users/sagar/OneDrive/Documents/Default\ Project/MCSD-CLI/.venv/bin:$PATH"
exec .venv/bin/python mcsd.py "$@"
LAUNCHEOF
    chmod +x /usr/local/bin/mcsd
    echo "Global launcher installed at /usr/local/bin/mcsd"
else
    echo "Cannot write to /usr/local/bin; skipping global launcher installation."
fi

echo ""
echo "=== Build complete ==="
echo "PyInstaller binary: /tmp/pyinstaller_dist/mcsd"
echo "Desktop entry: $HOME/.local/share/applications/mcsd.desktop"
echo "Data directory: $MCSD_HOME"
echo "Model: $MCSD_HOME/models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
echo "Runtime: $MCSD_HOME/runtime/llama-server"
