# Delivery Notes

This file previously claimed deliverables (`.deb` on a USB drive, AppImage,
desktop entry, global launcher, bundled model, user data scripts) that were not
actually present or working in the repository. Those claims have been removed.

For accurate setup, usage, build and testing instructions see:

- `README.md` — installation, commands, offline behaviour, building, testing
- `DELIVERY_SUMMARY.md` — scope, build outputs, limitations
- `THIRD_PARTY_NOTICES.md` / `licenses/` — Qwen2.5 (Apache-2.0) and llama.cpp
  (MIT) notices

Quick reference:

```bash
./install.sh          # user-level install into ~/.local/share/mcsd-assistant
./build.sh            # PyInstaller binary + .deb (if dpkg-deb) + optional AppImage
.venv/bin/python -m pytest -q
```
