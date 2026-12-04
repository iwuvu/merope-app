"""WhatsApp through the linked device (merope/wa_bridge.py) with WhatsApp on screen as the fallback
(merope/macros/whatsapp.py). A fake bridge stands in for the worker; the fake WhatsApp Desktop from
test_macros_whatsapp proves when the screen is (not) touched. Nothing is sent anywhere.

    .venv\\Scripts\\python -m unittest tests.test_wa_bridge -v
"""
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import wa_bridge as WB  # noqa: E402
from merope.macros import whatsapp as W  # noqa: E402
from tests.test_macros_whatsapp import Base, FakeApp, FakeWhatsApp  # noqa: E402


class FakeBridge:
    def __init__(self, contacts=(), state="linked", fail=None):
        self.rows = list(contacts)
        self.state = state
        self.fail = fail
        self.sent = []

    def status(self):
        return self.state

    def has_session(self):
        return self.state != "off"

    def installed(self):
        return True

    def start(self):
        return False

    def wait_linked(self, secs=0):
        return self.state == "linked"

    def contacts(self):
        return list(self.rows)

    def send_text(self, jid, text):
        if self.fail:
            raise WB.BridgeError(self.fail)
        self.sent.append((jid, "text:" + text))
        return {"id": "3EB0AAA", "ts": 1}

    def send_file(self, jid, path, caption=""):
        if self.fail:
            raise WB.BridgeError(self.fail)
        self.sent.append((jid, Path(path).name))
        return {"id": "3EB0BBB", "ts": 1}


class Route(Base):
    def setUp(self):
        super().setUp()
        self.aliases = Path(tempfile.mkdtemp()) / "whatsapp_aliases.json"
        self._path, self._ask = W._aliases_path, W._ask
        W._aliases_path = lambda: self.aliases
        self.questions = []
        self.answers = []

        def ask(ctx, q, options):
            self.questions.append((q, list(options)))
            return self.answers.pop(0) if self.answers else None
        W._ask = ask

    def tearDown(self):
        W._aliases_path, W._ask = self._path, self._ask
        super().tearDown()

    def app(self, bridge, verdicts=("allow",)):
        a = FakeApp(list(verdicts))
        a.wa_bridge = bridge
        return a

    def test_linked_sends_via_api_and_never_touches_the_screen(self):
        b = FakeBridge([("96891234567@s.whatsapp.net", "Sam Jones"), ("120363@g.us", "Da brotherz")])
        p, app = FakeWhatsApp(), self.app(b)
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text="tell Sam Jones")
        self.assertTrue(r["ok"], r)
        self.assertEqual(b.sent, [("96891234567@s.whatsapp.net", "text:on my way")])
        self.assertIn("sent via linked WhatsApp (API)", "\n".join(r["evidence"]))
        self.assertIn("(sent via linked WhatsApp (API))", r["detail"])
        self.assertFalse(p.launched)
        self.assertEqual((p.keys, p.clicks, p.sent), ([], [], []))
        self.assertEqual(len(app.asked), 1)       # the text wasn't in the request: the usual Send card

        self.answers = ["Da brotherz"]            # a close spelling: asked once (the screen path asks too)
        r = self.run_macro(p, app, "send_file", {"chat": "Da Brothers", "name": "eMushrif Deal Playbook"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.questions[-1][0], "Do you mean Da brotherz?")
        self.assertEqual(b.sent[-1], ("120363@g.us", self.pdf.name))
        self.assertEqual(len(app.asked), 1)       # Da Brothers is trusted for files: no card, like on screen
        self.assertFalse(p.launched)

    def test_consent_no_means_nothing_sent_and_no_screen_retry(self):
        b = FakeBridge([("968@s.whatsapp.net", "Sam Jones")])
        p, app = FakeWhatsApp(chats=("Sam Jones",)), self.app(b, ["deny"])
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "hi"}, text="hmm")
        self.assertEqual(r["ending"], "SafetyStop")
        self.assertEqual((b.sent, p.sent, p.launched), ([], [], False))

    def test_likely_name_asks_then_sends_and_remembers(self):
        b = FakeBridge([("96899@s.whatsapp.net", "الوارث"), ("96811@s.whatsapp.net", "يوسف")])
        p, app = FakeWhatsApp(), self.app(b)
        self.answers = ["الوارث"]
        r = self.run_macro(p, app, "send_text", {"chat": "Alwarith", "text": "salam"}, text="send Alwarith salam")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.questions, [("Do you mean الوارث?", ["الوارث", "No"])])
        self.assertEqual(b.sent, [("96899@s.whatsapp.net", "text:salam")])
        self.assertEqual(W.aliases().get("alwarith"), "الوارث")
        self.assertFalse(p.launched)
        # next time: no question
        self.questions.clear()
        r = self.run_macro(p, app, "send_text", {"chat": "Alwarith", "text": "again"}, text="send Alwarith again")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.questions, [])

    def test_no_to_the_likely_name_sends_nothing(self):
        b = FakeBridge([("96899@s.whatsapp.net", "الوارث")])
        p, app = FakeWhatsApp(), self.app(b)
        self.answers = ["No"]
        r = self.run_macro(p, app, "send_text", {"chat": "Alwarith", "text": "salam"}, text="send Alwarith salam")
        self.assertEqual(r["ending"], "NeedsYou")
        self.assertEqual((b.sent, W.aliases()), ([], {}))

    def test_several_equal_matches_ask_which(self):
        b = FakeBridge([("1@s.whatsapp.net", "Sara Ali"), ("2@s.whatsapp.net", "Sara Omar")])
        p, app = FakeWhatsApp(), self.app(b)
        self.answers = ["Sara Omar"]
        r = self.run_macro(p, app, "send_text", {"chat": "Sara", "text": "hi"}, text="message Sara hi")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.questions[0][1], ["Sara Ali", "Sara Omar"])
        self.assertEqual(b.sent, [("2@s.whatsapp.net", "text:hi")])
        self.assertEqual(W.aliases().get("sara"), "Sara Omar")

    def test_unlinked_uses_the_screen(self):
        b = FakeBridge([("968@s.whatsapp.net", "Sam Jones")], state="off")
        p, app = FakeWhatsApp(chats=("Sam Jones",)), self.app(b)
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text="tell Sam")
        self.assertTrue(r["ok"], r)
        self.assertEqual(b.sent, [])
        self.assertEqual(p.sent, [("Sam Jones", "text:on my way")])
        self.assertNotIn("API", "\n".join(r["evidence"]))

    def test_config_off_uses_the_screen(self):
        b = FakeBridge([("968@s.whatsapp.net", "Sam Jones")])
        p, app = FakeWhatsApp(chats=("Sam Jones",)), self.app(b)
        app.cfg["whatsapp"] = {"bridge": "off"}
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "x"}, text="tell Sam")
        self.assertTrue(r["ok"], r)
        self.assertEqual((b.sent, p.sent), ([], [("Sam Jones", "text:x")]))

    def test_bridge_error_falls_back_without_asking_twice(self):
        b = FakeBridge([("968@s.whatsapp.net", "Sam Jones")], fail="websocket closed")
        p, app = FakeWhatsApp(chats=("Sam Jones",)), self.app(b, ["allow"])
        r = self.run_macro(p, app, "send_file", {"chat": "Sam Jones", "path": str(self.pdf)}, text="hmm")
        self.assertTrue(r["ok"], r)
        self.assertEqual(p.sent, [("Sam Jones", self.pdf.name)])
        self.assertEqual(len(app.asked), 1)       # approved once, for this chat
        self.assertIn("linked WhatsApp failed", r["evidence"][0])

    def test_unknown_name_falls_back_to_the_screen(self):
        b = FakeBridge([("968@s.whatsapp.net", "Sam Jones")])
        p, app = FakeWhatsApp(chats=("the user (You)",)), self.app(b)
        r = self.run_macro(p, app, "send_text", {"chat": "the user", "text": "note"}, text="send the user note")
        self.assertTrue(r["ok"], r)
        self.assertEqual((b.sent, p.sent), ([], [("the user (You)", "text:note")]))

    def test_open_chat_resolves_through_the_bridge(self):
        b = FakeBridge([("968@s.whatsapp.net", "Da brotherz")])
        p, app = FakeWhatsApp(), self.app(b)
        r = self.run_macro(p, app, "open_chat", {"chat": "Da brotherz"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(p.open, "Da brotherz")

    def test_dry_run_sends_nothing(self):
        b = FakeBridge([("968@s.whatsapp.net", "Sam Jones")])
        p, app = FakeWhatsApp(), self.app(b)
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "x", "dry_run": True})
        self.assertTrue(r["ok"], r)
        self.assertEqual((b.sent, app.asked), ([], []))


class Manager(unittest.TestCase):
    """Bridge talking to a stand-in worker over 127.0.0.1 with the per-run token."""

    def setUp(self):
        self.calls = []
        state = {"linked": True}
        calls = self.calls

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _out(self, code, obj):
                raw = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.headers.get("X-Merope-Token") != "tok":
                    return self._out(403, {"error": "forbidden"})
                if self.path == "/status":
                    return self._out(200, {"linked": state["linked"], "qr": "" if state["linked"] else "2@abc",
                                           "png": "data:image/png;base64,xx"})
                return self._out(200, {"contacts": [["1@s.whatsapp.net", "Sam"], ["2@g.us", ""]]})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                calls.append((self.path, body))
                if self.path == "/send_text" and body.get("jid") == "bad":
                    return self._out(500, {"error": "not on WhatsApp"})
                return self._out(200, {"id": "X1", "ts": 5})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.state = state
        self.b = WB.Bridge(folder=Path(tempfile.mkdtemp()), python=sys.executable)
        self.b.proc = type("P", (), {"poll": lambda s: None, "returncode": None, "wait": lambda s, t=None: 0})()
        self.b.port, self.b.token = self.srv.server_address[1], "tok"

    def tearDown(self):
        self.b.proc = None
        self.srv.shutdown()

    def test_status_qr_contacts_send(self):
        self.assertEqual(self.b.status(), "linked")
        self.assertEqual(self.b.contacts(), [("1@s.whatsapp.net", "Sam")])
        self.assertEqual(self.b.send_text("1@s.whatsapp.net", "hi")["id"], "X1")
        self.b.send_file("1@s.whatsapp.net", "C:/x.pdf", "cap")
        self.assertEqual(self.calls[-1], ("/send_file", {"jid": "1@s.whatsapp.net", "path": "C:/x.pdf",
                                                         "caption": "cap"}))
        with self.assertRaises(WB.BridgeError):
            self.b.send_text("bad", "x")
        self.state["linked"] = False
        self.assertEqual(self.b.status(), "needs_qr")
        self.assertEqual(self.b.qr()["code"], "2@abc")

    def test_wrong_token_and_not_running_are_off(self):
        self.b.token = "nope"
        self.assertEqual(self.b.status(), "off")
        self.b.proc = None
        self.assertEqual(self.b.status(), "off")
        self.assertEqual(self.b.qr(), {})
        with self.assertRaises(WB.BridgeError):
            self.b.send_text("1@s.whatsapp.net", "x")

    def test_not_installed_and_mode(self):
        b = WB.Bridge(folder=Path(tempfile.mkdtemp()))
        self.assertFalse(b.installed())
        self.assertFalse(b.start())
        self.assertEqual(WB.mode({}), "auto")
        self.assertEqual(WB.mode({"whatsapp": {"bridge": "off"}}), "off")

    def test_unlink_forgets_the_session(self):
        self.b.session.parent.mkdir(parents=True, exist_ok=True)
        self.b.session.write_bytes(b"x")
        ok, _ = self.b.unlink()
        self.assertTrue(ok)
        self.assertFalse(self.b.has_session())
        self.assertIn(("/logout", {}), self.calls)


if __name__ == "__main__":
    unittest.main()
