import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import dcnconect
from dcnconect import App, FADAL_COMMAND_HELP, SERIAL_PROFILES


class FakeWidget:
    def __init__(self):
        self.inserted = []

    def __getattr__(self, _name):
        return lambda *args, **kwargs: None

    def insert(self, _index, text, *_tags):
        self.inserted.append(text)


class TestFadalCommandHelp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commands = {
            command: description
            for _section, entries in FADAL_COMMAND_HELP
            for command, description in entries
        }

    def test_all_requested_enter_next_command_entries_are_documented(self):
        self.assertEqual(
            set(self.commands),
            {"TA,1", "PU,2", "DNC", "DNCX", "MU", "PR", "PA,#", "SETP"},
        )

    def test_pu_help_does_not_claim_the_app_has_a_serial_receiver(self):
        description = self.commands["PU,2"]
        self.assertIn("no recibe por RS-232", description)
        self.assertIn("Verificación", description)

    def test_setp_is_described_as_a_permanent_change(self):
        description = self.commands["SETP"].lower()
        self.assertIn("permanentes", description)
        self.assertIn("baud rate", description)

    def test_dncx_is_documented_but_remains_unsupported_by_the_app(self):
        self.assertIn("88HS", self.commands["DNCX"])
        self.assertFalse(SERIAL_PROFILES["DNCX · XMODEM"]["supported"])

    def test_dnc_and_program_selection_are_clearly_described(self):
        self.assertIn("sin almacenarlo", self.commands["DNC"])
        self.assertIn("PA,1001", self.commands["PA,#"])

    def test_tips_window_renders_all_commands_and_safety_notes_without_transport(self):
        window = FakeWidget()
        view = FakeWidget()
        root = SimpleNamespace(
            winfo_screenwidth=lambda: 1024,
            winfo_screenheight=lambda: 768,
        )
        dummy_app = SimpleNamespace(root=root, show_connection_manual=Mock())
        with (
            patch.object(dcnconect.tk, "Toplevel", return_value=window),
            patch.object(dcnconect.tk, "Frame", return_value=FakeWidget()),
            patch.object(dcnconect.tk, "Label", return_value=FakeWidget()),
            patch.object(dcnconect.tk, "Button", return_value=FakeWidget()),
            patch.object(dcnconect, "ScrolledText", return_value=view),
        ):
            App.show_tips(dummy_app)

        rendered = "".join(view.inserted)
        for command in self.commands:
            self.assertIn(command, rendered)
        self.assertIn("no recibe por RS-232", rendered)
        self.assertIn("DNCX/XMODEM", rendered)
        self.assertIn("parámetros permanentes", rendered)
        dummy_app.show_connection_manual.assert_not_called()


if __name__ == "__main__":
    unittest.main()
