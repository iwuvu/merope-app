"""The drive's stuck detector (merope/stuck.py, adapted from OpenHands' StuckDetector): the same action on the same
target 3 times, a screen that doesn't change after 3 actions, an A/B/A/B loop; mark_resumed starts afresh. In the
drive (merope/drive.py) being stuck stops and asks: "I'll show you", "Try a different way" or "Stop". Fakes only."""
import base64
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image  # noqa: E402

from merope import drive, stuck as S  # noqa: E402
from tests.test_drive_ax import App, FakePlat, Patched, make  # noqa: E402
from tests.test_never_list import FakeAsker  # noqa: E402


def fp(shade):
    buf = io.BytesIO()
    Image.new("RGB", (320, 180), (shade, shade, shade)).save(buf, format="JPEG")
    return S.fingerprint(base64.b64encode(buf.getvalue()).decode())


A, B, C, D = fp(10), fp(80), fp(160), fp(240)


def run(det, steps):
    """steps: (action dict, before fp, after fp)."""
    for a, before, after in steps:
        det.acted(a, before)
        det.observed(after)
    return det.why()


class Detector(unittest.TestCase):
    def test_fingerprint_tolerates_noise_not_change(self):
        self.assertTrue(S.same_screen(A, fp(11)))
        self.assertFalse(S.same_screen(A, B))
        self.assertIsNone(S.fingerprint("not an image"))
        self.assertFalse(S.same_screen(None, A))

    def test_same_action_same_target_three_times(self):
        click = {"action": "click_element", "id": 4, "summary": "press Save"}
        why = run(S.StuckDetector(), [(click, A, B), (dict(click, summary="Save again"), B, B), (click, B, B)])
        self.assertIn("3 times", why)
        # a wizard's Next: same button, a new page each time
        self.assertIsNone(run(S.StuckDetector(), [(click, A, B), (click, B, C), (click, C, D)]))
        self.assertIsNone(run(S.StuckDetector(), [(click, A, B), (click, B, C)]))
        other = {"action": "click_element", "id": 5}
        self.assertIsNone(run(S.StuckDetector(), [(click, A, B), (other, B, C), (click, C, D)]))

    def test_pixel_clicks_on_the_same_spot_count_as_one_target(self):
        why = run(S.StuckDetector(), [({"action": "click", "x": 100, "y": 200}, A, B),
                                      ({"action": "click", "x": 103, "y": 198}, B, B),
                                      ({"action": "click", "x": 99, "y": 201}, B, B)])
        self.assertIsNotNone(why)

    def test_screen_unchanged_after_three_different_actions(self):
        why = run(S.StuckDetector(), [({"action": "click_element", "id": 1}, A, A),
                                      ({"action": "key", "keys": "enter"}, A, A),
                                      ({"action": "click_element", "id": 2}, A, A)])
        self.assertEqual(why, "the screen hasn't changed after my last 3 tries")
        # one typed letter is a change
        dot = Image.new("RGB", (1280, 720), (10, 10, 10))
        dot.paste((240, 240, 240), (600, 300, 609, 315))
        buf = io.BytesIO()
        dot.save(buf, format="JPEG")
        typed = S.fingerprint(base64.b64encode(buf.getvalue()).decode())
        self.assertFalse(S.unchanged(A, typed))
        self.assertTrue(S.same_screen(A, typed))

    def test_alternating_loop(self):
        a, b = {"action": "click_element", "id": 1, "summary": "open Tab A"}, {"action": "click_element", "id": 2,
                                                                               "summary": "open Tab B"}
        why = run(S.StuckDetector(), [(a, A, B), (b, B, C), (a, C, B), (b, B, C)])
        self.assertIn("back and forth", why)
        # the same alternation with the screen moving on (copying rows across) is not a loop
        self.assertIsNone(run(S.StuckDetector(), [(a, A, B), (b, B, C), (a, C, D), (b, D, A)]))

    def test_waits_are_not_steps_and_resume_starts_afresh(self):
        det = S.StuckDetector()
        wait = {"action": "wait", "seconds": 2}
        self.assertIsNone(run(det, [(wait, A, A)] * 5))
        click = {"action": "click_element", "id": 4}
        run(det, [(click, A, B), (click, B, B)])
        det.mark_resumed()
        self.assertIsNone(run(det, [(click, B, B)]))
        self.assertIsNotNone(run(det, [(click, B, B), (click, B, B)]))


CLICK = '{"action":"click_element","id":1,"summary":"open the File menu"}'


class DriveStuck(Patched):
    """The fake screen never changes and the same control is clicked: the 3rd look says stuck."""

    def test_try_a_different_way_goes_on_with_a_nudge(self):
        app = App([CLICK, CLICK, CLICK, '{"action":"key","keys":"alt+f","summary":"File menu by key"}',
                   '{"action":"done","evidence":"menu open"}'])
        d = make(app)
        d.max_steps = 8
        d.asker = FakeAsker([drive.DIFFERENT_WAY])
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        q, opts = d.asker.questions[0]
        self.assertTrue(q.startswith("I'm stuck: I tried the same thing (open the File menu) 3 times"), q)
        self.assertEqual(opts[0], "I'll show you")
        nudged = [t for s, t in app.prompts if s.startswith("You operate") and "DIFFERENT route" in t]
        self.assertTrue(nudged)
        self.assertEqual(d.stuck_asks, 1)

    def test_stop_ends_with_stuck(self):
        app = App([CLICK] * 6)
        d = make(app)
        d.max_steps = 8
        d.asker = FakeAsker(["Stop"])
        out = d.run()
        self.assertTrue(out.startswith("ending: Stuck"), out)
        self.assertIn("you said stop", out)
        self.assertEqual(len([s for s, _ in app.prompts if s.startswith("You operate")]), 3)  # no 4th model call

    def test_stuck_again_and_again_stops(self):
        app = App([CLICK] * 20)
        d = make(app)
        d.max_steps = 20
        d.asker = FakeAsker([drive.DIFFERENT_WAY] * 5)
        out = d.run()
        self.assertTrue(out.startswith("ending: Stuck"), out)
        self.assertEqual(len(d.asker.questions), drive.MAX_STUCK_ASKS)

    def test_show_me_without_input_hold_watches_the_user(self):
        app = App([CLICK, CLICK, CLICK, '{"action":"done","evidence":"menu open"}'])
        d = make(app)
        d.max_steps = 8
        d.asker = FakeAsker(["I'll show you"])
        from merope import askuser
        orig = askuser.watch_user
        askuser.watch_user = lambda *a, **k: "The user showed you the way (you showed me: click Edit)."
        try:
            out = d.run()
        finally:
            askuser.watch_user = orig
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertTrue(any("The user showed you the way" in t for _, t in app.prompts))

    def test_a_changing_screen_with_new_actions_is_not_stuck(self):
        app = App(['{"action":"click_element","id":1}', '{"action":"click_element","id":2}',
                   '{"action":"key","keys":"ctrl+s"}', '{"action":"done","evidence":"ok"}'])
        d = make(app, FakePlat())
        d.max_steps = 8
        d.asker = FakeAsker([])
        shots = iter([A, B, C, D, A, B])
        from merope import stuck
        orig = stuck.fingerprint
        stuck.fingerprint = lambda b64: next(shots, None)
        try:
            from unittest import mock
            from merope import winput
            with mock.patch.object(winput, "wait_modifiers_released", lambda *a: True), \
                    mock.patch.object(winput, "press_combo", lambda k: 1), \
                    mock.patch.object(winput, "parse_combo", lambda k: None):
                out = d.run()
        finally:
            stuck.fingerprint = orig
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertEqual(d.asker.questions, [])


if __name__ == "__main__":
    unittest.main()
