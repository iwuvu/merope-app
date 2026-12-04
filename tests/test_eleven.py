"""ElevenLabs voices (merope/eleven.py): word timings from the alignment, several accounts with failover when one runs
out, and tts.Speaker falling back to the free voice so Merope never goes silent. No network: _request is faked.

    .venv\\Scripts\\python -m unittest tests.test_eleven -v
"""
import base64
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import eleven as E  # noqa: E402

VOICE = "21m00Tcm4TlvDq8ikWAM"
PCM = base64.b64encode((np.ones(2400) * 1000).astype("<i2").tobytes()).decode()
ALIGN = {"characters": list("Hi there."), "character_start_times_seconds": [0, .05, .1, .2, .25, .3, .35, .4, .45]}


def ok_reply(method, path, key, body=None, timeout=0):
    if "/text-to-speech/" in path:
        return {"audio_base64": PCM, "alignment": ALIGN}
    if path == "/voices":
        return {"voices": [{"voice_id": VOICE, "name": "Rachel", "labels": {"gender": "female", "accent": "american"}}]}
    return {"character_count": 100, "character_limit": 10000}


class Words(unittest.TestCase):
    def test_alignment_to_words(self):
        self.assertEqual(E.words_from_alignment(ALIGN), [(0.0, "Hi"), (0.2, "there")])

    def test_ids_and_tags(self):
        self.assertTrue(E.is_voice(VOICE))
        self.assertFalse(E.is_voice("af_heart"))
        self.assertFalse(E.is_voice("en-US-AvaMultilingualNeural"))
        self.assertEqual(E.clean("[laughs] Oh hi", "eleven_flash_v2_5"), "Oh hi")
        self.assertEqual(E.clean("[laughs] Oh hi", "eleven_v3"), "[laughs] Oh hi")


class Synth(unittest.TestCase):
    def setUp(self):
        E._spent.clear()
        E._first_voice.clear()

    def test_one_line(self):
        words = []
        with mock.patch.object(E, "_request", side_effect=ok_reply) as req:
            s, sr = E.synth("Hi there.", VOICE, key="k1", words=words)
        self.assertEqual(sr, 24000)
        self.assertEqual(len(s), 2400)
        self.assertAlmostEqual(float(s[0]), 1000 / 32768, places=4)
        self.assertEqual(words[-1][1], "there")
        path, body = req.call_args[0][1], req.call_args[0][3]
        self.assertIn("with-timestamps?output_format=pcm_24000", path)
        self.assertEqual(body["model_id"], "eleven_flash_v2_5")

    def test_next_account_when_one_runs_out(self):
        used = []

        def reply(method, path, key, body=None, timeout=0):
            used.append(key)
            if key == "k1":
                raise RuntimeError("ElevenLabs 401: This request exceeds your quota")
            return ok_reply(method, path, key, body)
        with mock.patch.object(E, "get_key", return_value="k1, k2"), mock.patch.object(E, "_request", side_effect=reply):
            E.synth("Hi there.", VOICE)
            self.assertEqual(used, ["k1", "k2"])
            used.clear()
            E.synth("Again.", VOICE)          # the spent key is skipped now
            self.assertEqual(used, ["k2"])

    def test_cloned_voice_missing_on_other_account(self):
        other = "AbCdEfGhIjKlMnOpQrSt"

        def reply(method, path, key, body=None, timeout=0):
            if f"/text-to-speech/{VOICE}" in path:
                raise RuntimeError("ElevenLabs 404: voice_not_found")
            if path == "/voices":
                return {"voices": [{"voice_id": other, "name": "Adam"}]}
            return ok_reply(method, path, key, body)
        with mock.patch.object(E, "get_key", return_value="k2"), mock.patch.object(E, "_request", side_effect=reply):
            s, _ = E.synth("Hi.", VOICE)
        self.assertEqual(len(s), 2400)

    def test_no_key(self):
        with mock.patch.object(E, "get_key", return_value=""):
            with self.assertRaises(RuntimeError):
                E.synth("Hi.", VOICE)

    def test_usage_sums_accounts(self):
        with mock.patch.object(E, "get_key", return_value="k1 k2"), mock.patch.object(E, "_request", side_effect=ok_reply):
            u = E.usage()
        self.assertEqual(u, {"used": 200, "limit": 20000, "accounts": 2})


class SpeakerFallback(unittest.TestCase):
    def _speaker(self):
        from merope import tts
        sp = tts.Speaker.__new__(tts.Speaker)
        sp.engine, sp.gen, sp.speed, sp.kokoro = "eleven", 0, 1.0, None
        sp.eleven_voice, sp.eleven_model, sp.eleven_ok = VOICE, "", True
        sp.edge_voice, sp.edge_ok, sp.voice = tts.EDGE_DEFAULT, True, "af_heart"
        sp._play_q = __import__("queue").Queue()
        return sp, tts

    def test_eleven_speaks_with_word_timings(self):
        sp, tts = self._speaker()
        with mock.patch.object(E, "get_key", return_value="k1"), mock.patch.object(E, "_request", side_effect=ok_reply):
            sp._synth_one((0, "Hi there.", None, None, None, 0))
        item = sp._play_q.get_nowait()
        self.assertIsNotNone(item[2])
        self.assertEqual(item[6][-1][1], "there")

    def test_falls_back_to_the_free_voice(self):
        sp, tts = self._speaker()
        with mock.patch.object(E, "get_key", return_value=""), \
                mock.patch.object(tts, "edge_synth", return_value=(np.zeros(10, "float32"), 24000)) as edge:
            sp._synth_one((0, "Hi there.", None, None, None, 0))
        edge.assert_called_once()
        self.assertIsNotNone(sp._play_q.get_nowait()[2])
        self.assertFalse(sp.eleven_ok)


class SettingsPage(unittest.TestCase):
    def test_voice_page_has_eleven(self):
        qml = (Path(__file__).resolve().parents[1] / "merope/ui/qml/settings/Voice.qml").read_text(encoding="utf-8")
        self.assertIn('value: "eleven", label: "ElevenLabs"', qml)
        self.assertIn('Merope.secretSet("elevenlabs", text)', qml)


if __name__ == "__main__":
    unittest.main()
