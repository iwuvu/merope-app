"""count_paint counted itself forever (RecursionError in every paintEvent since v1.4.9), so overlay windows such as
the cursor buddy never painted and showed as a blank white box in front of the screen.

    .venv\Scripts\python -m unittest tests.test_fx_paint_count -v
"""
import os
import sys
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import fx  # noqa: E402


class PaintCount(unittest.TestCase):
    def test_counts_once_without_recursing(self):
        fx.FRAME_STATS["paints"] = 0
        fx.SOURCE_STATS.pop("Probe", None)
        fx.count_paint("Probe")
        fx.count_paint("Probe")
        self.assertEqual(fx.FRAME_STATS["paints"], 2)
        self.assertEqual(fx.SOURCE_STATS["Probe"][1], 2)


if __name__ == "__main__":
    unittest.main()
