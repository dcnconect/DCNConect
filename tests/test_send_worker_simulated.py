import hashlib
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import dcnconect
from dcnconect import App


class FakePort:
    def __init__(self, *_args, short_write=False, block_write=False, **_kwargs):
        self.incoming = [bytes([dcnconect.XON])]
        self.writes = []
        self.closed = False
        self.write_timeout = _kwargs.get("write_timeout")
        self.short_write = short_write
        self.block_write = block_write
        self.write_started = threading.Event()
        self.closed_event = threading.Event()

    def read(self, _size=1):
        if self.incoming:
            return self.incoming.pop(0)
        if self.closed:
            return b""
        time.sleep(0.001)
        return b""

    def write(self, data):
        self.write_started.set()
        if self.block_write:
            self.closed_event.wait(2)
            return 0
        if self.short_write:
            accepted = max(0, len(data) - 1)
            self.writes.append(bytes(data[:accepted]))
            return accepted
        self.writes.append(bytes(data))
        return len(data)

    def flush(self):
        return None

    def close(self):
        self.closed = True
        self.closed_event.set()


class FakeProgress:
    def __init__(self):
        self.values = []

    def configure(self, **kwargs):
        self.values.append(kwargs)


class FakeLabel:
    def __init__(self):
        self.values = []

    def configure(self, **kwargs):
        self.values.append(kwargs)


class FakeRoot:
    def __init__(self):
        self.callbacks = 0

    def after(self, _delay, callback):
        self.callbacks += 1
        callback()


class TestSimulatedSendWorker(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root_dir = Path(self.tempdir.name)
        self.original_data = dcnconect.DATA
        self.original_serial = dcnconect.serial
        self.original_ports = dcnconect.list_ports
        dcnconect.DATA = self.root_dir / "appdata"
        dcnconect.DATA.mkdir()
        self.ports = [SimpleNamespace(device="SIM-PORT")]
        dcnconect.list_ports = SimpleNamespace(comports=lambda: self.ports)
        self.fake_port = None

    def tearDown(self):
        dcnconect.DATA = self.original_data
        dcnconect.serial = self.original_serial
        dcnconect.list_ports = self.original_ports
        self.tempdir.cleanup()

    def make_harness(self, *, short_write=False, block_write=False, mutate_source=False):
        class FakeSerialModule:
            SEVENBITS = 7
            EIGHTBITS = 8
            PARITY_EVEN = "E"
            PARITY_NONE = "N"
            STOPBITS_ONE = 1

            @staticmethod
            def Serial(*args, **kwargs):
                self.fake_port = FakePort(*args, short_write=short_write, block_write=block_write, **kwargs)
                return self.fake_port

        dcnconect.serial = FakeSerialModule
        source = self.root_dir / "piece.nc"
        content = b"%\nO1\nM30\n%\n"
        source.write_bytes(content)
        expected = hashlib.sha256(content).hexdigest()
        if mutate_source:
            source.write_bytes(b"%\nO2\nM30\n%\n")

        class Harness:
            pass

        app = Harness()
        app.file = source
        app.reviewed_raw_sha256 = expected
        app.root = FakeRoot()
        app.progress = FakeProgress()
        app.transport_stats = FakeLabel()
        app.send_status = FakeLabel()
        app.stop_btn = FakeLabel()
        app.send_btn = FakeLabel()
        app.readback_btn = FakeLabel()
        app.verify_info = FakeLabel()
        app.verify_result = FakeLabel()
        app.flow_condition = threading.Condition()
        app.flow_paused = False
        app.flow_error = None
        app.flow_monitor_stop = threading.Event()
        app.flow_monitor_thread = None
        app.cancel_event = threading.Event()
        app.stop_flag = False
        app.sending = True
        app.closing = False
        app.port_obj = None
        app.send_snapshot = None
        app.transmitted_snapshot = None
        app.bytes_sent = 0
        app.lines_sent = 0
        app.total_bytes = 0
        app.total_lines = 0
        app.transport_started_at = None
        app.transport_port = "SIM-PORT"
        app.transport_baud = 9600
        app.transport_profile = {"bytesize": 7, "parity": "E", "stopbits": 1, "xonxoff": True}
        app.transport_protocol = "TA"
        app.transport_delay_ms = 5
        app.mode = SimpleNamespace(get=lambda: "HARDWARE")
        app.file = source
        app.completed = None
        app.final_text = None
        app.status_events = []
        app.audit = lambda *args, **kwargs: None
        app._queue_transport_status = lambda text, color: app.status_events.append((text, color))
        app._transport_port_opened = lambda: None
        app.finish_send = lambda text, completed: (setattr(app, "final_text", text), setattr(app, "completed", completed), setattr(app, "sending", False))
        app._clear_transmitted_snapshot = lambda: None
        app.format_bytes = App.format_bytes
        app.update_transport_stats = lambda: App.update_transport_stats(app)
        app.wait_for_initial_xon = lambda: App.wait_for_initial_xon(app)
        app.wait_for_flow_resume = lambda: App.wait_for_flow_resume(app)
        app.wait_transport_delay = lambda seconds: App.wait_transport_delay(app, seconds)
        app.flow_monitor_worker = lambda: App.flow_monitor_worker(app)
        app.start_flow_monitor = lambda: App.start_flow_monitor(app)
        return app

    def test_sends_exact_reviewed_bytes_and_keeps_sent_snapshot_for_readback(self):
        app = self.make_harness()

        App.send_worker(app)

        self.assertTrue(app.completed)
        self.assertEqual(b"".join(self.fake_port.writes), b"%\rO1\rM30\r%\r")
        self.assertTrue(self.fake_port.closed)
        self.assertEqual(self.fake_port.write_timeout, 2)
        self.assertIsNotNone(app.transmitted_snapshot)
        self.assertTrue(app.transmitted_snapshot.exists())
        self.assertIn("recepción no verificada", app.final_text)

    def test_changed_source_is_rejected_before_opening_serial_port(self):
        app = self.make_harness(mutate_source=True)

        App.send_worker(app)

        self.assertFalse(app.completed)
        self.assertIsNone(self.fake_port)
        self.assertIn("cambió desde la revisión", app.final_text)

    def test_short_write_is_failure_not_full_progress(self):
        app = self.make_harness(short_write=True)

        App.send_worker(app)

        self.assertFalse(app.completed)
        self.assertEqual(app.bytes_sent, len(b"%"))
        self.assertEqual(b"".join(self.fake_port.writes), b"%")
        self.assertIn("Escritura incompleta", app.final_text)
        self.assertTrue(self.fake_port.closed)
        self.assertIsNone(app.transmitted_snapshot)

    def test_operator_stop_closes_blocked_fake_write_promptly_and_stays_unverified(self):
        app = self.make_harness(block_write=True)
        worker = threading.Thread(target=App.send_worker, args=(app,))
        worker.start()
        deadline = time.monotonic() + 1
        while self.fake_port is None and worker.is_alive() and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertIsNotNone(self.fake_port, "el worker no abrió el puerto fake")
        self.assertTrue(self.fake_port.write_started.wait(1), "el worker no llegó a write()")

        App.stop_send(app)

        worker.join(0.75)
        self.assertFalse(worker.is_alive(), "la detención no interrumpió pronto la escritura fake")
        self.assertTrue(self.fake_port.closed)
        self.assertFalse(app.completed)
        self.assertEqual(b"".join(self.fake_port.writes), b"")
        self.assertEqual(app.bytes_sent, 0)
        self.assertIsNone(app.transmitted_snapshot)


if __name__ == "__main__":
    unittest.main()
