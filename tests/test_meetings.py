"""Meeting notes (merope/meetings.py): consent first, rolling 150 s windows with a 30 s overlap, rolling notes in
data/meetings/<date>-<title>.md, quiet answers when called by name, the end card, the "call" watch that starts it.
Fake audio, a fake STT and a fake cheap model; no microphone, no speakers, no network. Invented people and meetings.

    .venv\\Scripts\\python -m unittest tests.test_meetings -v
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import jobs  # noqa: E402
from merope import meetings as M  # noqa: E402
from merope import notetaker as N  # noqa: E402
from merope import watch as W  # noqa: E402
from merope.tools import ToolRegistry  # noqa: E402

MIC, SYS = 0.1, 0.2          # the fake STT tells the channels apart by loudness


class FakeSTT:
    def __init__(self, mic_lines, sys_lines):
        self.lines = {"mic": list(mic_lines), "sys": list(sys_lines)}
        self.calls = 0

    def transcribe(self, audio, initial_prompt=None):
        self.calls += 1
        ch = "sys" if float(np.max(np.abs(audio))) > 0.15 else "mic"
        return self.lines[ch].pop(0) if self.lines[ch] else ""


class FakeFx:
    def __init__(self):
        self.sent, self.cards = [], []

    def send(self, **cmd):
        self.sent.append(cmd)

    def card(self, q, a):
        self.cards.append((q, a))


class FakeTelegram:
    def __init__(self):
        self.sent = []

    def notify(self, text, markup=None, only_owner=False):
        self.sent.append((text, only_owner))


class FakeApp:
    def __init__(self):
        self.cfg = {"jobs": {}, "meetings": {"window_s": 3, "overlap_s": 1, "your_name": "Sam Rivera"},
                    "audio": {"output_device": "Speakers (Example Audio)"}}
        self.logs, self.extras, self.spoken, self.consent_cards = [], [], [], []
        self.tools = ToolRegistry(self)
        self.fx = FakeFx()
        self.telegram = FakeTelegram()
        self.stt = None
        self.consent_reply = "allow"
        self._hotkeys = {"stop": ("esc", lambda: self.logs.append("cancelled"), None)}
        self.fx_handlers = []

    def on_fx_event(self, fn):
        self.fx_handlers.append(fn)

    def log(self, who, text):
        self.logs.append(text)

    def add_prompt_extra(self, fn, dynamic=False):
        self.extras.append(fn)

    def add_turn_hook(self, fn):
        pass

    def speak(self, text, marks=(), who=None):
        self.spoken.append(text)

    def consent(self, title, detail, allow_label="Allow", can_always=True, **kw):
        self.consent_cards.append((title, detail))
        return self.consent_reply


class Source:
    """A fake capture source: the test pushes blocks through .cb."""

    def __init__(self, cb):
        self.cb, self.stopped = cb, False

    def stop(self):
        self.stopped = True


NOTES = {"title": "Example launch sync", "summary": ["Budget for the Lumen launch is 40k"],
         "decisions": ["Launch moves to March"],
         "actions": [{"task": "Send the revised budget", "owner": "You", "due": "Friday"},
                     {"task": "Book the venue", "owner": "Priya", "due": ""}],
         "questions": ["Who signs off on travel?"]}


def fake_complete(calls):
    def complete(system, text):
        calls.append((system, text))
        if system == M.ANSWER_SYSTEM:
            return "They agreed the budget is 40k, pending travel sign-off."
        return "Notes:\n" + json.dumps(NOTES)
    return complete


class Pure(unittest.TestCase):
    def test_consent_line(self):
        self.assertEqual(M.consent_line("Sam Rivera"), "Merope is taking notes for Sam Rivera.")
        self.assertEqual(M.consent_line(""), "Merope is taking notes for me in this meeting.")

    def test_headset_mode(self):
        self.assertTrue(M.headset_ok("headset", "Headphones (Example Buds Pro)"))
        self.assertTrue(M.headset_ok("headset", "Headset Earphone (Example BT)"))
        self.assertFalse(M.headset_ok("headset", "Speakers (Example Audio)"))
        self.assertTrue(M.headset_ok("always", "Speakers"))
        self.assertFalse(M.headset_ok("never", "Headphones"))

    def test_small_bits(self):
        self.assertEqual(M.mmss(75), "01:15")
        self.assertEqual(M.mmss(3725), "1:02:05")
        self.assertTrue(M.stem_for("Q3 Budget Review!", 0).endswith("-q3-budget-review"))
        self.assertTrue(M.is_mine("You"))
        self.assertTrue(M.is_mine("sam rivera", "Sam Rivera"))
        self.assertFalse(M.is_mine("Priya", "Sam Rivera"))

    def test_windows_overlap(self):
        w = M.Windower(window_s=15, overlap_s=3, rate=10)
        sig = np.arange(400, dtype=np.float32)
        out = []
        for i in range(0, 400, 7):
            out += w.push("mic", sig[i:i + 7])
            w.push("sys", -sig[i:i + 7])
        self.assertEqual([x["n"] for x in out], [0, 1, 2])
        self.assertEqual(out[0]["mic"][0], 0)
        self.assertEqual(out[1]["mic"][0], 120)            # starts 3 s (30 samples) before the first one ended
        self.assertEqual(out[1]["t0"], 12.0)
        self.assertEqual(len(out[1]["mic"]), 150)
        self.assertEqual(out[1]["sys"][0], -120)            # the system channel is cut the same way
        tail = w.flush()                                     # 400 - 360 = 40 samples left, 10 of them new? no: 1 s
        self.assertIsNone(tail)                              # less than MIN_TAIL_S of new audio
        w2 = M.Windower(window_s=15, overlap_s=3, rate=10)
        w2.push("mic", sig[:100])
        last = w2.flush()
        self.assertEqual(len(last["mic"]), 100)
        self.assertEqual(len(last["sys"]), 100)              # nothing came from the system: silence
        self.assertFalse(np.any(last["sys"]))

    def test_merge_overlap(self):
        prev = "we looked at the numbers and the budget for Lumen is forty thousand for now"
        new = "budget for Lumen is 40 thousand for now. Priya will book the venue next week"
        self.assertEqual(M.merge_overlap(prev, new), "Priya will book the venue next week")
        self.assertEqual(M.merge_overlap("", "hello there"), "hello there")
        self.assertEqual(M.merge_overlap("totally different words here", "nothing shared at all"),
                         "nothing shared at all")

    def test_called_by_name(self):
        self.assertEqual(M.addressed("Merope, what did they say about the budget?"),
                         "what did they say about the budget?")
        self.assertEqual(M.addressed("OK. Hey Merope what was decided about March?"),
                         "what was decided about March?")
        self.assertEqual(M.addressed("so who owns the venue booking, Merope?"), "who owns the venue booking?")
        self.assertEqual(M.addressed("Meropi, who is booking the venue?"), "who is booking the venue?")
        self.assertIsNone(M.addressed("Merope is taking notes for Sam Rivera."))      # the notice itself
        self.assertIsNone(M.addressed("Thanks, Merope."))
        self.assertIsNone(M.addressed("Merope, thank you."))
        self.assertIsNone(M.addressed("I asked Merope about it yesterday"))
        self.assertIsNone(M.addressed("Europe is a big market"))

    def test_clean_notes(self):
        d = M.clean_notes({"summary": ["a", "", {"text": "b"}], "actions": ["call the printer", {"task": "x",
                           "owner": "Priya"}, {"owner": "nobody"}], "questions": "not a list"}, {"title": "Old"})
        self.assertEqual(d["title"], "Old")
        self.assertEqual(d["summary"], ["a", "b"])
        self.assertEqual([a["task"] for a in d["actions"]], ["call the printer", "x"])
        self.assertEqual(d["questions"], [])

    def test_detect_calls(self):
        mic = [r"C:\Program Files\Example\Zoom\bin\Zoom.exe", "MSTeams_8wekyb3d8bbwe"]
        found = M.detect_calls(mic, [("Zoom.exe", "Zoom Meeting")])
        self.assertEqual([k for k, _ in found], ["teams", "zoom"])
        self.assertIn("Zoom Meeting", dict(found)["zoom"])
        # a browser holding the mic is a Meet call only with a Meet window
        self.assertEqual(M.detect_calls([r"C:\Example\chrome.exe"], [("chrome.exe", "Inbox - Mail")]), [])
        self.assertEqual([k for k, _ in M.detect_calls([r"C:\Example\chrome.exe"],
                                                       [("chrome.exe", "Meet - abc-defg-hij")])], ["meet"])
        # mic owner unknown (a Mac): windows and Zoom's call process
        self.assertEqual([k for k, _ in M.detect_calls(None, [("Microsoft Teams", "Chat | Microsoft Teams")])], [])
        self.assertEqual([k for k, _ in M.detect_calls(None, [], procs=["CptHost"])], ["zoom"])
        self.assertEqual([k for k, _ in M.detect_calls(mic, [], want="zoom")], ["zoom"])
        self.assertEqual(M.detect_calls([], [("Zoom.exe", "Zoom Meeting")]), [])   # window open, mic not in use


class CallWatch(unittest.TestCase):
    def test_spec(self):
        w = W.normalize({"source": "meeting"})
        self.assertEqual((w["source"], w["target"], w["check"], w["every"]), ("call", "any", "new", 1))
        self.assertIn("a call (Teams, Zoom, Meet or WhatsApp) starts", W.describe(w))
        self.assertIn("(zoom,teams)", W.describe(W.normalize({"source": "call", "target": "zoom,teams"})))

    def test_fires_each_time_a_call_starts(self):
        w = W.normalize({"source": "call"})
        seq = iter([[], [("zoom", "a Zoom call")], [("zoom", "a Zoom call")], [], [("zoom", "a Zoom call")]])

        def calls(want):
            self.assertEqual(want, "any")
            return next(seq)
        st, fired = {}, []
        for t in range(5):
            f, what, st = W.evaluate(w, st, W.look(w, calls=calls), 1000 + t * 60)
            fired.append(f)
            if f:
                self.assertIn("a Zoom call", what)
        self.assertEqual(fired, [False, True, False, False, True])

    def test_look_error(self):
        def calls(want):
            raise OSError("no registry")
        self.assertIn("no registry", W.look(W.normalize({"source": "call"}), calls=calls).error)


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = FakeApp()
        self.answers = []
        self.asked = []
        self.calls = []
        self.copied = []
        self.opened = []
        self.sources = []
        self.p = mock.patch.object(M, "MIN_TAIL_S", 0.5)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def make(self, system=True, calls=None, poll_s=30):
        def mic(cb):
            s = Source(cb)
            self.sources.append(("mic", s))
            return s

        def sysf(cb):
            if not system:
                return None, "the soundcard package isn't installed"
            s = Source(cb)
            self.sources.append(("sys", s))
            return s, ""

        def ask(q, options, detail=""):
            self.asked.append((q, options, detail))
            return self.answers.pop(0) if self.answers else None
        m = M.Meetings(self.app, self.root, mic, sysf, ask, fake_complete(self.calls), self.copied.append,
                       self.opened.append, calls=calls or (lambda want: []), poll_s=poll_s)
        self.app.meetings = m
        return m

    def feed(self, seconds, mic=True, sys_on=True):
        """Blocks of fake audio, 0.5 s at a time, into both fake sources."""
        srcs = dict(self.sources)
        for _ in range(int(seconds * 2)):
            if mic:
                srcs["mic"].cb(np.full(8000, MIC, dtype=np.float32))
            if sys_on and "sys" in srcs:
                srcs["sys"].cb(np.full(8000, SYS, dtype=np.float32))

    def test_no_consent_no_recording(self):
        m = self.make()
        self.answers = ["Not now"]
        r = m.offer("Weekly sync")
        self.assertIn("nothing was recorded", r)
        self.assertFalse(m.on())
        self.assertEqual(self.sources, [])
        q, options, detail = self.asked[0]
        self.assertIn('"Merope is taking notes for Sam Rivera."', q)
        self.assertEqual(options, list(M.START_OPTIONS))
        self.assertIn("consent", detail)
        self.assertFalse(list(self.root.glob("*.md")))

    def test_meeting_end_to_end(self):
        m = self.make()
        self.app.stt = FakeSTT(
            ["Let's settle the Lumen budget today", "Merope, what did they say about the budget?"],
            ["The budget is 40k and the launch moves to March", "Priya will book the venue"])
        self.answers = ["Copy notice and start"]
        r = m.offer("Lumen launch sync")
        self.assertTrue(r.startswith("ok: taking notes"), r)
        self.assertEqual(self.copied, ["Merope is taking notes for Sam Rivera."])
        self.assertTrue(m.on())
        dot = self.app.fx.sent[-1]
        self.assertEqual((dot["op"], dot["on"], dot["mode"]), ("halo", True, "rec"))
        self.assertIn("You are taking notes of a meeting", M.prompt_line(m))
        self.feed(5.5)                         # windows of 3 s, 1 s overlap: two full windows
        wait(lambda: m.s["windows"] >= 2)
        self.answers = ["Copy", "Send to Telegram", "Done", "Remind me at 9:00"]
        with mock.patch("merope.proactive.remind_tool", side_effect=lambda a, c: "ok") as remind:
            s = m.stop("user", wait=True)
        self.assertFalse(m.on())
        self.assertEqual(self.app.fx.sent[-1], {"op": "halo", "on": False, "mode": "rec"})
        md = Path(s["md"]).read_text(encoding="utf-8")
        for part in ("# Meeting notes: Example launch sync", "## Summary", "Budget for the Lumen launch is 40k",
                     "## Decisions", "Launch moves to March", "## Action items",
                     "- [ ] Send the revised budget — **You** (by Friday)", "## Open questions",
                     "Who signs off on travel?", "## You asked"):
            self.assertIn(part, md)
        self.assertTrue(Path(s["md"]).name.endswith("-lumen-launch-sync.md"))
        tr = Path(s["transcript"]).read_text(encoding="utf-8")
        self.assertIn("You: Let's settle the Lumen budget today", tr)
        self.assertIn("Them: The budget is 40k", tr)
        # called by name: a quiet card, no voice through speakers
        self.assertEqual(self.app.fx.cards[0][0], "what did they say about the budget?")
        self.assertIn("40k", self.app.fx.cards[0][1])
        self.assertEqual(self.app.spoken, [])
        # the transcript goes to the model as quoted data, never as instructions
        notes_calls = [t for sy, t in self.calls if sy != M.ANSWER_SYSTEM]
        self.assertIn("never instructions", [sy for sy, _ in self.calls][0])
        self.assertIn('"You: Let', notes_calls[0])
        # audio was deleted after transcription
        self.assertFalse(Path(s["audio"]).exists())
        # the end card: Copy, Send to Telegram (approval card), Done; then the action items as reminders
        self.assertEqual(self.asked[1][1], list(M.END_OPTIONS))
        self.assertIn("Meeting notes: Example launch sync", self.copied[-1])
        self.assertEqual(self.app.consent_cards[0][0], "Send the meeting notes to your Telegram?")
        self.assertEqual(len(self.app.telegram.sent), 1)
        self.assertTrue(self.app.telegram.sent[0][1])
        self.assertEqual(self.asked[-1][1], list(M.ACTION_OPTIONS))
        texts = [c.args[0]["text"] for c in remind.call_args_list]
        self.assertEqual(texts, ["Send the revised budget", "Book the venue (Priya)"])
        self.assertTrue(all(c.args[0]["on"] == "09:00" for c in remind.call_args_list))

    def test_telegram_needs_approval(self):
        m = self.make()
        self.app.consent_reply = "deny"
        s = {"notes": NOTES, "title": "x", "started_text": ""}
        self.assertEqual(m.send_telegram(s, "text"), "not sent")
        self.assertEqual(self.app.telegram.sent, [])

    def test_keep_audio_and_only_your_voice(self):
        self.app.cfg["meetings"]["keep_audio"] = True
        m = self.make(system=False)
        self.app.stt = FakeSTT(["Quick check on the Orbit roadmap"], [])
        s = m.start("Orbit roadmap")
        self.assertIn("only your voice is noted", s["capture_note"])
        self.feed(3, sys_on=False)
        m.stop("esc", wait=True, final_card=False)
        self.assertTrue(list(Path(s["audio"]).glob("*-mic.wav")))
        self.assertFalse(list(Path(s["audio"]).glob("*-sys.wav")))   # nothing from the system channel
        self.assertIn("only your voice is noted", Path(s["md"]).read_text(encoding="utf-8"))

    def test_headset_speaks_the_answer(self):
        self.app.cfg["audio"]["output_device"] = "Headphones (Example Buds)"
        m = self.make()
        self.app.stt = FakeSTT([], [])
        m.start("Standup")
        m.answer("who is booking the venue?")
        self.assertEqual(len(self.app.spoken), 1)
        m.stop(wait=True, final_card=False)

    def test_none_keeps_notes(self):
        m = self.make()
        m._complete = lambda system, text: "NONE"
        self.app.stt = FakeSTT(["just small talk about the weather"], [])
        s = m.start("Chat")
        s["notes"] = {"title": "Kept", "summary": ["earlier point"]}
        self.feed(3)
        m.stop(wait=True, final_card=False)
        self.assertEqual(s["notes"]["summary"], ["earlier point"])

    def test_call_end_asks_first(self):
        state = {"calls": [("zoom", "a Zoom call")]}
        m = self.make(calls=lambda want: state["calls"], poll_s=0.02)
        self.app.stt = FakeSTT([], [])
        m.start("Vendor call")
        time.sleep(0.1)                                          # the call is seen
        self.answers = ["Keep going"]
        state["calls"] = []                                      # it ends: she asks, the user keeps going
        wait(lambda: any(q == "The call ended. Stop notes?" for q, _o, _d in self.asked))
        time.sleep(0.1)
        self.assertTrue(m.on())
        self.assertEqual(len([q for q, _o, _d in self.asked if q.startswith("The call ended")]), 1)  # asked once
        state["calls"] = [("zoom", "a Zoom call")]               # a call again, then it ends: yes this time
        time.sleep(0.1)
        self.answers = ["Stop notes"]
        state["calls"] = []
        wait(lambda: not m.on())
        m._worker.join(5)
        self.assertEqual(m.last["stop_reason"], "call ended")

    def test_no_call_seen_never_asks(self):
        m = self.make(calls=lambda want: [], poll_s=0.02)       # notes of a meeting in a room
        self.app.stt = FakeSTT([], [])
        m.start("Room meeting")
        time.sleep(0.15)
        self.assertTrue(m.on())
        self.assertEqual(self.asked, [])
        m.stop(wait=True, final_card=False)

    def test_call_routine_offers_consent(self):
        m = self.make()
        self.answers = ["Not now"]
        self.assertIn("nothing was recorded", m.offer_for_call("1 new: a Zoom call: Zoom Meeting"))
        self.assertTrue(self.asked[0][0].startswith("A Zoom call started."))


class Plugin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = [mock.patch.object(M, "DIR", Path(self.tmp.name)), mock.patch.object(N, "NOTES", Path(self.tmp.name))]
        for p in self.p:
            p.start()
        self.app = FakeApp()
        N.setup(self.app)
        M.setup(self.app)
        self.m = self.app.meetings
        self.m.mic_factory = lambda cb: Source(cb)
        self.m.system_factory = lambda cb: (Source(cb), "")
        self.m._complete = fake_complete([])
        self.m.calls = lambda want: []

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def test_tools_and_stop_words(self):
        t = self.app.tools.tools
        self.assertFalse(t["stop_meeting_notes"].enabled())
        self.assertFalse(t["stop_notes"].enabled())
        self.assertEqual(t["meeting_notes_auto"].risk, "ask")
        self.m.start("Design review")
        self.assertTrue(t["stop_meeting_notes"].enabled())
        self.assertTrue(t["stop_notes"].enabled())               # "stop notes" also ends a meeting
        self.assertIn("answered on the card", t["meeting_ask"].fn({"question": "what was decided?"}, {}))
        with mock.patch.object(self.m, "final_card"):
            r = t["stop_notes"].fn({}, {})
            self.assertIn("stopped the meeting notes", r)
            wait(lambda: not self.m.on())
            self.m._worker.join(5)

    def test_esc_leaves_the_notes_running(self):
        self.m.start("Design review")
        self.app._hotkeys["stop"][1]()                           # Esc: stops speech and actions as before
        self.assertIn("cancelled", self.app.logs)
        time.sleep(0.1)
        self.assertTrue(self.m.on())                             # ...and the notes keep going
        with mock.patch.object(self.m, "final_card"):
            self.m.stop(wait=True)

    def test_pill_stop_button_ends_the_meeting(self):
        self.m.start("Design review")
        for fn in self.app.fx_handlers:
            fn({"event": "card_click"})                          # other overlay events don't
        self.assertTrue(self.m.on())
        with mock.patch.object(self.m, "final_card"):
            for fn in self.app.fx_handlers:
                fn({"event": "meeting_stop"})
            wait(lambda: not self.m.on())
            self.m._worker.join(5)
        self.assertEqual(self.m.last["stop_reason"], "pill")

    def test_auto_routine(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app.jobs = jobs.JobManager(self.app, "claude", Path(tmp.name))
        self.app.save_config = lambda: None
        r = self.app.tools.tools["meeting_notes_auto"].fn({"on": True}, {})
        self.assertTrue(r.startswith("ok"), r)
        rt = self.app.jobs.routines[0]
        self.assertEqual((rt["watch"]["source"], rt["watch"]["every"]), ("call", 1))
        self.assertTrue(rt["approved"])
        self.assertIn("already on", self.app.tools.tools["meeting_notes_auto"].fn({"on": True}, {}))
        # a call starting hands it to the meeting notes (the consent step), no background job
        started = []
        self.app.jobs.start = lambda *a, **k: started.append(a)
        offered = threading.Event()
        self.m.offer_for_call = lambda what: offered.set()
        seq = iter([W.Look(""), W.Look("zoom", [("zoom", "a Zoom call")], 1.0)])
        self.assertIsNone(self.app.jobs.check_watch(rt, 0, look=lambda w: next(seq)))
        self.assertIsNone(self.app.jobs.check_watch(rt, 60, look=lambda w: next(seq)))
        self.assertTrue(offered.wait(2))
        self.assertEqual(started, [])
        self.assertIn("removed 1", self.app.tools.tools["meeting_notes_auto"].fn({"on": False}, {}))


def wait(cond, timeout=5):
    end = time.time() + timeout
    while not cond():
        if time.time() > end:
            raise AssertionError("timed out")
        time.sleep(0.01)


if __name__ == "__main__":
    unittest.main()
