# Third-Party Notices

The MCSD Offline AI Assistant is MIT-licensed (see `LICENSE`). It downloads
and uses the following third-party components at setup time. Those components
are not bundled in the source repository and remain under their own licenses.

## Qwen2.5-1.5B-Instruct (GGUF: `qwen2.5-1.5b-instruct-q4_k_m.gguf`)

- Copyright: Alibaba Cloud / Qwen team
- License: Apache License 2.0
- Model page: https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct
- GGUF distribution: https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF
- License text: https://www.apache.org/licenses/LICENSE-2.0 (also copied to
  `licenses/Qwen2.5-Apache-2.0.txt`)
- The model file downloaded to `~/.local/share/mcsd-assistant/models/` is
  redistributed unmodified under the terms of the Apache License 2.0.

## llama.cpp (CPU runtime: `llama-server`, `llama-cli`)

- Copyright: The ggml authors and llama.cpp contributors
- License: MIT License
- Project: https://github.com/ggml-org/llama.cpp
- License text copied to `licenses/llama.cpp.LICENSE`. The downloaded release
  archive also includes its own `LICENSE` file in the runtime directory.

## Python dependencies

Installed from PyPI under their respective licenses:

| Package | License |
|---|---|
| `rich` | MIT |
| `python-docx` | MIT |
| `pypdf` | BSD-3-Clause |
| `pytest` (development only) | MIT |
| `pyinstaller` (build only) | GPL-2.0-or-later with bootloader exception |
