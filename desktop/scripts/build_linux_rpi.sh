#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
cd "$APP_DIR"

if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
  echo "Falta Tkinter para el Python del sistema. En Debian/Ubuntu instala python3-tk." >&2
  exit 1
fi

ARCH="$(uname -m)"
case "$ARCH" in
  x86_64) NAME="DCNConect-Desktop-Linux-x86_64" ;;
  aarch64|arm64) NAME="DCNConect-Desktop-Linux-ARM64" ;;
  *) echo "Arquitectura no soportada por este script: $ARCH" >&2; exit 1 ;;
esac

python3 -m venv .build-venv
.build-venv/bin/python -m pip install -r requirements.txt pyinstaller==6.14.2 pyinstaller-hooks-contrib==2026.11
.build-venv/bin/python -c 'import tkinter, serial'
.build-venv/bin/python -m PyInstaller --noconfirm --clean --onedir \
  --name "$NAME" --distpath dist --workpath .build/work --specpath .build \
  dcnconect_desktop.py

dist/"$NAME"/"$NAME" --self-test
echo "Build terminado: dist/$NAME/$NAME"
