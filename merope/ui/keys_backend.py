"""Settings > Shortcuts backend: one row per registered hotkey (app.add_hotkey), conflict checks, reset.

Combos use the `keyboard` library's names ("ctrl", "right ctrl", "ctrl+shift+m", "f8"). A lone modifier is fine
(push-to-talk defaults to Ctrl held alone; main.App._bind_modifier_ptt). Conflicts: two hotkeys whose keys
overlap ("ctrl" covers "left ctrl" and "right ctrl"). Changes go to config hotkeys.<name> and are bound at once
(ConfigBridge hook "hotkeys." -> app.bind_keys()).
"""
from PySide6.QtCore import Property, QObject, Signal, Slot

SUBTITLES = {
    "push_to_talk": "Hold it, talk, let go. Move the pointer while you hold it to highlight something",
    "stop": "Stop talking, clear the drawings and stop the turn",
    "dictation": "Hold to dictate into any app. Double-tap for hands-free",
    "text_mode": "Type a question instead of saying it",
    "quick_ask": "Opens a small bar over any app: type, press Enter, and Merope gets it",
}
TITLES = {"push_to_talk": "Push to talk", "stop": "Stop", "dictation": "Dictation", "text_mode": "Type to Merope",
          "quick_ask": "Ask Merope"}
ORDER = ["push_to_talk", "quick_ask", "stop", "dictation", "text_mode"]

_ALIASES = {"control": "ctrl", "left control": "left ctrl", "right control": "right ctrl", "win": "windows",
            "left win": "left windows", "right win": "right windows", "escape": "esc", "return": "enter",
            "option": "alt", "altgr": "alt gr", "alt gr": "right alt"}
_FAMILIES = ("ctrl", "alt", "shift", "windows")
# Mac names (merope/hotkeys.py, the Mac shortcut recorder) belong to the same families, so "right option" clashes
# with "alt" and "left cmd" with "windows"; they are stored as recorded, never aliased down to "alt"
_SYNONYMS = {"control": "ctrl", "option": "alt", "opt": "alt", "cmd": "windows", "command": "windows",
             "win": "windows"}


def normalize(combo: str) -> str:
    parts = [p.strip().lower() for p in str(combo or "").split("+") if p.strip()]
    return "+".join(_ALIASES.get(p, p) for p in parts)


def clean(combo: str) -> str:
    """The combo as stored: lower case, single spaces, Mac names kept ("right option" stays "right option")."""
    parts = [" ".join(p.strip().lower().split()) for p in str(combo or "").split("+") if p.strip()]
    return "+".join(parts)


def _key(part: str):
    """(family, side) for a part: ("ctrl", None) covers both sides; non-modifiers are (name, None)."""
    side, base = None, part
    if part.startswith(("left ", "right ")):
        side, base = part.split(" ", 1)
    base = _SYNONYMS.get(base, base)
    if base in _FAMILIES:
        return base, side
    return part, None


def overlaps(a: str, b: str) -> bool:
    """True when pressing one combo would also trigger the other."""
    ka = sorted(_key(p) for p in normalize(a).split("+") if p)
    kb = sorted(_key(p) for p in normalize(b).split("+") if p)
    if not ka or len(ka) != len(kb):
        return False
    for (fa, sa), (fb, sb) in zip(ka, kb):
        if fa != fb or (sa and sb and sa != sb):
            return False
    return True


def find_conflict(current: dict, name: str, combo: str) -> str | None:
    """Name of another hotkey that already uses (an overlapping) combo, else None."""
    for other, value in current.items():
        if other != name and value and overlaps(value, combo):
            return other
    return None


def title_of(app, name) -> str:
    titles = getattr(app, "_hotkey_titles", {}) or {}
    return titles.get(name) or TITLES.get(name) or name.replace("_", " ").capitalize()


class KeysBackend(QObject):
    changed = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        if getattr(app, "bridge", None) is not None:
            app.bridge.hotkeysChanged.connect(self.changed)
        app.config_bridge.changed.connect(lambda k: k.startswith("hotkey") and self.changed.emit())

    def _names(self):
        names = list(getattr(self.app, "_hotkeys", {}))
        return sorted(names, key=lambda n: (ORDER.index(n) if n in ORDER else 99, n))

    def current(self) -> dict:
        out = {}
        for n in self._names():
            try:
                out[n] = self.app.hotkey(n)
            except Exception:  # noqa: BLE001
                out[n] = ""
        return out

    def _get_items(self):
        cur = self.current()
        hk = getattr(self.app, "_hotkeys", {})
        return [{"name": n, "title": title_of(self.app, n), "subtitle": SUBTITLES.get(n, ""), "value": cur.get(n, ""),
                 "default": hk[n][0] if n in hk else ""} for n in self._names()]

    items = Property("QVariantList", _get_items, notify=changed)

    def _get_custom(self):
        hk = getattr(self.app, "_hotkeys", {})
        cur = self.current()
        return any(cur.get(n) and normalize(cur[n]) != normalize(hk[n][0]) for n in hk)

    customized = Property(bool, _get_custom, notify=changed)

    @Slot(str, str, result=str)
    def conflict(self, name, combo):
        other = find_conflict(self.current(), name, combo)
        return f"Already used by {title_of(self.app, other)}" if other else ""

    @Slot(str, str, result=str)
    def assign(self, name, combo):
        """Set hotkeys.<name> = combo unless it clashes; returns the conflict text ("" when it was set)."""
        combo = clean(combo)
        if not combo:
            return ""
        import sys
        if sys.platform == "darwin":   # the Mac key watcher (merope/hotkeys.py): one key, or modifiers + one key
            try:
                from ..hotkeys import mac_combo, mac_key
                if "+" in combo:
                    mac_combo(combo, getattr(self.app, "cfg", None))
                else:
                    mac_key(combo, getattr(self.app, "cfg", None))
            except ValueError:
                if "+" in combo:
                    return "On a Mac, pick one key, or modifiers and one key (like Option+Space)"
                return f"{combo.title()} can't be watched on a Mac; pick another key"
        msg = self.conflict(name, combo)
        if msg:
            return msg
        self.app.config_bridge.set(f"hotkeys.{name}", combo)
        self.changed.emit()
        return ""

    @Slot(str)
    def reset(self, name):
        hk = getattr(self.app, "_hotkeys", {})
        if name in hk:
            self.app.config_bridge.set(f"hotkeys.{name}", hk[name][0])
            self.changed.emit()

    @Slot()
    def resetAll(self):  # noqa: N802
        hk = getattr(self.app, "_hotkeys", {})
        node = self.app.cfg.setdefault("hotkeys", {})
        for n, entry in hk.items():
            node[n] = entry[0]
        self.app.config_bridge.notify("hotkeys.all")
        self.app.config_bridge._save.start()
        self.changed.emit()
        self.app.bridge.toast("Shortcuts are back to their defaults.", "info")
