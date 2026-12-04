"""The rebuilt drive (merope/drive.py): CONTROLS from the accessibility tree, set-of-mark, element actions and their
fallbacks, strict verification (unknown is never a pass), typed endings, settle before each screenshot, the
elevated-window stop, zoom, and snap's name check. Everything runs against a fake merope.plat: no real input."""
import base64
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image  # noqa: E402

from merope import capture, drive, driveverify as V, snap, winput  # noqa: E402
from merope.plat.base import Element, Window  # noqa: E402


def _jpeg(w=1280, h=720):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (30, 30, 40)).save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode()


JPG = _jpeg()


def shot():
    # a 2560x1440 monitor sent at 1280x720
    return capture.Shot(images=[(JPG, "Screenshot.")], left=0, top=0, width=2560, height=1440, img_w=1280, img_h=720)


WIN = Window(handle=5, title="Untitled - Notepad", app="Notepad.exe", pid=99, rect=(0, 0, 2560, 1440))


class FakePlat:
    name = "win"

    def __init__(self, elevated=False):
        self.elevated = elevated
        self.sent = False          # the "Send" button was invoked
        self.text = ""
        self.invoked, self.clicks, self.keys = [], [], []
        self.settles = 0
        self.stranded = 0
        self.invoke_ok = True
        self.set_ok = True

    def foreground(self):
        return WIN

    def is_own_window(self, w):
        return False

    def window_elevated(self, w):
        return self.elevated

    def wait_screen_settle(self, **kw):
        self.settles += 1
        return True

    def ax_tree(self, window=None, max_nodes=150, visible_only=True):
        els = [Element("e0", "Untitled - Notepad", "Window", (0, 0, 2560, 1440), depth=0),
               Element("e1", "Text editor", "Document", (0, 60, 2560, 1300), value=self.text, patterns=["value"],
                       depth=1),
               Element("e2", "File", "MenuItem", (0, 30, 40, 20), patterns=["expand"], depth=2),
               Element("e3", "Send", "Button", (2400, 1380, 100, 40), patterns=["invoke"], depth=2),
               Element("e3b", "Send", "Button", (2400, 1380, 100, 40), patterns=["invoke"], depth=3),  # duplicate
               Element("e4", "", "Group", (10, 10, 5, 5), depth=2),                                    # tiny, unnamed
               Element("e5", "Offscreen", "Button", (4000, 100, 50, 20), patterns=["invoke"], depth=2)]
        for i in range(10):
            els.append(Element(f"t{i}", f"Label {i}", "Text", (100, 200 + 30 * i, 200, 20), depth=2))
        if self.sent:
            els.append(Element("e9", "Sent", "Text", (2300, 1300, 80, 20), depth=2))
        return els

    def ax_invoke(self, el):
        self.invoked.append(el.name)
        if el.name == "Send":
            self.sent = True
        return "invoke" if self.invoke_ok else ""

    def ax_set_value(self, el, text):
        if self.set_ok:
            self.text = text
        return self.set_ok

    def ax_focused(self):
        return Element("f", "Text editor", "Document", (0, 60, 2560, 1300), value=self.text)

    def click(self, x, y, button="left", count=1):
        self.clicks.append((x, y, button, count))
        return True

    def scroll(self, x, y, dy=0, dx=0):
        return True

    def press_combo(self, c):
        self.keys.append(c)
        return True

    def cursor_pos(self):
        return (5, 5)

    def launch_app(self, name, wait_s=8.0):
        return WIN if name.lower() == "notepad" else None

    def focus_window(self, w, timeout_s=0.6):
        return True

    def open_url(self, url):
        return True

    def open_path(self, p):
        return True

    def release_stranded_keys(self):
        self.stranded += 1
        return []


class FakeFx:
    def __init__(self):
        self.marks = []

    def set_monitor(self, *a):
        pass

    def draw(self, m):
        self.marks.append(m)

    def send(self, **k):
        pass


class Provider:
    s = {"coords": "pixels"}


class App:
    """complete() answers drive steps from `steps`, checks from `verdicts`, the final check from `finals`."""

    def __init__(self, steps, verdicts=(), finals=('{"ok":true,"why":"Sent is shown"}',)):
        self.cfg = {"drive": {"preview_s": 0, "block_input": False}, "permissions": {"mode": "auto"},
                    "vision": {"snap_to_controls": False}}
        self.steps, self.verdicts, self.finals = list(steps), list(verdicts), list(finals)
        self.prompts, self.images = [], []
        self.provider = Provider()
        self.fx = FakeFx()
        self.turn_id = 1
        self.asked = []

    def complete(self, system, text, images=(), **k):
        self.prompts.append((system[:30], text))
        self.images.append(list(images))
        if system == V.VERIFY_SYSTEM:
            return self.verdicts.pop(0) if self.verdicts else '{"ok":true,"why":"looks right"}'
        if system == drive.FINAL_SYSTEM:
            return self.finals.pop(0) if self.finals else '{"ok":"unsure","why":"?"}'
        return self.steps.pop(0) if self.steps else '{"action":"cannot","reason":"script ran out"}'

    def set_state(self, *a):
        pass

    def consent(self, *a, **k):
        self.asked.append(a[0])
        return "deny"

    def cancel(self):
        pass


class FakeAsks:
    """A fake askuser.Asks: a "Your turn" card is recorded and answered Stop at once, so a test never waits on a
    real prompt."""

    def __init__(self):
        self.asked = []

    def ask(self, question, options=(), cancelled=None, *a, **k):
        self.asked.append(question)
        return drive.STOP

    def answer(self, text):
        return False


def make(app, p=None, goal="press Send in the editor"):
    d = drive.Driver(app, goal, 6, lambda: False, "press send")
    d.p = p or FakePlat()
    # the never-list looks at the window under a pixel / in front: answer for the fake screen, not the real desktop
    d.point_ident = lambda x, y: {}
    d.never_ident = lambda w: {}
    d.asker = FakeAsks()
    d.vlog = V.StepLog("t-" + str(id(d)), Path(tempfile.mkdtemp()))
    d.focus_info = lambda: {"ok": False}
    return d


class Patched(unittest.TestCase):
    def setUp(self):
        self.patches = [mock.patch.object(capture, "grab", lambda *a, **k: shot()),
                        mock.patch.object(drive.time, "sleep", lambda s: None),
                        mock.patch.object(winput, "cursor_pos", lambda: (5, 5)),
                        mock.patch.object(winput, "release_modifiers", lambda: None)]
        for x in self.patches:
            x.start()

    def tearDown(self):
        for x in self.patches:
            x.stop()


class Parse(unittest.TestCase):
    def test_element_and_direct_actions(self):
        a = drive.parse_action('{"action":"click_element","id":"[12]","summary":"Send it"}')
        self.assertEqual((a["action"], a["id"]), ("click_element", 12))
        a = drive.parse_action('{"action":"fill_element","id":3,"text":"hi","submit":true}')
        self.assertEqual((a["text"], a["submit"]), ("hi", True))
        self.assertEqual(drive.parse_action('{"action":"launch","app":"Notepad"}')["app"], "Notepad")
        self.assertEqual(drive.parse_action('{"action":"open_app","name":"Paint"}')["action"], "launch")
        self.assertEqual(drive.parse_action('{"action":"zoom","x":1,"y":2,"w":30,"h":40}')["w"], 30.0)
        self.assertEqual(drive.parse_action('{"action":"scroll_element","id":2,"dy":-2}')["dy"], -2)
        self.assertEqual(drive.parse_action('{"action":"cannot","reason":"locked"}')["reason"], "locked")
        for bad in ('{"action":"click_element"}', '{"action":"open_url","url":"file:///c:/x"}',
                    '{"action":"zoom","x":1,"y":2,"w":0,"h":4}', '{"action":"done","summary":"ok"}',
                    '{"action":"launch"}'):
            with self.assertRaises(ValueError, msg=bad):
                drive.parse_action(bad)
        a = drive.parse_action('{"action":"done","evidence":"the Sent label shows"}')
        self.assertEqual(a["evidence"], "the Sent label shows")


class Controls(unittest.TestCase):
    def test_list_is_deduped_capped_and_in_screenshot_pixels(self):
        els = FakePlat().ax_tree()
        ctrls = drive.build_controls(els, shot())
        names = [e.name for _, e in ctrls]
        self.assertEqual(names.count("Send"), 1)                 # duplicate subtree dropped
        self.assertNotIn("Offscreen", names)                     # centre off this monitor
        self.assertNotIn("Untitled - Notepad", names)            # the window root
        self.assertEqual([n for n, _ in ctrls], list(range(1, len(ctrls) + 1)))
        txt = drive.format_controls(ctrls, shot(), "pixels")
        self.assertIn('Button "Send" (1225,700)', txt)           # (2450,1400) physical -> /2
        self.assertLessEqual(len(drive.build_controls(els * 30, shot(), cap=5)), 5)

    def test_interactive_named_first_under_the_cap(self):
        els = FakePlat().ax_tree()
        kept = [e.name for _, e in drive.build_controls(els, shot(), cap=3)]
        self.assertIn("Send", kept)
        self.assertIn("File", kept)
        self.assertFalse(any(k.startswith("Label") for k in kept))

    def test_set_of_mark_keeps_the_image_size(self):
        els = FakePlat().ax_tree()
        ctrls = drive.build_controls(els, shot())
        out = drive.mark_image(JPG, ctrls, shot())
        img = Image.open(io.BytesIO(base64.b64decode(out)))
        self.assertEqual(img.size, (1280, 720))
        self.assertNotEqual(out, JPG)


class Run(Patched):
    def test_click_element_verified_by_ax_then_done(self):
        app = App(['{"action":"click_element","id":%d,"summary":"press Send","expect":"a \\"Sent\\" label appears"}',
                   '{"action":"done","evidence":"Sent label next to the button"}'])
        p = FakePlat()
        d = make(app, p)
        num = next(n for n, e in drive.build_controls(p.ax_tree(), shot()) if e.name == "Send")
        app.steps[0] = app.steps[0] % num
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertEqual(p.invoked, ["Send"])
        self.assertIn("AX: a control named 'Sent' is there", out)
        first = app.prompts[0][1]
        self.assertIn("CONTROLS:", first)
        self.assertIn('Button "Send"', first)
        self.assertIn("Foreground window", first)
        self.assertFalse(any(s.startswith("You check ONE") for s, _ in app.prompts))  # AX answered, no model check
        self.assertGreaterEqual(p.settles, 2)                     # settle before each look
        self.assertEqual(p.stranded, 1)                           # stranded keys released at the end
        self.assertIn("Numbered marks", app.images[0][0][1])

    def test_fill_element_read_back_is_the_proof(self):
        app = App(['{"action":"fill_element","id":1,"text":"hello"}', '{"action":"done","evidence":"hello typed"}'])
        p = FakePlat()
        d = make(app, p)
        out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertEqual(p.text, "hello")
        self.assertIn("holds the text (read back)", out)

    def test_failed_invoke_counts_as_a_failure_and_ends_failed(self):
        app = App(['{"action":"click_element","id":1}'] * 3)
        p = FakePlat()
        p.invoke_ok = False
        out = make(app, p).run()
        self.assertTrue(out.startswith("ending: Failed"), out)

    def test_unknown_control_id_is_reported_back(self):
        app = App(['{"action":"click_element","id":999}', '{"action":"cannot","reason":"no such control"}'])
        out = make(app).run()
        self.assertIn("there is no control [999]", out)
        self.assertTrue(out.startswith("ending: Failed"))

    def test_unknown_verdict_is_rechecked_once_then_could_not_see(self):
        app = App(['{"action":"key","keys":"ctrl+s","expect":"saved"}'], verdicts=["gibberish", "still nothing"])
        d = make(app)
        with mock.patch.object(winput, "wait_modifiers_released", lambda *a: True), \
                mock.patch.object(winput, "press_combo", lambda k: 1), mock.patch.object(winput, "parse_combo",
                                                                                         lambda k: None):
            out = d.run()
        self.assertTrue(out.startswith("ending: CouldNotSee"), out)
        self.assertEqual(sum(1 for s, _ in app.prompts if s.startswith("You check ONE")), 2)

    def test_unsure_then_sure_passes(self):
        app = App(['{"action":"key","keys":"ctrl+s","expect":"saved"}', '{"action":"done","evidence":"saved"}'],
                  verdicts=['{"ok":"unsure","why":"blurry"}', '{"ok":true,"why":"title lost the star"}'])
        d = make(app)
        with mock.patch.object(winput, "wait_modifiers_released", lambda *a: True), \
                mock.patch.object(winput, "press_combo", lambda k: 1), mock.patch.object(winput, "parse_combo",
                                                                                         lambda k: None):
            out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)

    def test_done_needs_the_final_check(self):
        app = App(['{"action":"done","evidence":"it is sent"}', '{"action":"cannot","reason":"not sent"}'],
                  finals=['{"ok":false,"why":"nothing was sent"}'])
        out = make(app).run()
        self.assertTrue(out.startswith("ending: Failed"), out)
        self.assertIn("REJECTED", out)
        app = App(['{"action":"done","evidence":"it is sent"}'], finals=["?", '{"ok":"unsure"}'])
        out = make(app).run()
        self.assertTrue(out.startswith("ending: CouldNotSee"), out)

    def test_elevated_window_stops_with_a_clear_message(self):
        app = App(['{"action":"click_element","id":1}'])
        out = make(app, FakePlat(elevated=True)).run()
        self.assertTrue(out.startswith("ending: SafetyStop"), out)
        self.assertIn("runs as admin; I can't control it", out)
        self.assertEqual(app.prompts, [])

    def test_step_limit_is_out_of_agent_messages(self):
        app = App(['{"action":"wait","seconds":0}'] * 10)
        d = make(app)
        d.max_steps = 2
        out = d.run()
        self.assertTrue(out.startswith("ending: OutOfAgentMessages"), out)

    def test_zoom_is_not_a_step_and_rides_along(self):
        app = App(['{"action":"zoom","x":0,"y":0,"w":100,"h":50}', '{"action":"cannot","reason":"read it"}'])
        d = make(app)
        d.max_steps = 1

        def fake_zoom(a, s, c):
            d.zoom_img = (JPG, "ZOOM: close-up")
            return "zoom on x 0-100"
        d._zoom = fake_zoom
        out = d.run()
        self.assertTrue(out.startswith("ending: Failed"), out)          # cannot, not the step limit
        self.assertEqual(app.images[1][-1][1], "ZOOM: close-up")

    def test_launch_is_direct(self):
        app = App(['{"action":"launch","app":"Notepad"}', '{"action":"done","evidence":"Notepad is open"}'])
        out = make(app).run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertIn("Notepad", out)

    def test_declined_send_is_remembered_for_the_turn(self):
        from merope import guard as G
        app = App(['{"action":"click_element","id":%d,"summary":"press Send"}'])
        p = FakePlat()
        num = next(n for n, e in drive.build_controls(p.ax_tree(), shot()) if e.name == "Send")
        app.steps[0] = app.steps[0] % num
        d = make(app, p, goal="look at the editor")
        d.user_text = "look at the editor"
        out = d.run()
        self.assertTrue(out.startswith("ending: SafetyStop"), out)
        self.assertEqual(len(app.asked), 1)
        d2 = make(app, p, goal="look at the editor")
        d2.user_text = "look"
        with self.assertRaises(drive.StopDrive):
            d2.check_step({"action": "click", "summary": "press Send"}, None, {"name": "Send"})
        self.assertEqual(len(app.asked), 1)
        self.assertFalse(p.sent)
        del G


class Pixels(Patched):
    def test_pixel_click_still_works_as_fallback(self):
        app = App(['{"action":"click","x":640,"y":360,"summary":"click the middle","expect":"x"}',
                   '{"action":"done","evidence":"clicked"}'])
        d = make(app)
        sent = []
        with mock.patch.object(winput, "move_to", lambda *a, **k: None), \
                mock.patch.object(winput, "send", lambda i: sent.append(i) or len(i)), \
                mock.patch.object(drive.Driver, "_scroll_comp", lambda self, s, gx, gy: (gx, gy, "")):
            out = d.run()
        self.assertTrue(out.startswith("ending: Finished"), out)
        self.assertEqual(d.last_xy, (1280, 720))
        self.assertTrue(sent)


class AxAssert(unittest.TestCase):
    def els(self, *names):
        return [Element(f"e{i}", n, "Button", (0, 0, 10, 10)) for i, n in enumerate(names + ("x",) * 20)]

    def test_quotes_keep_apostrophes(self):
        self.assertEqual(drive._QUOTED.findall('a "Don\'t save" button'), ["Don't save"])
        self.assertEqual(drive._QUOTED.findall("click 'Don't save' and the 'hello. Modified.' tab is gone"),
                         ["Don't save", "hello. Modified."])
        self.assertEqual(drive._QUOTED.findall("it's the user's file"), [])

    def test_exists_gone_title_value(self):
        self.assertEqual(drive.ax_assert('a "Send" button appears', self.els("Send"))[0], True)
        self.assertEqual(drive.ax_assert('a "Send" button appears', self.els("Attach"))[0], False)
        self.assertEqual(drive.ax_assert('the "Save as" dialog closes', self.els("Attach"))[0], True)
        self.assertEqual(drive.ax_assert('the "Save as" dialog closes', self.els("Save as"))[0], False)
        self.assertEqual(drive.ax_assert('title shows "notes.txt"', self.els(), "notes.txt - Notepad")[0], True)
        foc = Element("f", "Search", "Edit", (0, 0, 1, 1), value="Da Brothers")
        self.assertEqual(drive.ax_assert('the box holds "Da Brothers"', self.els(), "", foc)[0], True)
        self.assertEqual(drive.ax_assert("menu opens", self.els())[0], None)
        self.assertEqual(drive.ax_assert('"Send" appears', [Element("e", "x", "Pane", (0, 0, 1, 1))])[0], None)


class Snap(unittest.TestCase):
    def test_names_disagree(self):
        self.assertTrue(snap.names_disagree("Send button", "Attach"))
        self.assertFalse(snap.names_disagree("Send button", "Send 1 selected"))
        self.assertFalse(snap.names_disagree("search box", "Search or start a new chat"))
        self.assertFalse(snap.names_disagree("", "Attach"))
        self.assertFalse(snap.names_disagree("the button", "Attach"))   # nothing named: no opinion

    def test_snap_refuses_a_disagreeing_control(self):
        def fake_frame(px, py, wh, disp, deadline_s=0.3):
            snap._last.name = "Attach"
            return (100, 100, 140, 140)
        with mock.patch.object(snap, "control_frame_near", fake_frame), mock.patch.object(snap, "_scale", lambda: 1):
            out = snap.snap_mark({"type": "point", "x": 50, "y": 50}, (0, 0, 2560, 1440), target="Send")
            self.assertNotIn("snapped", out)
            self.assertEqual(out["snap_refused"], "Attach")
            out = snap.snap_mark({"type": "point", "x": 50, "y": 50}, (0, 0, 2560, 1440), target="Attach file")
            self.assertTrue(out["snapped"])

    def test_target_words(self):
        self.assertEqual(drive._target_words({"summary": "click the Send button", "expect": ""}), "Send")
        self.assertEqual(drive._target_words({"summary": "x", "expect": 'a "Done" label'}), "Done")


if __name__ == "__main__":
    unittest.main()
