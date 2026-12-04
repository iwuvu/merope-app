"""Walkthroughs that wait for the real click (merope/guided.py, findings/13 §4): a waiting point mark arms it, the
overlay's target_clicked event starts the next guided step as a new turn (after the screen settles and her own turn
ends), and it lets go on time (a polite nudge, then expiry), on an app switch, on push-to-talk, on a new request,
when a turn ends with no waiting ring, and after max_steps. Fakes only: no overlay, no model."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from merope import guided as G, protocol  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeApp:
    def __init__(self, cfg=None):
        self.cfg = cfg or {}
        self.asked, self.said = [], []
        self.idle = True

    def ask(self, text, typed=False, **k):
        self.asked.append(text)

    def speak(self, text):
        self.said.append(text)

    def is_idle(self):
        return self.idle


def make(cfg=None, front=("chrome.exe", False)):
    app = FakeApp(cfg)
    clock = Clock()
    state = {"front": front, "settled": 0}

    def settle():
        state["settled"] += 1
    g = G.Guided(app, clock=clock, front=lambda: state["front"], settle=settle, spawn=lambda fn, *a: fn(*a),
                 sleep=lambda s: setattr(clock, "t", clock.t + s))
    return g, app, clock, state


RING = {"type": "point", "x": 40, "y": 980, "label": "Start", "wait": True}
CLICK = {"event": "target_clicked", "label": "Start", "step": 1, "wait": True, "x": 20, "y": 1060}


class Flow(unittest.TestCase):
    def test_click_on_the_waiting_ring_asks_for_the_next_step(self):
        g, app, clock, state = make()
        g.on_user_text("how do I change my wallpaper?")
        g.on_mark(RING)
        self.assertTrue(g.armed)
        clock.t += 5
        g.on_fx(CLICK)
        self.assertEqual(state["settled"], 1)                  # fresh, settled screen before the next turn
        self.assertEqual(len(app.asked), 1)
        p = app.asked[0]
        self.assertTrue(p.startswith("(guided step 2 of the walkthrough toward: how do I change my wallpaper?"), p)
        self.assertIn('the user just clicked "Start"', p)
        self.assertFalse(g.armed)
        # the follow-up turn's own words never replace the goal; its waiting ring arms step 3
        g.on_user_text(p)
        g.on_mark(dict(RING, label="Personalize"))
        g.on_turn(p, "Now click Personalize.", None)
        g.on_fx(dict(CLICK, label="Personalize"))
        self.assertTrue(app.asked[1].startswith("(guided step 3 of the walkthrough toward: how do I change my"))

    def test_it_waits_for_her_own_turn_to_finish(self):
        g, app, clock, state = make()
        g.on_user_text("show me around")
        g.on_mark(RING)
        app.idle = False
        g.on_fx(CLICK)                     # waits follow_wait_s at most, then asks anyway
        self.assertEqual(len(app.asked), 1)
        self.assertGreaterEqual(clock.t, 1000 + G.DEFAULTS["follow_wait_s"])

    def test_plain_rings_and_unarmed_clicks_do_nothing(self):
        g, app, clock, state = make()
        g.on_mark({"type": "point", "x": 1, "y": 1, "label": "here"})      # no wait: an explanation ring
        self.assertFalse(g.armed)
        g.on_fx(CLICK)
        g.on_fx({"event": "notch_click"})
        self.assertEqual(app.asked, [])

    def test_next_keeps_the_walkthrough_and_a_new_request_ends_it(self):
        g, app, clock, state = make()
        g.on_user_text("teach me Excel filters")
        g.on_mark(RING)
        g.on_user_text("next step of the tour")         # the Next button fallback
        self.assertEqual(g.goal, "teach me Excel filters")
        g.on_mark(RING)
        g.on_user_text("what's the weather")
        self.assertEqual(g.goal, "")
        self.assertFalse(g.armed)

    def test_turn_without_a_waiting_ring_ends_it(self):
        g, app, clock, state = make()
        g.on_user_text("teach me")
        g.on_mark(RING)
        g.on_fx(CLICK)
        g.on_turn(app.asked[0], "Done! That's it.", None)
        self.assertEqual((g.goal, g.step), ("", 0))

    def test_max_steps(self):
        g, app, clock, state = make({"guided": {"max_steps": 2}})
        g.on_user_text("teach me")
        g.on_mark(RING)
        g.on_fx(CLICK)
        g.on_mark(RING)
        g.on_fx(CLICK)
        self.assertEqual(len(app.asked), 1)
        self.assertEqual(app.said, [G.LAST])
        self.assertEqual(g.goal, "")


class LettingGo(unittest.TestCase):
    def test_polite_nudge_once_then_expiry(self):
        g, app, clock, state = make()
        g.on_user_text("teach me")
        g.on_mark(RING)
        clock.t += G.DEFAULTS["nudge_s"] + 1
        g.tick()
        g.tick()
        self.assertEqual(app.said, [G.NUDGE])
        self.assertTrue(g.armed)
        clock.t += G.DEFAULTS["expire_s"]
        g.tick()
        self.assertEqual(app.said, [G.NUDGE, G.EXPIRED])
        self.assertFalse(g.armed)
        g.on_fx(CLICK)
        self.assertEqual(app.asked, [])

    def test_another_app_in_front_lets_go_quietly(self):
        g, app, clock, state = make()
        g.on_user_text("teach me")
        g.on_mark(RING)
        state["front"] = ("python.exe", True)      # Merope's own window: ignored
        g.tick()
        g.tick()
        self.assertTrue(g.armed)
        state["front"] = ("spotify.exe", False)
        g.tick()
        self.assertTrue(g.armed)                   # one look is not enough
        g.tick()
        self.assertFalse(g.armed)
        self.assertEqual(app.said, [])

    def test_push_to_talk_disarms(self):
        g, app, clock, state = make()
        g.on_user_text("teach me")
        g.on_mark(RING)
        g.on_ptt(down=True)
        self.assertFalse(g.armed)
        g.on_fx(CLICK)
        self.assertEqual(app.asked, [])


class Wiring(unittest.TestCase):
    def test_prompt_asks_for_a_waiting_point_and_keeps_next(self):
        for s in (protocol.SYSTEM_NORM, protocol.SYSTEM_PX):
            self.assertIn('"wait":true', s)
            self.assertIn("(guided step N", s)
            self.assertIn('"text":"Next"', s)

    def test_setup_registers_hooks(self):
        from merope import main

        class App:
            cfg = {}

            def __init__(self):
                self.fx_handlers, self.turn_hooks, self.bus = [], [], {}
                self._mark_hooks = []

            add_mark_hook = main.App.add_mark_hook
            _draw_kept = main.App._draw_kept

            def on_fx_event(self, fn):
                self.fx_handlers.append(fn)

            def add_turn_hook(self, fn):
                self.turn_hooks.append(fn)

            def on(self, ev, fn):
                self.bus[ev] = fn

        app = App()
        app.retention = None
        drawn = []
        app.fx = type("Fx", (), {"draw": lambda self, m: drawn.append(m)})()
        orig = G.Guided.watch
        G.Guided.watch = lambda self: self
        try:
            G.setup(app)
        finally:
            G.Guided.watch = orig
        app.bus["chat"](kind="user", text="walk me through Settings")
        app._draw_kept(RING)                       # main.App._draw_kept calls the mark hooks
        self.assertEqual(drawn, [RING])
        self.assertTrue(app.guided.armed)
        self.assertEqual(app.guided.goal, "walk me through Settings")


if __name__ == "__main__":
    unittest.main()
