"""The Family page (qml/pages/Family.qml): Merope, Atlas and the sisters as merope/soul keeps them.

Members: name, role, colour, how they feel (words + a few 0..1 bars), what they're thinking, their voice, how many
times they spoke first today. Buttons: hear her voice, let her speak now (the inner mind writes the line), read her
diary. The family room, the Claude plan usage (merope/usage.py), and settings: on/off, crosstalk, the daily limit.
Refreshes every few seconds while the page is open (cheap: files are small).
"""
import datetime as dt
import threading
import time

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

CROSSTALK = [{"value": "auto", "label": "When it fits"}, {"value": "often", "label": "Often"},
             {"value": "off", "label": "Off"}]
BUDGETS = [{"value": 0, "label": "Never"}, {"value": 3, "label": "3 a day"}, {"value": 6, "label": "6 a day"},
           {"value": 10, "label": "10 a day"}, {"value": 15, "label": "15 a day"}]
BARS = [("mood", "Mood"), ("arousal", "Energy"), ("affection", "Affection"), ("worry", "Worry"), ("pride", "Pride"),
        ("annoyance", "Annoyed")]


class FamilyBackend(QObject):
    changed = Signal()
    diaryChanged = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self._members, self._room, self._usage = [], [], {}
        self._diary_key, self._diary = "", ""
        self._busy = set()
        self._timer = QTimer(self)
        self._timer.setInterval(4000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    # ---- data
    @property
    def soul(self):
        return getattr(self.app, "soul", None)

    def _cfg(self):
        from ..soul import _scfg
        return _scfg(self.app)

    def _member(self, key):
        from ..soul import characters as C, emotion as E
        s = self.soul
        st = s.states[key].settle()
        v = st.v
        p = s.persona(key)
        hb = s._hb_day()
        spoke = sum(1 for x in hb.get("spoken", []) if x.get("key") == key)
        last = float(hb.get("last", {}).get(key, {}).get("spoke", 0) or 0)
        bars = []
        for k, label in BARS:
            if k == "mood":
                val = (v["valence"] + 1) / 2
            elif k == "annoyance":
                val = max(v["anger"], v["exasperation"])
            else:
                val = v[k]
            bars.append({"key": k, "label": label, "value": round(max(0.0, min(1.0, val)), 3)})
        voice = C.VOICES.get(key, {})
        d = s.drives(key)
        return {"key": key, "name": p.get("name") or s.chars[key]["name"], "color": p.get("color") or "#9DB8FF",
                "role": s.chars[key]["role_for_user"], "family": s.chars[key]["family_role"],
                "feeling": E.describe(st) or "steady", "thought": str(st.meta.get("open_thought") or ""),
                "voice": voice.get("desc", ""), "bars": bars, "spokeToday": spoke,
                "lastSpoke": _ago(last) if last else "", "urge": d["urge"], "why": d["why"],
                "busy": key in self._busy, "pronoun": "him" if key == "atlas" else "her"}

    @Slot()
    def refresh(self):
        s = self.soul
        if s is None:
            self._members, self._room = [], []
        else:
            try:
                from ..soul import characters as C
                self._members = [self._member(k) for k in C.KEYS]
                self._room = [{"time": _clock(r.get("t", 0)), "who": r.get("who", ""), "text": r.get("text", ""),
                               "color": self._color_of(r.get("who", ""))} for r in reversed(s.room(30))]
            except Exception:  # noqa: BLE001
                import traceback
                traceback.print_exc()
        try:
            from .. import usage
            w = usage.windows()
            self._usage = {k: {"used": float(x.get("utilization") or 0), "resets": usage._reset_text(x.get("resetsAt"))}
                           for k, x in w.items()}
        except Exception:  # noqa: BLE001
            self._usage = {}
        self.changed.emit()

    def _color_of(self, name):
        for m in self._members:
            if m["name"] == name:
                return m["color"]
        return "#9DB8FF"

    def _spoken_today(self):
        s = self.soul
        return len(s._hb_day().get("spoken", [])) if s else 0

    def _usage_part(self, name, field):
        u = self._usage.get(name) or {}
        return u.get(field, 0.0 if field == "used" else "")

    available = Property(bool, lambda self: self.soul is not None, notify=changed)
    members = Property("QVariantList", lambda self: self._members, notify=changed)
    room = Property("QVariantList", lambda self: self._room, notify=changed)
    spokenToday = Property(int, _spoken_today, notify=changed)
    budget = Property(int, lambda self: int(self._cfg()["daily_budget"]), notify=changed)
    crosstalk = Property(str, lambda self: str(self._cfg().get("crosstalk", "auto")), notify=changed)
    silentFamily = Property(bool, lambda self: bool(self._cfg().get("silent_family", True)), notify=changed)
    enabled = Property(bool, lambda self: bool(self._cfg()["enabled"]), notify=changed)
    hasUsage = Property(bool, lambda self: bool(self._usage), notify=changed)
    fiveUsed = Property(float, lambda self: float(self._usage_part("five_hour", "used")), notify=changed)
    fiveResets = Property(str, lambda self: str(self._usage_part("five_hour", "resets")), notify=changed)
    weekUsed = Property(float, lambda self: float(self._usage_part("seven_day", "used")), notify=changed)
    weekResets = Property(str, lambda self: str(self._usage_part("seven_day", "resets")), notify=changed)
    crosstalkOptions = Property("QVariantList", lambda self: CROSSTALK, constant=True)
    budgetOptions = Property("QVariantList", lambda self: BUDGETS, constant=True)
    diaryKey = Property(str, lambda self: self._diary_key, notify=diaryChanged)
    diaryText = Property(str, lambda self: self._diary, notify=diaryChanged)

    # ---- actions
    @Slot(str)
    def hear(self, key):
        """A line in her voice that shows it off (one of her own jokes about it)."""
        s = self.soul
        if s is None:
            return
        from ..soul import characters as C
        jokes = C.VOICES.get(key, {}).get("jokes") or []
        line = jokes[0] if jokes else f"Hi, I'm {s.chars[key]['name']}."
        s.speak(key, line)

    @Slot(str)
    def talk(self, key):
        """Let her speak now: the inner mind writes what she'd say (runs off the GUI thread)."""
        s = self.soul
        if s is None or key in self._busy:
            return
        self._busy.add(key)
        self.refresh()

        def go():
            try:
                s._do_speak(key, {"why": "duty", "urge": 1.0}, time.time())
            except Exception:  # noqa: BLE001
                import traceback
                traceback.print_exc()
            finally:
                self._busy.discard(key)
                self.app.ui(self.refresh)
        threading.Thread(target=go, daemon=True, name="family-talk").start()

    @Slot(str)
    def openDiary(self, key):
        s = self.soul
        if s is None:
            return
        if self._diary_key == key:      # a second click closes it
            self._diary_key, self._diary = "", ""
        else:
            try:
                text = (s.base / key / "diary.md").read_text(encoding="utf-8").strip()
                entries = [e.strip() for e in text.split("\n## ") if e.strip()]
                last = entries[-1] if entries else ""
                if last and not last.startswith("## "):
                    last = "## " + last
                self._diary = last.replace("## ", "", 1) if last else ""
            except OSError:
                self._diary = ""
            self._diary = self._diary or f"No diary entry yet. {s.chars[key]['name']} writes at night, when you're away."
            self._diary_key = key
        self.diaryChanged.emit()

    def _set(self, key, value):
        try:
            self.app.config_bridge.set(f"soul.{key}", value)
        except Exception:  # noqa: BLE001
            self.app.cfg.setdefault("soul", {})[key] = value
        self.refresh()

    @Slot(bool)
    def setEnabled(self, on):  # noqa: N802
        self._set("enabled", bool(on))

    @Slot(str)
    def setCrosstalk(self, v):  # noqa: N802
        if v in ("auto", "often", "off"):
            self._set("crosstalk", v)

    @Slot(bool)
    def setSilentFamily(self, on):  # noqa: N802
        self._set("silent_family", bool(on))

    @Slot(int)
    def setBudget(self, n):  # noqa: N802
        self._set("daily_budget", max(0, min(30, int(n))))


def _clock(t) -> str:
    try:
        d = dt.datetime.fromtimestamp(float(t))
    except (TypeError, ValueError):
        return ""
    return d.strftime("%H:%M") if d.date() == dt.date.today() else d.strftime("%a %H:%M")


def _ago(t) -> str:
    from ..soul.episodes import ago
    return ago(float(t))
