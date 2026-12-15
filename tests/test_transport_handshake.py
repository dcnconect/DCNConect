import time
import unittest
from types import SimpleNamespace

from dcnconect import App, XON, XON_TIMEOUT


class FakePort:
    def __init__(self, data=b""):
        self.data = list(data)

    def read(self, _size=1):
        if self.data:
            return bytes([self.data.pop(0)])
        time.sleep(0.001)
        return b""


class FakeApp:
    def __init__(self, port, stop=False):
        self.mode = SimpleNamespace(get=lambda: "HARDWARE")
        self.port_obj = port
        self.stop_flag = stop
        self.events = []

    def audit(self, state, detail, **extra):
        self.events.append((state, detail, extra))


class TestTaHandshake(unittest.TestCase):
    def test_accepts_initial_xon(self):
        app = FakeApp(FakePort(b"\x00" + bytes([XON])))
        self.assertTrue(App.wait_for_initial_xon(app))
        self.assertEqual(app.events[0][0], "TA_XON_RECEIVED")

    def test_cancelled_before_xon(self):
        app = FakeApp(FakePort(), stop=True)
        with self.assertRaisesRegex(InterruptedError, "cancelado"):
            App.wait_for_initial_xon(app)

    def test_timeout_without_xon(self):
        app = FakeApp(FakePort())
        original = __import__("dcnconect").XON_TIMEOUT
        __import__("dcnconect").XON_TIMEOUT = 0.01
        try:
            with self.assertRaises(TimeoutError):
                App.wait_for_initial_xon(app)
        finally:
            __import__("dcnconect").XON_TIMEOUT = original


if __name__ == "__main__":
    unittest.main()
