# -*- mode: python ; coding: utf-8 -*-

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata


ROOT = Path.cwd()
SRC = ROOT / "src"
APP_VERSION = os.environ.get("APP_VERSION", "0.2.1")

datas = collect_data_files("customtkinter")
datas += collect_data_files("tkinterdnd2")
# The updater reads the versions of biometeo and its dependencies at runtime.
datas += copy_metadata("biometeo", recursive=True)
datas += [
    (
        str(SRC / "biometeo_frontend" / "assets" / "icon.png"),
        "biometeo_frontend/assets",
    )
]
binaries = collect_dynamic_libs("tkinterdnd2")

a = Analysis(
    [str(SRC / "biometeo_frontend" / "main.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        "tkinterdnd2",
        "customtkinter",
        "pandas",
        "biometeo",
        *collect_submodules("biometeo"),
    ],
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
    a.binaries,
    a.datas,
    [],
    name="Biometeo Frontend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=str(ROOT / "icon.ico"),
)
