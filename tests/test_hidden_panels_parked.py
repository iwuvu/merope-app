"""Never-shown panels wait off-screen on Windows: a hidden Qt Quick window can keep a blank DWM surface on screen
(2026-11-29: black boxes from the welcome tour and consent windows; 2026-12-04: a white box from "Sign in to
Claude"). The sign-in window is parked too, and showing it always positions it first.

    .venv\Scripts\python -m unittest tests.test_hidden_panels_parked -v
"""
import inspect
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.ui import shell  # noqa: E402


class Parked(unittest.TestCase):
    def test_login_window_is_parkable(self):
        cls = next(c for c in vars(shell).values() if inspect.isclass(c) and hasattr(c, "_parkable"))
        obj = cls.__new__(cls)
        obj.onboarding, obj.consent, obj.login_window = mock.Mock(), None, mock.Mock()
        self.assertIn(obj.login_window, cls._parkable(obj))

    def test_show_login_positions_first(self):
        cls = next(c for c in vars(shell).values() if inspect.isclass(c) and hasattr(c, "_show_login"))
        src = inspect.getsource(cls._show_login)
        self.assertLess(src.index("setX"), src.index("w.show()"))


if __name__ == "__main__":
    unittest.main()
