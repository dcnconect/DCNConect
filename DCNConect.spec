# -*- mode: python ; coding: utf-8 -*-
"""Cross-platform PyInstaller onedir build for DCNConect."""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

project_root = Path(SPECPATH).resolve()
resource_names = (
    "fadal_background.png",
    "Fadal_VMC_4020_Comunicacion_Serial.txt",
    "Manual_del_Usuario.pdf",
)
datas = []
for resource_name in resource_names:
    resource_path = project_root / resource_name
    if not resource_path.is_file():
        raise FileNotFoundError(f"Required application resource not found: {resource_path}")
    # The application resolves these files next to dcnconect.py (__file__).
    datas.append((str(resource_path), "."))

hiddenimports = collect_submodules("serial")
icon_path = project_root / "iconapp.ico"
app_icon = str(icon_path) if sys.platform == "win32" and icon_path.is_file() else None

a = Analysis(
    [str(project_root / "dcnconect.py")],
    pathex=[str(project_root)],
    binaries=[],
    datas=datas,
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
    [],
    exclude_binaries=True,
    name="DCNConect",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=app_icon,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="DCNConect",
)
