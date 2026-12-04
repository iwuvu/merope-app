"""The control halo (merope/fx_halo.py, op "halo"), the talking cursor (op "cursor_say") and take over and teach
(merope/takeover.py): the user's real input pauses the drive, what they show is recorded and saved as a demo.

    .venv\\Scripts\\python -m unittest tests.test_halo -v
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from merope import drive, fx as F, fx_halo as H, inputblock, macros, takeover as T  # noqa: E402
from tests import test_drive_ax as DA  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class RecFx(DA.FakeFx):
    def __init__(self):
        super().__init__()
        self.sent = []

    def send(self, **k):
        self.sent.append(k)

    def act(self, **k):
        pass

    def halos(self):
        return [c for c in self.sent if c.get("op") == "halo"]


# ------------------------------------------------------------------------------------------- the overlay
class Overlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = F.Fx(tray=False)
        cls.fx.buddy.timer.stop()

    @classmethod
    def tearDownClass(cls):
        for w in (cls.fx.buddy, cls.fx.notch, cls.fx.caption, cls.fx.halo):
            w.close()

    def test_on_step_off(self):
        h = self.fx.halo
        self.fx.handle({"op": "halo", "on": True, "rect": None, "label": "", "step": 1})
        self.assertTrue(h.on)
        self.assertTrue(h.isVisible())
        self.assertEqual(h.text(), "Merope is working · Step 1 · Esc to stop")
        self.fx.handle({"op": "halo", "on": True, "rect": [10, 20, 400, 300], "label": "", "step": 3})
        self.assertEqual(h.step, 3)
        self.assertIn("Step 3", h.text())
        h.repaint()                                       # paints without errors
        self.fx.handle({"op": "halo", "on": True, "label": T.LEAD_LABEL, "step": 3})
        self.assertEqual(h.text(), "You're leading — I'm watching · Esc to stop")
        self.fx.handle({"op": "halo", "on": False})
        self.assertFalse(h.on)
        self.assertFalse(h.isVisible())
        self.assertFalse(h.timer.isActive())

    def test_clear_turns_it_off(self):
        self.fx.handle({"op": "halo", "on": True, "step": 2})
        self.assertTrue(self.fx.halo.on)
        self.fx.handle({"op": "clear"})
        self.assertFalse(self.fx.halo.on)

    def test_meeting_pill_survives_esc_and_its_stop_button_emits(self):
        events = []
        h = self.fx.halo
        old = h._emit
        h._emit = events.append
        try:
            self.fx.handle({"op": "halo", "on": True, "rect": None, "label": "Taking meeting notes", "mode": "rec"})
            pill = h.rec
            self.assertTrue(pill.isVisible())
            self.assertFalse(h.isVisible())                  # no border round the screen
            self.assertEqual(pill.timer.interval(), H.REC_FRAME_MS)
            pill.repaint()
            self.fx.handle({"op": "clear"})                   # Esc clears the overlay...
            self.fx.handle({"op": "halo", "on": False})       # ...and a drive's halo goes off
            self.assertTrue(pill.isVisible())                 # the meeting pill stays
            from PySide6.QtCore import QPoint
            from PySide6.QtTest import QTest
            QTest.mouseClick(pill, Qt.LeftButton, pos=QPoint(5, 5))          # on the label: nothing
            self.assertEqual(events, [])
            c = pill.stop_rect().center()
            QTest.mouseClick(pill, Qt.LeftButton, pos=QPoint(int(c.x()), int(c.y())))
            self.assertEqual(events, [{"event": "meeting_stop"}])
            self.fx.handle({"op": "halo", "on": False, "mode": "rec"})
            self.assertFalse(pill.isVisible())
            self.assertFalse(pill.timer.isActive())
        finally:
            h._emit = old
            if h.rec is not None:
                h.rec.close()

    def test_cursor_say_goes_to_the_bubble(self):
        self.fx.cursor_updates = True
        self.fx.handle({"op": "cursor_say", "text": "Searching chats for Alwarith"})
        self.assertEqual(self.fx.buddy.note_text, "Searching chats for Alwarith")

    def test_window_rect_to_logical(self):
        scr = [(QRect(0, 0, 1280, 720), 2.0), (QRect(2560, 0, 1920, 1080), 1.0)]
        r, g = H.to_logical([200, 100, 1000, 600], scr)
        self.assertEqual((r.x(), r.y(), r.width(), r.height()), (100, 50, 500, 300))
        r, g = H.to_logical([2600, 10, 400, 300], scr)
        self.assertEqual((r.x(), r.width()), (2600, 400))
        r, _ = H.to_logical([200, 100, 1000, 600], [(QRect(0, 0, 1280, 720), 2.0)], mac=True)
        self.assertEqual((r.x(), r.width()), (100, 500))


# ------------------------------------------------------------------------------------------- helpers
class Helpers(unittest.TestCase):
    def test_halo_cmd_and_client(self):
        self.assertEqual(T.halo_cmd(False), {"op": "halo", "on": False})
        c = T.halo_cmd(True, (1, 2, 30, 40), "x", 2)
        self.assertEqual((c["rect"], c["step"]), ([1, 2, 30, 40], 2))
        self.assertIsNone(T.halo_cmd(True, (1, 2, 0, 0))["rect"])
        from merope import fxclient
        sent = []
        fc = fxclient.FxClient.__new__(fxclient.FxClient)
        fc._send = lambda **k: sent.append(k)
        fc.halo(True, rect=[0, 0, 10, 10], step=4)
        fc.cursor_say("hello")
        self.assertEqual(sent[0]["op"], "halo")
        self.assertEqual(sent[1], {"op": "cursor_say", "text": "hello"})

    def test_human_label_and_throttle(self):
        self.assertEqual(T.human_label("searched chats for 'Alwarith'"), "Searched chats for Alwarith")
        self.assertEqual(T.human_label("click_element [3] (via invoke)"), "Click_element")
        self.assertLess(len(T.human_label("x" * 30 + " " + "y" * 30)), 41)
        clk, fx = Clock(), RecFx()
        talk = T.CursorTalk(fx, clock=clk)
        self.assertTrue(talk.say("Opening WhatsApp"))
        clk.t += 0.3
        self.assertFalse(talk.say("Searching chats"))      # too soon
        clk.t += 0.4
        self.assertTrue(talk.say("Searching chats"))
        self.assertEqual([c["text"] for c in fx.sent], ["Opening WhatsApp", "Searching chats"])

    def test_os_adapters(self):
        held = set()
        self.assertEqual(T.win_key(0xA2, 0, 0, True, held)["key"], "ctrl")
        self.assertEqual(T.win_key(0x43, 0, 0, True, held)["key"], "c")         # ctrl+c: the letter
        T.win_key(0xA2, 0, 0, False, held)
        self.assertEqual(T.win_key(0x41, 0, 0, True, held, lambda vk, sc, sh: "ا")["key"], "ا")
        self.assertTrue(T.win_key(0x41, 0, T.LLKHF_INJECTED, True, held)["injected"])
        self.assertEqual(T.win_key(0x0D, 0, 0, True, held)["key"], "Enter")
        m = T.win_mouse(0x0201, 5, 6, 0, 0)
        self.assertEqual((m["kind"], m["button"], m["injected"]), ("mouse_down", "left", False))
        self.assertTrue(T.win_mouse(0x0201, 5, 6, T.LLMHF_INJECTED, 0)["injected"])
        self.assertEqual(T.win_mouse(0x020A, 0, 0, 0, (0xFF88 << 16))["dy"], -1.0)
        # macOS: the CGEvent source state id says who posted it
        mh = set()
        self.assertFalse(T.mac_key("down", 0, "a", 0, T.MAC_HID_STATE, mh)["injected"])
        self.assertTrue(T.mac_key("down", 0, "a", 0, 0, mh)["injected"])
        self.assertEqual(T.mac_key("flags", 55, "", T.MAC_MOD_FLAGS["cmd"], 1, mh)["kind"], "key_down")
        self.assertEqual(T.mac_key("down", 9, "V", T.MAC_MOD_FLAGS["cmd"], 1, mh)["key"], "v")   # cmd+v
        self.assertEqual(T.mac_key("flags", 55, "", 0, 1, mh)["kind"], "key_up")
        self.assertEqual(mh, set())
        self.assertEqual(T.mac_key("down", 36, "\r", 0, 1, mh)["key"], "Enter")
        mm = T.mac_mouse("left_down", 10.0, 20.0, 1)
        self.assertEqual((mm["kind"], mm["injected"]), ("mouse_down", False))
        self.assertTrue(T.mac_mouse("move", 1, 1, 0)["injected"])

    def test_blocker_lets_the_leader_through(self):
        b = inputblock.InputBlocker()
        self.assertEqual(b.decide_mouse(0), "block")
        self.assertEqual(b.decide_key(0x41, 0, True), "block")
        b.leading = True
        self.assertEqual(b.decide_mouse(0), "pass")
        self.assertEqual(b.decide_key(0x41, 0, True), "pass")
        self.assertEqual(b.decide_key(0x1B, 0, True), "escape")         # Esc still stops her


# ------------------------------------------------------------------------------------------- the watcher
class Watcher(unittest.TestCase):
    def setUp(self):
        self.clk = Clock()
        self.w = T.TakeoverWatch(clock=self.clk, locate=lambda x, y: {"name": "Search", "role": "Edit",
                                                                       "automation_id": "search"})

    def test_injected_input_is_ignored(self):
        self.assertFalse(self.w.feed("mouse_down", injected=True, x=1, y=1))
        self.assertFalse(self.w.feed("key_down", injected=True, key="a"))
        for _ in range(20):
            self.w.feed("mouse_move", injected=True, x=1, y=1)
        self.assertFalse(self.w.leading)

    def test_real_click_pauses_and_idle_resumes(self):
        self.assertTrue(self.w.feed("mouse_down", x=10, y=10))
        self.assertTrue(self.w.leading)
        self.w.feed("mouse_up", x=10, y=10)
        self.clk.t += 2.0
        self.assertFalse(self.w.idle())
        self.w.feed("key_down", key="h")
        self.clk.t += 3.9
        self.assertFalse(self.w.idle())
        self.clk.t += 0.2
        self.assertTrue(self.w.idle())
        evs = self.w.finish()
        self.assertFalse(self.w.leading)
        self.assertEqual(evs[0]["element"]["automation_id"], "search")
        self.assertEqual(evs[-1]["element"]["name"], "Search")             # typing went into the clicked field

    def test_a_nudge_is_not_a_takeover_but_a_sweep_is(self):
        for _ in range(3):
            self.assertFalse(self.w.feed("mouse_move", x=1, y=1))
        self.assertFalse(self.w.feed("mouse_up", x=1, y=1))                # release of an old press
        self.assertFalse(self.w.feed("key_down", key="Escape"))            # Esc is the stop key
        self.assertFalse(self.w.leading)
        for _ in range(T.MOVE_BURST):
            self.w.feed("mouse_move", x=1, y=1)
        self.assertTrue(self.w.leading)

    def test_summary_and_demo_file(self):
        self.w.locate = lambda x, y: {"name": "Search" if x < 50 else "الوارث", "role": "ListItem" if x >= 50
                                      else "Edit"}
        self.w.feed("mouse_down", x=10, y=10)
        self.w.feed("mouse_up", x=10, y=10)
        self.clk.t += 0.5
        for ch in "الوارث":
            self.w.feed("key_down", key=ch)
            self.w.feed("key_up", key=ch)
        self.clk.t += 0.5
        self.w.feed("mouse_down", x=80, y=80)
        self.w.feed("mouse_up", x=80, y=80)
        evs = self.w.finish()
        line = T.summary(evs)
        self.assertEqual(line, "you showed me: click 'Search' → type 'الوارث' → click 'الوارث'")
        d = tempfile.mkdtemp()
        p = T.save_demo("Send the file to الوارث", evs, d)
        self.assertTrue(p.exists())
        self.assertTrue(p.name.startswith("send-the-file-to-الوارث-"))
        data = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(data["summary"], line)
        self.assertEqual(data["source"], "takeover")
        self.assertEqual([a["kind"] for a in data["actions"]], ["click", "text", "click"])
        from merope.rea import trace
        self.assertEqual(len(trace.normalise([trace.Event.from_dict(e) for e in data["events"]])), len(evs))

    def test_password_is_masked(self):
        self.w.locate = lambda x, y: {"name": "Password", "role": "Edit", "is_password": True}
        self.w.feed("mouse_down", x=1, y=1)
        self.w.feed("mouse_up", x=1, y=1)
        for ch in "secret":
            self.w.feed("key_down", key=ch)
        line = T.summary(self.w.finish())
        self.assertNotIn("secret", line)
        self.assertIn("••••", line)


# ------------------------------------------------------------------------------------------- the drive
class FakeBlocker:
    def __init__(self):
        self.on_user, self.leading, self.stopped = None, False, False

    def pause(self, on=True):
        pass

    def stop(self):
        self.stopped = True


class Drive(DA.Patched):
    def test_halo_on_steps_off(self):
        app = DA.App(['{"action":"key","keys":"ctrl+s","summary":"Saving the file"}',
                      '{"action":"done","evidence":"Sent label next to the button"}'])
        app.fx = RecFx()
        d = DA.make(app)
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        halos = app.fx.halos()
        self.assertTrue(halos[0]["on"])
        self.assertEqual(halos[0]["rect"], list(DA.WIN.rect))                # the window she works in
        self.assertIn(2, [h.get("step") for h in halos])                     # step count updated
        self.assertEqual(halos[-1], {"op": "halo", "on": False})
        says = [c["text"] for c in app.fx.sent if c.get("op") == "cursor_say"]
        self.assertEqual(says, ["Saving the file"])

    def test_halo_off_when_it_breaks(self):
        app = DA.App([])
        app.fx = RecFx()
        d = DA.make(app)
        with mock.patch.object(drive.Driver, "_run", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                d.run()
        self.assertEqual(app.fx.halos()[-1], {"op": "halo", "on": False})

    def test_user_takes_over_and_teaches(self):
        clk = Clock()
        watch = T.TakeoverWatch(clock=clk, locate=lambda x, y: {"name": "Search" if x < 50 else "الوارث",
                                                                "role": "Edit" if x < 50 else "ListItem"})
        blocker = FakeBlocker()

        class App(DA.App):
            n = 0

            def complete(s, system, text, images=(), **k):
                if system == drive.SYSTEM or system.startswith("You operate"):
                    s.n += 1
                    if s.n == 1:      # while she thinks, the user clicks and types
                        for kw in ({"kind": "mouse_down", "x": 10, "y": 10}, {"kind": "mouse_up", "x": 10, "y": 10}):
                            if blocker.on_user(**kw):
                                blocker.leading = True
                        for ch in "الوارث":
                            blocker.on_user(kind="key_down", key=ch)
                        blocker.on_user(kind="mouse_down", x=80, y=80)
                        blocker.on_user(kind="mouse_up", x=80, y=80)
                return super().complete(system, text, images, **k)

        app = App(['{"action":"key","keys":"ctrl+s","summary":"stale"}',
                   '{"action":"done","evidence":"Sent label next to the button"}'])
        app.cfg["drive"]["block_input"] = True
        app.fx = RecFx()
        d = DA.make(app)
        d._make_blocker = lambda: blocker
        d._make_watch = lambda: watch
        d.demo_dir = tempfile.mkdtemp()

        def tick(s):
            clk.t += 0.5
        with mock.patch.object(drive.time, "sleep", tick):
            out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertIn("you showed me: click 'Search' → type 'الوارث' → click 'الوارث'", out)
        self.assertEqual(d.p.keys, [])                                       # her stale step never ran
        self.assertIn(T.LEAD_LABEL, [h.get("label") for h in app.fx.halos()])
        self.assertFalse(blocker.leading)                                    # control back to her
        self.assertTrue(blocker.stopped)
        files = list(Path(d.demo_dir).glob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertIn("showed", app.prompts[-2][1] + app.prompts[-1][1] + "".join(t for _, t in app.prompts))

    def test_learning_can_be_turned_off(self):
        app = DA.App(['{"action":"done","evidence":"Sent label next to the button"}'])
        app.cfg["drive"].update(block_input=True, learn_from_takeover=False)
        app.fx = RecFx()
        d = DA.make(app)
        blocker = FakeBlocker()
        d._make_blocker = lambda: blocker
        d.run()
        self.assertIsNone(d.watch)
        self.assertIsNone(blocker.on_user)


# ------------------------------------------------------------------------------------------- macros
class Macros(unittest.TestCase):
    def test_recipe_runs_under_the_halo_and_talks(self):
        class Mod:
            NAME = "demo"

            @staticmethod
            def go(ctx, args):
                ctx.step("searched chats for 'Alwarith'")
                return macros.finished(["ok"])
            ACTIONS = {"go": go}

        class App:
            fx = RecFx()
        p = mock.Mock()
        p.foreground.return_value = DA.WIN
        p.is_own_window.return_value = False
        with mock.patch.dict(macros.REGISTRY, {"demo": Mod, "whatsapp": Mod}, clear=True):
            r = macros.run(App, {"app": "demo", "action": "go"}, p=p)
        self.assertTrue(r["ok"], r)
        halos = App.fx.halos()
        self.assertTrue(halos[0]["on"])
        self.assertEqual(halos[1]["step"], 1)
        self.assertEqual(halos[-1], {"op": "halo", "on": False})
        self.assertIn({"op": "cursor_say", "text": "Searched chats for Alwarith"}, App.fx.sent)


if __name__ == "__main__":
    unittest.main()
