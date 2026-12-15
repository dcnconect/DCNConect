import hashlib
import tempfile
import unittest
from pathlib import Path

from transport_utils import SnapshotCancelled, SnapshotChangedError, create_verified_snapshot


class TestVerifiedTransportSnapshot(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_large_source_is_copied_exactly_with_small_chunks(self):
        source = self.root / "large.nc"
        payload = (b"N10 G04 P0.001\r\n" * 120_000) + b"M30\r\n"
        source.write_bytes(payload)
        expected = hashlib.sha256(payload).hexdigest()

        snapshot = create_verified_snapshot(
            source, expected, self.root / "spool", chunk_size=97_531
        )

        self.assertEqual(snapshot.read_bytes(), payload)
        self.assertEqual(snapshot.parent, self.root / "spool")
        self.assertEqual(hashlib.sha256(snapshot.read_bytes()).hexdigest(), expected)

    def test_rejects_changed_content_and_removes_temporary_file(self):
        source = self.root / "changed.nc"
        source.write_bytes(b"reviewed version")

        with self.assertRaises(SnapshotChangedError):
            create_verified_snapshot(source, "0" * 64, self.root / "spool", chunk_size=4)

        self.assertEqual(list((self.root / "spool").iterdir()), [])

    def test_cancellation_removes_partial_snapshot(self):
        source = self.root / "large.nc"
        source.write_bytes(b"x" * 100_000)
        checks = iter((False, True))

        with self.assertRaises(SnapshotCancelled):
            create_verified_snapshot(
                source,
                hashlib.sha256(source.read_bytes()).hexdigest(),
                self.root / "spool",
                cancel_check=lambda: next(checks),
                chunk_size=10,
            )

        self.assertEqual(list((self.root / "spool").iterdir()), [])

    def test_invalid_chunk_size_is_rejected(self):
        source = self.root / "small.nc"
        source.write_bytes(b"x")
        with self.assertRaises(ValueError):
            create_verified_snapshot(source, "0" * 64, self.root, chunk_size=0)


if __name__ == "__main__":
    unittest.main()
