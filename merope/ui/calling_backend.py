"""Settings > Calling (qml/settings/Calling.qml): say a companion's name instead of holding the key (merope/wake.py).

Settings live in config "wake" (wake.DEFAULTS). The Test row puts the listener in test mode for 20 s: every speech
segment is judged and shown here (score + reasons), and nothing is sent to the model.
"""
import time

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .. import wake as W

REASONS = {"": "Listening for names", "speaking": "Listening (waits while they speak)",
           "push_to_talk": "Listening (paused while you hold the key)", "paused": "Paused (listening is paused)",
           "quiet": "Paused (quiet mode)", "on_call": "Paused (you're in a call)",
           "fullscreen": "Paused (a full-screen app is in front)", "error": "The microphone couldn't be opened",
           "muted": "Muted while you hold the key",
           "bluetooth": "Paused (your mic is a Bluetooth headset: hold the talk key, or pick another mic)",
           "off": "Off"}
SENS = [{"value": "relaxed", "label": "Relaxed"}, {"value": "balanced", "label": "Balanced"},
        {"value": "strict", "label": "Strict"}]
FOLLOW = [{"value": 6, "label": "6 seconds"}, {"value": 10, "label": "10 seconds"}, {"value": 15, "label": "15 seconds"},
          {"value": 25, "label": "25 seconds"}, {"value": 40, "label": "40 seconds"}]


class CallingBackend(QObject):
    changed = Signal()
    testChanged = Signal()
    levelChanged = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.lst = getattr(app, "wake", None)
        self._test = dict(getattr(self.lst, "last", {}) or {})   # the last thing it judged, until a test runs
        self._level = 0.0
        if self.lst is not None:
            self.lst.listeners.append(lambda st: self.app.ui(self.changed.emit))
            self.lst.test_listeners.append(lambda v: self.app.ui(self._got_test, dict(v)))
        try:
            app.config_bridge.changed.connect(lambda key: key.startswith("wake.") and self.changed.emit())
        except Exception:  # noqa: BLE001
            pass
        comp = getattr(app, "companions", None)
        if comp is not None and hasattr(comp, "listeners"):
            comp.listeners.append(lambda: self.app.ui(self.changed.emit))
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._poll)

    # ---- config
    def _w(self):
        return W.wcfg(self.app.cfg)

    def _set(self, key, value):
        try:
            self.app.config_bridge.set(f"wake.{key}", value)
        except Exception:  # noqa: BLE001
            self.app.cfg.setdefault("wake", {})[key] = value
        self.changed.emit()

    def _names(self):
        comp = getattr(self.app, "companions", None)
        out = []
        if self.lst is not None:
            try:
                for key, name in self.lst.display_names().items():
                    out.append({"key": key, "name": name, "color": self.lst.persona(key).get("color") or "#9DB8FF"})
                return out
            except Exception:  # noqa: BLE001
                out = []
        try:
            for key, name in comp.names():
                out.append({"key": key, "name": name, "color": comp.persona(key)["color"]})
        except Exception:  # noqa: BLE001
            out = [{"key": "merope", "name": "Merope", "color": "#9DB8FF"},
                   {"key": "atlas", "name": "Atlas", "color": "#FF9A6B"}]
        return out

    def _status(self):
        w = self._w()
        if not w["enabled"]:
            return "Off. Hold the key to talk as usual."
        return self._live_status()

    def _live_status(self):
        lst = self.lst
        if lst is None or not getattr(self.app, "need_mic", False) and not lst.running:
            return "Starts with Merope's microphone"
        st = lst.state()
        if st["open"]:
            return f"{st['name']} is listening for a follow-up"
        if lst.spotter is not None and lst.spotter.model is None:
            return "Loading the small speech model..." if not lst.spotter.error else "No speech model for names"
        return REASONS.get(st["reason"], st["reason"] or "Listening")

    def _tone(self):
        w = self._w()
        if not w["enabled"]:
            return "neutral"
        st = self.lst.state() if self.lst is not None else {"reason": "off", "open": False}
        if st.get("reason") == "error":
            return "danger"
        if st.get("reason") in ("paused", "quiet", "on_call", "fullscreen", "off", "bluetooth"):
            return "warning"
        return "success"

    def _learned(self):
        if self.lst is None:
            return ""
        d = self.lst.store.data
        n_neg, n_pos = len(d.get("negatives", [])), len(d.get("positives", []))
        off = self.lst.store.offset
        if not (n_neg or n_pos):
            return "Nothing learned yet. Say \"I wasn't talking to you\" or \"I was talking to you\" to teach them."
        bits = []
        if n_neg:
            bits.append(f"{n_neg} time{'s' if n_neg != 1 else ''} it wasn't for them")
        if n_pos:
            bits.append(f"{n_pos} time{'s' if n_pos != 1 else ''} they missed you")
        return "Learned from " + " and ".join(bits) + (f" · a little {'stricter' if off > 0 else 'more eager'}" if off else "")

    def _secret_status(self):
        w = self._w()
        if not (w["secret_enabled"] and w["secret_word"]):
            return "Off"
        return f"Say “{w['secret_word']}”, then your request (or both together). " + self._live_status()

    def _mic_note(self):
        from .. import audio
        try:
            return audio.mic_note(self.app.cfg)
        except Exception:  # noqa: BLE001
            return ""

    enabled = Property(bool, lambda self: bool(self._w()["enabled"]), notify=changed)
    micMode = Property(str, lambda self: str(self._w()["mic_mode"]), notify=changed)
    micModes = Property("QVariantList", lambda self: [{"value": "push", "label": "Hold key"},
                                                       {"value": "open", "label": "Always open"}], constant=True)
    secretEnabled = Property(bool, lambda self: bool(self._w()["secret_enabled"]), notify=changed)
    secretWord = Property(str, lambda self: str(self._w()["secret_word"] or ""), notify=changed)
    secretStatus = Property(str, _secret_status, notify=changed)
    micNote = Property(str, _mic_note, notify=changed)
    clearVoice = Property(bool, lambda self: bool((self.app.cfg.get("audio") or {}).get("bt_clear_voice", True)),
                          notify=changed)
    followS = Property(int, lambda self: int(self._w()["follow_s"]), notify=changed)
    sensitivity = Property(str, lambda self: str(self._w()["sensitivity"]), notify=changed)
    chime = Property(bool, lambda self: bool(self._w()["chime"]), notify=changed)
    pauseCalls = Property(bool, lambda self: bool(self._w()["pause_calls"]), notify=changed)
    pauseFullscreen = Property(bool, lambda self: bool(self._w()["pause_fullscreen"]), notify=changed)
    pauseQuiet = Property(bool, lambda self: bool(self._w()["pause_quiet"]), notify=changed)
    names = Property("QVariantList", _names, notify=changed)
    status = Property(str, _status, notify=changed)
    statusTone = Property(str, _tone, notify=changed)
    learned = Property(str, _learned, notify=changed)
    sensitivities = Property("QVariantList", lambda self: SENS, constant=True)
    follows = Property("QVariantList", lambda self: FOLLOW, constant=True)

    # ---- test readout
    def _testing(self):
        return self.lst is not None and time.time() < self.lst.test_until

    def _got_test(self, v):
        self._test = v
        self.testChanged.emit()

    def _poll(self):
        if self.lst is None:
            return
        seg = self.lst.segmenter
        self._level = float(seg.last_level) if seg is not None else 0.0
        self.levelChanged.emit()
        if not self._testing():
            self._timer.stop()
            self.testChanged.emit()

    testing = Property(bool, _testing, notify=testChanged)
    testHeard = Property(str, lambda self: str(self._test.get("heard") or ""), notify=testChanged)
    testSummary = Property(str, lambda self: str(self._test.get("summary") or ""), notify=testChanged)
    testScore = Property(float, lambda self: float(self._test.get("score") or 0.0), notify=testChanged)
    testAddressed = Property(bool, lambda self: bool(self._test.get("addressed")), notify=testChanged)
    level = Property(float, lambda self: self._level, notify=levelChanged)

    # ---- slots
    @Slot(bool)
    def setEnabled(self, on):  # noqa: N802
        self._set("enabled", bool(on))
        W.apply(self.app)

    @Slot(str)
    def setMicMode(self, mode):  # noqa: N802
        W.set_mic_mode(self.app, str(mode))
        self.changed.emit()

    @Slot(bool)
    def setSecretEnabled(self, on):  # noqa: N802
        W.set_secret_word(self.app, None, bool(on))
        self.changed.emit()

    @Slot(str, result=str)
    def setSecretWord(self, word):  # noqa: N802
        err = W.set_secret_word(self.app, word, None)
        self.changed.emit()
        return err.removeprefix("error: ")

    @Slot(bool)
    def setClearVoice(self, on):  # noqa: N802
        try:
            self.app.config_bridge.set("audio.bt_clear_voice", bool(on))
        except Exception:  # noqa: BLE001
            self.app.cfg.setdefault("audio", {})["bt_clear_voice"] = bool(on)
        self.changed.emit()

    @Slot(int)
    def setFollow(self, s):  # noqa: N802
        self._set("follow_s", max(3, min(120, int(s))))

    @Slot(str)
    def setSensitivity(self, s):  # noqa: N802
        if s in ("relaxed", "balanced", "strict"):
            self._set("sensitivity", s)

    @Slot(bool)
    def setChime(self, on):  # noqa: N802
        self._set("chime", bool(on))

    @Slot(bool)
    def setPauseCalls(self, on):  # noqa: N802
        self._set("pause_calls", bool(on))

    @Slot(bool)
    def setPauseFullscreen(self, on):  # noqa: N802
        self._set("pause_fullscreen", bool(on))

    @Slot(bool)
    def setPauseQuiet(self, on):  # noqa: N802
        self._set("pause_quiet", bool(on))

    @Slot(result=str)
    def startTest(self):  # noqa: N802
        if self.lst is None:
            return "Name listening isn't available here."
        if not self.lst.running:
            if not getattr(self.app, "need_mic", False):
                return "Name listening needs Merope's microphone."
            try:
                self.lst.start()
            except Exception as e:  # noqa: BLE001
                return f"Couldn't open the microphone: {e}"
        self._test = {}
        self.lst.start_test(20.0)
        self._timer.start()
        self.testChanged.emit()
        return ""

    @Slot()
    def stopTest(self):  # noqa: N802
        if self.lst is not None:
            self.lst.stop_test()
            W.apply(self.app)   # keeps listening when the wake word is on
        self._timer.stop()
        self.testChanged.emit()

    @Slot()
    def resetLearning(self):  # noqa: N802
        if self.lst is not None:
            self.lst.store.data.update(negatives=[], positives=[], offset=0.0)
            self.lst.store.save()
        self.changed.emit()
