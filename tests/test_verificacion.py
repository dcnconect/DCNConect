#!/usr/bin/env python3
"""Pruebas unitarias de verificacion.py.

No abre puertos, no usa pyserial y no conecta hardware. Simula el archivo
original y la lectura posterior obtenida después de una transmisión.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
