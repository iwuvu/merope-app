"""Merope's own browser (merope/own_browser.py) and the extension bridge (merope/browser_ext.py): the launch plan
(own profile, random local port, never the user's profile), the marker and her pointer over a fake CDP transport,
the gate (never-list sites, purchases / posts / sends need a yes and a one-use permit), the router's browser
route, and pairing over a real local websocket. Nothing real is launched; the example sites and tokens are made up.

    PYTHONIOENCODING=utf-8 .venv\\Scripts\\python -m unittest tests.test_own_browser -v
"""
import json
import secrets
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import browser_cdp as B  # noqa: E402
from merope import browser_ext as X  # noqa: E402
from merope import never_list as N  # noqa: E402
from merope import own_browser as O  # noqa: E402
from merope import permits as P  # noqa: E402
from tests.test_browser_cdp import GO, NAME, FakeCDP  # noqa: E402


def own_on_form(**handlers):
    fake = FakeCDP(**handlers)
    fake.h.setdefault("Page.getFrameTree", {"frameTree": {"frame": {"id": "F1"}}})
    fake.h.setdefault("Page.createIsolatedWorld", {"executionContextId": 7})
    fake.h.setdefault("Runtime.evaluate", lambda p, f: {"result": {"value": True if "data-mx" in p["expression"]
                                                                   else "made"}})
    b = O.OwnBrowser({}, transport=fake, glide_step_s=0)
    b.open("https://example.com/signup")
    return b, fake


# ================================================================================================ launch plan
class Launch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def fake_exes(self, *names):
        out = []
        for n in names:
            p = self.tmp / "bin" / f"{n}.exe"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"MZ")
            out.append((n, p))
        return out

    def test_pick_chrome_then_edge_only(self):
        paths = self.fake_exes("brave", "edge", "chrome")
        self.assertEqual(O.pick_browser({}, paths)[0], "chrome")
        self.assertEqual(O.pick_browser({"prefer": "edge"}, paths)[0], "edge")
        self.assertIsNone(O.pick_browser({}, self.fake_exes("brave", "chromium")))

    def test_argv_uses_her_profile_and_a_local_port(self):
        prof = self.tmp / "data" / "browser-profile"
        argv = O.launch_argv("chrome.exe", prof, 51234)
        self.assertIn(f"--user-data-dir={prof}", argv)
        self.assertIn("--remote-debugging-port=51234", argv)
        self.assertIn("--remote-debugging-address=127.0.0.1", argv)
        self.assertIn("--new-window", argv)
        self.assertEqual(argv[-1], "about:blank")
        self.assertNotIn("--remote-debugging-port=0", argv)

    def test_user_profile_folders_are_refused(self):
        user = self.tmp / "Google" / "Chrome" / "User Data"
        user.mkdir(parents=True)
        dirs = [("chrome", user)]
        self.assertFalse(O.profile_is_safe(user, dirs))
        self.assertFalse(O.profile_is_safe(user / "Default", dirs))
        self.assertFalse(O.profile_is_safe(self.tmp / "Google", dirs))
        self.assertTrue(O.profile_is_safe(self.tmp / "merope" / "browser-profile", dirs))
        b = O.OwnBrowser({}, profile_dir=user / "Default", user_dirs=dirs, paths=self.fake_exes("chrome"),
                         launcher=lambda argv: self.fail("must not launch"))
        with self.assertRaises(B.CDPError) as e:
            b.connect()
        self.assertEqual(e.exception.kind, "refused")

    def test_start_launches_her_window_and_ignores_the_users_browser(self):
        # the user's Chrome has remote debugging on (a live port in its DevToolsActivePort): must be ignored
        user = self.tmp / "Chrome" / "User Data"
        user.mkdir(parents=True)
        user_srv = socket.socket()
        user_srv.bind(("127.0.0.1", 0))
        user_srv.listen()
        (user / "DevToolsActivePort").write_text(f"{user_srv.getsockname()[1]}\n/devtools/browser/user\n")
        prof = self.tmp / "data" / "browser-profile"
        listeners, launched, urls = [], [], []

        def launcher(argv):
            launched.append(list(argv))
            port = int(next(a for a in argv if a.startswith("--remote-debugging-port=")).split("=")[1])
            s = socket.socket()
            s.bind(("127.0.0.1", port))
            s.listen()
            listeners.append(s)
            (prof / "DevToolsActivePort").write_text(f"{port}\n/devtools/browser/own-1\n")
            return None

        def factory(url):
            urls.append(url)
            return FakeCDP()
        try:
            b = O.OwnBrowser({}, profile_dir=prof, user_dirs=[("chrome", user)], paths=self.fake_exes("chrome"),
                             launcher=launcher, transport_factory=factory)
            b.connect()
            self.assertEqual(len(launched), 1)
            self.assertIn(f"--user-data-dir={prof}", launched[0])
            self.assertEqual(urls, [f"ws://127.0.0.1:{b.port}/devtools/browser/own-1"])
            self.assertNotEqual(b.port, user_srv.getsockname()[1])
            self.assertTrue(b.launched)
            # a second Merope reuses her open window instead of starting another
            b2 = O.OwnBrowser({}, profile_dir=prof, user_dirs=[("chrome", user)], paths=self.fake_exes("chrome"),
                              launcher=lambda argv: self.fail("must reuse"), transport_factory=factory)
            b2.connect()
            self.assertEqual(urls[-1], urls[0])
        finally:
            user_srv.close()
            for s in listeners:
                s.close()

    def test_no_devtools_file_uses_json_version_and_port_file(self):
        prof = self.tmp / "prof"
        listeners, urls = [], []

        def launcher(argv):        # like headless Chrome with a fixed port: no DevToolsActivePort file
            port = int(next(a for a in argv if a.startswith("--remote-debugging-port=")).split("=")[1])
            s = socket.socket()
            s.bind(("127.0.0.1", port))
            s.listen()
            listeners.append(s)

        def http_ws(base):
            return base.replace("http://", "ws://") + "/devtools/browser/own-2"
        try:
            b = O.OwnBrowser({}, profile_dir=prof, user_dirs=[], paths=self.fake_exes("edge"), launcher=launcher,
                             http_ws=http_ws, transport_factory=lambda u: urls.append(u) or FakeCDP())
            b.connect()
            self.assertEqual(urls[0], f"ws://127.0.0.1:{b.port}/devtools/browser/own-2")
            self.assertEqual((prof / O.PORT_FILE).read_text(encoding="utf-8"), str(b.port))
            b2 = O.OwnBrowser({}, profile_dir=prof, user_dirs=[], paths=self.fake_exes("edge"), http_ws=http_ws,
                              launcher=lambda a: self.fail("must reuse"),
                              transport_factory=lambda u: urls.append(u) or FakeCDP())
            b2.connect()
            self.assertEqual(urls[1], urls[0])
            # a non-local answer is never used
            b3 = O.OwnBrowser({}, profile_dir=prof, user_dirs=[], paths=[], http_ws=lambda base: "ws://10.0.0.5:1/x",
                              launcher=lambda a: None, transport_factory=lambda u: self.fail("remote endpoint"))
            with self.assertRaises(B.CDPError):
                b3.connect()
        finally:
            for s in listeners:
                s.close()

    def test_cdp_url_in_config_is_ignored(self):
        b = O.OwnBrowser({"cdp_url": "ws://127.0.0.1:9222/devtools/browser/x"}, transport=FakeCDP())
        self.assertNotIn("cdp_url", b.cfg)
        self.assertEqual(b._find_endpoint(), (None, ""))

    def test_no_browser_installed(self):
        b = O.OwnBrowser({}, profile_dir=self.tmp / "p", user_dirs=[], paths=[], launcher=lambda a: None)
        with self.assertRaises(B.CDPError) as e:
            b.connect()
        self.assertEqual(e.exception.kind, "no_browser")


# ================================================================================================ marker + pointer
class MarkerAndPointer(unittest.TestCase):
    def test_marker_script_values_are_literals(self):
        js = O.marker_js()
        self.assertIn(json.dumps("Merope · "), js)
        self.assertIn(json.dumps("Merope is using this window"), js)
        self.assertIn("attachShadow({mode: 'closed'})", js)
        self.assertIn("'pointer-events': 'none'", js)
        self.assertIn("MutationObserver", js)
        hostile = O.marker_js(prefix='"); alert(1); ("')
        self.assertIn(json.dumps('"); alert(1); ("'), hostile)

    def test_every_tab_is_marked_in_an_isolated_world(self):
        b, fake = own_on_form()
        adds = [m for m in fake.sent if m["method"] == "Page.addScriptToEvaluateOnNewDocument"]
        self.assertEqual(len(adds), 1)
        self.assertEqual(adds[0]["params"]["worldName"], O.WORLD)
        self.assertIn("Merope is using this window", adds[0]["params"]["source"])
        evals = [m for m in fake.sent if m["method"] == "Runtime.evaluate"]
        self.assertTrue(evals and all(m["params"].get("contextId") == 7 for m in evals))
        self.assertTrue(any("data-merope" in m["params"]["expression"] for m in evals))

    def test_click_glides_her_pointer_first(self):
        b, fake = own_on_form()
        b.snapshot()
        fake.sent.clear()
        out = b.click("e23" if "e23" in b.tabs[b.current].refs else next(
            r for r, i in b.tabs[b.current].refs.items() if i["backend"] == GO))
        self.assertIn("clicked", out)
        mouse = [m["params"] for m in fake.sent if m["method"] == "Input.dispatchMouseEvent"]
        moves = [m for m in mouse if m["type"] == "mouseMoved"]
        self.assertEqual(len(moves), O.GLIDE_STEPS)
        self.assertEqual([m["type"] for m in mouse[-2:]], ["mousePressed", "mouseReleased"])
        self.assertEqual((moves[-1]["x"], moves[-1]["y"]), (mouse[-1]["x"], mouse[-1]["y"]))
        pointer = [m for m in fake.sent if m["method"] == "Runtime.evaluate" and "data-mx" in
                   m["params"]["expression"]]
        self.assertGreaterEqual(len(pointer), O.GLIDE_STEPS + 1)
        self.assertIn("true)", pointer[-1]["params"]["expression"])    # the click pulse
        first_press = next(i for i, m in enumerate(fake.sent) if m["method"] == "Input.dispatchMouseEvent"
                           and m["params"]["type"] == "mousePressed")
        first_ptr = next(i for i, m in enumerate(fake.sent) if m["method"] == "Runtime.evaluate")
        self.assertLess(first_ptr, first_press)

    def test_fill_glides_to_the_field(self):
        b, fake = own_on_form()
        b.snapshot()
        ref = next(r for r, i in b.tabs[b.current].refs.items() if i["backend"] == NAME)
        fake.sent.clear()
        b.fill(ref, "Example Person")
        self.assertEqual(fake.values[NAME], "Example Person")
        self.assertTrue(any(m["method"] == "Input.dispatchMouseEvent" for m in fake.sent))

    def test_pointer_off(self):
        fake = FakeCDP()
        fake.h["Page.getFrameTree"] = {"frameTree": {"frame": {"id": "F1"}}}
        fake.h["Page.createIsolatedWorld"] = {"executionContextId": 7}
        b = O.OwnBrowser({"cursor": False}, transport=fake, glide_step_s=0)
        b.open("https://example.com/signup")
        b.snapshot()
        fake.sent.clear()
        b.click(next(r for r, i in b.tabs[b.current].refs.items() if i["backend"] == GO))
        self.assertFalse(any("data-mx" in str(m["params"]) for m in fake.sent))

    def test_glide_path(self):
        pts = O.glide_path(0, 0, 300, 200, 8)
        self.assertEqual(len(pts), 8)
        self.assertEqual(pts[-1], (300.0, 200.0))
        self.assertTrue(any(abs(y - x * 2 / 3) > 3 for x, y in pts[:-1]))   # a curve, not a line
        self.assertEqual(O.glide_path(5, 5, 10, 10, 4)[-1], (10.0, 10.0))

    def test_navigating_to_a_never_listed_page_is_refused(self):
        b, fake = own_on_form()
        for url in ("chrome://settings", "edge://passwords", "https://vault.bitwarden.com/#/vault",
                    "javascript:alert(1)", "file:///C:/example.txt"):
            with self.assertRaises(B.CDPError) as e:
                b.navigate(url)
            self.assertEqual(e.exception.kind, "refused")
            self.assertIn("Your turn", e.exception.message)

    def test_sign_in_card(self):
        b, fake = own_on_form()
        asked = []
        out = b.sign_in("https://example.org/login", lambda q, o: asked.append((q, o)) or "Done")
        self.assertIn("signed in", out)
        self.assertIn("Sign in to example.org here", asked[0][0])
        self.assertEqual(asked[0][1], [O.SIGN_IN_DONE, O.SIGN_IN_NOT_NOW])
        with self.assertRaises(B.CDPError):
            b.sign_in("https://example.org/login", lambda q, o: "Not now")


# ================================================================================================ the gate
class FakeDriver(O.Driver):
    def __init__(self, els, url="https://shop.example.com/cart"):
        self.els, self.url, self.calls = els, url, []

    def open(self, url):
        self.calls.append(("open", url))
        self.url = url
        return "opened"

    def snapshot(self, query=""):
        return "snap"

    def read_text(self, ref=None):
        return "text"

    def find(self, role, name):
        for ref, i in self.els.items():
            if (not role or i.get("role") == role) and name.lower() in i.get("name", "").lower():
                return ref
        return ""

    def info(self, ref):
        return dict(self.els[ref], ax_name=self.els[ref].get("name"))

    def click(self, ref):
        self.calls.append(("click", ref))
        return "clicked " + ref

    def type(self, ref, text):
        self.calls.append(("type", ref, text))
        return "typed"

    def press(self, key):
        self.calls.append(("press", key))
        return "pressed"

    def wait_for(self, text, timeout=10):
        return "there"

    def scroll(self, direction):
        return "scrolled"

    def page_url(self):
        return self.url

    def sign_in(self, url, ask):
        return "signed in"


ELS = {"e1": {"role": "button", "name": "Place your order"}, "e2": {"role": "button", "name": "Next"},
       "e3": {"role": "textbox", "name": "Write a comment", "tag": "textarea"},
       "e4": {"role": "searchbox", "name": "Search products", "tag": "input", "type": "search"},
       "e5": {"role": "textbox", "name": "Password", "tag": "input", "type": "password"},
       "e6": {"role": "button", "name": "Post"}}


class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        P.use_folder(self.tmp / "permits")
        self.asked = []

    def tearDown(self):
        P.use_folder(None)

    def confirm(self, answer):
        def f(text, detail):
            self.asked.append((text, detail))
            return answer
        return f

    def test_purchase_needs_a_yes(self):
        d = FakeDriver(ELS)
        with self.assertRaises(O.Stop):
            O.run_steps(d, [{"op": "click", "role": "button", "name": "Place your order"}],
                        confirm=self.confirm(False))
        self.assertNotIn(("click", "e1"), d.calls)
        self.assertEqual(self.asked[0][1]["category"], "purchase")
        O.run_steps(d, [{"op": "click", "ref": "e1"}], confirm=self.confirm(True))
        self.assertIn(("click", "e1"), d.calls)
        args = {"site": "shop.example.com", "category": "purchase", "target": "Place your order Place your order",
                "text": ""}
        self.assertTrue(P.spent("browser", args))
        O.run_steps(d, [{"op": "click", "ref": "e1"}], confirm=self.confirm(True))
        self.assertIn("Again?", self.asked[-1][0])

    def test_plain_clicks_and_search_run_without_asking(self):
        d = FakeDriver(ELS)
        O.run_steps(d, [{"op": "click", "ref": "e2"}, {"op": "type", "ref": "e4", "text": "blue mug"},
                        {"op": "press", "key": "Enter"}], confirm=self.confirm(False))
        self.assertEqual(self.asked, [])
        self.assertEqual(d.calls[-1], ("press", "Enter"))

    def test_posting_a_comment_asks(self):
        d = FakeDriver(ELS, "https://forum.example.net/t/1")
        with self.assertRaises(O.Stop):
            O.run_steps(d, [{"op": "type", "ref": "e3", "text": "Nice write-up"}, {"op": "press", "key": "Enter"}],
                        confirm=self.confirm(False))
        self.assertNotIn(("press", "Enter"), d.calls)
        self.assertIn("Nice write-up", self.asked[0][0])
        d2 = FakeDriver(ELS, "https://forum.example.net/t/1")
        O.run_steps(d2, [{"op": "click", "ref": "e6"}], confirm=self.confirm(True))
        self.assertEqual(self.asked[-1][1]["category"], "send")

    def test_password_is_the_users(self):
        d = FakeDriver(ELS, "https://example.org/login")
        with self.assertRaises(O.Stop) as e:
            O.run_steps(d, [{"op": "type", "ref": "e5", "text": "x"}], confirm=self.confirm(True))
        self.assertIn("yours to type", str(e.exception))
        self.assertIn("Sign in to example.org here", str(e.exception))
        self.assertFalse(any(c[0] == "type" for c in d.calls))

    def test_never_list_sites(self):
        d = FakeDriver(ELS)
        for url in ("https://passwords.google.com/", "chrome://settings/passwords", "https://my.1password.com/"):
            with self.assertRaises(O.Stop):
                O.run_steps(d, [{"op": "open", "url": url}], confirm=self.confirm(True))
        self.assertEqual(d.calls, [])
        d.url = "https://vault.bitwarden.com/#/vault"
        with self.assertRaises(O.Stop):
            O.run_steps(d, [{"op": "click", "ref": "e2"}], confirm=self.confirm(True))

    def test_unknown_ops_refused(self):
        for op in ("evaluate", "upload", "cookies", "screenshot", ""):
            with self.assertRaises(O.Stop):
                O.run_steps(FakeDriver(ELS), [{"op": op}])

    def test_check_site(self):
        self.assertIsNone(N.check_site("https://example.com/"))
        self.assertIsNone(N.check_site("about:blank"))
        self.assertIsNone(N.check_site("https://notlastpass.com.example.com/"))
        self.assertEqual(N.check_site("https://lastpass.com/vault").category, "passwords")
        self.assertEqual(N.check_site("https://eu.vault.bitwarden.eu/").category, "passwords")
        self.assertEqual(N.check_site("chrome://extensions").category, "browser")
        self.assertEqual(N.check_site("about:config").category, "browser")


# ================================================================================================ router
class Routing(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        P.use_folder(self.tmp / "permits")

    def tearDown(self):
        P.use_folder(None)

    def skill(self):
        from merope.tiers import skill as sk
        from tests.test_tiers_router import wa_skill
        d = json.loads(json.dumps(wa_skill().data))
        d["routes"] = [
            {"tier": 4, "kind": "vision", "goal": "order {{contact}}"},
            {"tier": 3, "kind": "browser", "url": "https://shop.example.com/",
             "page_steps": [{"op": "click", "role": "button", "name": "Place your order"}]},
        ]
        self.assertEqual(sk.validate(d), [])
        return sk.Skill(d)

    def run_with(self, port, confirm=True):
        from merope.tiers.router import Router
        from tests.test_tiers_router import Events
        self.vision_calls = []

        def vision(goal, **kw):
            self.vision_calls.append(goal)
            return {"ok": True}
        return Router(None, emit=Events(), vision=vision, browser=port, confirm=lambda t, d: confirm,
                      data_dir=self.tmp).run(self.skill(), {"contact": "Example", "text": "hi"})

    def port(self, driver):
        rp = O.RouterPort({})
        rp._b = O.OwnBrowser({}, transport=FakeCDP())
        rp.has = lambda: True
        import merope.own_browser as mod
        orig = mod.OwnDriver
        mod.OwnDriver = lambda b: driver
        self.addCleanup(setattr, mod, "OwnDriver", orig)
        return rp

    def test_browser_route_before_vision(self):
        d = FakeDriver(ELS)
        r = self.run_with(self.port(d))
        self.assertTrue(r.ok, r.error)
        self.assertEqual((r.tier, r.kind), (3, "browser"))
        self.assertEqual(d.calls[0], ("open", "https://shop.example.com/"))
        self.assertIn(("click", "e1"), d.calls)
        self.assertEqual(self.vision_calls, [])

    def test_a_no_stops_and_never_falls_to_vision(self):
        from merope.tiers.router import Router
        from tests.test_tiers_router import Events
        d = FakeDriver(ELS)
        answers = iter([True, False])         # yes to the skill's own gate, no to the purchase click
        r = Router(None, emit=Events(), vision=lambda g, **k: self.fail("vision ran"), browser=self.port(d),
                   confirm=lambda t, dd: next(answers), data_dir=self.tmp).run(self.skill(), {"contact": "Example",
                                                                                         "text": "hi"})
        self.assertFalse(r.ok)
        self.assertTrue(r.error.startswith("stopped"), r.error)
        self.assertNotIn(("click", "e1"), d.calls)

    def test_off_or_missing_skips_to_vision(self):
        r = self.run_with(None)
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.kind, "vision")
        self.assertTrue(any("browser" in str(e.get("skipped")) for e in r.escalations))

    def test_dry_run_and_refused_ops(self):
        rp = O.RouterPort({})
        out = rp.run("https://example.com/", [{"op": "snapshot"}], dry_run=True)
        self.assertEqual(out["steps"][0], {"op": "open", "url": "https://example.com/"})
        with self.assertRaises(O.Stop):
            rp.run("", [{"op": "evaluate"}], dry_run=True)
        self.assertFalse(O.RouterPort({"mode": "off"}).has())
        self.assertFalse(O.RouterPort({"mode": "extension"}).has())


# ================================================================================================ plugin wiring
class Wiring(unittest.TestCase):
    def tearDown(self):
        B._browser, B._app = None, None

    def test_tool_uses_her_own_window_by_default(self):
        class App:
            cfg = {}
        B._browser, B._app = None, App()
        self.assertIsInstance(B.browser(), O.OwnBrowser)
        B._browser = None
        App.cfg = {"browser": {"mode": "classic"}}
        b = B.browser()
        self.assertIs(type(b), B.Browser)

    def test_guard_refuses_never_listed_pages(self):
        from merope import guard as G  # noqa: F401
        v = B._step_verdict({"op": "open", "url": "https://passwords.google.com/"}, {}, None)
        self.assertEqual(v.decision, "refuse")
        v = B._step_verdict({"op": "open", "url": "https://example.com/"}, {}, None)
        self.assertEqual(v.decision, "allow")

    def test_settings_schema(self):
        schema = O.settings_schema("C:/example/chrome-ext")
        rows = [r for g in schema for r in g["rows"]]
        self.assertTrue(any(r.get("action") == "pairCode" for r in rows))
        self.assertTrue(any("Load unpacked" in r.get("text", "") for r in rows))
        self.assertTrue(any(r.get("key") == "browser.mode" for r in rows))

    def test_config_defaults(self):
        d = json.loads((Path(__file__).resolve().parents[1] / "config.default.json").read_text(encoding="utf-8"))
        self.assertEqual(d["browser"]["mode"], "own")
        self.assertFalse(d["browser"]["extension"]["enabled"])


# ================================================================================================ extension bridge
class Bridge(unittest.TestCase):
    ORIGIN = "chrome-extension://" + "abcdefghijklmnopabcdefghijklmnop"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.br = X.Bridge(self.tmp, port=0)
        self.br.start()
        self.url = f"ws://127.0.0.1:{self.br.port}{X.PATH}"

    def tearDown(self):
        self.br.stop()

    def ws(self, origin=None):
        import websocket
        return websocket.create_connection(self.url, timeout=5, origin=origin or self.ORIGIN)

    def test_web_pages_are_refused(self):
        import websocket
        for origin in ("https://example.com", "http://127.0.0.1:8000", "null"):
            with self.assertRaises(websocket.WebSocketBadStatusException):
                self.ws(origin)

    def test_pairing_once_then_token(self):
        c = self.ws()
        c.send(json.dumps({"type": "hello", "code": "WRONG123"}))
        self.assertEqual(json.loads(c.recv())["type"], "refused")
        c.close()
        code = self.br.new_code()
        self.assertEqual(len(code), X.CODE_LEN)
        self.assertTrue(set(code) <= set(X.ALPHABET))
        c = self.ws()
        c.send(json.dumps({"type": "hello", "code": code.lower()}))
        got = json.loads(c.recv())
        self.assertEqual(got["type"], "paired")
        token = got["token"]
        c.close()
        state = json.loads((self.tmp / X.STATE_FILE).read_text(encoding="utf-8"))
        self.assertNotIn(token, json.dumps(state))
        self.assertEqual(state["origin"], self.ORIGIN)
        c = self.ws()                                    # the code works once
        c.send(json.dumps({"type": "hello", "code": code}))
        self.assertEqual(json.loads(c.recv())["type"], "refused")
        c.close()
        c = self.ws("chrome-extension://" + "z" * 32)    # the token, from another extension
        c.send(json.dumps({"type": "hello", "token": token}))
        self.assertEqual(json.loads(c.recv())["type"], "refused")
        c.close()
        c = self.ws()
        c.send(json.dumps({"type": "hello", "token": token}))
        self.assertEqual(json.loads(c.recv())["type"], "paired")
        c.close()

    def test_old_code_expires(self):
        code = self.br.new_code()
        self.br._code = (code, time.time() - 1)
        ok, why, _ = self.br.check_hello({"code": code}, self.ORIGIN)
        self.assertFalse(ok)

    def test_calls_round_trip_through_the_gate(self):
        P.use_folder(self.tmp / "permits")
        self.addCleanup(P.use_folder, None)
        fake_token = secrets.token_hex(8)
        c = self.ws()
        c.send(json.dumps({"type": "hello", "code": self.br.new_code(), "note": fake_token}))
        json.loads(c.recv())
        seen = []

        def extension():
            while True:
                try:
                    m = json.loads(c.recv())
                except Exception:  # noqa: BLE001
                    return
                seen.append(m["op"])
                a = m["args"]
                res = {"page_url": "https://shop.example.com/cart", "find": "e1",
                       "info": {"role": "button", "name": "Buy now"}, "click": "clicked e1",
                       "open": "opened"}.get(m["op"], "ok")
                c.send(json.dumps({"type": "reply", "id": m["id"], "ok": True, "result": res, "a": a}))
        t = threading.Thread(target=extension, daemon=True)
        t.start()
        for _ in range(50):
            if self.br.connected():
                break
            time.sleep(0.02)
        port = X.ExtPort(self.br)
        self.assertTrue(port.has())
        asked = []
        out = port.run("https://shop.example.com/", [{"op": "click", "role": "button", "name": "Buy now"}],
                       confirm=lambda text, d: asked.append(d["category"]) or True)
        self.assertTrue(out["ok"])
        self.assertEqual(asked, ["purchase"])
        self.assertIn("click", seen)
        with self.assertRaises(X.ExtError):
            self.br.call("evaluate", {})
        with self.assertRaises(O.Stop):
            port.run("https://passwords.google.com/", [], confirm=lambda t, d: True)
        c.close()

    def test_not_connected(self):
        with self.assertRaises(X.ExtError) as e:
            self.br.call("snapshot", {})
        self.assertEqual(e.exception.kind, "no_browser")
        self.assertFalse(X.origin_ok("chrome-extension://"))
        self.assertFalse(X.origin_ok("chrome-extension://abc/evil"))
        self.assertTrue(X.origin_ok(self.ORIGIN))


if __name__ == "__main__":
    unittest.main()
