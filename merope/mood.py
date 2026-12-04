"""Merope's attitude: a small mood that comes from real events, never from a timer or a dice roll.

    calm        nothing much is going on (the default)
    focused     several things in a row in the last few minutes
    pleased     the last three things worked
    apologetic  something just failed, or the user just corrected her
    tired       late at night (23:00-05:00) or in quiet hours

It only nudges: one short line in the turn's message about word choice, a small speed factor for her own voice
(main.App._say_as) and an optional `mood` on face.state (merope/face_bus.py) so the face can add a subtle variation.
Rules (BRAND.md, quiet voice):
  - the user's tone always wins: a tense user gets "focused" instead of "pleased" or "tired", a light one never gets
    "apologetic", and the line tells her to match the user's tone over her own;
  - at most one remark about her mood a day (the allowance is offered in one turn, then withdrawn until tomorrow);
  - never guilt, never fishing for reassurance, and never a feeling stated as fact ("that went smoothly", not
    "I feel happy").

config.json "inner": {"mood": true}. Off: no line, no speed change, no face field.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
from pathlib import Path

MOODS = ("calm", "focused", "pleased", "apologetic", "tired")
WINDOW_S = 3600            # events older than this don't count
APOLOGY_S = 20 * 60        # a failure / correction colours the next 20 minutes
FOCUS_S = 10 * 60
FOCUS_EVENTS = 2
STREAK = 3
TONE_S = 10 * 60           # the user's last tone counts this long
LATE = ("23:00", "05:00")
PACE = {"calm": 1.0, "focused": 1.04, "pleased": 1.0, "apologetic": 0.97, "tired": 0.94}
WORDS = {
    "focused": "keep it brisk: short sentences, straight to the next step",
    "pleased": "a touch warmer than usual, still plain",
    "apologetic": "own the slip plainly once, then fix it; no grovelling, no repeated sorry",
    "tired": "softer, slower and shorter; don't start anything new unless asked",
}
WHY = {
    "focused": "you're in the middle of several things",
    "pleased": "the last few things worked",
    "apologetic": "something just went wrong or you were corrected",
    "tired": "it's late",
}
KINDS = ("success", "failure", "correction")

_TENSE = re.compile(r"!!|\b(hurry|quick(ly)?|asap|urgent|come on|seriously|ugh|wtf|damn|stop it|again\?)\b", re.I)
_LIGHT = re.compile(r"\b(haha+|lol|lmao|thanks|thank you|nice|great|perfect|love it|cool)\b|:\)|😂|😄|🙂", re.I)
_CORRECTION = re.compile(
    r"^\s*(no|nope|wrong)\b|\b(that'?s (wrong|not (it|right|what i))|not that|i said|i meant|you misunderstood|"
    r"that isn'?t|try again|you got it wrong)\b", re.I)


def tone_of(text: str) -> str:
    """The user's tone from their words: tense, light or plain."""
    t = str(text or "")
    caps = [w for w in re.findall(r"[A-Za-z]{4,}", t) if w.isupper()]
    if _TENSE.search(t) or len(caps) >= 2:
        return "tense"
    if _LIGHT.search(t):
        return "light"
    return "plain"


def is_correction(text: str) -> bool:
    return bool(_CORRECTION.search(str(text or "")))


def _hm(s: str) -> dt.time:
    h, m = str(s).split(":")
    return dt.time(int(h), int(m))


def late(now: dt.datetime, window=LATE) -> bool:
    s, e, t = _hm(window[0]), _hm(window[1]), now.time().replace(tzinfo=None)
    return (t >= s or t < e) if s > e else (s <= t < e)


class Mood:
    """Pure logic plus a tiny saved state (the day the remark was offered). Thread-safe."""

    def __init__(self, path: Path | None = None, enabled=lambda: True, clock=time.time, now=dt.datetime.now,
                 quiet=lambda: False):
        self.path = Path(path) if path else None
        self.enabled = enabled
        self.clock = clock
        self.now = now
        self.quiet = quiet
        self.lock = threading.RLock()
        self.events: list[tuple[float, str]] = []
        self.tone: tuple[float, str] = (-1e18, "plain")
        self.state = self._load()

    # ---- saved state
    def _load(self) -> dict:
        if self.path is None:
            return {}
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.state), encoding="utf-8")
        except OSError:
            pass

    def on(self) -> bool:
        try:
            return bool(self.enabled())
        except Exception:  # noqa: BLE001
            return False

    # ---- real events
    def note(self, kind: str):
        if kind not in KINDS:
            return
        t = self.clock()
        with self.lock:
            self.events.append((t, kind))
            self.events = [e for e in self.events if t - e[0] <= WINDOW_S][-50:]

    def note_user(self, text: str) -> str:
        """The user's words at the start of a turn: their tone, and a correction when it is one."""
        tone = tone_of(text)
        with self.lock:
            self.tone = (self.clock(), tone)
        if is_correction(text):
            self.note("correction")
        return tone

    def user_tone(self) -> str:
        t, tone = self.tone
        return tone if self.clock() - t <= TONE_S else "plain"

    # ---- the mood
    def raw(self) -> str:
        """The mood from events and the hour alone (before the user's tone)."""
        t = self.clock()
        with self.lock:
            ev = [e for e in self.events if t - e[0] <= WINDOW_S]
        if ev and ev[-1][1] in ("failure", "correction") and t - ev[-1][0] <= APOLOGY_S:
            return "apologetic"
        try:
            quiet = bool(self.quiet())
        except Exception:  # noqa: BLE001
            quiet = False
        if quiet or late(self.now()):
            return "tired"
        streak = 0
        for _, k in reversed(ev):
            if k != "success":
                break
            streak += 1
        if streak >= STREAK:
            return "pleased"
        if len([e for e in ev if t - e[0] <= FOCUS_S]) >= FOCUS_EVENTS:
            return "focused"
        return "calm"

    def current(self) -> str:
        """The mood after yielding to the user's tone. "" when the mood is switched off."""
        if not self.on():
            return ""
        m, tone = self.raw(), self.user_tone()
        if tone == "tense" and m in ("pleased", "tired"):
            return "focused"
        if tone == "light" and m == "apologetic":
            return "calm"
        return m

    def pace(self) -> float:
        """A speed factor for her own voice; never slower than normal while the user is tense."""
        m = self.current()
        if not m:
            return 1.0
        p = PACE.get(m, 1.0)
        return max(1.0, p) if self.user_tone() == "tense" else p

    # ---- the once-a-day remark
    def _today(self) -> str:
        return self.now().date().isoformat()

    def remark_open(self) -> bool:
        return self.state.get("remark_day") != self._today()

    def prompt_line(self) -> str:
        """One line for the turn's message (dynamic prompt extra), or "" when calm or off. Offering the remark
        closes it for the rest of the day, so she can't comment on her mood twice."""
        m = self.current()
        if not m or m == "calm":
            return ""
        line = (f"[Your mood: {m}, because {WHY[m]}.] Let it only tint the words: {WORDS[m]}. The user's tone comes "
                "first: if it differs from yours, match theirs. Never state a feeling as fact, never guilt the user, "
                "never ask for reassurance.")
        with self.lock:
            if self.remark_open():
                self.state["remark_day"] = self._today()
                self._save()
                return line + (" If it fits naturally you may make one brief remark about it (\"that went "
                               "smoothly\", \"it's getting late\"); otherwise don't mention it.")
        return line + " Don't mention your mood."


class Feed:
    """Chat events (merope/ui/chat.py) -> mood events: "user" (tone, correction), "error" (failure) and "end"
    (success, unless that turn already failed or was cancelled)."""

    def __init__(self, mood: Mood):
        self.mood = mood
        self.failed: set = set()

    def __call__(self, kind="", **kw):
        turn = kw.get("turn")
        if kind == "user":
            self.mood.note_user(kw.get("text") or "")
        elif kind == "error":
            self.mood.note("failure")
            self.failed.add(turn)
        elif kind == "end":
            if turn in self.failed:
                self.failed.discard(turn)
            elif not kw.get("cancelled"):
                self.mood.note("success")


def setup(app):
    from .config import ROOT

    def enabled():
        return bool(((app.cfg or {}).get("inner") or {}).get("mood", True))

    def quiet():
        from .face_bus import _quiet_hours
        return _quiet_hours(app)

    mood = Mood(ROOT / "data" / "inner" / "mood.json", enabled=enabled, quiet=quiet)
    app.mood = mood

    app.on("chat", Feed(mood))
    app.add_prompt_extra(mood.prompt_line, dynamic=True)
