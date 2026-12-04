"""merope/telegram.py with a fake Telegram: pairing, owner-only, addressing two Meropes, replies, approvals, bots."""
import json
import threading
import unittest
from unittest import mock

from merope import telegram as tg


class FakeTelegram:
    """Answers Bot API calls; records what was sent."""

    def __init__(self):
        self.calls = []
        self.bots = {"111:" + "a" * 35: {"id": 111, "username": "merope_win_bot", "first_name": "Merope"},
                     "222:" + "b" * 35: {"id": 222, "username": "merope_mac_bot", "first_name": "Merope"}}

    def __call__(self, url, data, headers, timeout):
        token, method = url.split("/bot", 1)[1].split("/", 1)
        params = json.loads(data) if data and headers.get("Content-Type") == "application/json" else {}
        self.calls.append((method, params))
        if token not in self.bots:
            return json.dumps({"ok": False, "description": "Unauthorized"}).encode()
        if method == "getMe":
            return json.dumps({"ok": True, "result": self.bots[token]}).encode()
        if method == "sendMessage":
            return json.dumps({"ok": True, "result": {"message_id": len(self.calls)}}).encode()
        if method == "getUpdates":
            return json.dumps({"ok": True, "result": []}).encode()
        return json.dumps({"ok": True, "result": True}).encode()

    def sent(self, method="sendMessage"):
        return [p for m, p in self.calls if m == method]


class FakeApp:
    def __init__(self):
        self.cfg = {}
        self.asked = []
        self.logged = []
        self.answered = []
        self.consents = mock.Mock()
        self.consents.answer = lambda rid, v: self.answered.append((rid, v))

    def save_config(self):
        pass

    def ui(self, fn, *a):
        fn(*a)

    def ask(self, text, typed=False, quiet=False, source=None):
        self.asked.append((text, quiet, source))

    def log(self, who, text):
        self.logged.append(text)


def msg(text, user=7, chat=7, ctype="private", reply_from=None, upd=1):
    m = {"message_id": 5, "text": text, "from": {"id": user}, "chat": {"id": chat, "type": ctype}}
    if reply_from:
        m["reply_to_message"] = {"from": {"id": reply_from}}
    return {"update_id": upd, "message": m}


class TelegramTest(unittest.TestCase):
    def setUp(self):
        self.secrets = {}
        p = mock.patch("merope.secrets.get_key", side_effect=lambda k: self.secrets.get(k, ""))
        q = mock.patch("merope.secrets.set_key", side_effect=lambda k, v: self.secrets.__setitem__(k, v))
        h = mock.patch.object(tg, "HIST", tg.Path(self._tmp()) / "h.jsonl")
        for x in (p, q, h):
            x.start()
            self.addCleanup(x.stop)
        self.fake = FakeTelegram()
        self.app = FakeApp()
        self.link = tg.Link(self.app, http=self.fake)
        self.link.start = lambda: None     # no polling thread in tests

    def _tmp(self):
        import tempfile
        d = tempfile.mkdtemp()
        return d

    def connect(self, token="111:" + "a" * 35):
        return self.link.connect_token(token)

    def test_bad_token_is_explained(self):
        with self.assertRaises(ValueError):
            self.connect("hello")

    def test_connect_names_the_bot_and_stores_the_token(self):
        self.assertIn("@merope_win_bot", self.connect())
        self.assertEqual(self.secrets["telegram:111"], "111:" + "a" * 35)
        methods = [m for m, _ in self.fake.calls]
        for m in ("setMyName", "setMyDescription", "setMyCommands"):
            self.assertIn(m, methods)
        self.assertTrue(self.link.links()["chat"].endswith(f"?start={self.link.code}"))

    def test_pairing_then_owner_only(self):
        self.connect()
        self.link.handle(msg("hello", user=9))                       # nobody is paired yet: ignored
        self.assertEqual(self.app.asked, [])
        self.link.handle(msg(f"/start {self.link.code}", user=7))    # the deep link
        self.assertEqual(self.link.cfg["owner"], 7)
        self.link.handle(msg("what's on my screen?", user=7))
        self.assertEqual(self.app.asked[-1], ("what's on my screen?", True, "telegram"))
        self.link.handle(msg("hi", user=9, chat=9))                  # a stranger
        self.assertEqual(len(self.app.asked), 1)

    def test_wrong_code_does_not_pair(self):
        self.connect()
        self.link.handle(msg("/start 000000" if self.link.code != "000000" else "/start 111111"))
        self.assertIsNone(self.link.cfg.get("owner"))

    def test_reply_collects_say_lines_and_drawings(self):
        self.connect()
        self.link.cfg["owner"] = 7
        self.link.handle(msg("draw me a graph"))
        self.link.on_chat(kind="user", turn=3, text="draw me a graph", source="telegram")
        self.link.on_chat(kind="say", turn=3, text="Here's your graph.", who="merope")
        self.link.on_chat(kind="say", turn=3, text="Nice one.", who="atlas")
        self.link.on_chat(kind="marks", turn=3)
        self.link.on_chat(kind="say", turn=4, text="not this turn")
        self.link._reply = lambda t: self.reply.append(t)   # noqa: B023
        self.reply = []
        self.link.on_chat(kind="end", turn=3)
        for th in threading.enumerate():
            if th is not threading.current_thread() and th.daemon:
                th.join(0.5)
        body = tg.say_lines_to_text(self.reply[0]["lines"])
        self.assertEqual(body, "Here's your graph.\nAtlas: Nice one.")
        self.assertTrue(self.reply[0]["drew"])

    def test_address_two_meropes(self):
        me = ["win", "windows", "@merope_win_bot"]
        a = tg.address
        self.assertEqual(a("win: open notes", me, False, False, None, "win")[:2], (True, "open notes"))
        self.assertFalse(a("mac: open notes", me, False, False, None, "win")[0])
        self.assertTrue(a("both: hi", me, False, False, "mac", "win")[0])
        self.assertTrue(a("كلكم: هلا", me, False, False, "mac", "win")[0])
        self.assertFalse(a("and then?", me, False, False, "mac", "win")[0])     # last named was the Mac
        self.assertTrue(a("and then?", me, False, False, "win", "win")[0])
        self.assertTrue(a("and then?", me, True, False, "mac", "win")[0])       # a reply to her
        self.assertTrue(a("hey @merope_win_bot look", me, False, False, "mac", "win")[0])
        self.assertTrue(a("anything", me, False, True, "mac", "win")[0])        # her direct chat
        self.assertTrue(a("first message", me, False, False, None, "win")[0])   # nobody named yet: all answer

    def test_consent_buttons_answer_the_pc_card(self):
        self.connect()
        self.link.cfg["owner"] = 7
        self.link.last_seen = tg.time.time()
        self.link.on_consent({"id": "r1", "title": "Run a command?", "detail": "dir", "canAlways": True})
        markup = self.fake.sent()[-1]["reply_markup"]["inline_keyboard"][0]
        self.assertEqual([b["callback_data"] for b in markup], ["c:r1:allow", "c:r1:always", "c:r1:deny"])
        self.link.handle({"update_id": 2, "callback_query": {"id": "q", "from": {"id": 7}, "data": "c:r1:allow",
                                                             "message": {"chat": {"id": 7}, "message_id": 3}}})
        self.assertEqual(self.app.answered, [("r1", "allow")])
        self.link.handle({"update_id": 3, "callback_query": {"id": "q", "from": {"id": 9}, "data": "c:r1:deny"}})
        self.assertEqual(len(self.app.answered), 1)                 # strangers can't answer

    def test_no_phone_approvals_when_away_from_telegram(self):
        self.connect()
        self.link.cfg["owner"] = 7
        n = len(self.fake.sent())
        self.link.on_consent({"id": "r2", "title": "x"})
        self.assertEqual(len(self.fake.sent()), n)

    def test_switch_disconnect_forget(self):
        self.connect()
        self.connect("222:" + "b" * 35)
        self.assertEqual(self.link.cfg["active"], 222)
        self.link.cfg["owner"] = 7
        self.assertIn("merope_win_bot", self.link.switch(""))
        self.assertIn("same Merope", self.fake.sent()[-1]["text"])
        self.assertIn("Disconnected", self.link.disconnect())
        self.assertFalse(self.link.cfg["enabled"])
        self.link.forget(222)
        self.assertEqual([b["id"] for b in self.link.cfg["bots"]], [111])
        self.assertEqual(self.secrets["telegram:222"], "")

    def test_memory_survives_a_new_bot(self):
        self.link.remember("you", "my exam is on friday")
        self.link.remember("merope", "Good luck!")
        self.assertIn("friday", self.link.recent_context())

    def test_split_long_messages(self):
        parts = tg.split_message("line\n" * 2000, 1000)
        self.assertTrue(all(len(p) <= 1000 for p in parts))
        self.assertEqual("".join(parts).count("line"), 2000)

    def test_job_notices(self):
        self.connect()
        self.link.cfg["owner"] = 7
        jobs = [{"id": "j1", "title": "Clean Downloads", "state": "Working"}]
        self.link._jobs = lambda: jobs
        self.link.on_jobs_changed()
        jobs[0]["state"] = "Done"
        jobs[0]["detail"] = "Moved 40 files"
        self.link.on_jobs_changed()
        self.assertIn("Done: Clean Downloads", self.fake.sent()[-1]["text"])


if __name__ == "__main__":
    unittest.main()
