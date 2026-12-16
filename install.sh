#!/bin/bash
set -e
# Install script for MCSD CLI on WSL Ubuntu 24.04
# Sets up the virtual environment, model, and runtime.

echo "=== MCSD Installer ==="

cd "/mnt/c/Users/sagar/OneDrive/Documents/Default Project/MCSD-CLI"

# Create virtual environment if it doesn't exist
if [ ! -d .venv ]; then
    python3 -m venv .venv
fi
. .venv/bin/activate

# Upgrade pip and install requirements
pip install --upgrade pip
pip install -r requirements-dev.txt

# Create data directory structure
MCSD_HOME="${MCSD_HOME:-$HOME/.local/share/mcsd-assistant}"
mkdir -p "$MCSD_HOME" "$MCSD_HOME/models" "$MCSD_HOME/database" "$MCSD_HOME/knowledge" "$MCSD_HOME/runtime" "$MCSD_HOME/logs" "$MCSD_HOME/originals" "$MCSD_HOME/exports"

# Download Qwen model if not present
MODEL_PATH="$MCSD_HOME/models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
if [ ! -f "$MODEL_PATH" ]; then
    echo "Downloading Qwen2.5-1.5B-Instruct Q4_K_M model..."
    MODEL_URL="https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    curl -L --fail --retry 3 -C - -o "$MODEL_PATH.part" "$MODEL_URL" 2>&1 || {
        echo "Model download failed. Please download manually: $MODEL_URL"
        exit 1
    }
    mv "$MODEL_PATH.part" "$MODEL_PATH"
    echo "Model installed to $MODEL_PATH"
else
    echo "Model already present at $MODEL_PATH"
fi

# Download llama.cpp runtime if not present
RUNTIME_DIR="$MCSD_HOME/runtime"
if [ ! -f "$RUNTIME_DIR/llama-server" ]; then
    echo "Downloading llama.cpp runtime..."
    curl -L --fail --retry 3 -o /tmp/llama-b13361.tar.gz "https://github.com/ggml-org/llama.cpp/releases/download/b13361/llama-b13361-bin-ubuntu-x64.tar.gz" 2>&1 || {
        echo "Runtime download failed"
        exit 1
    }
    mkdir -p "$RUNTIME_DIR"
    tar xzf /tmp/llama-b13361.tar.gz -C "$RUNTIME_DIR"
    chmod +x "$RUNTIME_DIR/llama-server"
    chmod +x "$RUNTIME_DIR/llama-cli"
    echo "llama.cpp runtime installed."
fi

# Copy the original DOCX files if not present
ORIG_DIR="$MCSD_HOME/originals"
ZIP_SOURCE="/mnt/c/Users/sagar/.deepai-code/scratch/MCSD_Lab_1-6_Documents.zip"
if [ ! -f "$ORIG_DIR/MCSD_Lab_1-6_Documents.zip" ]; then
    mkdir -p "$ORIG_DIR"
    cp "$ZIP_SOURCE" "$ORIG_DIR/MCSD_Lab_1-6_Documents.zip"
    echo "Original documents copied to $ORIG_DIR"
fi

# Initialize the database
export MCSD_HOME
export MCSD_CONFIG="$MCSD_HOME/config.json"
. .venv/bin/activate
python3 mcsd.py doctor 2>&1 | tail -10

echo ""
echo "=== Install complete ==="
echo "Data directory: $MCSD_HOME"
echo "Model: $MODEL_PATH"
echo "Runtime: $RUNTIME_DIR/llama-server"
echo "You can now run: mcsd"
