"""Drawing in time with the words (merope/wordsync.py): a MARK names the word it shows ("at") and is drawn when that
word is spoken, its pen time fitted to the time until the next named word; Edge's word timings are kept (tts.py);
pacing speeds up as well as slows down (fx_board.pace); a broken MARK line is never read aloud (protocol.py).

    .venv\\Scripts\\python -m unittest tests.test_word_sync -v
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import wordsync as W  # noqa: E402
from merope.protocol import LineParser, SYSTEM  # noqa: E402

# "The kidney filters blood into the bladder." as Edge would time it
WORDS = [(0.0, "The"), (0.2, "kidney"), (0.7, "filters"), (1.2, "blood"), (1.6, "into"), (1.8, "the"),
         (2.0, "bladder")]


class Anchors(unittest.TestCase):
    def test_word_and_variants(self):
        self.assertEqual(W.anchor_time("kidney", WORDS), 0.2)
        self.assertEqual(W.anchor_time("Kidneys", WORDS), 0.2)        # plural / case
        self.assertEqual(W.anchor_time("the bladder", WORDS), 1.8)    # a phrase: its first word
        self.assertEqual(W.anchor_time("the", WORDS, after=1.0), 1.8)  # the next "the" after the last anchor
        self.assertIsNone(W.anchor_time("liver", WORDS))

    def test_phrase_not_said_verbatim_uses_its_main_word(self):
        self.assertEqual(W.anchor_time("urinary bladder", WORDS), 2.0)

    def test_estimate_spreads_over_the_clip(self):
        est = W.estimate("The kidney filters blood", 2.0)
        self.assertEqual([w for _, w in est], ["The", "kidney", "filters", "blood"])
        self.assertEqual(est[0][0], 0.0)
        self.assertTrue(all(a[0] < b[0] < 2.0 for a, b in zip(est, est[1:])))


class Plan(unittest.TestCase):
    def test_each_mark_waits_for_its_word(self):
        marks = [{"type": "sketch", "of": "kidney", "at": "kidney"}, {"type": "arrow", "at": "bladder"}]
        (d1, m1), (d2, m2) = W.plan(marks, WORDS, beat=2.6)
        self.assertAlmostEqual(d1, 0.2 - W.LEAD_S)
        self.assertAlmostEqual(d2, 2.0 - W.LEAD_S)
        self.assertNotIn("at", m1)
        self.assertTrue(m1["sync"])
        self.assertAlmostEqual(m1["pace_s"], round((2.0 - 0.2) * W.FILL, 2))   # grows until "bladder"
        self.assertNotIn("pace_s", m2)                                          # arrows aren't paced

    def test_without_at_like_before(self):
        marks = [{"type": "flow"}, {"type": "steps"}]
        out = W.plan(marks, WORDS, beat=2.6)
        self.assertEqual([d for d, _ in out], [0.0, 0.0])
        self.assertEqual([m["pace_s"] for _, m in out], [round(2.6 * W.FILL / 2, 2)] * 2)

    def test_late_mark_fits_what_is_left(self):
        (d, m), = W.plan([{"type": "write", "text": "x", "at": "blood"}], WORDS, beat=2.6, elapsed=1.5)
        self.assertEqual(d, 0.0)
        self.assertAlmostEqual(m["pace_s"], round((2.6 - 1.5) * W.FILL, 2))

    def test_typed_turn_draws_at_once(self):
        (d, m), = W.plan([{"type": "ring", "at": "bladder"}], [], beat=0.0)
        self.assertEqual(d, 0.0)
        self.assertNotIn("sync", m)

    def test_unknown_word_goes_with_the_previous_mark(self):
        out = W.plan([{"type": "ring", "at": "blood"}, {"type": "box", "at": "liver"}], WORDS, beat=2.6)
        self.assertEqual(out[0][0], out[1][0])


class Parser(unittest.TestCase):
    def test_broken_mark_never_spoken(self):
        p = LineParser()
        ev = p.feed('MARK: {"type":"ring","x":1\nSAY: Here.\nSay: {"type":"box"} oops\n')
        self.assertEqual(ev, [("say", "Here.")])

    def test_prompt_asks_for_at(self):
        self.assertIn('"at"', SYSTEM)


class EdgeWords(unittest.TestCase):
    def test_word_boundaries_kept(self):
        from merope import tts

        class FakeCom:
            def __init__(self, *a, **k):
                self.k = k

            async def stream(self):
                yield {"type": "WordBoundary", "offset": 2_000_000, "duration": 3_000_000, "text": "kidney"}
                yield {"type": "audio", "data": b"x"}

        fake = mock.MagicMock(Communicate=FakeCom)
        words = []
        with mock.patch.dict(sys.modules, {"edge_tts": fake}), \
                mock.patch("soundfile.read", return_value=(__import__("numpy").zeros(10, "float32"), 24000)):
            tts.edge_synth("The kidney", "en-US-AvaMultilingualNeural", words=words)
        self.assertEqual(words, [(0.2, "kidney")])

    def test_split_line_rest_estimated_after_first_piece(self):
        from merope import tts
        rest = tts.estimate_rest("First part, then the rest of it.", "First part,", 1.0, 3.0)
        self.assertEqual(rest[0][0], 1.0)
        self.assertEqual(rest[-1][1], "it")


class Pace(unittest.TestCase):
    def test_speeds_up_and_slows_down(self):
        from merope import fx_board

        class BM:
            def __init__(self, start, dur):
                self.start, self.dur, self.ops = start, dur, []

        fast = [BM(10.0, 2.0)]
        fx_board.pace(fast, 10.0, 1.0)
        self.assertAlmostEqual(fast[0].dur, 1.0)
        floor = [BM(10.0, 2.0)]
        fx_board.pace(floor, 10.0, 0.1)
        self.assertAlmostEqual(floor[0].dur, 2.0 * fx_board.PACE_MIN)
        slow = [BM(10.0, 1.0)]
        fx_board.pace(slow, 10.0, 3.0)
        self.assertAlmostEqual(slow[0].dur, 3.0)


class CatchUp(unittest.TestCase):
    def test_queued_pieces_squeezed_so_lag_never_builds(self):
        from merope import fx

        class BM:
            def __init__(self, start, dur):
                self.start, self.dur, self.ops = start, dur, []

        now = 100.0
        drawing, queued = BM(99.0, 2.0), BM(101.0, 3.0)     # one in progress, one waiting until now+1
        canvas = mock.Mock(marks=[drawing, queued], next_free=104.06, LAG_MAX=fx.Canvas.LAG_MAX)
        fx.Canvas._catch_up(canvas, now)
        self.assertEqual((drawing.start, drawing.dur), (99.0, 2.0))   # never jumps mid-stroke
        self.assertLess(canvas.next_free - now, 0.7)       # was 4 s behind; squeezed (at most ~6.7x faster)
        self.assertGreaterEqual(queued.start, now)

    def test_not_behind_nothing_changes(self):
        from merope import fx
        canvas = mock.Mock(marks=[], next_free=100.1, LAG_MAX=fx.Canvas.LAG_MAX)
        fx.Canvas._catch_up(canvas, 100.0)
        self.assertEqual(canvas.next_free, 100.1)


if __name__ == "__main__":
    unittest.main()
