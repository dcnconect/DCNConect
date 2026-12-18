import importlib.util
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP_PATH = Path(__file__).resolve().parents[2] / "desktop" / "dcnconect_desktop.py"
SPEC = importlib.util.spec_from_file_location("dcnconect_desktop", APP_PATH)
app = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = app
SPEC.loader.exec_module(app)


class FakeConsole:
    def __init__(self):
        self.events = []

    def say(self, text):
        self.events.append(("log", text))

    def machine(self, text):
        self.events.append(("rx", text))

    def progress(self, *args):
        self.events.append(("progress", args))

    def end_progress(self):
        self.events.append(("progress_end",))


class FakeSerial:
    def __init__(self, incoming=b"", writes=None):
        self.incoming = bytearray(incoming)
        self.write_results = list(writes or [])
        self.written = bytearray()
        self.closed = False
        self.link = None
        self.inject_xoff_after_first_write = False
        self._injected_xoff = False
        self.block_read_until_closed = False

    def read(self, _size):
        if self.block_read_until_closed:
            while not self.closed:
                time.sleep(0.002)
            return b""
        if self.incoming:
            value = bytes(self.incoming)
            self.incoming.clear()
            return value
        time.sleep(0.002)
        return b""

    def write(self, data):
        result = self.write_results.pop(0) if self.write_results else len(data)
        if isinstance(result, Exception):
            raise result
        count = min(result, len(data))
        self.written.extend(data[:count])
        if self.inject_xoff_after_first_write and not self._injected_xoff:
            self._injected_xoff = True
            self.incoming.extend([app.XOFF])
            deadline = time.monotonic() + 1
            while self.link is not None and not self.link.xoff and time.monotonic() < deadline:
                time.sleep(0.001)
        return result

    def flush(self):
        pass

    def close(self):
        self.closed = True


class SendLink:
    def __init__(self, ser):
        self.ser = ser
        self.tx_bytes = 0
        self.rx_bytes = 0
        self.stopped = False
        self.stop_reason = ""
        self.logs = []

    def wait_xon(self, _timeout):
        return True

    def wait_ready(self, _timeout=None):
        return not self.stopped

    def sleep(self, _seconds, _timeout=None):
        return not self.stopped

    def log(self, kind, text):
        self.logs.append((kind, text))

    def request_stop(self, reason):
        self.stopped = True
        self.stop_reason = reason


def valid_config(**overrides):
    data = {
        "baud": 9600,
        "bytesize": 7,
        "parity": "E",
        "stopbits": 1.0,
        "flow": "xonxoff",
        "block_lines": 1,
        "block_delay": 10,
        "xon_timeout": 1.0,
    }
    data.update(overrides)
    return data


def make_program(directory, name="JOB.nc", content=b"%\nO1\nM30\n%\n", config=None):
    path = directory / name
    path.write_bytes(content)
    program = app.load_program(path, keep_empty=False, config=config or valid_config())
    program.blocks, program.total_chars = app.build_blocks(program.lines, "\r\n", 1)
    return path, program


class LinkTests(unittest.TestCase):
    def test_ui_event_queue_drops_oldest_when_bounded_queue_is_full(self):
        events = queue.Queue(maxsize=1)
        console = app.UiConsole(events)
        console.say("anterior")
        console.machine("reciente")
        self.assertEqual(events.qsize(), 1)
        self.assertEqual(events.get_nowait(), ("rx", "reciente"))

    def test_close_releases_reader_blocked_in_serial_read(self):
        console = FakeConsole()
        ser = FakeSerial()
        ser.block_read_until_closed = True
        link = app.Link(ser, console, None)
        link.start()
        deadline = time.monotonic() + 1
        while link._reader.ident is None and time.monotonic() < deadline:
            time.sleep(0.002)
        link.close()
        self.assertTrue(ser.closed)
        self.assertFalse(link._reader.is_alive())

    def test_xon_timeout_zero_fails_closed(self):
        console = FakeConsole()
        link = app.Link(FakeSerial(), console, None)
        self.assertFalse(link.wait_xon(0))
        self.assertFalse(link.wait_xon(0.01))
        self.assertTrue(any("bloqueado" in event[1].lower() for event in console.events if event[0] == "log"))
        link.close()

    def test_xoff_and_xon_are_processed_by_manual_reader(self):
        console = FakeConsole()
        ser = FakeSerial(bytes([app.XOFF]))
        link = app.Link(ser, console, None)
        link.start()
        deadline = time.monotonic() + 1
        while not link.xoff and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(link.xoff)
        finished = threading.Event()
        waiter = threading.Thread(target=lambda: (link.wait_ready(), finished.set()))
        waiter.start()
        self.assertFalse(finished.wait(0.03), "wait_ready no debió pasar mientras había XOFF")
        ser.incoming.extend([app.XON])
        self.assertTrue(finished.wait(1))
        waiter.join(timeout=1)
        self.assertTrue(link.saw_xon)
        self.assertFalse(link.xoff)
        self.assertGreaterEqual(link.rx_bytes, 2)
        link.close()

    def test_xoff_during_write_stops_at_byte_boundary_until_xon(self):
        console = FakeConsole()
        ser = FakeSerial(incoming=bytes([app.XON]))
        ser.inject_xoff_after_first_write = True
        link = app.Link(ser, console, None)
        ser.link = link
        link.start()
        program = app.Program("JOB.nc", ["ABCD"], ["ABCD\r\n"], 6, [])
        result = []
        worker = threading.Thread(
            target=lambda: result.append(app.send_program(link, program, valid_config(), console)))
        worker.start()
        deadline = time.monotonic() + 1
        while not link.xoff and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(link.xoff, "el lector debió procesar XOFF durante la escritura")
        time.sleep(0.04)
        self.assertEqual(bytes(ser.written), b"A", "no deben salir más bytes mientras XOFF esté activo")
        ser.incoming.extend([app.XON])
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result, ["complete"])
        self.assertEqual(bytes(ser.written), b"ABCD\r\n")
        link.close()

    def test_xoff_wait_times_out_and_marks_transfer_error(self):
        console = FakeConsole()
        link = app.Link(FakeSerial(), console, None)
        link.xoff = True
        self.assertFalse(link.wait_ready(0.01))
        self.assertTrue(link.stopped)
        self.assertIn("timeout", link.stop_reason)
        link.close()


class FileIdentityAndPreflightTests(unittest.TestCase):
    def test_tx_sha256_matches_exact_normalized_wire_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, program = make_program(Path(tmp), content=b"%\nO1\nM30\n%\n")
            blocks, _ = app.build_blocks(program.lines, app.EOLS["crlf"], 1)
            expected = app.hashlib.sha256("".join(blocks).encode("ascii")).hexdigest()
            self.assertEqual(app.transmitted_sha256(blocks), expected)
            self.assertNotEqual(program.sha256, expected)

    def test_same_basename_different_path_is_not_same_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first_dir, second_dir = root / "one", root / "two"
            first_dir.mkdir()
            second_dir.mkdir()
            config = valid_config()
            _, program = make_program(first_dir, config=config)
            second_dir.joinpath("JOB.nc").write_bytes(b"%\nO2\nM30\n%\n")
            self.assertFalse(app.analysis_is_current(program, second_dir / "JOB.nc", config))
            self.assertTrue(app.analysis_is_current(program, first_dir / "JOB.nc", config))

    def test_changed_hash_or_configuration_requires_reanalysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, program = make_program(Path(tmp))
            path.write_bytes(b"%\nO1\nM02\n%\n")
            self.assertFalse(app.analysis_is_current(program, path, valid_config()))
            path.write_bytes(b"%\nO1\nM30\n%\n")
            self.assertFalse(app.analysis_is_current(program, path, valid_config(baud=19200)))

    def test_comments_do_not_count_as_m30(self):
        comment_only = app.fadal_rules(["%", "O1", "(M30)", "; M30", "%"])
        self.assertFalse(comment_only[3][0])
        code_with_comment = app.fadal_rules(["%", "O1", "M30 (comentario)", "%"])
        self.assertTrue(code_with_comment[3][0])

    def test_non_ascii_and_overlong_lines_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            non_ascii = root / "nonascii.nc"
            non_ascii.write_bytes(b"%\nO1\n(commento \xff)\nM30\n%\n")
            with self.assertRaisesRegex(ValueError, "no ASCII"):
                app.load_program(non_ascii, keep_empty=False)
            for control_byte in (app.XON, app.XOFF, 0x09, 0x00):
                control_file = root / f"control-{control_byte:02x}.nc"
                control_file.write_bytes(b"%\nO1\nG1 X1 " + bytes([control_byte]) + b"\nM30\n%\n")
                with self.assertRaisesRegex(ValueError, "carácter de control"):
                    app.load_program(control_file, keep_empty=False)
            long_line = root / "long.nc"
            long_line.write_text("%\nO1\n" + "G" * 256 + "\nM30\n%\n", encoding="ascii")
            with self.assertRaisesRegex(ValueError, "255 caracteres"):
                app.load_program(long_line, keep_empty=False)
            spaces = root / "spaces.nc"
            spaces.write_text("%\nO1\n" + " " * 256 + "\nM30\n%\n", encoding="ascii")
            with self.assertRaisesRegex(ValueError, "255 caracteres"):
                app.load_program(spaces, keep_empty=False)

    def test_program_size_and_line_count_limits_are_enforced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            oversized = root / "oversized.nc"
            with oversized.open("wb") as handle:
                handle.truncate(app.MAX_PROGRAM_BYTES + 1)
            with self.assertRaisesRegex(ValueError, "16 MiB"):
                app.load_program(oversized, keep_empty=False)
            too_many_lines = root / "too-many-lines.nc"
            too_many_lines.write_bytes(b"\n" * (app.MAX_PROGRAM_LINES + 1))
            with self.assertRaisesRegex(ValueError, "250,000 líneas"):
                app.load_program(too_many_lines, keep_empty=False)


class SerialWriteAndStatusTests(unittest.TestCase):
    def test_write_all_handles_short_writes_and_zero(self):
        ser = FakeSerial(writes=[2, 1])
        self.assertEqual(app.write_all(ser, b"ABC"), 3)
        self.assertEqual(bytes(ser.written), b"ABC")
        with self.assertRaisesRegex(OSError, "no avanzó") as raised:
            app.write_all(FakeSerial(writes=[2, 0]), b"ABCD")
        self.assertEqual(raised.exception.sent, 2)
        boom = OSError("desconexión")
        with self.assertRaisesRegex(OSError, "desconexión") as raised_error:
            app.write_all(FakeSerial(writes=[2, boom]), b"ABCD")
        self.assertEqual(raised_error.exception.sent, 2)

    def test_only_supported_88hs_serial_profile_is_accepted(self):
        app.validate_serial_profile(38400, 7, "E", 1.0, "xonxoff")
        for bad in ((57600, 7, "E", 1.0, "xonxoff"),
                    (9600, 8, "N", 1.0, "xonxoff"),
                    (9600, 7, "E", 1.0, "rtscts")):
            with self.assertRaises(ValueError):
                app.validate_serial_profile(*bad)

    def test_send_result_is_complete_only_after_full_local_write(self):
        console = FakeConsole()
        ser = FakeSerial(writes=[1, 1, 1, 1])
        link = SendLink(ser)
        program = app.Program("JOB.nc", ["O1"], ["O1\r\n"], 4, [])
        result = app.send_program(link, program, valid_config(), console)
        self.assertEqual(result, "complete")
        self.assertEqual(link.tx_bytes, 4)
        messages = [event[1] for event in console.events if event[0] == "log"]
        self.assertTrue(any("escritura local completa" in message.lower() for message in messages))
        self.assertTrue(any("no se confirma recepción" in message.lower() for message in messages))
        self.assertFalse(any("Fin del envio" in message for message in messages))

    def test_send_result_reports_write_error_and_partial_bytes(self):
        console = FakeConsole()
        link = SendLink(FakeSerial(writes=[1, 0]))
        program = app.Program("JOB.nc", ["O1"], ["O1\r\n"], 4, [])
        result = app.send_program(link, program, valid_config(), console)
        self.assertEqual(result, "error")
        self.assertEqual(link.tx_bytes, 1)
        self.assertTrue(any("Error de escritura" in event[1] for event in console.events if event[0] == "log"))

    def test_final_status_distinguishes_complete_error_and_stopped(self):
        self.assertIn("Completo (escritura local)", app.outcome_status("complete", "send.log"))
        self.assertIn("Error", app.outcome_status("error", "send.log"))
        self.assertIn("Detenido", app.outcome_status("stopped", "send.log"))
        self.assertNotIn("Listo", app.outcome_status("error", "send.log"))

    def test_xon_timeout_produces_error_without_transmitting(self):
        console = FakeConsole()
        ser = FakeSerial()
        link = app.Link(ser, console, None)
        program = app.Program("JOB.nc", ["O1"], ["O1\r\n"], 4, [])
        result = app.send_program(link, program, valid_config(xon_timeout=0.01), console)
        self.assertEqual(result, "error")
        self.assertEqual(bytes(ser.written), b"")
        link.close()

    def test_open_serial_disables_driver_xonxoff(self):
        captured = {}

        def factory(**kwargs):
            captured.update(kwargs)
            return FakeSerial()

        fake_module = SimpleNamespace(Serial=factory)
        with patch.object(app, "serial", fake_module):
            app.open_serial("FAKE", 9600, 7, "E", 1.0, "xonxoff")
        self.assertFalse(captured["xonxoff"])
        self.assertFalse(captured["rtscts"])


class ConfigTests(unittest.TestCase):
    def test_config_is_written_atomically_without_fixed_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_dir = root / "config"
            paths = app.AppPaths(root, root, root, cfg_dir, cfg_dir / "config.json",
                                 root / "send.log", root / "monitor.log")
            app.save_config(paths, {"baud": 9600, "text": "á"})
            self.assertEqual(app.load_config(paths), {"baud": 9600, "text": "á"})
            self.assertFalse((cfg_dir / "config.tmp").exists())
            self.assertEqual(list(cfg_dir.iterdir()), [paths.config_file])


class SelfTestTests(unittest.TestCase):
    def test_self_test_succeeds_without_stdout_for_windowed_builds(self):
        fake_serial_module = SimpleNamespace(Serial=FakeSerial)
        with patch.object(app, "serial", fake_serial_module), patch.object(app.sys, "stdout", None):
            self.assertEqual(app.self_test(), 0)


if __name__ == "__main__":
    unittest.main()
