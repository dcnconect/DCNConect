import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import dcnconect
from dcnconect import App, parse_memory_limit_kb


class Value:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


class Button:
    def __init__(self):
        self.state = None

    def configure(self, **kwargs):
        self.state = kwargs.get("state", self.state)

    def start_blink(self):
        pass

    def stop_blink(self):
        pass


class Label:
    def __init__(self):
        self.values = []

    def config(self, **kwargs):
        self.values.append(kwargs)

    configure = config


class TestMemoryLimitValidation(unittest.TestCase):
    def test_unreported_limit_is_optional_and_positive_finite_value_is_bytes(self):
        self.assertIsNone(parse_memory_limit_kb("  "))
        self.assertEqual(parse_memory_limit_kb("1.5"), 1536)

    def test_non_finite_zero_negative_and_non_numeric_limits_are_rejected(self):
        for value in ("nan", "NaN", "inf", "-inf", "0", "-0.1", "abc"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_memory_limit_kb(value)

    def test_invalid_limit_blocks_ta_before_any_serial_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            program = Path(tmp) / "part.nc"
            program.write_bytes(b"%\nO1\nM30\n%\n")
            app = SimpleNamespace(
                sending=False,
                file=program,
                hardware_ack=Value(True),
                send_ack=Value(True),
                review_valid=True,
                reviewed_raw_sha256="reviewed",
                protocol=Value("TA · programa almacenado"),
                memory_kb=Value("Infinity"),
                validate_serial_configuration=lambda: ({"protocol": "TA", "supported": True}, 8, []),
            )
            with patch.object(dcnconect.messagebox, "showerror") as showerror:
                App.start_send(app)
            showerror.assert_called_once()
            self.assertFalse(app.sending)


class TestHardwareAcknowledgement(unittest.TestCase):
    def test_unchecking_hardware_ack_disables_send_button(self):
        app = SimpleNamespace(
            hardware_ack=Value(False),
            send_ack=Value(True),
            next_mode=Button(),
            next_file=Button(),
            next_review=Button(),
            choose_btn=Button(),
            send_btn=Button(),
            file=Path("program.nc"),
            review_valid=True,
            protocol=Value("TA · programa almacenado"),
            port=Value("COM3"),
            sending=False,
            phase=4,
        )
        app.selected_serial_profile = lambda: {"supported": True}
        app.set_button = lambda button, enabled: Button.configure(button, state="normal" if enabled else "disabled")
        app.phase_for = lambda _button: 0

        App.update_next(app)

        self.assertEqual(app.send_btn.state, "disabled")

    def test_unchecking_hardware_ack_prevents_start_send(self):
        app = SimpleNamespace(
            sending=False,
            file=Path("program.nc"),
            hardware_ack=Value(False),
            send_ack=Value(True),
        )
        App.start_send(app)
        self.assertFalse(app.sending)


class TestRestrictedFilePaths(unittest.TestCase):
    def test_dotdot_stays_inside_root_and_external_symlinks_are_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "approved"
            child = root / "nested"
            outside = base / "outside"
            child.mkdir(parents=True)
            outside.mkdir()
            external_program = outside / "escape.nc"
            external_program.write_text("%\nO1\nM30\n%\n", encoding="ascii")
            link = root / "escape.nc"
            try:
                link.symlink_to(external_program)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlinks unavailable: {exc}")

            roots = [root.resolve()]
            self.assertEqual(App._resolve_restricted_path(child / "..", roots), root.resolve())
            self.assertIsNone(App._resolve_restricted_path(link, roots))
            self.assertIsNone(App._resolve_restricted_path(outside / "escape.nc", roots))
            self.assertIsNone(App._restricted_parent(root, roots))
            self.assertEqual(App._restricted_parent(child, roots), root.resolve())


class TestReadbackKeepsImmutableReference(unittest.TestCase):
    def test_invalid_mismatch_and_match_attempts_keep_same_transmitted_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            snapshot = folder / "transmitted.snapshot"
            snapshot_bytes = b"%\nO1\nM30\n%\n"
            snapshot.write_bytes(snapshot_bytes)
            original = folder / "source.nc"
            original.write_bytes(b"%\nO2\nM30\n%\n")
            invalid = folder / "invalid.nc"
            invalid.write_bytes(bytes([0xFF]))
            mismatch = folder / "mismatch.nc"
            mismatch.write_bytes(b"%\nO3\nM30\n%\n")
            match = folder / "match.nc"
            match.write_bytes(snapshot_bytes)

            app = SimpleNamespace(
                verify_ack=Value(True),
                transmitted_snapshot=snapshot,
                file=original,
                verify_result=Label(),
                verify_info=Label(),
                verify_hashes=Label(),
                audit=lambda *_args, **_kwargs: None,
            )
            selected = {"path": invalid}
            app.choose_restricted_file = lambda _title: selected["path"]

            App.choose_readback(app)
            self.assertEqual(snapshot.read_bytes(), snapshot_bytes)
            self.assertIs(app.transmitted_snapshot, snapshot)
            self.assertIn("INVÁLIDA", app.verify_result.values[-1]["text"])

            selected["path"] = mismatch
            App.choose_readback(app)
            self.assertEqual(snapshot.read_bytes(), snapshot_bytes)
            self.assertIs(app.transmitted_snapshot, snapshot)
            self.assertIn("NO COINCIDE", app.verify_result.values[-1]["text"])

            selected["path"] = match
            App.choose_readback(app)
            self.assertEqual(snapshot.read_bytes(), snapshot_bytes)
            self.assertIs(app.transmitted_snapshot, snapshot)
            self.assertIn("VERIFICADO", app.verify_result.values[-1]["text"])


class TestManualPdfOpener(unittest.TestCase):
    def test_uses_platform_default_pdf_opener(self):
        app = SimpleNamespace(root=None)
        with patch.object(dcnconect.sys, "platform", "win32"), patch.object(
            dcnconect.os, "startfile", create=True
        ) as startfile:
            App.show_manual_pdf(app)
            startfile.assert_called_once_with(str(Path(dcnconect.__file__).with_name("Manual_del_Usuario.pdf")))

        with patch.object(dcnconect.sys, "platform", "linux"), patch.object(
            dcnconect.subprocess, "Popen"
        ) as popen:
            App.show_manual_pdf(app)
            self.assertEqual(popen.call_args.args[0][0], "xdg-open")


if __name__ == "__main__":
    unittest.main()
