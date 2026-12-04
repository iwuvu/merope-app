"""The app's own page (merope/apppage.py): discovery, launch plans, consent + relaunch + restore, the op allow-list,
the router's apppage route, and WhatsApp's send through the page, all against a fake CDP server (a real local HTTP +
websocket server answering /json/list, /json/version and the CDP methods browser_cdp uses). Nothing real is launched.

    PYTHONIOENCODING=utf-8 .venv\\Scripts\\python -m unittest tests.test_apppage -v
"""
import base64
import hashlib
import json
import os
import re
import socket
import struct
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import apppage as A  # noqa: E402
from merope import browser_cdp as B  # noqa: E402
from merope import permits as P  # noqa: E402
from merope.macros import Ctx  # noqa: E402
from merope.macros import whatsapp as W  # noqa: E402

SEARCH, COMPOSER, HEADER = 10, 50, 60
CHATS = {20: "Da Brothers", 21: "Mom", 22: "Samir"}


# ================================================================================================ fake WhatsApp page
class FakePage:
    """WhatsApp Web as seen through CDP: a search box, chat rows, a header and message box once a chat is open,
    and bubbles in #main."""

    def __init__(self):
        self.values = {}
        self.focused = None
        self.open = None
        self.bubbles = []
        self.calls = []
        self.lose_enter = False

    def visible_rows(self):
        q = " ".join(self.values.get(SEARCH, "").lower().split())
        return {b: t for b, t in CHATS.items() if not q or q in t.lower()}

    def ax(self):
        nodes = [{"nodeId": "1", "role": {"value": "RootWebArea"}, "name": {"value": "WhatsApp"}, "childIds": []}]

        def add(nid, role, name, backend, value=None, props=None):
            n = {"nodeId": nid, "role": {"value": role}, "name": {"value": name}, "backendDOMNodeId": backend,
                 "childIds": [], "properties": props or []}
            if value is not None:
                n["value"] = {"value": value}
            nodes.append(n)
            nodes[0]["childIds"].append(nid)
        add("s", "textbox", "Search input textbox", SEARCH, self.values.get(SEARCH, ""))
        for b, t in self.visible_rows().items():
            add(f"r{b}", "row", f"{t} 08:17 last message", b, props=[{"name": "focusable", "value": {"value": True}}])
        if self.open:
            add("h", "button", f"Profile details {self.open}", HEADER)
            add("c", "textbox", f"Type a message to {self.open}", COMPOSER, self.values.get(COMPOSER, ""))
        return {"nodes": nodes}

    def handle(self, method, p):
        self.calls.append(method)
        if method == "Target.attachToTarget":
            return {"sessionId": "S1"}
        if method == "Target.getTargetInfo":
            return {"targetInfo": {"targetId": "PAGE1", "url": "https://web.whatsapp.com/"}}
        if method == "Accessibility.getFullAXTree":
            return self.ax()
        if method == "DOM.resolveNode":
            return {"object": {"objectId": f"obj-{p['backendNodeId']}"}}
        if method == "DOM.getBoxModel":
            x = p["backendNodeId"] * 10
            return {"model": {"border": [x, 5, x + 8, 5, x + 8, 9, x, 9]}}
        if method == "DOM.getNodeForLocation":
            return {"backendNodeId": int(p["x"]) // 10}
        if method == "DOM.focus":
            self.focused = p["backendNodeId"]
            return {}
        if method == "Input.dispatchMouseEvent":
            if p["type"] == "mouseReleased":
                b = int(p["x"]) // 10
                if b in CHATS:
                    self.open = CHATS[b]
                self.focused = b
            return {}
        if method == "Input.insertText":
            self.values[self.focused] = p["text"]
            return {}
        if method == "Input.dispatchKeyEvent":
            if p.get("type") == "keyDown" and p.get("key") == "Enter" and self.values.get(COMPOSER):
                if not self.lose_enter:
                    self.bubbles.append(self.values[COMPOSER])
                self.values[COMPOSER] = ""
            return {}
        if method == "Runtime.callFunctionOn":
            backend = int(p["objectId"].split("-")[1])
            js = p["functionDeclaration"]
            if js == B.FIELD_INFO_JS:
                return {"result": {"value": {"tag": "div", "editable": True}}}
            if js == B.SELECT_ALL_JS:
                self.focused = backend
                return {"result": {}}
            if js == B.VALUE_JS:
                return {"result": {"value": self.values.get(backend, "")}}
            return {"result": {"value": ""}}
        if method == "Runtime.evaluate":
            m = re.search(r"\)\((\".*\")\)$", p["expression"], re.S)
            t = " ".join(json.loads(m.group(1)).split()) if m else ""
            body = " ".join(" ".join(self.bubbles).split())
            return {"result": {"value": body.count(t) if t else 0}}
        return {}


class FakeServer:
    """A real CDP-like endpoint on 127.0.0.1:<port>: /json/list, /json/version and a websocket."""

    def __init__(self, port: int, page: FakePage):
        self.page, self.port = page, port
        srv = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _json(self, obj):
                body = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/json/list") or self.path == "/json":
                    return self._json([{"id": "PAGE1", "type": "page", "url": "https://web.whatsapp.com/",
                                        "title": "WhatsApp"},
                                       {"id": "SW", "type": "service_worker", "url": "https://web.whatsapp.com/sw"}])
                if self.path.startswith("/json/version"):
                    return self._json({"Browser": "Edg/fake",
                                       "webSocketDebuggerUrl": f"ws://127.0.0.1:{srv.port}/devtools/browser/x"})
                if self.headers.get("Upgrade", "").lower() == "websocket":
                    return self._ws()
                self.send_error(404)

            def _ws(self):
                k = self.headers["Sec-WebSocket-Key"]
                acc = base64.b64encode(hashlib.sha1((k + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode())
                                       .digest()).decode()
                self.wfile.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                                  f"Sec-WebSocket-Accept: {acc}\r\n\r\n").encode())
                self.wfile.flush()
                while True:
                    msg = self._read()
                    if msg is None:
                        return
                    req = json.loads(msg)
                    res = srv.page.handle(req.get("method"), req.get("params") or {})
                    self._send(json.dumps({"id": req["id"], "result": res, "sessionId": req.get("sessionId")}))

            def _read(self):
                h = self.rfile.read(2)
                if len(h) < 2:
                    return None
                op, ln = h[0] & 0x0F, h[1] & 0x7F
                if ln == 126:
                    ln = struct.unpack(">H", self.rfile.read(2))[0]
                elif ln == 127:
                    ln = struct.unpack(">Q", self.rfile.read(8))[0]
                mask = self.rfile.read(4) if h[1] & 0x80 else b"\0\0\0\0"
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(self.rfile.read(ln)))
                return None if op == 8 else data.decode()

            def _send(self, text):
                data = text.encode()
                n = len(data)
                head = bytes([0x81, n]) if n < 126 else bytes([0x81, 126]) + struct.pack(">H", n) if n < 65536 \
                    else bytes([0x81, 127]) + struct.pack(">Q", n)
                self.wfile.write(head + data)
                self.wfile.flush()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


# ================================================================================================ fixtures
class Env(unittest.TestCase):
    """A temp LOCALAPPDATA with WhatsApp (WebView2, packaged) and Discord (Electron) installed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._la = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = str(self.tmp / "la")
        self.wa_dir = self.tmp / "WindowsApps" / "WhatsApp"
        self.wa_dir.mkdir(parents=True)
        (self.wa_dir / "WhatsApp.Root.exe").write_bytes(b"MZ")
        (self.wa_dir / "Microsoft.Web.WebView2.Core.dll").write_bytes(b"MZ")
        (self.tmp / "la" / "Packages" / "5319275A.WhatsAppDesktop_t" / "LocalCache" / "EBWebView").mkdir(parents=True)
        dc = self.tmp / "la" / "Discord" / "app-1.0.9253"
        (dc / "resources").mkdir(parents=True)
        (dc / "Discord.exe").write_bytes(b"MZ")
        (dc / "resources" / "app.asar").write_bytes(b"x")
        self.procs = [{"pid": 100, "ppid": 1, "name": "WhatsApp.Root.exe", "cmd": "WhatsApp.Root.exe"},
                      {"pid": 101, "ppid": 100, "name": "msedgewebview2.exe", "cmd": "msedgewebview2.exe --type=x"}]
        self.launched, self.quits, self.servers = [], [], []
        self.page = FakePage()
        P.use_folder(self.tmp / "permits")

    def tearDown(self):
        for s in self.servers:
            s.stop()
        if self._la is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = self._la
        P.use_folder(None)

    def appx(self, package):
        return (str(self.wa_dir), "5319275A.WhatsAppDesktop_t") if "WhatsApp" in package else ("", "")

    def launch(self, argv, env):
        self.launched.append((list(argv), dict(env)))
        m = re.search(r"--remote-debugging-port=(\d+)", " ".join(argv) + " " + env.get(A.ENV_VAR, ""))
        if m:
            self.servers.append(FakeServer(int(m.group(1)), self.page))
        return 4242

    def quit(self, inst, pids):
        self.quits.append((inst.key, list(pids)))

    def pages(self, enabled=True, **kw):
        return A.AppPages({"enabled": enabled, **kw}, self.tmp / "data", procs=lambda: self.procs,
                          launch=self.launch, quit=self.quit, appx=self.appx, platform="windows", wait=5)


class Answers:
    def __init__(self, *answers):
        self.answers, self.questions = list(answers), []

    def __call__(self, q, opts):
        self.questions.append((q, list(opts)))
        return self.answers.pop(0) if self.answers else None


# ================================================================================================ tests
class Discovery(Env):
    def test_engines_from_files(self):
        d = self.tmp / "e"
        (d / "resources").mkdir(parents=True)
        self.assertEqual(A.engine_of(d)[0], None)
        (d / "resources" / "app.asar").write_bytes(b"")
        self.assertEqual(A.engine_of(d)[0], "electron")
        w = self.tmp / "w"
        w.mkdir()
        (w / "WebView2Loader.dll").write_bytes(b"")
        self.assertEqual(A.engine_of(w)[0], "webview2")
        mac = self.tmp / "Slack.app" / "Contents" / "Frameworks" / "Electron Framework.framework"
        mac.mkdir(parents=True)
        self.assertEqual(A.engine_of(self.tmp / "Slack.app")[0], "electron")
        exe = self.tmp / "x" / "Odd.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"MZ....Chrome/120 Electron/28.1.0....")
        self.assertEqual(A.engine_of(exe.parent, exe)[0], "electron")

    def test_find_whatsapp_and_discord(self):
        wa = A.find("whatsapp", {}, appx=self.appx, platform="windows")
        self.assertEqual((wa.engine, wa.via, wa.package), ("webview2", "package", "5319275A.WhatsAppDesktop_t"))
        self.assertTrue(any("EBWebView" in e for e in wa.evidence))
        dc = A.find("discord", {}, appx=self.appx, platform="windows")
        self.assertEqual((dc.engine, dc.via), ("electron", "direct"))
        self.assertTrue(dc.exe.endswith("Discord.exe"))
        self.assertIsNone(A.find("slack", {}, appx=self.appx, platform="windows"))

    def test_alias_is_preferred_for_packaged_apps(self):
        al = self.tmp / "la" / "Microsoft" / "WindowsApps" / "5319275A.WhatsAppDesktop_t"
        al.mkdir(parents=True)
        (al / "WhatsApp.Root.exe").write_bytes(b"")
        wa = A.find("whatsapp", {}, appx=self.appx, platform="windows")
        self.assertEqual(wa.via, "alias")

    def test_webview2_children_and_open_port(self):
        wa = A.find("whatsapp", {}, appx=self.appx, platform="windows")
        self.assertEqual(len(A.webview2_children(A.app_pids(wa, self.procs), self.procs)), 1)
        self.assertIsNone(A.open_debug_port(wa, self.procs))
        procs = self.procs + [{"pid": 102, "ppid": 100, "name": "msedgewebview2.exe",
                               "cmd": "msedgewebview2.exe --remote-debugging-port=45123 --type=browser"}]
        self.assertEqual(A.open_debug_port(wa, procs), 45123)


class Plans(Env):
    def test_launch_plans(self):
        dc = A.find("discord", {}, appx=self.appx, platform="windows")
        argv, env = A.plan_launch(dc, 45001)
        self.assertEqual(argv[1:], ["--remote-debugging-port=45001"])
        self.assertEqual(env, {})
        wa = A.find("whatsapp", {}, appx=self.appx, platform="windows")
        argv, env = A.plan_launch(wa, 45002)
        self.assertEqual(env[A.ENV_VAR], "--remote-debugging-port=45002 --remote-allow-origins=http://127.0.0.1")
        self.assertNotIn(A.ENV_VAR, os.environ)               # only the child's environment holds it
        self.assertIn("Invoke-CommandInDesktopPackage", argv[-1])
        argv, env = A.plan_normal(wa)
        self.assertEqual(argv, ["explorer.exe", "shell:AppsFolder\\5319275A.WhatsAppDesktop_t!App"])
        self.assertNotIn(A.ENV_VAR, A.child_env({}))

    def test_mac_electron_and_no_webview2(self):
        slack = A.Install("slack", "Slack", "electron", exe="/Applications/Slack.app", via="mac_open")
        argv, _ = A.plan_launch(slack, 45003)
        self.assertEqual(argv, ["open", "-a", "/Applications/Slack.app", "--args", "--remote-debugging-port=45003"])
        with self.assertRaises(A.AppPageError):
            A.plan_launch(A.Install("x", "X", None, exe="/Applications/X.app", via="mac_open"), 1)

    def test_free_port_is_local_and_high(self):
        p = A.free_port()
        self.assertGreater(p, 1024)
        with socket.socket() as s:
            s.bind(("127.0.0.1", p))                         # free right now


class Manager(Env):
    def test_off_by_default(self):
        with self.assertRaises(A.AppPageError) as e:
            self.pages(enabled=False).open("whatsapp", Answers("Yes, reopen it"))
        self.assertEqual(e.exception.kind, "off")
        self.assertEqual(self.launched, [])

    def test_probe_is_read_only(self):
        r = self.pages().probe("whatsapp")
        self.assertTrue(r["ok"])
        self.assertEqual(r["engine"], "webview2")
        self.assertIn("close and reopen", r["detail"])
        self.assertIn("untested", r["detail"])
        self.assertEqual(self.pages().probe("slack")["state"], "skip")
        self.assertEqual((self.launched, self.quits), ([], []))

    def test_never_list_app_is_refused(self):
        pages = self.pages(apps={"wt": {"path": str(self.tmp / "WindowsTerminal.exe"), "engine": "electron"}})
        (self.tmp / "WindowsTerminal.exe").write_bytes(b"MZ")
        with self.assertRaises(A.AppPageError) as e:
            pages.open("wt", Answers("Yes"))
        self.assertEqual(e.exception.kind, "never")
        self.assertEqual(pages.probe("wt")["state"], "fail")

    def test_consent_declined_launches_nothing(self):
        ask = Answers("No")
        with self.assertRaises(A.AppPageError) as e:
            self.pages().open("whatsapp", ask)
        self.assertEqual(e.exception.kind, "declined")
        self.assertIn("close WhatsApp and reopen it once", ask.questions[0][0])
        self.assertEqual((self.launched, self.quits), ([], []))

    def test_relaunch_connect_and_restore(self):
        pages, ask = self.pages(), Answers("Yes, reopen it", "Restart it normally")
        page = pages.open("whatsapp", ask)
        self.assertEqual(self.quits, [("whatsapp", [100])])         # closed once ...
        argv, env = self.launched[0]                                # ... and reopened with the port in its env
        self.assertIn("--remote-debugging-port=", env[A.ENV_VAR])
        self.assertTrue(page.relaunched)
        self.assertIn("textbox: Search input textbox", page.snapshot())
        note = pages.finish(page, ask)
        self.assertIn("restarted WhatsApp normally", note)
        self.assertEqual(self.launched[-1], (["explorer.exe", "shell:AppsFolder\\5319275A.WhatsAppDesktop_t!App"], {}))
        self.assertEqual(len(ask.questions), 2)
        # next time: no consent question, the restore question only
        ask2 = Answers("Leave it")
        page = pages.open("whatsapp", ask2)
        self.assertIn("still has its debug port open", pages.finish(page, ask2))
        self.assertEqual(len(ask2.questions), 1)

    def test_allow_list(self):
        page = self.pages().open("whatsapp", Answers("Yes, reopen it"))
        try:
            for op in ("evaluate", "navigate", "cookies", "ipc_invoke", "storage", "open", "screenshot", ""):
                with self.assertRaises(A.AppPageError) as e:
                    page.run({"op": op, "expression": "1"})
                self.assertEqual(e.exception.kind, "refused")
            for name in ("evaluate", "navigate", "cookies", "ipc_invoke", "get_cookies", "open"):
                self.assertFalse(hasattr(page, name), name)
            self.assertNotIn("Page.navigate", self.page.calls)
            self.assertNotIn("Target.createTarget", self.page.calls)
            page.run({"op": "type", "role": "textbox", "name": "search", "text": "Mom"})
            self.assertEqual(self.page.values[SEARCH], "Mom")
            self.assertEqual(page.run({"op": "find", "role": "row", "name": "mom"})[:1], "e")
        finally:
            page.close()


class Routing(Env):
    def test_router_tries_app_page_before_accessibility(self):
        from merope.tiers.router import Router
        from tests.test_tiers_router import Events, wa_motor, wa_skill
        from merope.tiers import skill as sk
        s = wa_skill()
        d = json.loads(json.dumps(s.data))
        d["routes"].append({"tier": 3, "kind": "apppage", "app": "whatsapp",
                            "page_steps": [{"op": "type", "role": "textbox", "name": "search", "text": "{{contact}}"},
                                           {"op": "click", "role": "row", "name": "{{contact}}"}]})
        self.assertEqual(sk.validate(d), [])
        skill = sk.Skill(d)
        pages = self.pages()
        port = A.RouterPort(pages, Answers("Yes, reopen it", "Leave it"))
        motor = wa_motor()
        r = Router(motor, emit=Events(), apppage=port, confirm=lambda t, dd: True, data_dir=self.tmp).run(
            skill, {"contact": "Mom", "text": "hi"})
        self.assertTrue(r.ok, r.error)
        self.assertEqual((r.tier, r.kind), (3, "apppage"))
        self.assertEqual(self.page.open, "Mom")
        self.assertFalse(any(c[0].startswith("ax.") for c in motor.calls))
        # app page off: skipped, the accessibility route runs
        motor = wa_motor()
        r = Router(motor, apppage=A.RouterPort(self.pages(enabled=False)), confirm=lambda t, dd: True,
                   data_dir=self.tmp / "2").run(skill, {"contact": "Mum", "text": "hi"})
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.kind, "ax")
        self.assertTrue(any("app page" in str(e.get("skipped")) for e in r.escalations))


class FakeApp:
    def __init__(self, pages, answers):
        self.cfg = {"permissions": {"mode": "auto"}, "apppage": {"enabled": True}}
        self.apppages = pages
        self.asks = self
        self.answers, self.questions, self.cards = list(answers), [], []
        self.turn_id = 1

    def ask(self, question, options=(), cancelled=None, speak=True):
        self.questions.append(question)
        return self.answers.pop(0) if self.answers else None

    def consent(self, title, detail, **kw):
        self.cards.append(title)
        return "allow"


class WhatsAppPage(Env):
    def ctx(self, app, said):
        return Ctx(app, said, p=object(), sleep=lambda s: None)

    def test_send_text_through_the_page(self):
        app = FakeApp(self.pages(), ["Yes, reopen it", "Restart it normally"])
        r = W.a_send_text(self.ctx(app, "send see you at 8 to da brothers"),
                          {"chat": "Da Brothers", "text": "see you at 8"})
        self.assertTrue(r["ok"], r)
        self.assertIn(W.PAGE_EVIDENCE, r["detail"])
        self.assertEqual(self.page.bubbles, ["see you at 8"])
        ev = "\n".join(r["evidence"])
        self.assertIn("opened 'Da Brothers'", ev)
        self.assertIn("approval used once", ev)
        self.assertTrue(P.spent(W.TEXT_TOOL, W.permit_args("Da Brothers", "see you at 8")))
        self.assertTrue(app.questions[-1].startswith("Done in WhatsApp. Restart it normally"))
        self.assertEqual(len(self.quits), 2)                    # closed for the port, closed again to restore

    def test_card_when_request_doesnt_name_it_and_no_means_nothing_typed(self):
        app = FakeApp(self.pages(), ["Yes, reopen it", "Leave it"])
        app.consent = lambda title, detail, **kw: app.cards.append(title) or "deny"
        r = W.a_send_text(self.ctx(app, "do it"), {"chat": "Mom", "text": "hello"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["ending"], "SafetyStop")
        self.assertEqual(app.cards, ["Send this to Mom?"])
        self.assertEqual(self.page.values.get(COMPOSER, ""), "")
        self.assertEqual(self.page.bubbles, [])

    def test_no_bubble_means_not_sent_and_no_screen_retry(self):
        self.page.lose_enter = True
        app = FakeApp(self.pages(), ["Yes, reopen it", "Leave it"])
        r = W.a_send_text(self.ctx(app, "send hi there to mom"), {"chat": "Mom", "text": "hi there"})
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("pressed_send"))
        self.assertEqual(r["ending"], "CouldNotSee")

    def test_off_falls_back_untouched(self):
        app = FakeApp(self.pages(enabled=False), [])
        self.assertIsNone(W._page_send_text(self.ctx(app, "send hi to mom"), {"chat": "Mom", "text": "hi"}, "hi"))
        self.assertEqual((self.launched, app.questions), ([], []))

    def test_unknown_chat_falls_back_before_typing(self):
        app = FakeApp(self.pages(), ["Yes, reopen it", "Leave it"])
        self.assertIsNone(W._page_send_text(self.ctx(app, "send hi to zed"), {"chat": "Zedekiah", "text": "hi"},
                                            "hi"))
        self.assertEqual(self.page.values.get(COMPOSER, ""), "")


if __name__ == "__main__":
    unittest.main()
