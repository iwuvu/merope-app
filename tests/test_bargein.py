"""Barge-in (merope/bargein.py) and the speaker's heard / not-heard report (merope/tts.py), plus the voice earcons
(merope/fx_audio.py). Fake VAD, clock, speech model and speaker: no microphone, no audio device.
    .venv\\Scripts\\python -m unittest tests.test_bargein -v
"""
import queue
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from merope import bargein as B  # noqa: E402
from merope import fx_audio, tts  # noqa: E402


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class LevelVad:
    """Speech probability from loudness: anything above 0.005 RMS sounds like speech."""

    def __call__(self, frame):
        return 0.9 if B.A.rms(frame) > 0.005 else 0.05

    def reset(self):
        pass


class Speaker:
    def __init__(self):
        self.playing = True
        self.recent = []
        self.said = []
        self.report = (["Hello there."], ["The second half.", "And more."])

    def heard_report(self):
        return self.report

    def say(self, text, **k):
        self.said.append(text)

    def interrupt(self):
        pass


class Stt:
    def __init__(self, text=""):
        self.text = text

    def transcribe(self, audio):
        return self.text


class App:
    def __init__(self):
        self.cfg = {"voice": {"barge_in": True}}
        self.speaker = Speaker()
        self.stt = Stt("wait, what about Muscat")
        self.turns, self.events, self.states = [], [], []
        self.cancelled = 0
        self.paused = False

    def cancel(self):
        self.cancelled += 1
        self.speaker.playing = False

    def emit(self, event, **kw):
        self.events.append((event, kw))

    def set_state(self, state, detail=""):
        self.states.append(state)

    def voice_turn(self, text, started=None, stt_s=0.0):
        self.turns.append(text)


def tone(level):
    return (np.ones(B.FRAME, np.float32) * level)


class Detector(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.clock = Clock()
        self.bi = B.BargeIn(self.app, vad=LevelVad(), clock=self.clock, threaded=False)
        self.bi._bt = (self.clock.t, False)

    def play(self, level, seconds):
        for _ in range(int(round(seconds / B.FRAME_S))):
            self.bi.feed(tone(level))
            self.clock.t += B.FRAME_S

    def test_user_speech_stops_her_and_becomes_the_next_turn(self):
        self.play(0.01, 0.7)                 # her own voice in the mic: learned as echo
        self.assertEqual(self.app.cancelled, 0)
        self.play(0.1, 0.3)                  # the user, much louder, for ~250 ms
        self.assertEqual(self.app.cancelled, 1)
        self.assertTrue(self.bi.capturing)
        ev = dict(self.app.events)["barge_in"]
        self.assertEqual(ev, {"heard": ["Hello there."], "unheard": ["The second half.", "And more."]})
        self.play(0.1, 0.5)                  # they keep talking
        self.play(0.0, 0.7)                  # then pause: their words are done
        self.assertFalse(self.bi.capturing)
        self.assertEqual(self.app.turns, ["wait, what about Muscat"])
        note = self.bi.take_note()
        self.assertIn('You were cut off. They heard: "Hello there."', note)
        self.assertIn('Not heard: "The second half. And more."', note)
        self.assertEqual(self.bi.take_note(), "")      # one-off

    def test_trigger_needs_about_250_ms(self):
        self.play(0.01, 0.7)
        self.play(0.1, 0.16)                 # a cough
        self.play(0.01, 0.3)
        self.assertEqual(self.app.cancelled, 0)

    def test_her_echo_never_triggers(self):
        self.play(0.03, 0.7)                 # loud speakers: her voice is loud in the mic
        self.play(0.04, 2.0)                 # still her (a bit louder), speech-like all along
        self.assertEqual(self.app.cancelled, 0)

    def test_first_moments_of_a_burst_only_learn(self):
        self.play(0.1, 0.5)                  # loud from the very start: inside WARM_S
        self.assertEqual(self.app.cancelled, 0)

    def test_echo_transcript_is_a_false_alarm_and_she_resumes(self):
        self.app.stt.text = "The second half."      # the mic heard her, not the user
        self.play(0.01, 0.7)
        self.play(0.1, 0.3)
        self.play(0.0, 0.7)
        self.assertEqual(self.app.turns, [])
        self.assertEqual(self.app.speaker.said, ["The second half.", "And more."])
        self.assertGreater(self.bi.level, 3.0)      # the echo bar went up
        self.assertEqual(self.bi.take_note(), "")

    def test_not_while_quiet(self):
        self.app.speaker.playing = False
        self.play(0.2, 1.0)
        self.assertEqual(self.app.cancelled, 0)
        self.assertFalse(self.bi.capturing)


class Settings(unittest.TestCase):
    def test_defaults_and_off(self):
        self.assertEqual(B.vcfg({}), B.DEFAULTS)
        app = App()
        bi = B.BargeIn(app, vad=LevelVad())
        with mock.patch.object(B, "mic_name", return_value="Microphone (USB Audio)"), \
                mock.patch.object(B.A, "is_bluetooth", return_value=False):
            self.assertTrue(bi.enabled())
        app.cfg["voice"]["barge_in"] = False
        self.assertFalse(bi.enabled())

    def test_off_with_a_bluetooth_hands_free_mic(self):
        bi = B.BargeIn(App(), vad=LevelVad())
        with mock.patch.object(B, "mic_name", return_value="Headset (soundcore Liberty 4 Pro Hands-Free AG Audio)"):
            self.assertFalse(bi.enabled())
        self.assertTrue(B.is_bt("Headset Microphone (Bluetooth Hands-Free)"))
        with mock.patch.object(B.sys, "platform", "darwin"):
            self.assertTrue(B.is_bt("AirPods Pro"))

    def test_no_mic_when_clear_voice_let_go(self):
        app = App()
        bi = B.BargeIn(app, vad=LevelVad())
        bi._bt = (bi.clock(), False)
        hub = mock.Mock(running=False, held=True)
        with mock.patch.object(B.A, "shared", return_value=hub), mock.patch.object(B.A, "InputHub") as new:
            bi.poll()
        new.assert_not_called()
        self.assertIsNone(bi._tok)

    def test_attaches_to_the_shared_hub_while_speaking_and_lets_go(self):
        app = App()
        clock = Clock()
        bi = B.BargeIn(app, vad=LevelVad(), clock=clock)
        bi._bt = (clock.t, False)
        hub = B.A.InputHub(open_stream=False)
        with mock.patch.object(B.A, "shared", return_value=hub):
            bi.poll()
            self.assertIsNotNone(bi._tok)
            hub.feed(np.zeros(512, np.float32))
            self.assertEqual(bi._q.qsize(), 1)
            app.speaker.playing = False
            clock.t += 3
            bi.poll()
        self.assertIsNone(bi._tok)
        self.assertEqual(hub._subs, {})

    def test_cut_note_is_short(self):
        n = B.cut_note(["a" * 500], ["b" * 500])
        self.assertLess(len(n), 700)
        self.assertIn('They heard: "nothing"', B.cut_note([], ["x"]))


class HeardReport(unittest.TestCase):
    def speaker(self):
        sp = tts.Speaker.__new__(tts.Speaker)   # no threads, no audio device
        sp.gen, sp.playing, sp.last_end = 0, False, 0.0
        sp._synth_q, sp._play_q = queue.Queue(), queue.Queue()
        sp._whole, sp._tails, sp.mixer, sp._sapi = {}, set(), None, None
        return sp

    def test_85_percent_rule_and_queued_pieces(self):
        sp = self.speaker()
        sp.pieces = [{"text": "One.", "start": 100.0, "seconds": 2.0},      # finished
                     {"text": "Two.", "start": 102.0, "seconds": 2.0},      # 90% played: heard
                     {"text": "Three.", "start": 104.0, "seconds": 2.0}]    # not started yet
        sp._play_q.put((0, "Four.", None, None, 1.0, 0, []))
        sp._synth_q.put((0, "Five.", None, None, None, 0))
        sp._synth_q.put((0, tts._END, None, None, None, 0))
        sp._synth_q.put((-1, "Stale.", None, None, None, 0))
        heard, unheard = sp.heard_report(now=103.8)
        self.assertEqual(heard, ["One.", "Two."])
        self.assertEqual(unheard, ["Three.", "Four.", "Five."])
        heard, unheard = sp.heard_report(now=103.6)                       # 80%: not heard
        self.assertEqual(heard, ["One."])

    def test_cut_reports_then_forgets(self):
        sp = self.speaker()
        sp.pieces = [{"text": "One.", "start": 0.0, "seconds": 1.0}]
        sp._synth_q.put((0, "Two.", None, None, None, 0))
        with mock.patch.dict(sys.modules, {"sounddevice": mock.Mock()}):
            heard, unheard = sp.cut()
        self.assertEqual((heard, unheard), (["One."], ["Two."]))
        self.assertEqual(sp.pieces, [])
        self.assertTrue(sp._synth_q.empty())

    def test_new_burst_after_a_gap(self):
        sp = self.speaker()
        sp._note_piece("Old.", 0.0, 1.0)
        sp.last_end = 1.0
        sp._note_piece("New.", 10_000_000_000.0, 1.0)       # long after: a new burst
        self.assertEqual([p["text"] for p in sp.pieces], ["New."])
        sp.playing = True
        sp._note_piece("Next.", 10_000_000_001.0, 1.0)
        self.assertEqual([p["text"] for p in sp.pieces], ["New.", "Next."])


class Earcons(unittest.TestCase):
    def test_voice_earcons_are_short_and_quiet(self):
        for name in ("task-sent", "result-arriving", "needs-decision", "error"):
            buf = fx_audio.synth(name)
            self.assertIsNotNone(buf, name)
            self.assertLess(buf.size / fx_audio.SR, 0.6, name)
            self.assertLessEqual(float(np.abs(buf).max()), fx_audio.PEAK + 1e-6, name)
        self.assertLess(np.abs(fx_audio.synth("task-sent")).max(), np.abs(fx_audio.synth("agent-done")).max())


class WakeYields(unittest.TestCase):
    def test_wake_listener_pauses_while_barge_in_captures(self):
        from merope import wake as W
        app = App()
        app.speaker.playing = False
        app.speaker.last_end = 0.0
        app.bargein = mock.Mock(capturing=True)
        lst = W.Listener(app, threaded=False)
        self.assertEqual(lst.pause_reason(), "barge_in")
        app.bargein.capturing = False
        self.assertNotEqual(lst.pause_reason(), "barge_in")


if __name__ == "__main__":
    unittest.main()
