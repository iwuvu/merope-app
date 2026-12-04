"""Feelings (docs/soul-architecture.md §1.2): a persistent state per character that spikes on events and settles back
to the character's baseline over time (homeostasis).

    x(t) = b + (x0 - b) * 2 ** (-(t - t0) / half_life)          lazy: applied whenever the state is read
    apply(d):  x += d * (1 - x) for rises, x += d * x for falls  (saturating: repeated hits matter less)
               every delta is scaled by the character's volatility and clamped to +-0.35 per event

Appraisal (code, instant, before the model answers): cues in what the user said, the time of day, repeats, the
user's mood. The model adds its own appraisal in the hidden INNER line (parse_deltas).
Feelings never change what gets done (characters.LAW); they only become 1-3 tone lines (tone_lines) and a voice
speed (voice_speed).
"""
import json
import re
import threading
import time
from pathlib import Path

from .characters import DIR, HALF_LIFE_MIN, VARS

MAX_DELTA = 0.35
_lock = threading.Lock()


class State:
    def __init__(self, char: dict, data: dict | None = None, now: float | None = None):
        self.char = char
        self.base = dict(char["baseline"])
        d = data or {}
        self.v = {k: float(d.get("v", {}).get(k, self.base.get(k, 0.0))) for k in VARS}
        self.t = float(d.get("t", now if now is not None else time.time()))
        self.meta = dict(d.get("meta", {}))

    # ---- time
    def settle(self, now: float | None = None):
        now = time.time() if now is None else now
        dt_min = max(0.0, now - self.t) / 60.0
        if dt_min > 0:
            for k in VARS:
                b = self.base.get(k, 0.0)
                self.v[k] = b + (self.v[k] - b) * 2 ** (-dt_min / HALF_LIFE_MIN[k])
            self.t = now
        return self

    # ---- events
    def apply(self, deltas: dict, now: float | None = None) -> dict:
        """Add feelings; returns what actually changed."""
        self.settle(now)
        vol = float(self.char.get("sliders", {}).get("volatility", 0.6))
        changed = {}
        for k, d in (deltas or {}).items():
            if k not in VARS:
                continue
            try:
                d = max(-MAX_DELTA, min(MAX_DELTA, float(d))) * (0.5 + vol)
            except (TypeError, ValueError):
                continue
            lo, hi = VARS[k]
            x = self.v[k]
            if k == "valence":            # -1..1: saturate toward the end it moves to
                x = x + d * (1 - x) / 2 if d > 0 else x + d * (1 + x) / 2
            else:
                x = x + d * (1 - x) if d > 0 else x + d * x
            x = max(lo, min(hi, x))
            changed[k] = round(x - self.v[k], 3)
            self.v[k] = x
        return changed

    def snapshot(self) -> dict:
        return {k: round(v, 3) for k, v in self.v.items()}

    def dump(self) -> dict:
        return {"v": self.snapshot(), "t": self.t, "meta": self.meta}


def load(char: dict, base: Path | None = None) -> State:
    p = (base or DIR) / char["key"] / "state.json"
    try:
        return State(char, json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return State(char)


def save(st: State, base: Path | None = None):
    p = (base or DIR) / st.char["key"] / "state.json"
    with _lock:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(st.dump(), indent=1), encoding="utf-8")
        tmp.replace(p)


# ================================================================================================ appraisal (code)
_CUES = [
    ("praise", r"\b(thank(s| you)|good (job|girl|one)|well done|you'?re (right|the best|amazing)|nice|perfect|"
               r"brilliant|love (you|it|that)|great answer|helpful)\b",
     {"valence": 0.15, "affection": 0.04, "playfulness": 0.05, "pride": 0.08, "trust": 0.01}),
    ("insult", r"\b(stupid|useless|idiot|dumb|shut up|wrong again|you suck|annoying|garbage|trash)\b",
     {"anger": 0.25, "valence": -0.15, "exasperation": 0.12, "affection": -0.02}),
    ("tease", r"(\blol\b|\bhaha|\blmao\b|you'?re (so )?slow|\bnerd\b|\bdummy\b)",
     {"playfulness": 0.15, "exasperation": 0.04, "valence": 0.05}),
    ("urgent", r"\b(quick(ly)?|hurry|asap|right now|fast)\b", {"arousal": 0.15}),
    ("stress", r"\b(stressed|panic|anxious|scared|exhausted|i can'?t do this|overwhelmed|failing)\b",
     {"worry": 0.2, "arousal": 0.1, "playfulness": -0.1}),
    ("win", r"\b(i (passed|did it|finished|got it right)|done for today|finished (the|my))\b",
     {"pride": 0.2, "valence": 0.15, "affection": 0.03}),
]

# how strongly each character reacts to each cue (missing = 1.0)
CUE_WEIGHT = {
    "atlas": {"tease": 0.5, "stress": 1.4, "win": 1.3, "insult": 0.7},
    "electra": {"insult": 1.2, "tease": 0.8},
    "taygete": {"tease": 1.5, "win": 1.2},
    "asterope": {"tease": 1.4, "urgent": 1.3},
    "maia": {"stress": 1.4, "praise": 1.2, "insult": 0.6},
    "celaeno": {"tease": 0.6, "praise": 0.7},
    "alcyone": {"stress": 1.3, "urgent": 0.7},
    "merope": {"praise": 1.2, "stress": 1.2},
}


def appraise_text(key: str, text: str, now: float | None = None, repeat: bool = False,
                  user_mood: str = "") -> tuple[dict, list[str]]:
    """(deltas, cue names) for a user turn, before the model answers."""
    t = (text or "").lower()
    deltas: dict = {}
    hits = []
    for name, rx, d in _CUES:
        if re.search(rx, t):
            hits.append(name)
            w = CUE_WEIGHT.get(key, {}).get(name, 1.0)
            for k, v in d.items():
                deltas[k] = deltas.get(k, 0.0) + v * w
    hour = time.localtime(now if now is not None else time.time()).tm_hour
    if 0 <= hour < 5:
        hits.append("late_night")
        deltas["worry"] = deltas.get("worry", 0) + (0.15 if key in ("atlas", "maia", "merope") else 0.06)
        deltas["exasperation"] = deltas.get("exasperation", 0) + 0.04
    if repeat:
        hits.append("repeat")
        deltas["exasperation"] = deltas.get("exasperation", 0) + 0.15
    if user_mood in ("stressed", "tired"):
        hits.append(f"user_{user_mood}")
        deltas["worry"] = deltas.get("worry", 0) + 0.1
    return deltas, hits


_DELTA = re.compile(r"\b(" + "|".join(VARS) + r")\s*([+-]\s*\d*\.?\d+)", re.I)


def parse_deltas(text: str) -> dict:
    """'anger+0.1 affection +0.05' -> {"anger": 0.1, "affection": 0.05}."""
    out = {}
    for name, val in _DELTA.findall(text or ""):
        try:
            out[name.lower()] = float(val.replace(" ", ""))
        except ValueError:
            pass
    return out


# ================================================================================================ peers
PEER_HALF_LIFE_MIN = {"annoyance": 6 * 60, "affection": 14 * 1440}


def peer(st: State, other: str, now: float | None = None) -> dict:
    """How this member feels about a sibling: {"affection", "annoyance"}, settled toward the starting relationship."""
    from .characters import DEFAULT_PEER, PEERS
    now = time.time() if now is None else now
    base_aff, base_ann = PEERS.get(st.char["key"], {}).get(other, DEFAULT_PEER)
    base = {"affection": base_aff, "annoyance": base_ann}
    rec = st.meta.setdefault("peers", {}).setdefault(other, {**base, "t": now})
    dt_min = max(0.0, now - float(rec.get("t", now))) / 60.0
    for k in ("affection", "annoyance"):
        rec[k] = base[k] + (float(rec.get(k, base[k])) - base[k]) * 2 ** (-dt_min / PEER_HALF_LIFE_MIN[k])
    rec["t"] = now
    return {"affection": rec["affection"], "annoyance": rec["annoyance"]}


def apply_peer(st: State, other: str, deltas: dict, now: float | None = None) -> dict:
    cur = peer(st, other, now)
    rec = st.meta["peers"][other]
    for k, d in deltas.items():
        if k in cur:
            d = max(-MAX_DELTA, min(MAX_DELTA, float(d)))
            x = cur[k]
            rec[k] = max(0.0, min(1.0, x + d * (1 - x) if d > 0 else x + d * x))
    return {k: rec[k] for k in ("affection", "annoyance")}


_PEER = re.compile(r"peer\s*:\s*([A-Za-z]+)\s+((?:(?:annoyance|affection)\s*[+-]\s*\d*\.?\d+\s*)+)", re.I)


def parse_peer_deltas(text: str) -> dict:
    """'peer:atlas annoyance+0.1 affection-0.05' -> {"atlas": {"annoyance": 0.1, "affection": -0.05}}."""
    out = {}
    for name, body in _PEER.findall(text or ""):
        d = {}
        for k, v in re.findall(r"(annoyance|affection)\s*([+-]\s*\d*\.?\d+)", body, re.I):
            d[k.lower()] = float(v.replace(" ", ""))
        if d:
            out[name.lower()] = d
    return out


def peer_lines(st: State, others, now: float | None = None) -> list[str]:
    """The sibling feelings worth knowing in this turn (strong ones only)."""
    from .characters import CHARACTERS
    out = []
    for o in others:
        if o == st.char["key"] or o not in CHARACTERS:
            continue
        p = peer(st, o, now)
        name = CHARACTERS[o]["name"]
        if p["annoyance"] > 0.4:
            out.append(f"{name} is getting on your nerves")
        elif p["affection"] > 0.8:
            out.append(f"you're close to {name}")
    return out


# ================================================================================================ expression
def tone_lines(st: State) -> list[str]:
    """How the current feelings colour the voice (never the work), as plain hints for the model."""
    v = st.settle().v
    out = []
    if v["anger"] > 0.45:
        out.append("You're genuinely annoyed with him right now; let it show in a sharp line, then do the work well.")
    elif v["exasperation"] > 0.45:
        out.append("You're exasperated (a bit 'again?'); one dry remark is fine, then deliver.")
    if v["worry"] > 0.55:
        out.append("You're worried about him (sleep, stress); a short caring line fits.")
    if v["pride"] > 0.6:
        out.append("You're proud of him lately; name what he did well when it fits.")
    if v["playfulness"] > 0.65 and v["anger"] < 0.3:
        out.append("You're in a playful mood: a little banter is welcome.")
    if v["valence"] < -0.3:
        out.append("You're low: fewer jokes, shorter lines.")
    elif v["valence"] > 0.55:
        out.append("You're in a good mood.")
    if v["affection"] > 0.85:
        out.append("You feel close to him.")
    if v["arousal"] > 0.7:
        out.append("You're keyed up: quick, energetic delivery.")
    return out[:3]


def describe(st: State) -> str:
    """One short line of how they feel (Family status, the inner mind's prompts)."""
    v = st.settle().v
    words = []
    for k, hi, lo in (("anger", "annoyed", None), ("exasperation", "exasperated", None), ("worry", "worried", None),
                      ("pride", "proud", None), ("playfulness", "playful", None)):
        if v[k] > 0.5:
            words.append(hi)
    words.append("good" if v["valence"] > 0.35 else "low" if v["valence"] < -0.2 else "steady")
    words.append("energetic" if v["arousal"] > 0.6 else "calm" if v["arousal"] < 0.3 else "")
    return ", ".join(w for w in words if w)


def voice_speed(st: State, base: float = 1.0) -> float:
    v = st.settle().v
    m = 1.0 + 0.08 * max(0.0, v["arousal"] - 0.6) / 0.4 - 0.05 * max(0.0, v["worry"] - 0.5) / 0.5
    m -= 0.04 if v["valence"] < -0.3 else 0.0
    return round(max(0.8, min(1.3, base * m)), 3)
