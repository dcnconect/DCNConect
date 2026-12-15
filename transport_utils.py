"""Herramientas seguras y acotadas en memoria para preparar transferencias."""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Callable


class SnapshotChangedError(RuntimeError):
    """El archivo actual ya no coincide con el que se revisó en pantalla."""


class SnapshotCancelled(InterruptedError):
    """La preparación fue cancelada antes de abrir el puerto serial."""


def create_verified_snapshot(
    source: str | os.PathLike[str],
    expected_sha256: str,
    destination_dir: str | os.PathLike[str],
    *,
    cancel_check: Callable[[], bool] | None = None,
    chunk_size: int = 1024 * 1024,
) -> Path:
    """Copia una fuente en bloques a un temporal y verifica su SHA-256.

    La función nunca carga el programa completo en memoria. Si la fuente cambió,
    la copia falló o se pidió cancelación, elimina el temporal y propaga el error.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size debe ser mayor que cero")

    destination = Path(destination_dir)
    destination.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix="dcnconect-transport-", suffix=".nc", dir=destination)
    temporary_path = Path(temporary_name)
    digest = hashlib.sha256()

    try:
        with os.fdopen(fd, "wb") as snapshot_stream:
            with open(source, "rb") as source_stream:
                while True:
                    if cancel_check and cancel_check():
                        raise SnapshotCancelled("Preparación cancelada por el operador.")
                    block = source_stream.read(chunk_size)
                    if not block:
                        break
                    snapshot_stream.write(block)
                    digest.update(block)
            snapshot_stream.flush()
            os.fsync(snapshot_stream.fileno())

        if cancel_check and cancel_check():
            raise SnapshotCancelled("Preparación cancelada por el operador.")
        actual_sha256 = digest.hexdigest()
        if actual_sha256.lower() != expected_sha256.lower():
            raise SnapshotChangedError(
                "El contenido cambió desde la revisión. Vuelve a seleccionar y revisar el archivo."
            )
        return temporary_path
    except Exception:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
