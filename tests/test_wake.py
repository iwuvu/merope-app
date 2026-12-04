"""Calling Merope and Atlas by name (builder X): merope/wake.py + merope/addressee.py.

Speech clips are rendered offline with Kokoro (merope/tts.py's model files) into numpy arrays and resampled to
16 kHz; nothing is ever played. The real Silero VAD and a small faster-whisper model (GPU when available) hear them,
and a fake app records the turns. Nothing is written to config.json, data/wake.json or secrets.bin.

    .venv\\Scripts\\python -m unittest tests.test_wake -v
"""
import os
import sys
import threading
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _s in (sys.stdout, sys.stderr):   # the verdicts print "→": a Windows console (cp1252) can't, so never crash on it
    try:
        _s.reconfigure(errors="replace")
    except Exception:  # noqa: BLE001
        pass

from merope import addressee as A  # noqa: E402
from merope import audio as AU  # noqa: E402
from merope import companions as C  # noqa: E402
from merope import wake as W  # noqa: E402
from merope.config import ROOT  # noqa: E402

RATE = 16000


# ================================================================================================ clips
_KOKORO = {}


def kokoro():
    if "k" not in _KOKORO:
        try:
            from kokoro_onnx import Kokoro
            _KOKORO["k"] = Kokoro(str(ROOT / "models" / "kokoro-v1.0.onnx"), str(ROOT / "models" / "voices-v1.0.bin"))
        except Exception as e:  # noqa: BLE001
            _KOKORO["k"] = None
            _KOKORO["err"] = e
    return _KOKORO["k"]


_CLIPS = {}


def clip(text, voice="am_michael", speed=1.0, gain=1.0) -> np.ndarray:
    """Kokoro speech at 16 kHz, rendered to memory (never played)."""
    key = (text, voice, speed, gain)
    if key not in _CLIPS:
        k = kokoro()
        samples, sr = k.create(text, voice=voice, speed=speed, lang="en-us")
        n = int(len(samples) * RATE / sr)
        x = np.interp(np.linspace(0, len(samples) - 1, n), np.arange(len(samples)), samples).astype(np.float32)
        _CLIPS[key] = (x * gain).astype(np.float32)
    return _CLIPS[key]


def silence(s=0.6):
    rng = np.random.default_rng(7)
    return (rng.standard_normal(int(RATE * s)) * 0.0004).astype(np.float32)   # a quiet room, below the gate


# ================================================================================================ fakes
class Bus:
    def __init__(self):
        self.handlers = {}

    def on(self, ev, fn, ui=False):
        self.handlers.setdefault(ev, []).append(fn)

    def emit(self, ev, **kw):
        for fn in list(self.handlers.get(ev, [])):
            fn(**kw)


class FakeSpeaker:
    def __init__(self):
        self.playing, self.last_end, self.recent = False, 0.0, []


class FakeFx:
    def __init__(self):
        self.sent = []

    def send(self, **cmd):
        self.sent.append(cmd)


class FakeRecorder:
    _stream = None


class FakeApp(Bus):
    def __init__(self, stt=None):
        super().__init__()
        self.cfg = {"wake": {"enabled": True, "chime": True}, "tts": {"kokoro_voice": "af_heart"}}
        self.speaker = FakeSpeaker()
        self.fx = FakeFx()
        self.recorder = FakeRecorder()
        self.paused = False
        self.busy = threading.Lock()
        self.history = []
        self.plugins = {}
        self.turns, self.earcons, self.cancels = [], [], 0
        self.stt = stt
        self.need_mic = True
        self.companions = C.Companions(self)
        self.mood = self.companions.mood

    def save_config(self):
        raise AssertionError("tests never write config.json")

    def voice_turn(self, text, started=None, stt_s=0.0):
        self.turns.append(text)

    def earcon(self, name):
        self.earcons.append(name)

    def cancel(self):
        self.cancels += 1

    def ui(self, fn, *a):
        fn(*a)


class CountingSpotter:
    """Wraps a real spotter (or a fake transcript) and counts calls."""

    def __init__(self, inner=None, text=""):
        self.inner, self.text, self.calls = inner, text, 0
        self.desc = "test"
        self.model = object()

    def transcribe(self, audio, prompt=None, initial_prompt=None):
        self.calls += 1
        if self.inner is not None:
            return self.inner.transcribe(audio, prompt or initial_prompt)
        return self.text


_SPOT = {}


def real_spotter():
    """The small faster-whisper model the listener uses (loaded once; skip when none is available)."""
    if "s" not in _SPOT:
        sp = W.Spotter("auto")
        sp.candidates = lambda: [("small.en", "cuda", "float16", True), ("small", "cuda", "float16", True),
                                 ("base.en", "cpu", "int8", True), ("base", "cpu", "int8", True),
                                 ("small", "cpu", "int8", True)]
        _SPOT["s"] = sp if sp.load() else None
    return _SPOT["s"]


class FullStt:
    """Stands in for app.stt (the big model) with the spotter's model: same interface as stt.Transcriber."""

    def __init__(self, sp):
        self.sp, self.calls = sp, 0

    def transcribe(self, audio, initial_prompt=None):
        self.calls += 1
        return self.sp.transcribe(audio, initial_prompt)


def make_listener(app, spot=None, store=None):
    lst = W.Listener(app, store or A.WakeStore(None), spotter=spot, threaded=False)
    lst.vad = W.Vad()
    lst.segmenter = W.Segmenter(lst.vad, lst._segment)
    lst.screen_text = None
    lst.judge.complete = None          # no model calls in tests (a running Ollama would otherwise answer)
    lst.running = True
    return lst


def play(lst, *parts):
    """Feed audio through the listener in 32 ms blocks, as the microphone would (faster than real time)."""
    x = np.concatenate([silence(0.5)] + [p for p in parts] + [silence(0.8)])
    for i in range(0, len(x), 512):
        lst.feed(x[i:i + 512])


# ================================================================================================ pure tests
class Names(unittest.TestCase):
    def setUp(self):
        self.m = A.NameMatcher({"merope": ["Merope"] + C.ALIASES["merope"], "atlas": ["Atlas"] + C.ALIASES["atlas"]})

    def keys(self, text):
        return [(h.key, h.position) for h in self.m.find(text)]

    def test_exact_and_fuzzy_variants(self):
        self.assertEqual(self.keys("Merope, what's this?"), [("merope", "start")])
        self.assertEqual(self.keys("Meropi, open my mail."), [("merope", "start")])
        self.assertEqual(self.keys("Mirror P, what time is it?"), [("merope", "start")])
        self.assertEqual(self.keys("Mira pay, help me."), [("merope", "start")])
        self.assertEqual(self.keys("Adlas, can you look?"), [("atlas", "start")])
        self.assertEqual(self.keys("Can you read this, Atlas?"), [("atlas", "end")])
        self.assertFalse(self.m.find("Europe is big."))
        self.assertFalse(self.m.find("Alas, poor Yorick."))

    def test_at_last_only_in_vocative_position(self):
        self.assertEqual(self.keys("At last, can you check this code?"), [("atlas", "start")])
        self.assertFalse(self.m.find("We finished the report at last."))
        self.assertFalse(self.m.find("It finally worked at last and then it broke."))

    def test_renamed_companion(self):
        m = A.NameMatcher({"merope": ["Merope"], "atlas": ["Orion"]})
        self.assertEqual([h.key for h in m.find("Orion, what's this?")], ["atlas"])
        self.assertFalse([h for h in m.find("Atlas, what's this?") if h.key == "atlas" and h.exact])


class Judge(unittest.TestCase):
    def setUp(self):
        self.m = A.NameMatcher({"merope": ["Merope"], "atlas": ["Atlas"]})
        self.store = A.WakeStore(None)
        self.j = A.Judge(self.store)

    def v(self, text, window=False, feats=None, prior=()):
        return self.j.judge(text, self.m.find(text), feats or {}, window=window, prior=prior,
                            prior_names=sum(len(self.m.find(p)) for p in prior))

    def test_signal_table(self):
        self.assertTrue(self.v("Merope, what's this button?").addressed)
        self.assertEqual(self.v("Merope, what's this button?").kind, "vocative")
        self.assertFalse(self.v("Merope told me yesterday that it would rain.").addressed)
        self.assertFalse(self.v("I think Merope is great.").addressed)
        self.assertTrue(self.v("Can you read this for me, Atlas?").addressed)
        self.assertEqual(self.v("Merope.").kind, "call")
        self.assertEqual(self.v("Merope, I'm back.").kind, "hail")
        self.assertFalse(self.v("Atlas holds the sky up high, the clouds go drifting slowly by, the stars come "
                                "out to say goodnight, and Atlas holds them very tight.").addressed)
        self.assertTrue(self.v("And what about the second one?", window=True).addressed)
        self.assertFalse(self.v("And what about the second one?", window=False).addressed)
        self.assertFalse(self.v("hmm okay", window=True).addressed)

    def test_rhyme_across_segments(self):
        prior = ["Atlas, Atlas, strong and tall,"]
        v = self.v("hold the sky so it won't fall.", window=True, prior=prior)
        self.assertFalse(v.addressed, v.summary())
        self.assertIn("rhymes like a verse", v.reasons)
        # a real question right after a poem is still a question
        self.assertTrue(self.v("what's the weather tomorrow?", window=True, prior=prior).addressed)

    def test_loudness_and_singing(self):
        whisper = self.v("Merope, what's this?", feats={"rel_db": -12, "held": 0.0, "voiced": 0.4})
        normal = self.v("Merope, what's this?", feats={"rel_db": 0, "held": 0.0, "voiced": 0.4})
        sung = self.v("Merope, what's this?", feats={"rel_db": 0, "held": 0.6, "voiced": 0.8})
        self.assertLess(whisper.score, normal.score)
        self.assertLess(sung.score, normal.score)
        self.assertIn("whispered / mumbled", whisper.reasons)
        self.assertIn("sung (held notes)", sung.reasons)

    def test_pitch_features(self):
        t = np.arange(int(RATE * 0.5)) / RATE
        notes = np.concatenate([0.3 * np.sin(2 * np.pi * f * t) + 0.1 * np.sin(4 * np.pi * f * t)
                                for f in (220.0, 247.0, 262.0, 294.0)]).astype(np.float32)
        st = A.pitch_stats(A.pitch_track(notes))
        self.assertGreater(st["held"], 0.6)
        if kokoro() is not None:
            sp = A.pitch_stats(A.pitch_track(clip("Merope, what is this button for, and why is it blue?")))
            self.assertLess(sp["held"], st["held"])

    def test_correction_raises_threshold(self):
        before = self.j.threshold()
        borderline = "I think I'll go with the blue one."
        self.assertTrue(self.v(borderline, window=True).addressed)
        for _ in range(3):
            self.store.add("negative", "some other line")
        self.assertGreater(self.j.threshold(), before)
        self.assertFalse(self.v(borderline, window=True).addressed)
        self.assertEqual(A.correction("Merope, I wasn't talking to you"), "negative")
        self.assertEqual(A.correction("I was talking to you!"), "positive")
        self.assertIsNone(A.correction("talk to you later"))

    def test_sensitivity_moves_threshold(self):
        s = {"v": "balanced"}
        j = A.Judge(self.store, sensitivity=lambda: s["v"])
        b = j.threshold()
        s["v"] = "strict"
        self.assertGreater(j.threshold(), b)
        s["v"] = "relaxed"
        self.assertLess(j.threshold(), b)

    def test_ambiguous_zone_asks_model_with_timeout(self):
        calls = []

        def slow(system, text, cancelled):
            calls.append(text)
            time.sleep(3)
            return '{"addressed": true}'
        j = A.Judge(self.store, complete=slow, timeout=0.2)
        t0 = time.perf_counter()
        v = j.judge("I think I'll go with this one", [], {}, window=True)
        self.assertLess(time.perf_counter() - t0, 1.0)
        self.assertEqual(len(calls), 1)
        self.assertFalse(v.addressed)
        self.assertEqual(v.via, "timeout")
        j2 = A.Judge(self.store, complete=lambda s, t, c: '{"addressed": true}')
        v2 = j2.judge("I think I'll go with this one", [], {}, window=True)
        self.assertTrue(v2.addressed)
        self.assertEqual(v2.via, "model")
        clear = j2.judge("Merope, what's this button?", self.m.find("Merope, what's this button?"), {})
        self.assertEqual(clear.via, "rules")   # outside the zone: no model call

    def test_store_never_keeps_audio(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            st = A.WakeStore(Path(d) / "wake.json")
            st.add("negative", "Atlas is a book")
            st.note_loudness(-25.0)
            st.save()
            data = json.loads((Path(d) / "wake.json").read_text(encoding="utf-8"))
            self.assertEqual(set(data), {"negatives", "positives", "offset", "baseline_db", "segments"})
            self.assertGreater(data["offset"], 0)


class SharedInput(unittest.TestCase):
    def test_recorder_reads_the_shared_stream(self):
        hub = AU.InputHub(None, open_stream=False)
        AU.set_shared(hub)
        try:
            rec = AU.Recorder()
            rec.start()
            self.assertTrue(rec._stream)           # truthy while recording, like a real stream
            hub.feed(np.ones((512, 1), np.float32) * 0.1)
            hub.feed(np.ones(512, np.float32) * 0.2)
            got = rec.stop()
            self.assertEqual(len(got), 1024)
            self.assertIsNone(rec._stream)
            hub.feed(np.ones(512, np.float32))     # after stop: not recorded
            self.assertEqual(hub._subs, {})
        finally:
            AU.set_shared(None)


# ================================================================================================ listener
class ListenerLogic(unittest.TestCase):
    """The state machine with a fake transcript (no models besides the VAD)."""

    def setUp(self):
        self.app = FakeApp()
        self.spot = CountingSpotter(text="")
        self.app.stt = self.spot
        self.lst = make_listener(self.app, self.spot)

    def wake_op(self):
        return [c for c in self.app.fx.sent if c.get("op") == "wake"][-1]

    def seg(self, text, secs=1.5):
        self.spot.text = text
        a = (np.random.default_rng(3).standard_normal(int(RATE * secs)) * 0.05).astype(np.float32)   # unvoiced
        return W.Segment(a, secs, 0.32, time.perf_counter(), -20.0)

    def test_silence_costs_nothing(self):
        t0 = time.process_time()
        for _ in range(int(30 * RATE / 512)):        # 30 s of a quiet room
            self.lst.feed(silence(512 / RATE))
        cpu = time.process_time() - t0
        self.assertEqual(self.spot.calls, 0)
        self.assertEqual(self.lst.vad.calls, 0)      # the energy gate keeps even the VAD asleep
        self.assertLess(cpu / 30.0, 0.02)            # < 2 % of one core
        print(f"\n[wake] silent CPU: {100 * cpu / 30.0:.3f} % of one core (30 s of audio in {cpu * 1000:.0f} ms)")

    def test_window_follow_up_and_expiry(self):
        v = self.lst.handle(self.seg("Merope, what's this button?"))
        self.assertTrue(v.addressed)
        self.assertEqual(self.app.turns, ["Merope, what's this button?"])
        self.assertEqual(self.app.earcons, ["wake"])
        self.assertTrue(self.lst.window_open())
        self.app.emit("state", state="idle")            # the reply ended: the window restarts
        self.lst.handle(self.seg("And what about the second one?"))
        self.assertEqual(self.app.turns[-1], "And what about the second one?")
        self.app.emit("state", state="idle")
        self.assertTrue(self.wake_op()["open"])
        self.lst.window_until = time.time() - 1          # 10 s of silence
        self.lst.tick()
        self.assertFalse(self.lst.window_open())
        self.assertFalse(self.wake_op()["open"])
        self.lst.handle(self.seg("And what about the third one?"))
        self.assertEqual(len(self.app.turns), 2)        # no window: no name, no turn

    def test_thats_all_ends_window(self):
        self.lst.handle(self.seg("Merope."))
        self.assertTrue(self.lst.window_open())
        self.assertEqual(self.app.turns, [])
        self.lst.handle(self.seg("Okay, that's all."))
        self.assertFalse(self.lst.window_open())
        self.assertEqual(self.app.turns, [])

    def test_other_name_switches_companion(self):
        self.lst.handle(self.seg("Merope, what's this?"))
        self.assertEqual(self.app.companions.active, "merope")
        self.app.emit("state", state="idle")
        self.lst.handle(self.seg("Atlas, can you check the code?"))
        self.assertEqual(self.app.companions.active, "atlas")
        self.assertEqual(self.lst.window_key, "atlas")
        self.assertEqual(self.wake_op()["name"], "Atlas")

    def test_hail_waits_for_more(self):
        self.lst.handle(self.seg("Merope, I'm back."))
        self.assertEqual(self.app.turns, [])
        self.lst.handle(self.seg("can you open my notes?"))
        self.assertEqual(self.app.turns, ["Merope, I'm back. can you open my notes?"])
        self.app.emit("state", state="idle")
        self.lst.close_window()
        self.lst.handle(self.seg("Merope, good morning."))
        self.lst.hail = (self.lst.hail[0], time.time() - 5, 0.1, None)
        self.lst.tick()
        self.assertEqual(self.app.turns[-1], "Merope, good morning.")

    def test_speech_during_tts_is_ignored(self):
        self.app.speaker.playing = True
        self.assertIsNone(self.lst.handle(self.seg("Merope, what's this?")))
        self.app.speaker.playing = False
        self.app.speaker.last_end = time.time()          # the room still rings for a moment
        self.assertIsNone(self.lst.handle(self.seg("Merope, what's this?")))
        self.assertEqual(self.spot.calls, 0)
        self.app.speaker.last_end = 0.0
        self.app.speaker.recent = [(time.time(), "Merope here, what's this then?")]
        self.lst.handle(self.seg("Merope here, what's this then?"))   # her own line coming back: echo
        self.assertEqual(self.app.turns, [])

    def test_push_to_talk_pauses(self):
        self.app.emit("ptt", down=True)
        self.assertEqual(self.lst.pause_reason(), "push_to_talk")
        self.assertIsNone(self.lst.handle(self.seg("Merope, what's this?")))
        self.app.emit("ptt", down=False)
        self.app.recorder._stream = object()               # recording (also dictation)
        self.assertEqual(self.lst.pause_reason(), "push_to_talk")
        self.app.recorder._stream = None
        self.assertEqual(self.lst.pause_reason(), "")
        self.assertEqual(self.app.turns, [])

    def test_call_suppresses(self):
        from unittest import mock
        with mock.patch("merope.proactive.quiet_reason", return_value="on_call"):
            self.lst.poll_context()
        self.assertEqual(self.lst.pause_reason(), "on_call")
        self.assertIsNone(self.lst.handle(self.seg("Merope, what's this?")))
        self.assertEqual(self.spot.calls, 0)
        self.assertFalse(self.wake_op()["on"])     # the notch's mic dot goes out
        self.app.cfg["wake"]["pause_calls"] = False
        with mock.patch("merope.proactive.quiet_reason", return_value="on_call"):
            self.lst.poll_context()
        self.assertEqual(self.lst.pause_reason(), "")
        self.app.companions.be_quiet(60)
        with mock.patch("merope.proactive.quiet_reason", return_value=None):
            self.lst.poll_context()
        self.assertEqual(self.lst.pause_reason(), "quiet")

    def test_corrections(self):
        self.lst.handle(self.seg("Merope, what's this thing here?"))
        self.app.emit("state", state="idle")
        before = self.lst.judge.threshold()
        self.lst.handle(self.seg("Merope, I wasn't talking to you."))
        self.assertGreater(self.lst.judge.threshold(), before)
        self.assertEqual(self.app.cancels, 1)
        self.assertFalse(self.lst.window_open())
        self.assertEqual(self.lst.store.data["negatives"][-1]["text"], "Merope, what's this thing here?")
        # a miss, then "I was talking to you": answered after all
        self.lst.handle(self.seg("Merope is it going to rain today"))   # parsed as a mention: missed
        n = len(self.app.turns)
        self.lst.handle(self.seg("Merope, I was talking to you."))
        self.assertEqual(len(self.app.turns), n + 1)
        self.assertEqual(self.app.turns[-1], "Merope is it going to rain today")
        self.assertEqual(len(self.lst.store.data["positives"]), 1)

    def test_stop_listening_for_an_hour(self):
        self.lst.handle(self.seg("Merope, stop listening for two hours."))
        self.assertTrue(self.app.companions.quiet())
        self.assertGreater(self.app.companions.quiet_until - time.time(), 7000)
        self.assertEqual(self.app.turns, [])


@unittest.skipIf(os.environ.get("MEROPE_SKIP_MODEL_TESTS"), "model tests skipped")
class Clips(unittest.TestCase):
    """Kokoro speech through the real VAD, the real small Whisper and the judge."""

    @classmethod
    def setUpClass(cls):
        if kokoro() is None:
            raise unittest.SkipTest(f"kokoro unavailable: {_KOKORO.get('err')}")
        sp = real_spotter()
        if sp is None:
            raise unittest.SkipTest("no faster-whisper model available offline")
        cls.sp = sp

    def setUp(self):
        self.app = FakeApp()
        self.app.stt = FullStt(self.sp)
        self.spot = CountingSpotter(self.sp)
        self.lst = make_listener(self.app, self.spot)

    def test_vocative_addressed(self):
        play(self.lst, clip("Merope, what's this button?"))
        self.assertEqual(len(self.app.turns), 1, self.lst.last)
        self.assertIn("button", self.app.turns[0].lower())
        self.assertTrue(self.lst.window_open())

    def test_mention_ignored(self):
        play(self.lst, clip("Merope told me yesterday that it might rain."))
        self.assertEqual(self.app.turns, [], self.lst.last)

    def test_rhyming_verse_ignored(self):
        verse = ("Atlas, Atlas, strong and tall, hold the sky so it won't fall. "
                 "Atlas, Atlas, through the night, keep the stars all shining bright.")
        play(self.lst, clip(verse, speed=0.95))
        self.lst.hail = None if self.lst.hail is None else (self.lst.hail[0], time.time() - 5, 0, None)
        self.lst.tick()
        self.assertEqual(self.app.turns, [], [r[1] for r in self.lst.recent])

    def test_follow_up_in_window(self):
        play(self.lst, clip("Atlas."))
        self.assertTrue(self.lst.window_open())
        self.assertEqual(self.app.companions.active, "atlas")
        play(self.lst, clip("Can you open the settings page?"))
        self.assertEqual(len(self.app.turns), 1, self.lst.last)
        self.assertIn("settings", self.app.turns[0].lower())

    def test_no_name_no_turn(self):
        play(self.lst, clip("I need to remember to buy milk on the way home."))
        self.assertEqual(self.app.turns, [])
        self.assertEqual(self.app.stt.calls, 0)    # the big model never ran

    def test_speech_during_tts_ignored(self):
        self.app.speaker.playing = True
        play(self.lst, clip("Merope, what's this button?"))
        self.assertEqual(self.app.turns, [])
        self.assertEqual(self.spot.calls, 0)
        self.assertEqual(self.lst.segmenter.vad.calls, 0)

    def test_latency(self):
        """End of speech -> turn start, with the spotter + re-transcription (here both the small model)."""
        lat = []
        for text in ("Merope, what's this button?", "Atlas, can you check my code?",
                     "Hey Merope, open my calendar.", "Merope, how do I zoom in here?"):
            lst = make_listener(self.app, self.spot)
            play(lst, clip(text))
            lat += lst.latencies
        self.assertEqual(len(lat), 4)
        print(f"\n[wake] end of speech -> turn start: " + ", ".join(f"{x * 1000:.0f}" for x in lat) +
              f" ms (median {1000 * float(np.median(lat)):.0f} ms)")
        self.assertLess(float(np.median(lat)), 1.0)


if __name__ == "__main__":
    unittest.main()
