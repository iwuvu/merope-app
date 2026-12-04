"""Instant first sound and backchannels (merope/filler.py), the per-voice clip cache, Speaker.render (merope/tts.py)
and the spoken style in the prompt. Fake speaker, mixer, VAD, timers and clock: no audio device, no voice engine.
    .venv\\Scripts\\python -m unittest tests.test_filler -v
"""
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope import filler as F  # noqa: E402
from merope import protocol, taptalk  # noqa: E402


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class ManualTimer:
    def __init__(self):
        self.fns = []

    def __call__(self, delay, fn):
        self.fns.append(fn)

    def fire(self):
        fns, self.fns = self.fns, []
        for fn in fns:
            fn()


class Mixer:
    def __init__(self):
        self.clips = []

    def schedule(self, samples, sr, overlap_ms=0):
        self.clips.append((samples, sr))
        return 0.0

    def idle(self):
        return True


class Speaker:
    def __init__(self, engine="kokoro"):
        self.engine = engine
        self.voice = "af_heart"
        self.edge_voice = "en-US-AvaMultilingualNeural"
        self.eleven_voice = "abc123"
        self.kokoro = object()
        self.speed = 1.0
        self.volume = 1.0
        self.playing = False
        self.queued = []
        self.mixer = Mixer()
        self.rendered = []
        self.eleven_ok = self.edge_ok = True

    def queued_texts(self):
        return list(self.queued)

    def render(self, text, voice=None, speed=None, words=None, alive=None):
        self.rendered.append((text, voice))
        sr = 24000
        x = np.zeros(int(0.3 * sr), np.float32)
        x[1000:5000] = 0.2
        return x, sr


class LevelVad:
    def __call__(self, frame):
        return 0.9 if taptalk.rms(frame) > 0.01 else 0.05

    def reset(self):
        pass


class App:
    def __init__(self, cfg=None):
        self.cfg = cfg or {}
        self.speaker = Speaker()
        self.recorder = None
        self._tap = None


def speech(s):
    return (0.1 * np.sin(np.arange(int(s * 16000)) / 5.0)).astype(np.float32)


def quiet(s):
    return np.zeros(int(s * 16000), np.float32)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_renders_once_and_reloads_from_disk(self):
        sp = Speaker()
        c = F.VoiceCache(self.tmp.name)
        key = c.ensure(sp, None, threaded=False)
        self.assertEqual(key, "kokoro:af_heart:1.0")
        self.assertEqual(len(sp.rendered), len(F.PHRASES))
        self.assertTrue(c.ready(key))
        meta = json.loads((c.folder(key) / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["key"], key)
        c2 = F.VoiceCache(self.tmp.name)                     # a later run: nothing is synthesized again
        sp2 = Speaker()
        c2.ensure(sp2, None, threaded=False)
        self.assertEqual(sp2.rendered, [])
        samples, sr = c2.get(key, "mm")
        self.assertEqual(sr, 24000)
        self.assertLess(samples.size, int(0.3 * 24000))      # silence trimmed

    def test_one_cache_per_voice_and_engine(self):
        sp = Speaker("edge")
        self.assertEqual(F.voice_key(sp), "edge:en-US-AvaMultilingualNeural:1.0")
        sp.engine = "eleven"
        self.assertTrue(F.voice_key(sp).startswith("eleven:abc123"))
        sp.engine = "kokoro"
        self.assertEqual(F.voice_key(sp, "bm_george"), "kokoro:bm_george:1.0")
        self.assertTrue(F.voice_key(sp, {"blend": {"af_heart": 1}}).startswith("kokoro-fx:"))
        self.assertNotEqual(F.voice_key(sp, {"blend": {"af_heart": 1}}), F.voice_key(sp, {"blend": {"af_bella": 1}}))
        sp.kokoro = None
        sp.engine = "sapi"
        self.assertEqual(F.voice_key(sp), "")                # the system voice can't be cached

    def test_failed_eleven_is_not_stored(self):
        sp = Speaker("eleven")
        sp.eleven_ok = False                                  # another engine spoke instead
        c = F.VoiceCache(self.tmp.name)
        key = c.ensure(sp, None, threaded=False)
        self.assertTrue(c.ready(key))                        # usable this run
        self.assertFalse((c.folder(key) / "meta.json").exists())

    def test_pick_never_repeats(self):
        rng = random.Random(1)
        last = None
        for _ in range(50):
            n = F.pick(F.FIRST, last, rng)
            self.assertNotEqual(n, last)
            last = n
        self.assertEqual(F.pick(["mm"], "mm", rng), "mm")


class FirstSoundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App()
        self.timer = ManualTimer()
        self.cache = F.VoiceCache(self.tmp.name)
        self.cache.ensure(self.app.speaker, None, threaded=False)
        self.f = F.Filler(self.app, cache=self.cache, timer=self.timer, voice_fn=lambda: None,
                          rng=random.Random(3))
        self.f.on_state(state="transcribing")

    def test_plays_when_the_answer_is_slow(self):
        self.f.arm()
        self.timer.fire()
        self.assertEqual(len(self.app.speaker.mixer.clips), 1)
        self.assertIn(self.f.played[0], F.FIRST)
        self.assertEqual(self.app.speaker.recent[-1][1], F.PHRASES[self.f.played[0]])   # echo guard knows it

    def test_skipped_when_the_first_line_is_ready(self):
        self.app.speaker.queued = ["Oh, it's the blue one."]
        self.f.arm()
        self.timer.fire()
        self.assertEqual(self.app.speaker.mixer.clips, [])

    def test_skipped_when_already_speaking(self):
        self.app.speaker.playing = True
        self.f.arm()
        self.timer.fire()
        self.assertEqual(self.app.speaker.mixer.clips, [])

    def test_skipped_after_cancel_or_empty_text(self):
        self.f.arm()
        self.f.disarm()                                     # Esc / a new press
        self.timer.fire()
        self.f.on_state(state="idle")                       # nothing was heard
        self.f.arm()
        self.timer.fire()
        self.assertEqual(self.app.speaker.mixer.clips, [])

    def test_never_the_same_clip_twice_in_a_row(self):
        for _ in range(12):
            self.f.arm()
            self.timer.fire()
        p = self.f.played
        self.assertEqual(len(p), 12)
        self.assertTrue(all(a != b for a, b in zip(p, p[1:])))

    def test_off_in_settings(self):
        self.app.cfg = {"voice": {"first_sound": False}}
        self.f.arm()
        self.timer.fire()
        self.assertEqual(self.app.speaker.mixer.clips, [])

    def test_not_ready_cache_warms_and_skips(self):
        f = F.Filler(self.app, cache=F.VoiceCache(Path(self.tmp.name) / "other"), timer=self.timer,
                     voice_fn=lambda: "bm_george")
        f.on_state(state="thinking")
        f.cache.ensure = lambda *a, **k: "x"                 # don't render here
        f.arm()
        self.timer.fire()
        self.assertEqual(self.app.speaker.mixer.clips, [])


class BackchannelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App({"voice": {"backchannels": True}})
        self.clock = Clock()
        self.cache = F.VoiceCache(self.tmp.name)
        self.cache.ensure(self.app.speaker, None, threaded=False)
        self.f = F.Filler(self.app, cache=self.cache, timer=ManualTimer(), voice_fn=lambda: None,
                          rng=random.Random(5), clock=self.clock)
        self.f._new_ep = lambda: taptalk.EndPointer(vad=LevelVad(), silence_s=1e9, max_s=1e9)
        self.f.on_state(state="listening")

    def talk(self, seconds, source="ptt"):
        out = []
        step = 0.1
        x = speech(seconds)
        n = int(step * 16000)
        for i in range(0, len(x), n):
            self.clock.t += step
            out.append(self.f.feed(x[i:i + n], source))
        return [o for o in out if o]

    def pause(self, seconds, source="ptt"):
        out = []
        for _ in range(int(round(seconds / 0.1))):
            self.clock.t += 0.1
            out.append(self.f.feed(quiet(0.1), source))
        return [o for o in out if o]

    def test_long_hold_pause_gets_one_quiet_mhm(self):
        self.f.on_ptt(down=True)
        self.clock.t += 4.0                                   # a long hold
        self.talk(2.0)
        got = self.pause(1.5)
        self.assertEqual(len(got), 1)
        self.assertIn(got[0], F.BACK)
        samples, _ = self.app.speaker.mixer.clips[0]
        self.assertLessEqual(float(np.max(np.abs(samples))), 0.2 * F.BC_GAIN + 1e-6)   # quiet

    def test_never_while_speaking_and_not_within_8s(self):
        self.f.on_ptt(down=True)
        self.clock.t += 4.0
        self.assertEqual(self.talk(3.0), [])
        self.assertEqual(len(self.pause(1.2)), 1)
        self.talk(2.0)
        self.assertEqual(self.pause(1.2), [])                 # only ~3 s later
        self.clock.t += 8.0
        self.talk(2.0)
        self.assertEqual(len(self.pause(1.2)), 1)

    def test_short_hold_and_tap_mode_get_none(self):
        self.f.on_ptt(down=True)
        self.talk(2.0)
        self.assertEqual(self.pause(1.2), [])                 # held < 4 s at the pause
        self.f.on_ptt(down=True)
        self.app._tap = object()                              # tap mode ends on silence: no clip into the mic
        self.clock.t += 5.0
        self.talk(2.0)
        self.assertEqual(self.pause(1.2), [])

    def test_off_by_default(self):
        self.app.cfg = {}
        self.f.on_ptt(down=True)
        self.clock.t += 5.0
        self.talk(2.0)
        self.assertEqual(self.pause(1.2), [])

    def test_open_mic_only_when_she_is_listening(self):
        self.f.ep = None
        self.talk(2.0, "open")
        self.assertEqual(len(self.pause(1.2, "open")), 1)
        self.f.on_state(state="thinking")
        self.clock.t += 10
        self.talk(2.0, "open")
        self.assertEqual(self.pause(1.2, "open"), [])


class RenderTests(unittest.TestCase):
    def test_speaker_render_waterfall_without_queue(self):
        from merope import tts
        sp = tts.Speaker.__new__(tts.Speaker)
        sp.engine, sp.kokoro, sp.voice, sp.speed = "kokoro", None, "af_heart", 1.0
        self.assertIsNone(sp.render("Mm."))                    # no engine: None, never a crash

        class K:
            def create(self, text, voice, speed, lang):
                return np.ones(10, np.float32), 24000
        sp.kokoro = K()
        samples, sr = sp.render("Mm.")
        self.assertEqual(sr, 24000)


class PromptTests(unittest.TestCase):
    def test_spoken_style_and_first_line_rule(self):
        s = protocol.SYSTEM_PX
        self.assertIn("FIRST LINE:", s)
        self.assertIn("SPOKEN STYLE:", s)
        self.assertIn("React first", s)
        self.assertIn("contractions", s)


class SettingsTests(unittest.TestCase):
    def test_voice_rows_and_defaults(self):
        qml = (ROOT / "merope" / "ui" / "qml" / "settings" / "Voice.qml").read_text(encoding="utf-8")
        self.assertIn('Config.set("voice.backchannels", on)', qml)
        self.assertIn('Config.set("voice.first_sound", on)', qml)
        from merope.ui.settings_backend import DEFAULTS
        self.assertFalse(DEFAULTS["voice.backchannels"])
        self.assertTrue(DEFAULTS["voice.first_sound"])
        d = json.loads((ROOT / "config.default.json").read_text(encoding="utf-8"))["voice"]
        self.assertFalse(d["backchannels"])
        self.assertTrue(d["first_sound"])


if __name__ == "__main__":
    unittest.main()
