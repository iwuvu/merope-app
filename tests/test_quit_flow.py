"""Dock/menu Quit (a Qt Quit event) really quits: windows stop refusing their close, the loop exits."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from merope.ui import UiHost  # noqa: E402
from merope.ui.bridge import AppBridge  # noqa: E402

QML = Path(__file__).resolve().parents[1] / "merope" / "ui" / "qml"


class Host(UiHost):
    def __init__(self):
        self.bridge = AppBridge(self)
        self.quits = 0

    def quit(self):
        self.bridge.set_quitting()
        self.quits += 1


class QuitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])

    def test_quit_event_marks_quitting_and_quits(self):
        h = Host()
        h.install_quit_hooks(self.qt)
        try:
            self.assertFalse(h.bridge.quitting)
            QCoreApplication.sendEvent(self.qt, QEvent(QEvent.Type.Quit))
            self.assertTrue(h.bridge.quitting)
            self.assertEqual(h.quits, 1)
        finally:
            self.qt.removeEventFilter(h._quit_filter)

    def test_windows_accept_close_while_quitting(self):
        for name in ("Onboarding.qml", "Main.qml", "Consent.qml"):
            src = (QML / name).read_text(encoding="utf-8")
            line = next(ln for ln in src.splitlines() if "onClosing" in ln)
            self.assertIn("Merope.quitting", line, name)


if __name__ == "__main__":
    unittest.main()
