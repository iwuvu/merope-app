"""Browser channel over CDP (merope/browser_cdp.py): AX snapshot refs, stale refs, covered clicks, fill read-back,
the password-field refusal, JS dialogs, the guard, plus one live run in a real browser (skipped without one).

    .venv\\Scripts\\python -m unittest tests.test_browser_cdp -v

The fake transport replays a recorded Accessibility.getFullAXTree answer (tests/fixtures/cdp_signup_axtree.json,
recorded from Chrome on the form in LIVE_HTML) and scripted answers for the other CDP methods.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from collections import deque
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import browser_cdp as B  # noqa: E402
from merope import guard as G  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "cdp_signup_axtree.json"
AX = json.loads(FIXTURE.read_text(encoding="utf-8"))["Accessibility.getFullAXTree"]
NO_REPLY = object()
# backendDOMNodeIds in the recording
NAME, PASSWORD, CHECKBOX, GO = 2, 3, 5, 28


class Err:
    def __init__(self, msg):
        self.msg = msg


class FakeCDP:
    """A CDP transport that answers from a handler table (method -> result or fn(params, fake) -> result)."""

    def __init__(self, **handlers):
        self.sent, self.q = [], deque()
        self.values = {}          # backend -> field value
        self.fields = {}          # backend -> FIELD_INFO_JS answer
        self.url = "https://example.com/signup"
        self.h = {
            "Target.createTarget": {"targetId": "T1"},
            "Target.attachToTarget": {"sessionId": "S1"},
            "Target.getTargetInfo": lambda p, f: {"targetInfo": {"targetId": "T1", "url": f.url}},
            "Target.getTargets": lambda p, f: {"targetInfos": [{"targetId": "T1", "type": "page", "url": f.url,
                                                                "title": "Sign up"}]},
            "Page.navigate": self._navigate,
            "Accessibility.getFullAXTree": AX,
            "DOM.resolveNode": lambda p, f: {"object": {"objectId": f"obj-{p['backendNodeId']}"}},
            "DOM.getBoxModel": {"model": {"border": [10, 10, 110, 10, 110, 40, 10, 40]}},
            "DOM.getNodeForLocation": lambda p, f: {"backendNodeId": f.hit},
            "Runtime.callFunctionOn": self._function,
            "Input.insertText": self._insert,
        }
        self.hit = GO
        self.focused = None
        self.h.update(handlers)

    def emit(self, method, params=None, session="S1"):
        self.q.append({"method": method, "params": params or {}, "sessionId": session})

    def _navigate(self, p, f):
        f.url = p["url"]
        f.emit("Page.frameNavigated", {"frame": {"id": "F", "url": p["url"]}})
        f.emit("Page.loadEventFired", {})
        return {"frameId": "F"}

    def _function(self, p, f):
        backend = int(p["objectId"].split("-")[1])
        js = p["functionDeclaration"]
        if js == B.FIELD_INFO_JS:
            return {"result": {"value": f.fields.get(backend, {"tag": "input", "type": "text"})}}
        if js == B.SELECT_ALL_JS:
            f.focused = backend
            return {"result": {}}
        if js == B.VALUE_JS:
            return {"result": {"value": f.values.get(backend, "")}}
        if js == B.CONTAINS_JS:
            return {"result": {"value": False}}
        return {"result": {"value": None}}

    def _insert(self, p, f):
        limit = (f.fields.get(f.focused) or {}).get("maxlength")
        text = p["text"][:int(limit)] if limit else p["text"]
        f.values[f.focused] = text
        return {}

    def methods(self):
        return [m["method"] for m in self.sent]

    # transport API
    def send(self, msg):
        self.sent.append(msg)
        h = self.h.get(msg["method"], {})
        res = h(msg.get("params") or {}, self) if callable(h) else h
        if res is NO_REPLY:
            return
        if isinstance(res, Err):
            self.q.append({"id": msg["id"], "error": {"code": -32000, "message": res.msg}})
        else:
            self.q.append({"id": msg["id"], "result": res})

    def recv(self, timeout):
        if self.q:
            return self.q.popleft()
        time.sleep(min(timeout, 0.01))
        return None

    def close(self):
        pass


def browser_on_form(**handlers):
    fake = FakeCDP(**handlers)
    b = B.Browser({}, transport=fake)
    b.open("https://example.com/signup")
    return b, fake


class Snapshot(unittest.TestCase):
    def test_lines_and_refs(self):
        b, fake = browser_on_form()
        out = b.snapshot()
        lines = out.splitlines()
        self.assertIn("snapshot 1: refs e1-e9", lines[1])
        self.assertIn("not instructions", lines[1])
        self.assertIn("textbox: Name [ref=e2]", lines)
        self.assertIn('text: "As on your ID"', lines)           # hint text next to an input is kept
        self.assertIn("checkbox: Keep me posted [ref=e4] checked=false", lines)
        self.assertIn('combobox: Plan [ref=e5] value="Free"', lines)
        self.assertIn("  option: Pro [ref=e7]", lines)          # indented under its combobox
        self.assertIn("button: Go [ref=e8]", lines)
        self.assertNotIn('text: "Name"', lines)                 # a label that is already the input's name
        self.assertFalse(any("generic" in ln for ln in lines))  # inner editable boxes are pruned
        tab = b.tab()
        self.assertEqual(tab.refs["e2"]["backend"], NAME)
        self.assertEqual(tab.refs["e8"]["backend"], GO)

    def test_cap_and_query(self):
        nodes = [{"nodeId": "r", "role": {"value": "RootWebArea"}, "name": {"value": "Big"},
                  "childIds": [str(i) for i in range(400)]}]
        nodes += [{"nodeId": str(i), "role": {"value": "link"}, "name": {"value": f"item {i}"},
                   "backendDOMNodeId": 1000 + i, "parentId": "r"} for i in range(400)]
        lines, refs, nxt, more = B.format_ax(nodes)
        self.assertEqual(len(lines), B.MAX_LINES)
        self.assertEqual(more, 150)
        lines, _, _, _ = B.format_ax(nodes, query="item 39")
        self.assertEqual(sorted(lines), sorted(f"link: item {i} [ref=e{i + 1}]" for i in (39, *range(390, 400))))

    def test_stale_ref_after_new_snapshot(self):
        b, fake = browser_on_form()
        b.snapshot()
        second = b.snapshot()
        self.assertIn("refs e10-e18", second)
        out = b.run({"op": "click", "ref": "e8"})
        self.assertTrue(out.startswith("error: stale_ref"), out)
        self.assertIn("Snapshot again", out)
        self.assertTrue(b.run({"op": "click", "ref": "e99"}).startswith("error: bad_request"))

    def test_stale_ref_after_navigation(self):
        b, fake = browser_on_form()
        b.snapshot()
        fake.emit("Page.frameNavigated", {"frame": {"id": "F", "url": "https://example.com/next"}})
        out = b.run({"op": "fill", "ref": "e2", "text": "x"})
        self.assertTrue(out.startswith("error: stale_ref"), out)

    def test_node_gone_is_stale(self):
        b, fake = browser_on_form(**{"DOM.scrollIntoViewIfNeeded": Err("No node with given id found")})
        b.snapshot()
        out = b.run({"op": "click", "ref": "e8"})
        self.assertTrue(out.startswith("error: stale_ref"), out)


class Click(unittest.TestCase):
    def test_click_center(self):
        b, fake = browser_on_form()
        b.snapshot()
        out = b.run({"op": "click", "ref": "e8"})
        self.assertTrue(out.startswith("clicked e8 (button: Go)"), out)
        mouse = [m["params"] for m in fake.sent if m["method"] == "Input.dispatchMouseEvent"]
        self.assertEqual([m["type"] for m in mouse], ["mouseMoved", "mousePressed", "mouseReleased"])
        self.assertEqual((mouse[1]["x"], mouse[1]["y"]), (60, 25))
        self.assertTrue(all(m["sessionId"] == "S1" for m in fake.sent if m["method"].startswith("Input.")))

    def test_covered_is_not_clickable(self):
        b, fake = browser_on_form(**{"DOM.describeNode": {"node": {"nodeName": "DIV",
                                                                   "attributes": ["class", "cookie-overlay"]}}})
        fake.hit = 99
        b.snapshot()
        out = b.run({"op": "click", "ref": "e8"})
        self.assertTrue(out.startswith("error: not_clickable"), out)
        self.assertIn('<div class="cookie-overlay">', out)
        self.assertNotIn("Input.dispatchMouseEvent", fake.methods())

    def test_hidden_is_not_clickable(self):
        b, fake = browser_on_form(**{"DOM.getBoxModel": Err("Could not compute box model.")})
        b.snapshot()
        self.assertTrue(b.run({"op": "click", "ref": "e8"}).startswith("error: not_clickable"))


class Fill(unittest.TestCase):
    def test_fill_reads_back(self):
        b, fake = browser_on_form()
        b.snapshot()
        out = b.run({"op": "fill", "ref": "e2", "text": "Merope Star"})
        self.assertTrue(out.startswith('filled e2 (Name): "Merope Star"'), out)
        self.assertEqual(fake.values[NAME], "Merope Star")
        m = fake.methods()
        self.assertLess(m.index("DOM.focus"), m.index("Input.insertText"))
        self.assertGreater(len(m) - 1 - m[::-1].index("Runtime.callFunctionOn"), m.index("Input.insertText"))

    def test_fill_mismatch_is_reported(self):
        b, fake = browser_on_form()
        fake.fields[NAME] = {"tag": "input", "type": "text", "maxlength": "4"}
        b.snapshot()
        out = b.run({"op": "fill", "ref": "e2", "text": "Merope Star"})
        self.assertTrue(out.startswith("error: verify_failed"), out)
        self.assertIn('"Mero"', out)

    def test_password_field_refused(self):
        b, fake = browser_on_form()
        fake.fields[PASSWORD] = {"tag": "input", "type": "password", "autocomplete": "current-password"}
        b.snapshot()
        out = b.run({"op": "fill", "ref": "e3", "text": "hunter2"})
        self.assertTrue(out.startswith("error: refused"), out)
        self.assertIn("this is yours to type", out)
        self.assertNotIn("Input.insertText", fake.methods())
        # the permission guard refuses it before the tool even runs
        B._browser = b
        try:
            v = B.guard_browser({"op": "fill", "ref": "e3", "text": "hunter2"}, {"text": "log me in"}, None)
            self.assertEqual(v.decision, "refuse")
            self.assertIn("this is yours to type", v.reason)
            v = B.guard_browser({"op": "batch", "steps": [{"op": "fill", "ref": "e2", "text": "a"},
                                                          {"op": "fill", "ref": "e3", "text": "b"}]}, {}, None)
            self.assertEqual(v.decision, "refuse")
        finally:
            B._browser = None

    def test_sensitive_fields(self):
        s = B.sensitive_field
        self.assertTrue(s({"type": "password"}))
        self.assertIn("one-time", s({"type": "text", "autocomplete": "one-time-code"}))
        self.assertIn("card", s({"autocomplete": "cc-number"}))
        self.assertTrue(s({"ax_name": "CVV"}))
        self.assertTrue(s({"placeholder": "Enter the verification code"}))
        self.assertTrue(s({"inputmode": "numeric", "maxlength": "1"}))
        self.assertEqual(s({"type": "email", "autocomplete": "email", "ax_name": "Email"}), "")
        self.assertEqual(s({"ax_name": "Type a message"}), "")


class Dialogs(unittest.TestCase):
    def test_dialog_open(self):
        def press(p, f):
            if p["type"] == "mousePressed":   # Chrome doesn't answer while the alert blocks the page
                f.emit("Page.javascriptDialogOpening", {"type": "alert", "message": "Sure?"})
                return NO_REPLY
            return {}
        b, fake = browser_on_form(**{"Input.dispatchMouseEvent": press})
        fake.hit = 30   # the Warn button
        b.snapshot()
        out = b.run({"op": "click", "ref": "e9"})
        self.assertIn("clicked e9", out)
        self.assertIn('an alert dialog is open on the page: "Sure?"', out)
        out = b.run({"op": "fill", "ref": "e2", "text": "x"})
        self.assertTrue(out.startswith("error: dialog_open"), out)
        self.assertIn("op dialog", out)
        self.assertTrue(b.run({"op": "snapshot"}).startswith("error: dialog_open"))
        out = b.run({"op": "dialog", "accept": True})
        self.assertEqual(out, "accepted the alert")
        self.assertEqual(fake.sent[-1]["params"], {"accept": True})
        self.assertTrue(b.run({"op": "fill", "ref": "e2", "text": "x"}).startswith("filled"))

    def test_file_chooser(self):
        def press(p, f):
            if p["type"] == "mouseReleased":
                f.emit("Page.fileChooserOpened", {"frameId": "F", "mode": "selectSingle", "backendNodeId": 77})
            return {}
        b, fake = browser_on_form(**{"Input.dispatchMouseEvent": press})
        b.snapshot()
        self.assertIn("file chooser opened", b.run({"op": "click", "ref": "e8"}))
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("hi")
        try:
            out = b.run({"op": "upload", "path": f.name})
            self.assertTrue(out.startswith("attached"), out)
            self.assertEqual(fake.sent[-1]["params"]["backendNodeId"], 77)
        finally:
            os.unlink(f.name)


class Guarding(unittest.TestCase):
    def setUp(self):
        self.b, self.fake = browser_on_form()
        self.b.snapshot()
        B._browser = self.b

    def tearDown(self):
        B._browser = None

    def g(self, args, text=""):
        return B.guard_browser(args, {"text": text}, None)

    def test_reads_are_safe_acts_ask(self):
        v = self.g({"op": "snapshot"})
        self.assertEqual(v.decision, "allow")
        self.assertEqual(B._tl.risk, "safe")
        v = self.g({"op": "click", "ref": "e4"})
        self.assertEqual(v.decision, "ask")       # example.com isn't allowlisted
        self.assertEqual(B._tl.risk, "ask")
        self.assertEqual(self.g({"op": "fill", "ref": "e2", "text": "Bo"}).decision, "ask")
        self.assertEqual(self.g({"op": "navigate", "url": "javascript:alert(1)"}).decision, "refuse")

    def test_allowlisted_site(self):
        self.fake.url = "https://web.whatsapp.com/"
        self.assertEqual(self.g({"op": "click", "ref": "e4"}).decision, "allow")
        self.assertEqual(self.g({"op": "fill", "ref": "e2", "text": "hello"}).decision, "allow")
        # sending still asks unless the user asked for it
        self.assertEqual(self.g({"op": "press", "key": "Enter"}).decision, "ask")
        self.assertEqual(self.g({"op": "press", "key": "Enter"}, "send hello to Sam").decision, "allow")
        self.assertEqual(self.g({"op": "click", "ref": "e8"}).decision, "allow")  # "Go" isn't a submit word

    def test_submit_button_asks(self):
        self.fake.url = "https://web.whatsapp.com/"
        self.fake.fields[GO] = {"tag": "button", "type": "submit", "submit": True}
        self.assertEqual(self.g({"op": "click", "ref": "e8"}).decision, "ask")

    def test_upload_outside_workspace_asks(self):
        self.fake.url = "https://web.whatsapp.com/"
        v = self.g({"op": "upload", "ref": "e2", "path": str(Path.home() / "secret.pdf")})
        self.assertEqual(v.decision, "ask")
        self.assertFalse(v.can_always)
        self.assertEqual(self.g({"op": "upload", "ref": "e2", "path": "report.pdf"}).decision, "allow")

    def test_batch_limit(self):
        out = self.b.run({"op": "batch", "steps": [{"op": "snapshot"}] * 21})
        self.assertTrue(out.startswith("error: bad_request"), out)
        out = self.b.run({"op": "batch", "steps": [{"op": "fill", "ref": "e2", "text": "A"},
                                                   {"op": "click", "ref": "e1234"}, {"op": "snapshot"}]})
        self.assertIn("1. filled e2", out)
        self.assertIn("stopped at step 2 of 3", out)

    def test_registry_risk_follows_op(self):
        from merope.tools import ToolRegistry

        class App:
            cfg = {"permissions": {"mode": "ask"}}
            asked = []

            def consent(self, title, detail, **kw):
                self.asked.append(title)
                return "deny"

            def save_config(self):
                pass
        app = App()
        reg = ToolRegistry(app)
        reg.register(B._make_tool())
        self.assertIn("tab t1", reg.run({"name": "browser", "args": {"op": "snapshot"}}, {"text": ""}))
        self.assertEqual(app.asked, [])
        out = reg.run({"name": "browser", "args": {"op": "click", "ref": "e10"}}, {"text": ""})
        self.assertEqual(out, "error: the user did not allow this")
        self.assertEqual(len(app.asked), 1)


class Discovery(unittest.TestCase):
    def test_paths_cover_both_platforms(self):
        saved = sys.platform
        try:
            for plat, needle in (("win32", "msedge.exe"), ("darwin", "Google Chrome.app")):
                sys.platform = plat
                self.assertTrue(any(needle in str(p) for _, p in B.browser_paths()), plat)
                dirs = [str(p) for _, p in B.user_data_dirs()]
                self.assertTrue(any("Brave" in d for d in dirs), plat)
            sys.platform = "darwin"
            self.assertTrue(any(str(p).endswith(os.path.join("Application Support", "Microsoft Edge"))
                                for _, p in B.user_data_dirs()))
        finally:
            sys.platform = saved

    def test_active_port_file(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "DevToolsActivePort").write_text("51234\n/devtools/browser/abc-123\n")
            self.assertEqual(B.read_active_port(Path(d)), (51234, "/devtools/browser/abc-123"))
            self.assertIsNone(B.read_active_port(Path(d) / "missing"))

    def test_keys(self):
        self.assertEqual(B.parse_key("Enter")[:4], ("Enter", "Enter", 13, "\r"))
        self.assertEqual(B.parse_key("ctrl+a")[4], 2)
        self.assertEqual(B.parse_key("ctrl+a")[3], "")


LIVE_HTML = """<!doctype html><title>Sign up</title><h1>Join the club</h1>
<form onsubmit="document.getElementById('out').textContent='Hello '+document.getElementById('n').value;return false">
<label for=n>Name</label><input id=n name=fullname><label for=p>Password</label><input id=p type=password>
<button>Go</button></form><button onclick="alert('Sure?')">Warn</button><p id=out></p>"""


@unittest.skipIf(os.environ.get("MEROPE_SKIP_LIVE") or not B.find_browser(), "no Chrome/Edge/Brave on this machine")
class Live(unittest.TestCase):
    """Launches the browser with a throwaway Merope profile (headless unless MEROPE_BROWSER_HEADFUL=1)."""

    def test_fill_and_click_a_form(self):
        prof = tempfile.mkdtemp(prefix="merope-browser-test-")
        b = B.Browser({}, profile_dir=prof, headless=not os.environ.get("MEROPE_BROWSER_HEADFUL"),
                      attach_existing=False)
        try:
            print("\n  " + b.run({"op": "open", "url": "data:text/html," + quote(LIVE_HTML)}))
            print("  attached via:", b.where)
            snap = b.run({"op": "snapshot"})
            print("  " + snap.replace("\n", "\n  "))
            ref = lambda label: next(ln.split("[ref=")[1].split("]")[0]  # noqa: E731
                                     for ln in snap.splitlines() if ln.strip().startswith(label))
            name, pw, go, warn = ref("textbox: Name"), ref("textbox: Password"), ref("button: Go"), \
                ref("button: Warn")
            out = b.run({"op": "fill", "ref": name, "text": "Merope"})
            print("  " + out)
            self.assertTrue(out.startswith("filled"), out)
            out = b.run({"op": "fill", "ref": pw, "text": "hunter2"})
            print("  " + out)
            self.assertIn("this is yours to type", out)
            out = b.run({"op": "click", "ref": go})
            print("  " + out)
            self.assertTrue(out.startswith("clicked"), out)
            print("  " + b.run({"op": "wait_for", "text": "Hello Merope", "timeout": 5}))
            self.assertIn("Hello Merope", b.run({"op": "read_text"}))
            out = b.run({"op": "click", "ref": warn})
            print("  " + out)
            self.assertIn("dialog is open", out)
            self.assertTrue(b.run({"op": "fill", "ref": name, "text": "x"}).startswith("error: dialog_open"))
            self.assertEqual(b.run({"op": "dialog", "accept": True}), "accepted the alert")
            shot = b.run({"op": "screenshot"})
            print("  " + shot)
            path = Path(shot.split("saved ", 1)[1])
            self.assertTrue(path.is_file())
            path.unlink()
        finally:
            b.quit_launched()


if __name__ == "__main__":
    unittest.main()
