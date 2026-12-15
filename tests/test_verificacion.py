#!/usr/bin/env python3
"""Pruebas unitarias de verificacion.py.

No abre puertos, no usa pyserial y no conecta hardware. Simula el archivo
original y la lectura posterior obtenida después de una transmisión.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VERIFY_SCRIPT = PROJECT_ROOT / "verificacion.py"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from verificacion import canonical_bytes, compare_files, fingerprint  # noqa: E402


class TestCanonicalBytes(unittest.TestCase):
    def test_normaliza_crlf_y_cr_a_lf(self):
        self.assertEqual(canonical_bytes(b"A\r\nB\rC\n"), b"A\nB\nC\n")

    def test_conserva_mayusculas_espacios_y_contenido(self):
        data = b"g01  X1  (Comentario)\n"
        self.assertEqual(canonical_bytes(data), data)

    def test_no_agrega_salto_final(self):
        self.assertEqual(canonical_bytes(b"A"), b"A")
        self.assertEqual(canonical_bytes(b"A\n"), b"A\n")

    def test_conserva_bom_espacios_y_salto_terminal(self):
        self.assertEqual(canonical_bytes(b"\xef\xbb\xbf A  \r\n"), b"\xef\xbb\xbf A  \n")
        self.assertNotEqual(canonical_bytes(b"A"), canonical_bytes(b"A\n"))


class TestComparison(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.original = self.root / "original.nc"
        self.readback = self.root / "readback.nc"

    def tearDown(self):
        self.tmp.cleanup()

    def write_pair(self, original: bytes, readback: bytes):
        self.original.write_bytes(original)
        self.readback.write_bytes(readback)

    def test_archivos_identicos_coinciden(self):
        data = b"%\nO1001\nG01 X10.000 F100\nM30\n%\n"
        self.write_pair(data, data)
        result = compare_files(self.original, self.readback)
        self.assertTrue(result.coincide)
        self.assertEqual(result.motivo, "CONTENIDO_COINCIDE")
        self.assertEqual(result.original.sha256_canonico, result.lectura_posterior.sha256_canonico)

    def test_crlf_y_lf_coinciden(self):
        self.write_pair(
            b"%\r\nO1001\r\nG01 X10.000 F100\r\nM30\r\n%\r\n",
            b"%\nO1001\nG01 X10.000 F100\nM30\n%\n",
        )
        result = compare_files(self.original, self.readback)
        self.assertTrue(result.coincide)

    def test_lf_crlf_y_cr_tienen_el_mismo_hash_canonico(self):
        variants = (b"A\nB\n", b"A\r\nB\r\n", b"A\rB\r")
        fingerprints = []
        for index, content in enumerate(variants):
            path = self.root / f"lines-{index}.nc"
            path.write_bytes(content)
            fingerprints.append(fingerprint(path))
        canonical_hash = hashlib.sha256(b"A\nB\n").hexdigest()
        self.assertEqual([item.sha256_canonico for item in fingerprints], [canonical_hash] * 3)
        self.assertEqual([item.lineas for item in fingerprints], [2, 2, 2])
        self.assertEqual([item.size_canonico for item in fingerprints], [4, 4, 4])
        self.assertEqual(fingerprints[0].sha256_original, hashlib.sha256(variants[0]).hexdigest())
        self.assertNotEqual(fingerprints[0].sha256_original, fingerprints[1].sha256_original)

    def test_final_con_y_sin_lf_se_conserva_en_hash_y_conteo(self):
        with_lf = self.root / "with-lf.nc"
        without_lf = self.root / "without-lf.nc"
        with_lf.write_bytes(b"A\n")
        without_lf.write_bytes(b"A")
        with_fp = fingerprint(with_lf)
        without_fp = fingerprint(without_lf)
        self.assertNotEqual(with_fp.sha256_canonico, without_fp.sha256_canonico)
        self.assertEqual(with_fp.lineas, 1)
        self.assertEqual(without_fp.lineas, 1)
        self.assertEqual(with_fp.size_canonico, 2)
        self.assertEqual(without_fp.size_canonico, 1)

    def test_cambio_de_coordenada_no_coincide(self):
        self.write_pair(b"G01 X10.000 F100\n", b"G01 X10.100 F100\n")
        result = compare_files(self.original, self.readback)
        self.assertFalse(result.coincide)
        self.assertEqual(result.motivo, "CONTENIDO_NO_COINCIDE")

    def test_cambio_de_mayusculas_no_coincide(self):
        self.write_pair(b"G01 X10\n", b"g01 X10\n")
        self.assertFalse(compare_files(self.original, self.readback).coincide)

    def test_cambio_de_espacios_no_coincide(self):
        self.write_pair(b"G01 X10 Y20\n", b"G01  X10 Y20\n")
        self.assertFalse(compare_files(self.original, self.readback).coincide)

    def test_archivos_vacios_coinciden(self):
        self.write_pair(b"", b"")
        result = compare_files(self.original, self.readback)
        self.assertTrue(result.coincide)
        self.assertEqual(result.original.lineas, 0)

    def test_archivo_vacio_y_no_vacio_no_coinciden(self):
        self.write_pair(b"", b"\n")
        self.assertFalse(compare_files(self.original, self.readback).coincide)

    def test_fingerprint_conserva_hash_original_y_canonico(self):
        self.original.write_bytes(b"A\r\n")
        result = fingerprint(self.original)
        self.assertNotEqual(result.sha256_original, result.sha256_canonico)
        self.assertEqual(result.size_original, 3)
        self.assertEqual(result.size_canonico, 2)

    def test_normaliza_crlf_que_cruza_limite_de_bloque(self):
        self.original.write_bytes(b"ab\r\ncd\rEF\r")
        expected = b"ab\ncd\nEF\n"
        for block_size in (1, 2, 3, 4):
            with self.subTest(block_size=block_size), patch("verificacion._BLOCK_SIZE", block_size):
                result = fingerprint(self.original)
                self.assertEqual(result.sha256_canonico, hashlib.sha256(expected).hexdigest())
                self.assertEqual(result.size_original, 10)
                self.assertEqual(result.size_canonico, len(expected))
                self.assertEqual(result.lineas, 3)

    def test_lectura_acotada_sin_read_sin_limite(self):
        self.original.write_bytes(b"A\r\nB\rC\n" * 5)
        real_open = Path.open
        read_sizes = []

        class TrackingReader:
            def __init__(self, wrapped):
                self.wrapped = wrapped

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return self.wrapped.__exit__(exc_type, exc, traceback)

            def read(self, size=-1):
                read_sizes.append(size)
                return self.wrapped.read(size)

            def fileno(self):
                return self.wrapped.fileno()

        def tracked_open(path, mode="r", *args, **kwargs):
            return TrackingReader(real_open(path, mode, *args, **kwargs))

        with patch("verificacion._BLOCK_SIZE", 4), patch("verificacion.Path.open", new=tracked_open):
            result = fingerprint(self.original)
        self.assertTrue(read_sizes)
        self.assertTrue(all(size == 4 for size in read_sizes))
        self.assertEqual(result.size_original, len(b"A\r\nB\rC\n" * 5))

    def test_detecta_cambio_del_archivo_durante_lectura(self):
        self.original.write_bytes(b"A" * 32)
        real_open = Path.open

        class MutatingReader:
            def __init__(self, wrapped, path):
                self.wrapped = wrapped
                self.path = path
                self.mutated = False

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return self.wrapped.__exit__(exc_type, exc, traceback)

            def read(self, size=-1):
                data = self.wrapped.read(size)
                if not self.mutated:
                    previous_stat = self.path.stat()
                    with real_open(self.path, "wb") as writer:
                        writer.write(b"B" * 32)
                    os.utime(
                        self.path,
                        ns=(previous_stat.st_atime_ns, previous_stat.st_mtime_ns + 2_000_000_000),
                    )
                    self.mutated = True
                return data

            def fileno(self):
                return self.wrapped.fileno()

        def mutating_open(path, mode="r", *args, **kwargs):
            return MutatingReader(real_open(path, mode, *args, **kwargs), path)

        with patch("verificacion._BLOCK_SIZE", 8), patch("verificacion.Path.open", new=mutating_open):
            with self.assertRaisesRegex(OSError, "cambió durante la lectura"):
                fingerprint(self.original)

    def test_archivo_inexistente_falla(self):
        self.original.write_bytes(b"A\n")
        with self.assertRaises(FileNotFoundError):
            compare_files(self.original, self.root / "no_existe.nc")


class TestCli(unittest.TestCase):
    def test_cli_devuelve_cero_si_verifica(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / "original.nc"
            readback = root / "readback.nc"
            original.write_bytes(b"%\r\nM30\r\n%\r\n")
            readback.write_bytes(b"%\nM30\n%\n")
            proc = subprocess.run(
                [sys.executable, str(VERIFY_SCRIPT), str(original), str(readback), "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0)
            self.assertTrue(json.loads(proc.stdout)["coincide"])

    def test_cli_devuelve_uno_si_no_verifica(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / "original.nc"
            readback = root / "readback.nc"
            original.write_text("G01 X10\n", encoding="ascii")
            readback.write_text("G01 X11\n", encoding="ascii")
            proc = subprocess.run(
                [sys.executable, str(VERIFY_SCRIPT), str(original), str(readback), "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertFalse(json.loads(proc.stdout)["coincide"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
