"""Merope and Atlas: two companions in one conversation (builder V).

Merope is the star: warm, curious, playful-sharp, concise (BRAND.md voice). Atlas is her father (the Titan; the
six other sisters are the background agents of merope/agents_cast.py): serious, grounded, direct, dry humour,
protective of the user; slower and lower. His name / voice / speed edits live in config companions.atlas.

    ensure(app) -> Companions          app.companions (and app.mood), created lazily; in memory until setup(app)
    setup(app)                          plugin: persistence, tools be_quiet / talk_to, the chatter thread
    parse_address(text, aliases)        "Atlas, ..." / "talk to Atlas" / "let me talk to Merope" / "both of you"
    parse_quiet(text, now)              "shut up for an hour" / "quiet until tomorrow" / "you can talk again"
    infer_mood(text)                    text cues -> (label, confidence) | None
    Mood                                app.mood.update(source, label, confidence) (hook for an audio-emotion layer)
    Chatter                             when an unprompted check-in may happen (pure; fake clock in tests)

One model call per turn: the lead (the active companion; Merope when "both") answers in SAY lines; the other one
may add `ASIDE <Name>: ...` (max 1 per turn, at most 1 in GAP[banter] turns, never when the user is serious,
stressed or tired, never in quiet mode). In "both" mode the other one always adds 1-2 ASIDE lines. The model may
report `MOOD: serious|neutral|playful|stressed|tired`. History entries are tagged with the speaker ("Atlas: ...",
"Atlas (aside): ..."); untagged assistant entries are Merope's, so old chats read the same.

config.json "companions": {"active": "merope"|"atlas"|"both", "banter": "off"|"low"|"normal",
                           "chatter": true, "chatter_every": "rare"|"normal"|"often", "mood_adapt": true,
                           "chatter_hours": ["08:30", "22:00"]}
State (quiet mode) in data/companions.json.
"""
import datetime as dt
import json
import random
import re
import threading
import time
import traceback
from pathlib import Path

MEROPE, ATLAS, BOTH = "merope", "atlas", "both"
KEYS = (MEROPE, ATLAS)
MODES = (MEROPE, ATLAS, BOTH)
MEROPE_COLOR = "#9DB8FF"   # starlight (BRAND.md)
ATLAS_COLOR = "#E8AE92"    # ember: the father's colour (no sister uses it)
ATLAS_SPEED = 1.05         # brisk: the user wants Atlas fast
MOODS = ("serious", "neutral", "playful", "stressed", "tired")
HEAVY_MOODS = ("serious", "stressed", "tired")
GAP = {"off": 10 ** 9, "low": 8, "normal": 4}      # at least this many turns between two asides
CHATTER_EVERY = {"rare": (90, 180), "normal": (45, 90), "often": (25, 45)}  # minutes, randomised
MOOD_TTL_S = 25 * 60
UNPROMPTED_KEEP_S = 45 * 60
DEFAULTS = {"active": MEROPE, "banter": "low", "chatter": True, "chatter_every": "normal", "mood_adapt": True,
            "chatter_hours": ["08:30", "22:00"]}

BASE = {
    MEROPE: {"key": MEROPE, "name": "Merope", "role": "The star", "color": MEROPE_COLOR,
             "blurb": "Warm, curious, a little playful",
             "prompt": "Your manner: warm, curious, playful-sharp; close to the user, never gushing.",
             "first": None},
    ATLAS: {"key": ATLAS, "name": "Atlas", "role": "Her father", "color": ATLAS_COLOR,
            "blurb": "Serious, grounded, dry humour; father of the seven sisters",
            "prompt": ("Your manner: serious, grounded, direct, dry humour; protective of the user; fewer words; "
                       "you say the hard thing kindly."),
            "first": "You are {name}, the Titan who holds up the sky and father of Merope and her six sisters (the Pleiades): a voice companion who sees the user's screen and draws on it."},
}
OTHER_LINE = {
    MEROPE: "{name}, your father, is here too and hears everything: serious, grounded, dry humour, protective.",
    ATLAS: "{name}, your daughter (the star), is here too and hears everything: warm, curious, playful-sharp.",
}
STYLE_LINE = "Plain short sentences, no exclamation marks, no emoji."
TAGS_LINE = {MEROPE: "Earlier replies are tagged with who spoke; untagged ones are yours.",
             ATLAS: "Earlier replies are tagged with who spoke; untagged ones are Merope's."}
MOOD_LINES = {
    "stressed": "The user seems stressed: be calm, brief and practical. No jokes.",
    "serious": "The user is serious right now: focused and plain. No jokes.",
    "tired": "The user seems tired: gentle and short.",
    "playful": "The user is playful: be lighter, a little teasing is fine.",
}
MOOD_REPORT = "If the user's mood is clear, add a last line MOOD: serious|neutral|playful|stressed|tired."

ALIASES = {MEROPE: ["merope", "meropi", "merobe", "marope", "maropi", "meropee", "mirope", "merope's"],
           ATLAS: ["atlas", "atlus", "atlis", "adlas", "atlass", "atlas's"]}
FAMILY = {"father": ATLAS, "dad": ATLAS, "daddy": ATLAS, "brother": ATLAS, "big brother": ATLAS, "daughter": MEROPE, "sister": MEROPE, "little sister": MEROPE}


# ================================================================================================ helpers
def calm(text: str) -> str:
    """Brand voice for lines we generate: no exclamation marks, no emoji, one line."""
    t = " ".join(str(text or "").split())
    t = re.sub(r"!+", ".", t).replace("..", ".")
    t = re.sub(r"[\U0001F000-\U0001FAFF☀-➿️]", "", t)
    return t.strip().strip("\"'“”").strip()


def _hm(s) -> dt.time:
    h, m = (int(x) for x in str(s).split(":")[:2])
    return dt.time(h, m)


def fmt_time(ts: float, now: float | None = None) -> str:
    d = dt.datetime.fromtimestamp(ts)
    n = dt.datetime.fromtimestamp(now if now is not None else time.time())
    clock = d.strftime("%I:%M %p").lstrip("0")
    if d.date() == n.date():
        return clock
    if d.date() == n.date() + dt.timedelta(days=1):
        return "tomorrow " + clock
    return d.strftime("%a ") + clock


# ================================================================================================ addressing
_SWITCH = [
    r"\b(?:talk|speak|chat)\s+(?:to|with)\s+(?:you\s+)?{n}\b",
    r"\b(?:switch|go|change)\s+(?:back\s+)?(?:over\s+)?to\s+{n}\b",
    r"\bback\s+to\s+{n}\b",
    r"\bput\s+{n}\s+on\b",
    r"\b(?:give|pass|hand)\s+me\s+(?:over\s+)?(?:to\s+)?{n}\b",
    r"\b(?:is|where'?s|where\s+is)\s+{n}(?:\s+there)?\s*\??$",
    r"\b(?:i\s+want|i'd\s+like|can\s+i\s+have)\s+{n}\b",
    r"^{n}\s+(?:again|please)\b",
]
_VOCATIVE = r"^(?:(?:hey|hi|hello|ok|okay|yo|so|and|but|well)[\s,]+)?{n}\s*(?:[,.:;!?\-]|$)"
_BOTH = re.compile(r"\b(?:both\s+of\s+you|you\s+both|you\s+two|the\s+two\s+of\s+you|both,|hey\s+both|"
                   r"talk\s+to\s+(?:you\s+)?both|(?:merope|atlas)\s+and\s+(?:merope|atlas))\b")


def _name_alt(aliases: dict, family=False) -> list[tuple[str, str]]:
    out = []
    for key, names in aliases.items():
        for n in names:
            out.append((re.escape(n.lower()), key))
    if family:
        for word, key in FAMILY.items():
            out.append((r"(?:your|her|his|the)\s+" + re.escape(word), key))
    out.sort(key=lambda x: -len(x[0]))
    return out


def parse_address(text: str, aliases: dict | None = None) -> str | None:
    """Who the user turns to: "merope", "atlas", "both" or None (no change)."""
    t = " ".join(str(text or "").lower().replace("’", "'").split())
    if not t:
        return None
    aliases = aliases or ALIASES
    if _BOTH.search(t):
        return BOTH
    for pat, key in _name_alt(aliases, family=True):
        for sw in _SWITCH:
            if re.search(sw.format(n=pat), t):
                return key
    for pat, key in _name_alt(aliases):
        if re.search(_VOCATIVE.format(n=pat), t):
            return key
    return None


# ================================================================================================ quiet
_QUIET = re.compile(
    r"\b(?:shut\s+up|be\s+quiet|keep\s+quiet|stay\s+quiet|quiet\s+down|hush|stop\s+talking|stop\s+chatting|"
    r"leave\s+me\s+alone|don'?t\s+talk|do\s+not\s+talk|no\s+(?:more\s+)?(?:chatter|talking|chit[- ]?chat)|"
    r"give\s+me\s+(?:some\s+)?(?:peace|quiet)|quiet\s+(?:mode|for|until|till|please|now)|go\s+quiet|"
    r"mute\s+yourselves|mute\s+yourself|silence\s+please|zip\s+it)\b")
_TALK = re.compile(
    r"\b(?:(?:you\s+(?:can|may)|feel\s+free\s+to)\s+(?:talk|speak|chat)(?:\s+to\s+me)?\s+(?:again|now)|"
    r"(?:talk|speak|chat)\s+again|quiet\s+mode\s+off|(?:end|stop|cancel)\s+(?:the\s+)?quiet(?:\s+mode)?|"
    r"un-?mute(?:\s+yourselves|\s+yourself)?|you'?re\s+unmuted|back\s+to\s+normal)\b")
_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10, "fifteen": 15,
        "twenty": 20, "thirty": 30, "forty five": 45, "forty-five": 45, "a couple of": 2, "couple of": 2,
        "a few": 3, "few": 3}
_DUR = re.compile(r"\b(\d+(?:\.\d+)?|an?|one|two|three|four|five|six|ten|fifteen|twenty|thirty|forty[- ]five|"
                  r"a\s+couple\s+of|couple\s+of|a\s+few|few)\s*(minutes?|mins?|m\b|hours?|hrs?|h\b)")
_UNTIL = re.compile(r"\b(?:until|till|til|'til)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?")
QUIET_DEFAULT_MIN = 60
QUIET_MAX_H = 48


def parse_quiet(text: str, now: dt.datetime | None = None):
    """("quiet", until_epoch) | ("talk", None) | None. A bare "shut up" (no duration) counts only in a short
    message, so "shut up, that's hilarious" stays a joke."""
    t = " ".join(str(text or "").lower().replace("’", "'").split())
    if not t:
        return None
    now = now or dt.datetime.now()
    if _TALK.search(t) and not re.search(r"\bdon'?t\s+talk\s+again\b", t):
        return ("talk", None)
    if not _QUIET.search(t):
        return None
    until = None
    if "half an hour" in t or "half hour" in t:
        until = now + dt.timedelta(minutes=30)
    elif re.search(r"\b(?:until|till|til)\s+tomorrow|\bfor\s+(?:the\s+)?(?:rest\s+of\s+)?(?:the\s+)?day\b|"
                   r"\bfor\s+today\b|\brest\s+of\s+the\s+day\b|\btoday\b", t):
        until = (now + dt.timedelta(days=1)).replace(hour=7, minute=0, second=0, microsecond=0)
    elif re.search(r"\b(?:until|till|til)\s+(?:tonight|this\s+evening)\b", t):
        until = now.replace(hour=19, minute=0, second=0, microsecond=0)
    elif re.search(r"\b(?:until|till|til)\s+noon\b", t):
        until = now.replace(hour=12, minute=0, second=0, microsecond=0)
    else:
        m = _UNTIL.search(t)
        d = _DUR.search(t)
        if m:
            h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
            if ap == "pm" and h < 12:
                h += 12
            elif ap == "am" and h == 12:
                h = 0
            if h <= 23 and mi <= 59:
                cand = now.replace(hour=h, minute=mi, second=0, microsecond=0)
                if cand <= now and not ap and h < 12 and cand + dt.timedelta(hours=12) > now:
                    cand += dt.timedelta(hours=12)
                if cand <= now:
                    cand += dt.timedelta(days=1)
                until = cand
        elif d:
            raw = d.group(1).replace("-", " ")
            n = float(raw) if re.match(r"\d", raw) else _NUM.get(" ".join(raw.split()), 1)
            unit = d.group(2)
            until = now + (dt.timedelta(hours=n) if unit.startswith("h") else dt.timedelta(minutes=n))
        elif re.search(r"\b(?:a\s+bit|a\s+moment|a\s+minute)\b", t):
            until = now + dt.timedelta(minutes=20)
        elif re.search(r"\ba\s+while\b", t):
            until = now + dt.timedelta(minutes=60)
        elif len(t.split()) <= 7:
            until = now + dt.timedelta(minutes=QUIET_DEFAULT_MIN)
        else:
            return None
    until = min(until, now + dt.timedelta(hours=QUIET_MAX_H))
    if until <= now:
        return None
    return ("quiet", until.timestamp())


# ================================================================================================ mood
_MOOD_CUES = [
    ("stressed", 0.6, r"\b(?:stressed|stressing|panic|panicking|deadline|urgent|asap|freaking\s+out|overwhelmed|"
                      r"nothing\s+works|it'?s\s+broken|still\s+broken|for\s+god'?s\s+sake|damn\s+it|ugh+)\b|!!+"),
    ("tired", 0.55, r"\b(?:tired|exhausted|sleepy|knackered|long\s+day|can'?t\s+think|wiped\s+out|so\s+late|"
                    r"need\s+(?:some\s+)?sleep)\b"),
    ("playful", 0.55, r"\b(?:haha+|hehe+|lol|lmao|rofl|joke|funny|silly|tease|banter)\b|[\U0001F602\U0001F923\U0001F604\U0001F61C]|:\)|;\)|:d\b|xd\b"),
    ("serious", 0.5, r"\b(?:seriously|serious|important|focus|no\s+jokes|be\s+serious|this\s+matters|"
                     r"carefully|precisely|exactly)\b"),
]


def infer_mood(text: str):
    """(label, confidence) from cues in what the user said, or None."""
    t = str(text or "").lower()
    for label, conf, pat in _MOOD_CUES:
        if re.search(pat, t):
            return label, conf
    return None


class Mood:
    """A lightweight estimate of the user's mood. update(source, label, confidence) from any layer: "text" (cues),
    "model" (MOOD lines), later "audio" (an emotion model). current() is the freshest confident estimate; each
    one fades out over MOOD_TTL_S."""

    def __init__(self, clock=time.time, ttl=MOOD_TTL_S):
        self.clock = clock
        self.ttl = ttl
        self.lock = threading.Lock()
        self.est: dict[str, tuple[str, float, float]] = {}   # source -> (label, confidence, at)
        self.listeners: list = []

    def update(self, source: str, label: str, confidence: float = 0.6) -> bool:
        label = str(label or "").strip().lower().strip(".")
        if label not in MOODS:
            return False
        try:
            conf = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            conf = 0.6
        before = self.current()
        with self.lock:
            self.est[str(source or "other")] = (label, conf, self.clock())
        if self.current() != before:
            for fn in list(self.listeners):
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
        return True

    def scores(self) -> dict:
        now = self.clock()
        out = {}
        with self.lock:
            for label, conf, at in self.est.values():
                age = now - at
                if age < self.ttl:
                    s = conf * (1 - age / self.ttl)
                    if s > out.get(label, 0):
                        out[label] = s
        return out

    def current(self) -> str:
        sc = self.scores()
        if not sc:
            return "neutral"
        label, s = max(sc.items(), key=lambda kv: kv[1])
        return label if s >= 0.25 else "neutral"

    def heavy(self) -> bool:
        return self.current() in HEAVY_MOODS


# ================================================================================================ chatter
class Chatter:
    """When an unprompted check-in may happen. check(...) -> "go" or the reason it waits. Pure: pass the clock and
    the inputs (tests use a fake clock and fake quiet rules)."""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()
        self.next_at: float | None = None

    def schedule(self, now: float, every="normal"):
        lo, hi = CHATTER_EVERY.get(every, CHATTER_EVERY["normal"])
        self.next_at = now + self.rng.uniform(lo, hi) * 60

    def postpone(self, now: float, minutes: float):
        self.next_at = max(self.next_at or 0, now + minutes * 60)

    def check(self, now: float, *, enabled=True, every="normal", idle_s=60.0, since_turn_s=1e9, quiet=None,
              hours=("08:30", "22:00"), local: dt.datetime | None = None, mood="neutral", busy=False) -> str:
        if not enabled:
            return "off"
        if self.next_at is None:
            self.schedule(now, every)
            return "not_yet"
        if now < self.next_at:
            return "not_yet"
        local = local or dt.datetime.fromtimestamp(now)
        try:
            if not (_hm(hours[0]) <= local.time() < _hm(hours[1])):
                return "hours"
        except (ValueError, TypeError, IndexError):
            pass
        if busy:
            return "busy"
        if idle_s > 600:
            return "away"        # only when the user was active in the last 10 minutes
        if idle_s < 20:
            return "typing"      # never while they type or talk
        if since_turn_s < 300:
            return "talking"     # they were just talking to us
        if quiet:
            return "quiet"
        if mood in ("serious", "stressed"):
            self.postpone(now, 20)
            return "mood"
        return "go"


CHATTER_SYSTEM = (
    "{first}\n{persona} {style}\n"
    "You are starting a short, light moment with the user on your own: they did not ask. Say one or two short "
    "spoken sentences: a relevant check-in or comment from the time of day, what you know about them or recent "
    "topics. Warm and natural, never needy; no long questions; don't mention being asked to speak. "
    "If nothing natural comes to mind, reply PASS. Reply with the line only.")


# ================================================================================================ the pair
class Companions:
    """Who is active, the personas, banter (asides), quiet mode, mood and the chatter schedule."""

    def __init__(self, app, state_path: Path | None = None, clock=time.time, rng=None, persist=False):
        self.app = app
        self.clock = clock
        self.rng = rng or random.Random()
        self.state_path = Path(state_path) if state_path else None
        self.persist = persist
        self.lock = threading.RLock()
        self.mood = Mood(clock=clock)
        self.chatter = Chatter(self.rng)
        self.listeners: list = []           # fn() after active / quiet / settings changes
        self.turns = 0
        self.last_aside_turn = -10 ** 6
        self._turn_asides = 0
        self._turn_lead = MEROPE
        self.unprompted: list[tuple[float, str, str]] = []   # (at, key, text): chatter and app.speak lines by name
        self.quiet_until = 0.0
        self.stop = threading.Event()
        self._load()
        self.mood.listeners.append(self._changed)

    # ---- config
    @property
    def cfg(self) -> dict:
        c = self.app.cfg.get("companions")
        if not isinstance(c, dict):
            c = {}
            try:
                self.app.cfg["companions"] = c
            except TypeError:
                pass
        return c

    def get(self, key):
        v = self.cfg.get(key)
        return DEFAULTS[key] if v is None else v

    def set(self, key, value):
        self.cfg[key] = value
        self._save_cfg()
        self._changed()

    def _save_cfg(self):
        if self.persist:
            try:
                self.app.save_config()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    # ---- personas
    def persona(self, key: str) -> dict:
        key = key if key in KEYS else MEROPE
        p = dict(BASE[key])
        if key == ATLAS:
            # his own settings (companions.atlas = {name?, voice?, speed?}); he is no longer the code agent
            e = (self.app.cfg.get("companions") or {}).get("atlas") or {}
            e = e if isinstance(e, dict) else {}
            p["name"] = str(e.get("name") or p["name"])[:24]
            p["voice"] = str(e.get("voice") or "am_michael")
            p["color"] = ATLAS_COLOR
            try:
                p["speed"] = float(e["speed"]) if e.get("speed") is not None else ATLAS_SPEED
            except (TypeError, ValueError):
                p["speed"] = ATLAS_SPEED
        else:
            p["voice"] = None   # the Speaker's default voice (Settings > Voice)
            p["speed"] = None
        return p

    def personas(self) -> list[dict]:
        return [self.persona(k) for k in KEYS]

    def name(self, key) -> str:
        return self.persona(key)["name"] if key in KEYS else ("Both" if key == BOTH else "Merope")

    def aliases(self) -> dict:
        out = {k: list(v) for k, v in ALIASES.items()}
        for k in KEYS:
            n = self.persona(k)["name"].lower()
            if n not in out[k]:
                out[k].insert(0, n)
        return out

    def key_for(self, name: str) -> str | None:
        n = str(name or "").strip().lower().strip(":()[]*")
        for k, names in self.aliases().items():
            if n in names or n == k:
                return k
        return None

    # ---- who is talking
    @property
    def active(self) -> str:
        a = self.cfg.get("active")
        return a if a in MODES else MEROPE

    def lead(self, mode=None) -> str:
        m = mode or self.active
        return m if m in KEYS else MEROPE

    def other(self, key=None) -> str:
        return ATLAS if (key or self.lead()) == MEROPE else MEROPE

    def set_active(self, mode: str, source="ui") -> bool:
        if mode not in MODES:
            return False
        if mode == self.active:
            return False
        self.cfg["active"] = mode
        self._save_cfg()
        print(f"[companions] talking to {mode} ({source})", flush=True)
        self.notify_overlay()
        self._changed()
        return True

    # ---- small API for wake words (builder X): names(), switch(key), active; bus event "companion"
    def names(self) -> list[tuple[str, str]]:
        """[(key, display name)] of both companions (Atlas's name follows a rename in Settings > Agents)."""
        return [(k, self.persona(k)["name"]) for k in KEYS]

    def switch(self, key: str) -> bool:
        """Talk to key ("merope", "atlas" or "both"); a name works too. True when it changed."""
        k = key if key in MODES else (self.key_for(key) or "")
        return self.set_active(k, "wake") if k else False

    def notify_overlay(self):
        """The notch shows who is active (fx op "companion"; builder I's island: bus event "companion")."""
        p = self.persona(self.lead())
        label = "Merope & " + self.persona(ATLAS)["name"] if self.active == BOTH else p["name"]
        try:
            self.app.fx.send(op="companion", key=self.active, name=label, color=p["color"])
        except Exception:  # noqa: BLE001
            pass
        try:
            self.app.emit("companion", key=self.active, name=label, color=p["color"])
        except Exception:  # noqa: BLE001
            pass

    # ---- quiet mode
    def quiet(self) -> bool:
        return self.quiet_until > self.clock()

    def quiet_text(self) -> str:
        return f"Quiet until {fmt_time(self.quiet_until, self.clock())}" if self.quiet() else ""

    def be_quiet(self, minutes: float | None = None, until: float | None = None) -> float:
        now = self.clock()
        if until is None:
            until = now + max(1.0, float(minutes if minutes is not None else QUIET_DEFAULT_MIN)) * 60
        self.quiet_until = min(float(until), now + QUIET_MAX_H * 3600)
        self._save_state()
        self._changed()
        return self.quiet_until

    def talk_again(self):
        self.quiet_until = 0.0
        self._save_state()
        self._changed()

    def quiet_reason(self) -> str | None:
        """For proactive.quiet_reason: "user_quiet" while the user asked for quiet."""
        return "user_quiet" if self.quiet() else None

    # ---- banter
    def banter(self) -> str:
        b = self.get("banter")
        return b if b in GAP else "low"

    def mood_now(self) -> str:
        return self.mood.current() if self.get("mood_adapt") else "neutral"

    def aside_allowed(self) -> bool:
        if self.active == BOTH:
            return True
        if self.banter() == "off" or self.quiet() or self.mood_now() in HEAVY_MOODS:
            return False
        return self.turns - self.last_aside_turn >= GAP[self.banter()]

    # ---- a turn
    def begin_turn(self, text: str) -> dict:
        """Called once per user turn before the model: voice switching, quiet phrases, text mood cues.
        Returns {"lead": key, "notes": [lines for this turn's prompt]}."""
        notes = []
        with self.lock:
            now = self.clock()
            q = parse_quiet(text, dt.datetime.fromtimestamp(now))
            if q and q[0] == "quiet":
                self.be_quiet(until=q[1])
                notes.append(f"The user asked for quiet until {fmt_time(self.quiet_until, now)}: done (no tool "
                             f"needed). Acknowledge in a few words.")
            elif q and q[0] == "talk":
                was = self.quiet()
                self.talk_again()
                if was:
                    notes.append("The user said you may talk again: done. Acknowledge briefly.")
            target = parse_address(text, self.aliases())
            if target and self.set_active(target, "voice"):
                if target == BOTH:
                    notes.append("The user just asked to talk to both of you.")
                else:
                    notes.append(f"The user just turned to {self.name(target)}.")
            mi = infer_mood(text)
            if mi:
                self.mood.update("text", *mi)
            self.turns += 1
            self._turn_asides = 0
            self._turn_lead = self.lead()
            return {"lead": self._turn_lead, "notes": notes}

    def first_line(self, key=None) -> str | None:
        """The system prompt's first line for the lead (None: the protocol's own, Merope's)."""
        p = self.persona(key or self.lead())
        return p["first"].format(name=p["name"]) if p.get("first") else None

    def prompt_parts(self, notes=()) -> tuple[str, str]:
        """(stable, right_now): the persona lines that stay the same turn after turn (system prompt) and the ones
        that change (mood, aside, quiet, this turn's notes), which go with the turn's message."""
        lead = self._turn_lead if self.turns else self.lead()
        p, o = self.persona(lead), self.persona(self.other(lead))
        stable = [p["prompt"] + " " + STYLE_LINE, OTHER_LINE[lead].format(name=o["name"]) + " " + TAGS_LINE[lead],
                  MOOD_REPORT]
        full = self.prompt_block(notes).split("\n")
        now = [ln for ln in full if ln not in stable]
        return "\n".join(stable), "\n".join(now)

    def prompt_block(self, notes=()) -> str:
        """The compact persona block added to every turn's system prompt."""
        lead = self._turn_lead if self.turns else self.lead()
        p, o = self.persona(lead), self.persona(self.other(lead))
        lines = [p["prompt"] + " " + STYLE_LINE, OTHER_LINE[lead].format(name=o["name"]) + " " + TAGS_LINE[lead]]
        mood = self.mood_now()
        if self.active == BOTH:
            lines.append(f"The user is talking to both of you: you answer in SAY lines and {o['name']} adds his or "
                         f"her own take in 1-2 lines ASIDE {o['name']}: <line>.")
        elif self._family_silent():
            pass            # 'Family chime-ins' ON: no chiming in and no asides unless the user spawns them
        elif self._family_chimes_in():
            lines.append(f"{o['name']} and the sisters are in this chat and chime in often with their own "
                         f"SAY <Name>: lines (see the family rules).")
        elif self.aside_allowed():
            lines.append(f"{o['name']} may add ONE short line ASIDE {o['name']}: <line> only when it adds something "
                         f"or is genuinely funny. Usually none.")
        if self.quiet():
            lines.append(f"Quiet mode is on ({self.quiet_text().lower()}): keep to what was asked.")
        if mood in MOOD_LINES and self.get("mood_adapt"):
            lines.append(MOOD_LINES[mood])
        recent = self.recent_unprompted()
        if recent:
            lines.append("Said earlier without being asked: " + " ".join(f"{n}: {t}" for n, t in recent))
        lines.extend(notes or ())
        lines.append(MOOD_REPORT)
        return "\n".join(lines)

    def _family_silent(self) -> bool:
        """Settings > Family > 'Family chime-ins' is ON (soul.silent_family): Atlas and the sisters speak only when
        the user spawns them (start_job, family_talk, talk_to) or talks to both."""
        soul = getattr(getattr(self, "app", None), "soul", None)
        try:
            return soul is not None and bool(soul.cfg.get("silent_family"))
        except Exception:  # noqa: BLE001
            return False

    def _family_chimes_in(self) -> bool:
        """merope/soul is running with crosstalk on: the family's own rules decide who chimes in (not 'usually none')."""
        soul = getattr(getattr(self, "app", None), "soul", None)
        if soul is None or self.quiet():
            return False
        try:
            return str(soul.cfg.get("crosstalk", "often")) != "off" and bool(soul.cfg.get("enabled", True))
        except Exception:  # noqa: BLE001
            return False

    def accept_aside(self, who: str) -> str | None:
        """An ASIDE line from the model: the companion key when it may be spoken, else None (dropped)."""
        key = self.key_for(who)
        with self.lock:
            if key is None or key == self._turn_lead:
                return None
            if self.active != BOTH and self._family_silent():
                return None
            if self.active == BOTH:
                if self._turn_asides >= 2:
                    return None
            elif self._turn_asides >= 1 or not self.aside_allowed():
                return None
            self._turn_asides += 1
            self.last_aside_turn = self.turns
            return key

    def split_tagged(self, line: str):
        """A SAY line that starts with a companion's name ("Atlas: ..."): (key, rest). Else (None, line)."""
        m = re.match(r"^\s*\(?([A-Za-z']{3,24})\)?\s*:\s*(.+)$", line or "")
        if m:
            key = self.key_for(m.group(1))
            if key:
                return key, m.group(2).strip()
        return None, line

    def tag(self, key: str, text: str) -> str:
        """History content for a reply by key (Merope's stay untagged)."""
        return text if key == MEROPE or not text else f"{self.name(key)}: {text}"

    def history_text(self, lead: str, lines: list[str], asides: list[tuple[str, str]]) -> str:
        main = " ".join(lines)
        if not asides:
            return self.tag(lead, main)
        parts = [f"{self.name(lead)}: {main}"] if main else []
        parts += [f"{self.name(k)} (aside): {t}" for k, t in asides]
        return " ".join(parts)

    def note_unprompted(self, key: str, text: str):
        with self.lock:
            now = self.clock()
            self.unprompted = [u for u in self.unprompted if now - u[0] < UNPROMPTED_KEEP_S][-2:]
            self.unprompted.append((now, key, str(text)[:160]))

    def recent_unprompted(self):
        now = self.clock()
        return [(self.name(k), t) for at, k, t in self.unprompted if now - at < UNPROMPTED_KEEP_S][-2:]

    # ---- chatter
    def chatter_check(self, now=None, idle_s=None, quiet_reason=None, local=None) -> str:
        now = self.clock() if now is None else now
        app = self.app
        if idle_s is None:
            try:
                from . import winutil
                idle_s = winutil.idle_seconds()
            except Exception:  # noqa: BLE001
                idle_s = 1e9
        busy = False
        try:
            busy = not app.is_idle()
        except Exception:  # noqa: BLE001
            pass
        quiet = self.quiet_reason() or quiet_reason
        return self.chatter.check(
            now, enabled=bool(self.get("chatter")), every=self.get("chatter_every"), idle_s=idle_s,
            since_turn_s=now - float(getattr(app, "last_activity", 0) or 0), quiet=quiet,
            hours=tuple(self.get("chatter_hours")), local=local, mood=self.mood_now(), busy=busy)

    def chatter_speaker(self) -> str:
        if self.active == BOTH:
            return self.rng.choice(KEYS)
        return self.lead() if self.rng.random() < 0.7 else self.other()

    def chatter_prompt(self, key: str, local: dt.datetime | None = None) -> tuple[str, str]:
        p = self.persona(key)
        first = p["first"].format(name=p["name"]) if p.get("first") else \
            "You are Merope, a voice companion who lives on the user's screen as a small star."
        system = CHATTER_SYSTEM.format(first=first, persona=p["prompt"], style=STYLE_LINE)
        local = local or dt.datetime.fromtimestamp(self.clock())
        lines = [f"Now: {local.strftime('%A %H:%M')}", f"User's mood: {self.mood_now()}"]
        app = self.app
        learner = getattr(app, "learner", None)
        try:
            prof = learner.profile_text() if learner is not None else ""
        except Exception:  # noqa: BLE001
            prof = ""
        if prof:
            lines.append("About the user: " + prof[:600])
        try:
            from .proactive import chat_titles, memory_texts
            mems = memory_texts(app, 6)
            if mems and not prof:
                lines += ["What you know:"] + [f"- {m}" for m in mems]
            titles = chat_titles(getattr(app, "chat_dir", None), 5) if getattr(app, "chat_dir", None) else []
            if titles:
                lines += ["Recent topics:"] + [f"- {t}" for t in titles]
        except Exception:  # noqa: BLE001
            pass
        hist = list(getattr(app, "history", []) or [])[-4:]
        if hist:
            lines.append("Last exchange: " + " | ".join(str(h.get("content", ""))[:140] for h in hist))
        recent = self.recent_unprompted()
        if recent:
            lines.append("Already said earlier: " + " ".join(f"{n}: {t}" for n, t in recent))
        return system, "\n".join(lines)

    def chatter_line(self, key: str) -> str:
        """One generated line for key, or "" (PASS / no model / error)."""
        system, prompt = self.chatter_prompt(key)
        try:
            try:
                reply = self.app.complete(system, prompt, max_chars=600)
            except TypeError:
                reply = self.app.complete(system, prompt)
        except Exception as e:  # noqa: BLE001
            print(f"[companions] chatter: {type(e).__name__}: {e}", flush=True)
            return ""
        text = ""
        for line in str(reply or "").splitlines():
            line = re.sub(r"^\s*(?:SAY\s*:|[-*]\s+)", "", line, flags=re.I).strip()
            k, rest = self.split_tagged(line)
            line = rest if k else line
            if line:
                text = line
                break
        text = calm(re.sub(r"[*_#>`]+", "", text))
        if not text or text.upper().startswith("PASS") or len(text) < 4:
            return ""
        return text[:240]

    def chatter_tick(self, local=None) -> bool:
        """One scheduler step (the runner thread calls it). True when someone spoke."""
        try:
            from .proactive import quiet_reason
            qr = quiet_reason(self.app)
        except Exception:  # noqa: BLE001
            qr = None
        verdict = self.chatter_check(quiet_reason=qr, local=local)
        if verdict != "go":
            return False
        now = self.clock()
        self.chatter.schedule(now, self.get("chatter_every"))
        key = self.chatter_speaker()
        text = self.chatter_line(key)
        if not text:
            return False
        # the model took a moment: re-check that the user didn't start talking meanwhile
        try:
            if not self.app.is_idle() or self.quiet():
                return False
        except Exception:  # noqa: BLE001
            pass
        print(f"[companions] chatter ({key}): {text}", flush=True)
        self.app.speak(text, who=key)
        return True

    def run(self, tick_s=20):
        while not self.stop.wait(tick_s):
            try:
                self.chatter_tick()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    # ---- state
    def _load(self):
        if not self.state_path:
            return
        try:
            d = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.quiet_until = float(d.get("quiet_until") or 0)
        except (OSError, ValueError, TypeError):
            pass

    def _save_state(self):
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps({"quiet_until": self.quiet_until}), encoding="utf-8")
        except OSError:
            traceback.print_exc()

    def _changed(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                traceback.print_exc()


# ================================================================================================ app glue
def ensure(app) -> Companions:
    """app.companions (created in memory when missing: tests, previews) and app.mood."""
    c = getattr(app, "companions", None)
    if c is None:
        c = Companions(app)
        try:
            app.companions = c
            app.mood = c.mood
        except AttributeError:
            pass
    return c


def register_ui(app):
    """Settings > Companions (merope/ui/qml/settings/Companions.qml). Called by merope/ui/chat.install (every app,
    previews too) and again by setup(); idempotent. Placed under Voice once the core settings pages exist."""
    def factory(a):
        from .ui.companions_backend import CompanionsBackend
        return CompanionsBackend(a)
    sub = "Merope and her brother Atlas: who you talk to, banter and quiet time"

    def add():
        try:
            ids = app.pages.ids("settings")
            app.pages.add_settings_page("companions", "Companions", sub, "Companions.qml", None, factory,
                                        "voice" if "voice" in ids else None, "person")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    pages = getattr(app, "pages", None)
    if pages is None:
        return
    if "companions" not in pages.ids("settings"):
        add()
    try:
        app.ui(add)   # after create_shell registered Voice (and before the event loop shows anything)
    except Exception:  # noqa: BLE001
        pass


def setup(app):
    """Plugin: persistence, the be_quiet / talk_to tools and the chatter thread."""
    from .config import ROOT
    from .tools import Tool
    c = getattr(app, "companions", None)
    if c is None:
        c = Companions(app, ROOT / "data" / "companions.json", persist=True)
        app.companions = c
        app.mood = c.mood
    else:
        c.persist = True
        c.state_path = ROOT / "data" / "companions.json"
        c._load()
    app.cfg.setdefault("companions", {})

    def be_quiet(args, ctx):
        try:
            minutes = float(args.get("minutes", QUIET_DEFAULT_MIN))
        except (TypeError, ValueError):
            minutes = QUIET_DEFAULT_MIN
        if minutes <= 0:
            c.talk_again()
            return "quiet mode off: you may talk again"
        c.be_quiet(minutes)
        return f"quiet until {fmt_time(c.quiet_until, c.clock())}: no chatter or asides"

    def talk_to(args, ctx):
        who = str(args.get("who") or "").lower()
        key = BOTH if who in ("both", "both of you") else (c.key_for(who) or "")
        if not key:
            return "unknown: use merope, atlas or both"
        c.set_active(key, "tool")
        return f"from the next turn the user talks to {c.name(key)}"

    app.tools.register(Tool("be_quiet", "stop unprompted chatter and asides for a while (0 = talk again)",
                            '{"minutes": int}', "safe", be_quiet))
    app.tools.register(Tool("talk_to", "switch who answers the user", '{"who": "merope|atlas|both"}', "safe",
                            talk_to))
    register_ui(app)
    c.notify_overlay()
    threading.Thread(target=c.run, daemon=True, name="companions").start()


def shutdown(app):
    c = getattr(app, "companions", None)
    if c is not None:
        c.stop.set()
