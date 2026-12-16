# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the MCSD CLI.

Bundles the SQLite schema and the shipped default configuration next to the
frozen executable.  Without database/schema.sql the frozen app cannot create
its database and exits on startup.
"""
import os

project_root = SPECPATH

a = Analysis(
    ["mcsd.py"],
    pathex=[project_root],
    binaries=[],
    datas=[
        (os.path.join(project_root, "database", "schema.sql"), "database"),
        (os.path.join(project_root, "config.json"), "."),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="mcsd",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="mcsd",
)
