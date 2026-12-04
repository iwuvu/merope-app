"""Cloud speech-to-text in front of the local Whisper (merope/stt_cloud.py): engine order, failover, names.

    .venv\\Scripts\\python -m unittest tests.test_stt_cloud -v
"""
import io
import sys
import unittest
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import stt_cloud as C  # noqa: E402

AUDIO = np.zeros(16000, dtype=np.float32)


class Local:
    language = None
    desc = "large-v3-turbo on cuda"

    def __init__(self):
        self.prompts = []

    def transcribe(self, audio, initial_prompt=None):
        self.prompts.append(initial_prompt)
        return "from the pc"


def make(engine="auto", keys=("groq",), fail=None):
    calls = []

    def call(eng, audio, key, language, prompt):
        calls.append((eng, prompt))
        if fail and eng in fail:
            raise fail[eng]
        return f"from {eng}"
    local = Local()
    s = C.CloudSTT(local, lambda: {"stt": {"engine": engine}}, None, call_fn=call,
                   key_fn=lambda e: "k" if e in keys else "", clock=lambda: 100.0)
    return s, calls, local


class Engines(unittest.TestCase):
    def test_auto_uses_the_first_cloud_engine_with_a_key(self):
        s, calls, _ = make(keys=("elevenlabs", "groq"))
        self.assertEqual(s.transcribe(AUDIO), "from groq")
        self.assertEqual(calls[0][0], "groq")

    def test_no_key_uses_this_pc(self):
        s, calls, local = make(keys=())
        self.assertEqual(s.transcribe(AUDIO), "from the pc")
        self.assertEqual(calls, [])

    def test_failover_and_cooldown(self):
        s, calls, _ = make(keys=("groq", "elevenlabs"), fail={"groq": C.QuotaError("429")})
        self.assertEqual(s.transcribe(AUDIO), "from elevenlabs")
        self.assertGreater(s.cool["groq"], 100.0)
        s.transcribe(AUDIO)
        self.assertEqual([c[0] for c in calls], ["groq", "elevenlabs", "elevenlabs"])   # groq skipped while cool

    def test_offline_falls_back_to_this_pc(self):
        s, _, _ = make(keys=("groq",), fail={"groq": OSError("offline")})
        self.assertEqual(s.transcribe(AUDIO), "from the pc")

    def test_local_only(self):
        s, calls, _ = make(engine="local", keys=("groq",))
        self.assertEqual(s.transcribe(AUDIO), "from the pc")
        self.assertEqual(calls, [])

    def test_short_audio_is_empty(self):
        s, calls, _ = make()
        self.assertEqual(s.transcribe(np.zeros(100, dtype=np.float32)), "")

    def test_wav_is_16k_mono(self):
        w = wave.open(io.BytesIO(C.wav_bytes(AUDIO)))
        self.assertEqual((w.getframerate(), w.getnchannels(), w.getnframes()), (16000, 1, 16000))


class Names(unittest.TestCase):
    def test_close_misspelling_becomes_the_known_name(self):
        self.assertEqual(C.fix_names("send a message to Lwarth please", ["Merope", "Alwarith"]),
                         "send a message to Alwarith please")
        self.assertEqual(C.fix_names("send it to Edward", ["Merope", "Alwarith"]), "send it to Edward")
        self.assertEqual(C.fix_names("hello there", []), "hello there")


if __name__ == "__main__":
    unittest.main()
