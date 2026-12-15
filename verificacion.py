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
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


_BLOCK_SIZE = 1024 * 1024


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


def _stat_signature(stat_result) -> tuple[int, int, int, int, int]:
    """Metadatos que permiten detectar cambios ordinarios durante la lectura."""
    return (
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_size,
        stat_result.st_mtime_ns,
        stat_result.st_ctime_ns,
    )


def _update_canonical(
    data: bytes,
    digest,
    *,
    size: int,
    newline_count: int,
    last_byte: int | None,
) -> tuple[int, int, int | None]:
    if not data:
        return size, newline_count, last_byte
    digest.update(data)
    size += len(data)
    newline_count += data.count(b"\n")
    last_byte = data[-1]
    return size, newline_count, last_byte


def fingerprint(path: str | Path) -> FileFingerprint:
    """Calcula hashes y métricas en bloques, sin cargar el archivo completo.

    Se conserva un único byte de estado entre bloques para que una pareja CRLF
    dividida por el límite de lectura se normalice como una sola LF. Los
    metadatos del descriptor y de la ruta se comparan por separado para evitar
    diferencias entre las APIs de fstat y stat en Windows.
    """
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"No existe un archivo regular: {file_path}")
    path_before = _stat_signature(file_path.stat())

    raw_digest = hashlib.sha256()
    canonical_digest = hashlib.sha256()
    original_size = 0
    canonical_size = 0
    newline_count = 0
    last_canonical_byte: int | None = None
    pending_cr = False

    with file_path.open("rb") as stream:
        before = _stat_signature(os.fstat(stream.fileno()))
        if before[2] != path_before[2]:
            raise OSError(f"El archivo cambió durante la lectura: {file_path}")
        while True:
            block = stream.read(_BLOCK_SIZE)
            if not block:
                break
            raw_digest.update(block)
            original_size += len(block)

            if pending_cr:
                if block.startswith(b"\n"):
                    block = b"\n" + block[1:]
                else:
                    block = b"\n" + block
                pending_cr = False

            if block.endswith(b"\r"):
                pending_cr = True
                block = block[:-1]
            canonical_block = block.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            canonical_size, newline_count, last_canonical_byte = _update_canonical(
                canonical_block,
                canonical_digest,
                size=canonical_size,
                newline_count=newline_count,
                last_byte=last_canonical_byte,
            )

        if pending_cr:
            canonical_size, newline_count, last_canonical_byte = _update_canonical(
                b"\n",
                canonical_digest,
                size=canonical_size,
                newline_count=newline_count,
                last_byte=last_canonical_byte,
            )

        after = _stat_signature(os.fstat(stream.fileno()))

    # También detecta reemplazos del archivo mientras el descriptor seguía
    # apuntando al inode anterior. La comparación de metadatos no puede excluir
    # cambios que restauren deliberadamente todos los metadatos observables.
    path_after = _stat_signature(file_path.stat())
    if before != after or path_before != path_after or original_size != before[2]:
        raise OSError(f"El archivo cambió durante la lectura: {file_path}")

    lineas = 0 if canonical_size == 0 else newline_count + (last_canonical_byte != ord("\n"))
    return FileFingerprint(
        path=str(file_path.resolve()),
        size_original=original_size,
        size_canonico=canonical_size,
        sha256_original=raw_digest.hexdigest(),
        sha256_canonico=canonical_digest.hexdigest(),
        lineas=lineas,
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
