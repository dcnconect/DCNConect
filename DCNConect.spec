# -*- mode: python ; coding: utf-8 -*-
"""Build PyInstaller para DCNConect en Windows."""

from PyInstaller.utils.hooks import collect_submodules

hiddenimports = collect_submodules("serial")

a = Analysis(
    ["dcnconect.py"],
    pathex=["."],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="DCNConect",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon="iconapp.ico" if __import__("os").path.exists("iconapp.ico") else None,
)
