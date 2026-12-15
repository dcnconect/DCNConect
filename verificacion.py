#!/usr/bin/env python3
"""Hash canónico y comparación de programas CNC.

La canonicalización es deliberadamente conservadora:
- normaliza CRLF y CR a LF;
- conserva mayúsculas, minúsculas, espacios, comentarios y caracteres;
- no agrega ni elimina una línea final;
- no modifica ninguno de los archivos de entrada.

Esto permite ignorar únicamente diferencias de terminadores de línea entre
sistemas sin ocultar transformaciones de contenido.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class FileFingerprint:
    path: str
    size_original: int
    size_canonico: int
    sha256_original: str
    sha256_canonico: str
    lineas: int


@dataclass(frozen=True)
class ComparisonResult:
    coincide: bool
    motivo: str
    original: FileFingerprint
    lectura_posterior: FileFingerprint


def read_bytes(path: str | Path) -> bytes:
    """Lee el archivo sin alterarlo y produce errores claros."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"No existe un archivo regular: {file_path}")
    return file_path.read_bytes()


def canonical_bytes(data: bytes) -> bytes:
    """Normaliza solo los finales de línea.

    Orden de sustitución importante: primero CRLF, después CR aislado.
    No se elimina BOM, espacios, líneas vacías ni el salto final.
    """
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def line_count(canonical: bytes) -> int:
    """Cuenta líneas de forma estable, incluyendo una última línea sin LF."""
    if not canonical:
        return 0
    return canonical.count(b"\n") + (0 if canonical.endswith(b"\n") else 1)


def fingerprint(path: str | Path) -> FileFingerprint:
    original = read_bytes(path)
    canonical = canonical_bytes(original)
    return FileFingerprint(
        path=str(Path(path).resolve()),
        size_original=len(original),
        size_canonico=len(canonical),
        sha256_original=sha256(original),
        sha256_canonico=sha256(canonical),
        lineas=line_count(canonical),
    )


def compare_files(original_path: str | Path, readback_path: str | Path) -> ComparisonResult:
    """Compara un original contra una lectura posterior.

    La coincidencia usa el SHA-256 canónico, no el tamaño ni el hash del
    transporte. Si ambos archivos solo difieren en CRLF/LF, coinciden.
    """
    original = fingerprint(original_path)
    readback = fingerprint(readback_path)

    if original.sha256_canonico == readback.sha256_canonico:
        return ComparisonResult(True, "CONTENIDO_COINCIDE", original, readback)

    return ComparisonResult(False, "CONTENIDO_NO_COINCIDE", original, readback)


def result_as_dict(result: ComparisonResult) -> dict:
    data = asdict(result)
    data["recomendacion"] = (
        "PROGRAMA_VERIFICADO"
        if result.coincide
        else "NO_EJECUTAR_Y_REVISAR_LECTURA_POSTERIOR"
    )
    return data


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compara un archivo CNC original con su lectura posterior."
    )
    parser.add_argument("original", help="archivo original enviado")
    parser.add_argument("lectura", help="archivo leído posteriormente desde el control")
    parser.add_argument("--json", action="store_true", help="imprimir resultado como JSON")
    args = parser.parse_args()

    try:
        result = compare_files(args.original, args.lectura)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result_as_dict(result), ensure_ascii=False, indent=2))
    else:
        print("RESULTADO:", "PROGRAMA VERIFICADO" if result.coincide else "NO COINCIDE · NO EJECUTAR")
        print("Motivo:", result.motivo)
        print("Hash canónico original:        ", result.original.sha256_canonico)
        print("Hash canónico lectura posterior:", result.lectura_posterior.sha256_canonico)
        print("Líneas original / lectura:      ", result.original.lineas, "/", result.lectura_posterior.lineas)

    return 0 if result.coincide else 1


if __name__ == "__main__":
    raise SystemExit(main())
