"""REA: trace compression, abstraction to a gated skill, hotkey discovery, stacking (CLAUDE.md §0.7)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from merope.rea import stack  # noqa: E402
from merope.rea.abstract import abstract, collapse_menus, from_recording  # noqa: E402
from merope.rea.prune import prune  # noqa: E402
from merope.rea.trace import Event, normalise  # noqa: E402
from merope.tiers import skill as sk  # noqa: E402
from merope.tiers.router import Router  # noqa: E402
from tests.test_tiers_gate import BOX, SEND, FakeMotor  # noqa: E402

WIN = {"title": "WhatsApp", "process": "WhatsApp.exe", "rect": {"x": 0, "y": 0, "w": 1200, "h": 800}}
SEARCH = {"role": "Edit", "name": "Search", "rect": {"x": 10, "y": 60, "w": 300, "h": 30}}
MSG = {"role": "Edit", "name": "Type a message", "rect": BOX["rect"]}
SENDB = {"role": "Button", "name": "Send", "rect": SEND["rect"]}
PANE = {"role": "Pane", "name": ""}
MENU = {"role": "Button", "name": "Menu"}


def demo_trace():
    """A messy human demo: wandering, typo, a dismissed menu, a double click on the field, Merope's own events."""
    ev, t = [], [0.0]

    def add(kind, **kw):
        t[0] += kw.pop("dt", 0.05)
        ev.append(Event(t=t[0], kind=kind, window=WIN, **kw))

    def moves(x0, y0, x1, y1, n=40):
        for i in range(n):
            add("mouse_move", x=x0 + (x1 - x0) * i / n, y=y0 + (y1 - y0) * i / n, dt=0.016)

    def click(x, y, el, dt=0.1):
        add("mouse_down", x=x, y=y, element=el, dt=dt)
        add("mouse_up", x=x, y=y, element=el, dt=0.08)

    def typ(s, el):
        for ch in s:
            add("key_down", key=ch, element=el, dt=0.12)
            add("key_up", key=ch, element=el, dt=0.03)

    moves(600, 400, 500, 300)
    click(500, 300, PANE)                                  # wandering click on empty space
    moves(500, 300, 100, 75)
    click(100, 75, SEARCH, dt=2.5)                          # long hesitation = dead time
    typ("Mun", SEARCH)
    add("key_down", key="Backspace", element=SEARCH)        # typo correction
    add("key_down", key="m", element=SEARCH)
    add("key_down", key="Enter", element=SEARCH)
    moves(100, 75, 1150, 40)
    click(1150, 40, MENU)                                   # opened a menu by mistake...
    add("key_down", key="Escape", element=MENU)             # ...and dismissed it
    moves(1150, 40, 300, 520)
    click(300, 520, MSG)
    click(302, 521, MSG, dt=0.9)                            # duplicate focus click
    typ("hello", MSG)
    add("mouse_move", x=640, y=520, synthetic=True)         # Merope's own event: never recorded as user intent
    moves(300, 520, 640, 520)
    click(640, 520, SENDB)
    return normalise(ev)


class ReaTests(unittest.TestCase):
    def test_prune_compresses_trace(self):
        raw = demo_trace()
        acts, st = prune(raw)
        kinds = [a.kind for a in acts]
        self.assertEqual(kinds, ["click", "text", "key", "click", "text", "click"])
        self.assertEqual(acts[1].text, "Mum")                # backspace folded
        self.assertEqual(st.wandering_clicks, 1)
        self.assertEqual(st.dismissed, 1)
        self.assertEqual(st.duplicate_clicks, 1)
        self.assertEqual(st.synthetic_dropped, 1)
        self.assertGreater(st.compression, 15)               # >150 raw events -> 6 actions
        self.assertGreater(acts[0].path_px, 0)

    def test_abstract_makes_gated_parameterised_skill(self):
        acts, st = prune(demo_trace())
        d = abstract(acts, st, skill_id="whatsapp.send_recorded", name="Send WhatsApp (recorded)",
                     param_hints={"contact": "Mum"})
        self.assertEqual(sk.validate(d), [])
        self.assertEqual(set(d["params"]), {"contact", "message"})
        steps = d["routes"][0]["steps"]
        self.assertEqual(steps[1]["do"]["ax.set_value"]["value"], "{{contact}}")
        self.assertNotIn("motor.click", json.dumps(steps))   # every click anchored to AX, not coordinates
        last = steps[-1]
        self.assertIn("gate", last)
        self.assertEqual(last["gate"]["logical"]["ax.read"]["query"]["name"], "Type a message")
        self.assertIn("roi_diff", last["confirm"])
        self.assertTrue(d["safety"]["external"])
        self.assertEqual(d["safety"]["confirm"], "halo_gate")
        self.assertEqual(d["target"]["app"]["win"], "WhatsApp.exe")

    def test_recorded_skill_replays_through_router(self):
        acts, st = prune(demo_trace())
        d = abstract(acts, st, skill_id="whatsapp.send_recorded", name="Send WhatsApp", param_hints={"contact": "Mum"})
        m = FakeMotor({"Search": {"role": "Edit", "rect": SEARCH["rect"]}, "Type a message": BOX, "Send": SEND},
                      buffer="hey")
        with tempfile.TemporaryDirectory() as dd:
            r = Router(m, confirm=lambda t, x: True, data_dir=dd).run(sk.Skill(d), {"contact": "Dad", "message": "hey"})
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.tier, 3)
        vals = [p.get("value") for mth, p in m.calls if mth == "ax.set_value"]
        self.assertEqual(vals, ["Dad", "hey"])

    def test_menu_path_becomes_hotkey(self):
        ev = [Event(t=0.0, kind="mouse_down", x=10, y=10, element={"role": "MenuBarItem", "name": "File"}),
              Event(t=0.1, kind="mouse_up", x=10, y=10, element={"role": "MenuBarItem", "name": "File"}),
              Event(t=0.6, kind="mouse_down", x=20, y=60, element={"role": "MenuItem", "name": "Save"}),
              Event(t=0.7, kind="mouse_up", x=20, y=60, element={"role": "MenuItem", "name": "Save"})]
        acts, _ = prune(ev)
        out, found = collapse_menus(acts, "windows")
        self.assertEqual([(a.kind, a.combo) for a in out], [("key", "ctrl+s")])
        self.assertEqual(found, ["ctrl+s"])
        out2, _ = collapse_menus(prune(ev)[0], "macos")
        self.assertEqual(out2[0].combo, "meta+s")
        ev[2].element = ev[3].element = {"role": "MenuItem", "name": "Export PDF", "accelerator": "Ctrl+Shift+E"}
        out3, _ = collapse_menus(prune(ev)[0], "windows")
        self.assertEqual(out3[0].combo, "ctrl+shift+e")

    def test_chords_and_secret_masking(self):
        pw = {"role": "Edit", "name": "Password"}
        ev = [Event(t=0, kind="key_down", key="ctrl"), Event(t=0.1, kind="key_down", key="a"),
              Event(t=0.2, kind="key_up", key="ctrl"),
              Event(t=0.3, kind="key_down", key="•", element=pw, secret=True)]
        acts, _ = prune(ev)
        self.assertEqual((acts[0].kind, acts[0].combo), ("key", "ctrl+a"))
        d = abstract(acts, _, skill_id="x.login", name="Log in")
        self.assertTrue(d["params"]["password"]["secret"])

    def test_stacking_branch(self):
        acts, st = prune(demo_trace())
        s = sk.Skill(abstract(acts, st, skill_id="whatsapp.send_recorded", name="Send WhatsApp"))
        s2 = stack.add_branch(s, {"param_set": "attachment"},
                              [{"do": {"ax.invoke": {"query": {"role": "Button", "name": "Attach"}}}, "id": "attach"}],
                              after=2, new_params={"attachment": {"type": "path"}})
        self.assertEqual(sk.validate(s2.data), [])
        self.assertIn("branch", s2.data["routes"][0]["steps"][2])
        with self.assertRaises(sk.SkillError):
            stack.add_step(s, {"bogus": 1})

    def test_from_recording_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "events.jsonl"
            p.write_text("\n".join(json.dumps({**e.__dict__}) for e in demo_trace()), encoding="utf-8")
            data, st = from_recording(d, skill_id="wa.rec", name="Send WhatsApp")
            self.assertEqual(st.actions, 6)
            self.assertEqual(sk.validate(data), [])


if __name__ == "__main__":
    unittest.main()
