"""On a Mac, push-to-talk "right ctrl" is shown as the key the hotkey layer really listens for."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import main  # noqa: E402
from merope.ui.onboarding import pretty_key  # noqa: E402


class Fake:
    hotkey = main.App.hotkey

    def __init__(self, cfg):
        self.cfg = cfg
        self._hotkeys = {"push_to_talk": ("right ctrl", None, None), "stop": ("esc", None, None)}


def label(cfg, platform):
    app = Fake(cfg)
    with mock.patch.object(main.sys, "platform", platform):
        return pretty_key(type(app).hotkey(app, "push_to_talk")), pretty_key(type(app).hotkey(app, "stop"))


class MacLabelTests(unittest.TestCase):
    def test_mac_shows_right_option(self):
        self.assertEqual(label({}, "darwin"), ("Right Option", "Esc"))

    def test_mac_custom_key(self):
        self.assertEqual(label({"mac_ptt_key": "right cmd"}, "darwin")[0], "Right Command")

    def test_windows_unchanged(self):
        self.assertEqual(label({}, "win32")[0], "Right Ctrl")


if __name__ == "__main__":
    unittest.main()
