#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PYTHON_VERSION="3.12.3"
BUILD_ROOT="$ROOT/build/linux"
BUNDLE_PATH="$ROOT/dist/DCNConect"
VENV_PATH="$ROOT/.build/venv-linux"

if [[ "${1:-}" == "--clean-build" ]]; then
    # Only remove this script's isolated work directory and its own named bundle.
    rm -rf -- "$BUILD_ROOT" "$BUNDLE_PATH"
elif [[ -e "$BUNDLE_PATH" ]]; then
    echo "Ya existe $BUNDLE_PATH. Muévelo o usa --clean-build para reemplazar solo el bundle de DCNConect." >&2
    exit 2
elif [[ $# -gt 0 ]]; then
    echo "Uso: $0 [--clean-build]" >&2
    exit 2
fi

PYTHON_BIN="${PYTHON_BIN:-python3.12}"
command -v "$PYTHON_BIN" >/dev/null 2>&1 || {
    echo "No se encontró $PYTHON_BIN; se requiere Python $PYTHON_VERSION." >&2
    exit 2
}
ACTUAL_VERSION="$("$PYTHON_BIN" -c 'import platform; print(platform.python_version())')"
if [[ "$ACTUAL_VERSION" != "$PYTHON_VERSION" ]]; then
    echo "Se requiere Python $PYTHON_VERSION; se encontró $ACTUAL_VERSION." >&2
    exit 2
fi

if [[ ! -x "$VENV_PATH/bin/python" ]]; then
    mkdir -p "$(dirname "$VENV_PATH")"
    "$PYTHON_BIN" -m venv "$VENV_PATH"
fi
PYTHON="$VENV_PATH/bin/python"

printf '[1/5] Instalando pyserial==3.5 y pyinstaller==6.11.1...\n'
"$PYTHON" -m pip install 'pyserial==3.5' 'pyinstaller==6.11.1'
printf '[2/5] Ejecutando pruebas unitarias offline y comprobación de sintaxis...\n'
"$PYTHON" -m py_compile dcnconect.py verificacion.py
"$PYTHON" -m unittest discover -s tests -v
printf '[3/5] Construyendo DCNConect en modo onedir...\n'
mkdir -p "$ROOT/dist" "$BUILD_ROOT"
"$PYTHON" -m PyInstaller --clean --noconfirm \
    --distpath "$ROOT/dist" --workpath "$BUILD_ROOT" DCNConect.spec
printf '[4/5] Comprobando ejecutable y recursos empaquetados...\n'
[[ -x "$BUNDLE_PATH/DCNConect" ]] || { echo "No se generó $BUNDLE_PATH/DCNConect" >&2; exit 1; }
for resource in \
    fadal_background.png \
    Fadal_VMC_4020_Comunicacion_Serial.txt \
    Manual_del_Usuario.pdf; do
    [[ -f "$BUNDLE_PATH/_internal/$resource" ]] || {
        echo "Falta el recurso empaquetado: $resource" >&2
        exit 1
    }
done

printf '[5/5] Build finalizado. Bundle: %s\n' "$BUNDLE_PATH"
echo 'Compilación validada sin hardware; esto no demuestra soporte ni funcionamiento con hardware real.'
