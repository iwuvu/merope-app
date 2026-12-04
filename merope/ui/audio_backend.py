"""Settings > Microphone and the output part of Settings > Voice.

- inputs / outputs: device names for the pickers ("" = the Windows default); stored in config
  audio.input_device / audio.output_device (by name: indices change when a headset is plugged in).
- startTest() / stopTest(): a live level meter on the chosen mic (its own stream, never the push-to-talk one;
  refused while Merope is listening). `level` is the raw RMS 0..1, ~20 updates a second.
- micUsers: other apps Windows says are using the microphone right now (polled while the page is open).
- testSound(): an overlay chime + one spoken line through the chosen speaker.
"""
import threading
import time
import traceback

import numpy as np
from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .. import audio as _audio

TEST_LINE = "Hi, I'm Merope. This is how I sound."


def _pretty_app(key: str) -> str:
    """'C:#Program Files#Zoom#bin#Zoom.exe' / 'Microsoft.WindowsCamera_8wekyb3d8bbwe' -> 'Zoom' / 'WindowsCamera'."""
    s = key.replace("#", "\\")
    s = s.rsplit("\\", 1)[-1]
    s = s.split("_", 1)[0] if "_" in s and "\\" not in key else s
    s = s.removesuffix(".exe").removesuffix(".EXE")
    return s.split(".")[-1] if "." in s else s


class AudioBackend(QObject):
    devicesChanged = Signal()
    levelChanged = Signal()
    testingChanged = Signal()
    micUsersChanged = Signal()

    def __init__(self, app, sd=None, mic_users=None, parent=None):
        super().__init__(parent)
        self.app = app
        self._sd = sd
        self._mic_users_fn = mic_users
        self._inputs, self._outputs = [], []
        self._level = 0.0
        self._stream = None
        self._testing = False
        self._users: list[str] = []
        self._peak_t = 0.0
        self._poll = QTimer(self, interval=2500)
        self._poll.timeout.connect(self.refreshMicUsers)
        self.refresh()

    def sd(self):
        if self._sd is None:
            import sounddevice
            self._sd = sounddevice
        return self._sd

    # ---- devices
    @Slot()
    def refresh(self):
        try:
            self._inputs = _audio.list_devices("input", self.sd())
            self._outputs = _audio.list_devices("output", self.sd())
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self._inputs, self._outputs = [], []
        self.devicesChanged.emit()

    @staticmethod
    def _options(devs):
        return [{"value": "", "label": "Windows default"}] + [{"value": d["name"], "label": d["name"]} for d in devs]

    def _get_inputs(self):
        return self._options(self._inputs)

    def _get_outputs(self):
        return self._options(self._outputs)

    inputs = Property("QVariantList", _get_inputs, notify=devicesChanged)
    outputs = Property("QVariantList", _get_outputs, notify=devicesChanged)

    def _get_default_in(self):
        return next((d["name"] for d in self._inputs if d["default"]), "")

    defaultInput = Property(str, _get_default_in, notify=devicesChanged)

    def _get_bt_line(self):
        return _audio.BT_SETTINGS_LINE

    btLine = Property(str, _get_bt_line, constant=True)

    def _get_bt_note(self):
        try:
            return _audio.mic_note(getattr(self.app, "cfg", {}) or {}, self.sd())
        except Exception:  # noqa: BLE001
            return ""

    btNote = Property(str, _get_bt_note, notify=devicesChanged)

    # ---- mic test
    def _get_level(self):
        return self._level

    level = Property(float, _get_level, notify=levelChanged)

    def _get_testing(self):
        return self._testing

    testing = Property(bool, _get_testing, notify=testingChanged)

    def _push_level(self, v):
        self._level = v
        self.levelChanged.emit()

    @Slot(result=str)
    def startTest(self):  # noqa: N802
        if self._testing:
            return ""
        rec = getattr(self.app, "recorder", None)
        if rec is not None and getattr(rec, "_stream", None):
            return "Merope is listening right now. Try again in a moment."
        sd = self.sd()
        name = self.app.cfg.get("audio", {}).get("input_device", "")
        dev = _audio.resolve_device(name, "input", sd)
        last = [0.0]

        def cb(data, frames, t, status):
            now = time.perf_counter()
            if now - last[0] >= 0.05:
                last[0] = now
                self.app.ui(self._push_level, _audio.rms(np.asarray(data)[:, 0]))
        try:
            self._stream = sd.InputStream(samplerate=_audio.RATE, channels=1, dtype="float32", callback=cb, device=dev)
            self._stream.start()
        except Exception as e:  # noqa: BLE001
            self._stream = None
            return f"Couldn't open the microphone: {e}"
        self._testing = True
        self.testingChanged.emit()
        return ""

    @Slot()
    def stopTest(self):  # noqa: N802
        s, self._stream = self._stream, None
        if s is not None:
            try:
                s.stop()
                s.close()
            except Exception:  # noqa: BLE001
                pass
        if self._testing:
            self._testing = False
            self.testingChanged.emit()
        self._push_level(0.0)

    # ---- other apps on the mic
    def _get_users(self):
        return list(self._users)

    micUsers = Property("QVariantList", _get_users, notify=micUsersChanged)

    @Slot()
    def refreshMicUsers(self):  # noqa: N802
        fn = self._mic_users_fn
        if fn is None:
            try:
                from ..winutil import mic_users as fn
            except Exception:  # noqa: BLE001
                return
        try:
            users = sorted({_pretty_app(u) for u in fn()})
        except Exception:  # noqa: BLE001
            users = []
        if users != self._users:
            self._users = users
            self.micUsersChanged.emit()

    @Slot(bool)
    def watch(self, on):
        """The Microphone page is visible: poll mic users; hidden: stop polling and the test."""
        if on:
            self.refreshMicUsers()
            self._poll.start()
        else:
            self._poll.stop()
            self.stopTest()

    # ---- output
    @Slot()
    def testSound(self):  # noqa: N802
        app = self.app
        try:
            app.earcon("text-receive")
        except Exception:  # noqa: BLE001
            pass
        sp = getattr(app, "speaker", None)
        if sp is None:
            return
        threading.Timer(0.35, lambda: sp.say(TEST_LINE)).start()

    @Slot(str)
    def previewVoice(self, voice):  # noqa: N802
        sp = getattr(self.app, "speaker", None)
        if sp is None:
            return
        sp.interrupt()
        sp.set_voice(voice)
        sp.say(TEST_LINE)
