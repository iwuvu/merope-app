"""Settings > Companions (qml/settings/Companions.qml): Merope and Atlas, who answers, banter, mood, chatter, quiet.

Settings live in config "companions" (merope/companions.py DEFAULTS). Merope's voice is Settings > Voice's
(tts.kokoro_voice); Atlas's voice is his own (companions.atlas.voice); he is the sisters' father, not an agent; and this
page edit the same thing.
"""
import threading
import traceback

from PySide6.QtCore import Property, QObject, Signal, Slot

from ..companions import BOTH, KEYS, ensure

FREQUENCY = [{"value": "rare", "label": "Rarely (every 1.5-3 h)"},
             {"value": "normal", "label": "Sometimes (every 45-90 min)"},
             {"value": "often", "label": "Often (every 25-45 min)"}]
MOOD_LABEL = {"serious": "Serious", "neutral": "Neutral", "playful": "Playful", "stressed": "Stressed",
              "tired": "Tired"}


class CompanionsBackend(QObject):
    changed = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.comp = ensure(app)
        self.comp.listeners.append(lambda: self.app.ui(self.changed.emit))

    # ---- properties
    def _get_companions(self):
        out = []
        for p in self.comp.personas():
            voice = (self.app.cfg.get("tts", {}) or {}).get("kokoro_voice", "af_heart") if p["key"] == "merope" \
                else p.get("voice") or ""
            out.append({"key": p["key"], "name": p["name"], "role": p["role"], "blurb": p["blurb"],
                        "color": p["color"], "voice": voice})
        return out

    def _get_voices(self):
        from .voices import voice_list
        sp = getattr(self.app, "speaker", None)
        try:
            avail = sp.voices() if sp is not None and hasattr(sp, "voices") else None
        except Exception:  # noqa: BLE001
            avail = None
        return [{"value": v["id"], "label": f"{v['name']} · {v['traits'] or v['accent']}"}
                for v in voice_list(avail or None)]

    def _get_active(self):
        return self.comp.active

    def _get_modes(self):
        return [{"value": k, "label": self.comp.name(k)} for k in KEYS] + [{"value": BOTH, "label": "Both"}]

    def _get_banter(self):
        return self.comp.banter()

    def _get_chatter(self):
        return bool(self.comp.get("chatter"))

    def _get_every(self):
        return str(self.comp.get("chatter_every"))

    def _get_mood_adapt(self):
        return bool(self.comp.get("mood_adapt"))

    def _get_mood(self):
        return MOOD_LABEL.get(self.comp.mood.current(), "Neutral")

    def _get_quiet(self):
        return self.comp.quiet()

    def _get_quiet_text(self):
        return self.comp.quiet_text()

    companions = Property("QVariantList", _get_companions, notify=changed)
    voices = Property("QVariantList", _get_voices, constant=True)
    frequencies = Property("QVariantList", lambda self: FREQUENCY, constant=True)
    modes = Property("QVariantList", _get_modes, notify=changed)
    active = Property(str, _get_active, notify=changed)
    banter = Property(str, _get_banter, notify=changed)
    chatter = Property(bool, _get_chatter, notify=changed)
    chatterEvery = Property(str, _get_every, notify=changed)
    moodAdapt = Property(bool, _get_mood_adapt, notify=changed)
    mood = Property(str, _get_mood, notify=changed)
    quiet = Property(bool, _get_quiet, notify=changed)
    quietText = Property(str, _get_quiet_text, notify=changed)

    # ---- slots
    @Slot(str)
    def setActive(self, key):  # noqa: N802
        self.comp.set_active(str(key), "settings")

    @Slot(str)
    def setBanter(self, level):  # noqa: N802
        if level in ("off", "low", "normal"):
            self.comp.set("banter", level)

    @Slot(bool)
    def setChatter(self, on):  # noqa: N802
        self.comp.set("chatter", bool(on))

    @Slot(str)
    def setChatterEvery(self, every):  # noqa: N802
        if every in ("rare", "normal", "often"):
            self.comp.set("chatter_every", every)
            self.comp.chatter.next_at = None   # re-plan with the new frequency

    @Slot(bool)
    def setMoodAdapt(self, on):  # noqa: N802
        self.comp.set("mood_adapt", bool(on))

    @Slot(str, str)
    def setVoice(self, key, voice):  # noqa: N802
        voice = str(voice or "")
        if not voice:
            return
        if key == "merope":
            try:
                self.app.config_bridge.set("tts.kokoro_voice", voice)   # live (Settings > Voice's hook)
            except Exception:  # noqa: BLE001
                self.app.cfg.setdefault("tts", {})["kokoro_voice"] = voice
        else:
            comp = self.app.cfg.setdefault("companions", {})
            if not isinstance(comp.get("atlas"), dict):
                comp["atlas"] = {}
            comp["atlas"]["voice"] = voice
            try:
                self.app.save_config()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        self.changed.emit()

    @Slot(str)
    def preview(self, key):
        """A short hello in that companion's voice."""
        p = self.comp.persona(key)
        line = {"merope": "Hi, I'm Merope. I'm the small star next to your cursor.",
                "atlas": f"I'm {p['name']}, her father. I keep an eye on things."}.get(p["key"], "Hello.")

        def go():
            try:
                self.app._say_as(p, line) if hasattr(self.app, "_say_as") else self.app.speak(line)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        threading.Thread(target=go, daemon=True).start()

    @Slot(int)
    def quietFor(self, minutes):  # noqa: N802
        self.comp.be_quiet(int(minutes))

    @Slot()
    def talkAgain(self):  # noqa: N802
        self.comp.talk_again()
