"""Bluetooth headsets: the always-on listener never holds a Bluetooth mic open in the background (Windows switches
the headset to Hands-Free and normal stereo sound goes silent for every app). Fake device lists only.

    .venv\\Scripts\\python -m unittest tests.test_bt_mic -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import addressee as AD  # noqa: E402
from merope import audio as AU  # noqa: E402
from merope import wake as W  # noqa: E402

BT = "Headset (A20 PRO)"                    # what PortAudio calls the headset's mic
BT_ENDPOINT = "Headset (A20 PRO Hands-Free)"    # what Windows' Bluetooth enumerator calls it
CAM = "Microphone (Example HD Webcam)"


class FakeStream:
    def __init__(self, sd, device=None, **_kw):
        self.sd, self.device, self.active, self.closed = sd, device, False, False
        sd.opened.append(self)

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def close(self):
        self.active, self.closed = False, True


class FakeSD:
    def __init__(self, names, default=0):
        self.devs = [{"name": n, "hostapi": 0, "max_input_channels": 1, "max_output_channels": 0} for n in names]
        self.default = type("D", (), {"device": (default, -1)})()
        self.opened: list[FakeStream] = []

    def query_devices(self, *a):
        if a:
            i = a[0] if a[0] is not None and a[0] >= 0 else self.default.device[0]
            return self.devs[i]
        return self.devs

    def InputStream(self, device=None, **kw):  # noqa: N802 - sounddevice's name
        return FakeStream(self, device=device, **kw)

    def live(self):
        return [s for s in self.opened if not s.closed]


def cfg(mic=""):
    return {"audio": {"input_device": mic}, "wake": {"enabled": True}}


class Base(unittest.TestCase):
    def setUp(self):
        self._sd, self._probe, self._shared = AU._sd, AU._probe, AU.shared()
        AU._probe = lambda: {BT_ENDPOINT}          # Windows says: this endpoint is on the Bluetooth enumerator

    def use(self, names, default=0):
        sd = FakeSD(names, default)
        AU._sd = lambda: sd
        return sd

    def tearDown(self):
        AU._sd, AU._probe = self._sd, self._probe
        AU.set_shared(self._shared)


class Detect(Base):
    def test_probe_names_catch_a_plain_name(self):
        self.assertTrue(AU.is_bluetooth(BT, products=set()))
        self.assertTrue(AU.is_bluetooth("Headset (A20 PRO Hands-Free)", products=set()))
        self.assertFalse(AU.is_bluetooth(CAM, products=set()))
        self.assertFalse(AU.is_bluetooth("Microphone (Realtek(R) Audio)", products=set()))

    def test_name_rules_still_work_without_the_probe(self):
        AU._probe = lambda: set()
        self.assertTrue(AU.is_bluetooth("Headset (A20 PRO Hands-Free AG Audio)", products=set()))
        self.assertFalse(AU.is_bluetooth(BT, products=set()))

    def test_mac_transport_type_bluetooth(self):
        import json
        import subprocess
        out = json.dumps({"SPAudioDataType": [{"_items": [
            {"_name": "Example AirBuds", "coreaudio_device_transport": "coreaudio_device_type_bluetooth"},
            {"_name": "MacBook Pro Microphone", "coreaudio_device_transport": "coreaudio_device_type_builtin"}]}]})
        real = subprocess.run
        subprocess.run = lambda *a, **k: type("R", (), {"stdout": out})()
        try:
            self.assertEqual(AU._mac_bt_names(), {"Example AirBuds"})
        finally:
            subprocess.run = real


class Plan(Base):
    def test_auto_with_only_bluetooth_pauses(self):
        self.use(["Microsoft Sound Mapper - Input", BT], default=1)
        p = AU.listen_plan(cfg(""))
        self.assertTrue(p["paused"])
        self.assertEqual(p["bt"], BT)

    def test_auto_prefers_the_webcam(self):
        sd = self.use([BT, CAM], default=0)
        self.assertEqual(AU.listen_plan(cfg("auto")), {"device": None, "bt": BT, "paused": False})
        self.assertEqual(AU.resolve_device(None, "input", sd), 1)

    def test_picked_bluetooth_listens_on_the_webcam(self):
        self.use([BT, CAM], default=0)
        self.assertEqual(AU.listen_plan(cfg(BT)), {"device": CAM, "bt": BT, "paused": False})

    def test_non_bluetooth_choice_is_untouched(self):
        self.use([BT, CAM], default=1)
        self.assertEqual(AU.listen_plan(cfg("")), {"device": None, "bt": "", "paused": False})
        self.assertEqual(AU.listen_plan(cfg(CAM)), {"device": CAM, "bt": "", "paused": False})

    def test_settings_lines(self):
        self.use([BT], default=0)
        self.assertIn("only listen while you hold", AU.mic_note(cfg("")))
        self.use([BT, CAM], default=0)
        self.assertIn(f"on {CAM}", AU.mic_note(cfg(BT)))
        self.assertIn("never keeps a Bluetooth mic open in the background", AU.BT_SETTINGS_LINE)


class Hub(Base):
    def test_background_hub_refuses_a_bluetooth_mic(self):
        sd = self.use([BT], default=0)
        hub = AU.InputHub(None, sd=sd, background=True)
        with self.assertRaises(AU.BluetoothOnly):
            hub.start()
        self.assertEqual(sd.live(), [])
        self.assertFalse(hub.running)

    def test_push_to_talk_opens_bluetooth_only_while_held(self):
        sd = self.use([BT], default=0)
        rec = AU.Recorder(device=BT)
        rec.start()
        self.assertEqual(len(sd.live()), 1)
        rec.stop()
        self.assertEqual(sd.live(), [])


class App:
    def __init__(self, c):
        self.cfg = c
        self.said = []
        self.paused = False

    def speak(self, text, **_k):
        self.said.append(text)


def listener(app):
    lst = W.Listener(app, AD.WakeStore(None), spotter=object(), threaded=False)
    lst.ensure_models = lambda: None
    return lst


class Wake(Base):
    def setUp(self):
        super().setUp()
        AU.set_shared(None)

    def test_bluetooth_only_pauses_with_one_notice(self):
        sd = self.use([BT], default=0)
        app = App(cfg(""))
        lst = listener(app)
        lst.start()
        self.assertFalse(lst.running)
        self.assertEqual(lst.state()["reason"], "bluetooth")
        self.assertEqual(sd.live(), [])
        self.assertEqual(app.said, [AU.bt_pause_notice()])
        self.assertIn("hold Right", app.said[0])
        lst.start()
        lst.restart_device()
        self.assertEqual(len(app.said), 1)          # one-time
        self.assertEqual(sd.live(), [])

    def test_listens_on_the_webcam_and_push_to_talk_uses_the_headset(self):
        sd = self.use([BT, CAM], default=0)
        app = App(cfg(BT))
        lst = listener(app)
        lst.start()
        self.assertTrue(lst.running)
        self.assertEqual([sd.devs[s.device]["name"] for s in sd.live()], [CAM])
        rec = AU.Recorder(device=BT)            # push-to-talk: the picked headset, only while held
        rec.start()
        self.assertEqual(sorted(sd.devs[s.device]["name"] for s in sd.live()), sorted([CAM, BT]))
        rec.stop()
        self.assertEqual([sd.devs[s.device]["name"] for s in sd.live()], [CAM])
        self.assertEqual(app.said, [])
        lst.stop()

    def test_resumes_when_a_webcam_is_plugged_in(self):
        sd = self.use([BT], default=0)
        app = App(cfg(""))
        lst = listener(app)
        lst.start()
        self.assertFalse(lst.bt_recheck())
        sd.devs.append({"name": CAM, "hostapi": 0, "max_input_channels": 1, "max_output_channels": 0})
        self.assertTrue(lst.bt_recheck())
        self.assertTrue(lst.running)
        self.assertEqual([sd.devs[s.device]["name"] for s in sd.live()], [CAM])
        lst.stop()

    def test_stop_while_paused_turns_it_off(self):
        self.use([BT], default=0)
        lst = listener(App(cfg("")))
        lst.start()
        lst.stop()
        self.assertEqual(lst.reason, "off")


if __name__ == "__main__":
    unittest.main()
