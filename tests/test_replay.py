"""Replayable drawings (merope/lessons.py): beats kept with the chat reply, saved voice clips, the Replay run, and
the Speaker's kept clips. Fakes only: no model, speaker device, overlay or network.

    .venv\\Scripts\\python -m unittest tests.test_replay -v
"""
import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import lessons, tts  # noqa: E402
from merope.ui.chat import ChatStore, normalize_marks, photo_attachments  # noqa: E402


class Bus:
    def __init__(self):
        self.store = None

    def chat(self, kind, **kw):
        self.store.handle(kind, **kw)


def turn_lesson(turn=7):
    lines = ["The kidney filters blood.", "Then urine goes to the bladder."]
    sync = {0: (1.0, [(0.0, "The"), (0.2, "kidney"), (0.6, "filters"), (1.0, "blood")], 1.4),
            1: (3.0, [(0.0, "Then"), (0.3, "urine"), (0.7, "goes"), (1.2, "bladder")], 1.6)}
    drawn = [{"type": "card", "id": "c1", "title": "Kidney", "x": 500, "y": 100, "w": 440, "h": 640, "beat": f"{turn}.0"},
             {"type": "sketch", "in": "c1", "of": "kidney", "at": "kidney", "beat": f"{turn}.0"},
             {"type": "arrow", "x1": 1, "y1": 2, "x2": 3, "y2": 4, "at": "bladder", "beat": f"{turn}.1"},
             {"type": "photo", "query": "kidney", "file": "kidney-1.jpg", "path": "", "credit": "Photo: X · CC0",
              "x": 10, "y": 10, "w": 300, "h": 300, "beat": f"{turn}.1"},
             {"type": "button", "x": 5, "y": 5, "text": "Next", "beat": f"{turn}.1"},
             {"type": "write", "in": "c1", "text": "sum", "beat": f"{turn}.2"}]   # a beat past the last line
    return lines, sync, drawn


class BuildAndStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_groups_marks_by_beat(self):
        lines, sync, drawn = turn_lesson()
        les = lessons.build(lines, sync, drawn, 7, "merope", {"left": 0, "top": 0, "w": 1920, "h": 1080})
        self.assertEqual(len(les["beats"]), 2)
        self.assertEqual([m["type"] for m in les["beats"][0]["marks"]], ["card", "sketch"])
        self.assertEqual([m["type"] for m in les["beats"][1]["marks"]], ["arrow", "photo", "button", "write"])
        self.assertEqual(les["beats"][0]["words"][1], [0.2, "kidney"])
        self.assertAlmostEqual(les["beats"][1]["seconds"], 1.6)
        self.assertEqual(les["screen"]["w"], 1920)
        self.assertEqual(les["beats"][0]["marks"][1]["at"], "kidney")   # the word it goes with is kept

    def test_wav_roundtrip_and_join(self):
        sr = 24000
        a = (np.sin(np.arange(sr // 2) / 9) * 9000).astype(np.int16)
        b = (np.ones(sr // 4) * 100).astype(np.int16)
        joined = lessons.join_clips([(a, sr, [(0.0, "one")], "one"), (b, sr, [], "two three")])
        samples, rate, words = joined
        self.assertEqual(len(samples), len(a) + len(b))
        self.assertEqual(words[0], (0.0, "one"))
        self.assertAlmostEqual(words[1][0], 0.5, places=2)       # the second piece's words shifted by the first
        self.assertEqual([w for _t, w in words], ["one", "two", "three"])
        self.assertIsNone(lessons.join_clips([(a, sr, [], "x"), None]))
        p = self.dir / "x.wav"
        lessons.write_wav(p, samples, rate)
        back, r2 = lessons.read_wav(p)
        self.assertEqual(r2, sr)
        self.assertTrue(np.array_equal(back, samples))

    def test_chat_keeps_the_lesson_and_audio(self):
        bus = Bus()
        store = bus.store = ChatStore(bus, self.dir)
        lines, sync, drawn = turn_lesson(3)
        bus.chat("user", turn=3, text="How do kidneys work?", source="voice")
        for ln in lines:
            bus.chat("say", turn=3, text=ln)
        bus.chat("marks", turn=3, count=len(drawn), marks=drawn)
        les = lessons.build(lines, sync, drawn, 3)
        sr = 16000
        clip = ((np.ones(sr) * 500).astype(np.int16), sr, [(0.0, "The"), (0.25, "kidney")])
        bus.chat("lesson", turn=3, lesson=les, clips={0: clip})
        bus.chat("end", turn=3)
        reply = [m for m in store.messages() if m["role"] == "assistant"][0]
        name = reply["drawing"]["lesson"]
        self.assertTrue((self.dir / "lessons" / f"{name}.json").is_file())
        self.assertTrue((self.dir / "lessons" / name / "l0.wav").is_file())
        got, folder = store.lesson(reply["id"])
        self.assertEqual(folder, self.dir)
        self.assertEqual(got["beats"][0]["audio"], f"{name}/l0.wav")
        self.assertEqual(got["beats"][0]["words"][1], [0.25, "kidney"])     # the clip's own timings
        self.assertNotIn("audio", got["beats"][1])                          # not kept: re-spoken on replay
        # the photo is a chat attachment with its credit, and stays in the thumbnail's marks
        self.assertEqual(reply["drawing"]["photos"][0]["file"], "kidney-1.jpg")
        self.assertIn("CC0", reply["drawing"]["photos"][0]["credit"])
        self.assertTrue(any(m.get("file") == "kidney-1.jpg" for m in reply["drawing"]["marks"]))
        self.assertTrue(reply["drawing"]["marks"])        # the static thumbnail's marks are still there
        # deleting the conversation takes its lessons and audio with it
        store.delete_session(store.session["id"])
        self.assertFalse(any((self.dir / "lessons").iterdir()))

    def test_in_memory_store_keeps_lessons(self):
        bus = Bus()
        store = bus.store = ChatStore(bus, None)
        lines, sync, drawn = turn_lesson(4)
        bus.chat("user", turn=4, text="q")
        bus.chat("say", turn=4, text=lines[0])
        bus.chat("marks", turn=4, count=2, marks=drawn[:2])
        bus.chat("lesson", turn=4, lesson=lessons.build(lines, sync, drawn, 4))
        reply = [m for m in store.messages() if m["role"] == "assistant"][0]
        got, folder = store.lesson(reply["id"])
        self.assertIsNone(folder)
        self.assertEqual(len(got["beats"]), 2)
        self.assertEqual(store.lesson("nope"), (None, None))

    def test_normalize_and_attachments(self):
        ms = normalize_marks([{"type": "photo", "x": 1, "y": 2, "w": 3, "h": 4, "file": "a.jpg", "caption": "Cap"}])
        self.assertEqual(ms[0]["file"], "a.jpg")
        self.assertEqual(ms[0]["text"], "Cap")
        self.assertEqual(photo_attachments([{"type": "photo", "file": "a.jpg"}, {"type": "photo", "file": "a.jpg"},
                                            {"type": "ring"}])[0]["file"], "a.jpg")


# ------------------------------------------------------------------------------------------------ replay
class FakeFx:
    def __init__(self):
        self.sent = []

    def __getattr__(self, name):
        return lambda *a, **k: self.sent.append((name, a, k))


class FakeSpeaker:
    """Plays instantly: on_start at once, with the line's word timings as a real Speaker sets them."""

    def __init__(self):
        self.said, self.clips = [], []
        self.line_words, self.line_seconds = [], 0.0

    def say(self, text, on_start=None):
        self.said.append(text)
        self.line_words, self.line_seconds = tts.line_words(text, 1.0, []), 1.0
        on_start and on_start()

    def say_clip(self, text, samples, sr, words=(), on_start=None):
        self.clips.append((text, len(samples), sr))
        self.line_words, self.line_seconds = [tuple(w) for w in words], len(samples) / sr
        on_start and on_start()

    def after_all(self, cb):
        cb()


class FakeApp:
    def __init__(self, speaker=None):
        self.fx, self.speaker = FakeFx(), speaker
        self.turn_id, self.states, self.drawn, self.captions = 0, [], [], []

    def cancel(self):
        self.turn_id += 1
        self.fx.clear()

    def set_state(self, s, detail=""):
        self.states.append(s)

    def _fx_say(self, p, text):
        self.captions.append(text)

    def _say_as(self, p, text, on_start=None, *a):
        self.speaker.say(text, on_start)

    def _draw_kept(self, m):
        self.drawn.append(m)


class ReplayRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        lines, sync, drawn = turn_lesson()
        img = self.dir / "kidney-1.jpg"
        img.write_bytes(b"\xff\xd8\xff fake")
        drawn[3]["path"] = str(img)
        self.lesson = lessons.build(lines, sync, drawn, 7, "merope", {"left": 0, "top": 0, "w": 1920, "h": 1080})

    def tearDown(self):
        self.tmp.cleanup()

    def wait_drawn(self, app, n, timeout=4.0):
        end = time.time() + timeout
        while len(app.drawn) < n and time.time() < end:
            time.sleep(0.02)

    def test_replay_respeaks_and_draws_everything_on_its_words(self):
        sp = FakeSpeaker()
        app = FakeApp(sp)
        app.turn_id = 5
        lessons.replay(app, self.lesson, self.dir)
        self.assertEqual(app.turn_id, 6)                       # everything else stopped first
        self.assertEqual(app.fx.sent[0][0], "clear")
        self.assertIn(("set_monitor", (0, 0, 1920, 1080), {}), app.fx.sent)
        self.assertEqual(sp.said, [b["say"] for b in self.lesson["beats"]])
        self.assertEqual(app.captions, sp.said)
        self.wait_drawn(app, 5)
        types = sorted(m["type"] for m in app.drawn)
        self.assertEqual(types, sorted(["card", "sketch", "arrow", "photo", "write"]))   # no button
        self.assertTrue(all(str(m.get("beat", "r")).startswith("r") for m in app.drawn))
        self.assertTrue(all("at" not in m for m in app.drawn))
        self.assertEqual(app.states[-1], "idle")

    def test_replay_uses_saved_voice(self):
        sr = 8000
        les = lessons.save_audio(self.dir, "s-t7-ab", self.lesson,
                                 {0: ((np.ones(sr) * 300).astype(np.int16), sr, [(0.0, "The"), (0.4, "kidney")])})
        sp = FakeSpeaker()
        app = FakeApp(sp)
        lessons.replay(app, les, self.dir)
        self.assertEqual(sp.clips, [(les["beats"][0]["say"], sr, sr)])
        self.assertEqual(sp.said, [les["beats"][1]["say"]])     # the line without a clip is re-spoken
        self.wait_drawn(app, 5)
        self.assertEqual(len(app.drawn), 5)

    def test_stopped_replay_draws_nothing_more(self):
        class Slow(FakeSpeaker):
            def say(self, text, on_start=None):
                self.said.append(text)
                self.line_words = [(0.0, "The"), (0.5, "kidney"), (1.5, "bladder")]
                self.line_seconds = 2.0
                on_start and on_start()
        app = FakeApp(Slow())
        les = dict(self.lesson)
        les["beats"] = [dict(self.lesson["beats"][0], marks=[{"type": "ring", "x": 1, "y": 1, "r": 9, "at": "bladder"}])]
        lessons.replay(app, les, self.dir)
        app.turn_id += 1                                        # Esc / a new question
        time.sleep(1.6)
        self.assertEqual(app.drawn, [])

    def test_missing_photo_is_skipped(self):
        les = lessons.build(["Look."], {}, [{"type": "photo", "path": str(self.dir / "gone.jpg"), "beat": "1.0"},
                                           {"type": "ring", "x": 1, "y": 1, "beat": "1.0"}], 1)
        self.assertEqual([m["type"] for m in lessons.replay_marks(les["beats"][0], "r.0")], ["ring"])

    def test_no_speaker_still_draws(self):
        app = FakeApp(None)
        les = lessons.build(["Hi."], {0: (0, [], 0.05)}, [{"type": "ring", "x": 1, "y": 1, "beat": "1.0"}], 1)
        lessons.replay(app, les)
        self.wait_drawn(app, 1)
        self.assertEqual(len(app.drawn), 1)


# ------------------------------------------------------------------------------------------------ speaker
class SpeakerClips(unittest.TestCase):
    def bare(self):
        sp = tts.Speaker.__new__(tts.Speaker)
        sp.gen, sp.speed = 0, 1.0
        sp._synth_q, sp._play_q = queue.Queue(), queue.Queue()
        return sp

    def test_rendered_clips_are_kept_and_bounded(self):
        sp = self.bare()
        sp.render = lambda text, voice, speed, words, alive=None: (words.append((0.0, text)) or
                                                                  (np.full(100, 0.5, np.float32), 24000))
        for i in range(tts.KEEP_CLIPS + 5):
            sp._synth_one((0, f"line {i}", None, None, None, 0))
        self.assertIsNone(sp.take_clip("line 0"))
        got = sp.take_clip(f"line {tts.KEEP_CLIPS + 4}")
        self.assertEqual(got[1], 24000)
        self.assertEqual(got[0].dtype, np.int16)
        self.assertEqual(got[2], [(0.0, f"line {tts.KEEP_CLIPS + 4}")])
        self.assertEqual(sp._play_q.qsize(), tts.KEEP_CLIPS + 5)

    def test_say_clip_skips_synthesis(self):
        sp = self.bare()
        sp.render = lambda *a, **k: self.fail("a saved clip must not be synthesized again")
        sp.say_clip("Hello there.", (np.ones(50) * 1000).astype(np.int16), 16000, [[0.0, "Hello"]], on_start=print)
        sp._synth_one(sp._synth_q.get_nowait())
        gen, text, audio, cb, speed, overlap, words = sp._play_q.get_nowait()
        self.assertEqual(text, "Hello there.")
        self.assertEqual(audio[1], 16000)
        self.assertEqual(audio[0].dtype, np.float32)
        self.assertAlmostEqual(float(audio[0][0]), 1000 / 32767, places=4)
        self.assertEqual(words, [(0.0, "Hello")])
        self.assertIs(cb, print)

    def test_line_clip_joins_pieces(self):
        sp = self.bare()
        sp.render = lambda text, voice, speed, words, alive=None: (np.full(80, 0.1, np.float32), 8000)
        for part in ("First part.", "Second part."):
            sp._synth_one((0, part, None, None, None, 0))
        c = lessons.line_clip(sp, "First part. Second part.", pieces_of=lambda t: ["First part.", "Second part."])
        self.assertEqual(len(c[0]), 160)
        self.assertEqual([w for _t, w in c[2]], ["First", "part", "Second", "part"])
        self.assertIsNone(lessons.line_clip(sp, "never said", pieces_of=lambda t: [t]))


if __name__ == "__main__":
    unittest.main()
