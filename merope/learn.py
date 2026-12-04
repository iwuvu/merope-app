"""Learning about the user: background fact extraction, answer style, profile, recent companion context.

Set up by merope/memory.py (not a plugin of its own). Re-creates HeyClicky's behaviour with Merope's own code
(findings/8-memory-learning.md):

- Proactive learning: after finished turns (bus event chat kind "end"), debounced (every EVERY_TURNS exchanges, or
  EVERY_S seconds after the last pass when at least one is waiting; never closer than MIN_GAP_S), and only when a
  model is configured and config memory.auto_learn is on (default), one background app.complete pass reads the new
  exchanges and returns durable facts {text, category, confidence, sensitive, explicit, updates}. Facts are
  filtered (confidence, secrets never, sensitive categories only with memory.learn_sensitive or when the user asked
  to remember), deduped/merged into the MemoryStore as source "learned" (a "told" memory stays "told"), and listed
  in a small "recently learned" feed with undo.
- Answer style (HeyClicky 1.1.5 "answers adapt and remember style"): explicit feedback ("from now on keep it short",
  "don't use bullet points", "talk slower") sets a style rule at once; a bare one-off ("shorter") counts, and two
  within STYLE_WINDOW_S turn it on ("noticed"). data/style.json; one prompt line via app.add_prompt_extra.
- Profile: name, place, role, projects, preferences (<= PROFILE_CHARS) built from memories by category; fields the
  user edits on the Memory page win. With the two-tier layout (tiers = memory_profile.MemoryTiers) the stored profile
  (<= memory_profile.PROFILE_CAP, in the system prompt) replaces this, and the log is recalled by
  MemoryTiers.recall_block in front of the message, so context() adds only recent context and the interview.
- Recent companion context (HeyClicky's RECENT_COMPANION_CONTEXT): the last RECENT_N exchanges from earlier
  sessions (not those already in app.history), summarised.
- Agent notes: data/jobs/learned.json lines appear as memories with source "agent" (forgotten ones stay forgotten).
- Interview: four quick questions (typed on the Memory page, or spoken: Merope asks, the next turn is the answer).

State: data/style.json (style), data/learn.json (recent exchanges, recently-learned feed, profile edits, forgotten
agent notes). Per-turn context = profile + relevant memories + recent context, at most CONTEXT_TOTAL chars.
Threads: chat events arrive on any thread; the extraction pass runs on its own daemon thread; state is guarded by
self.lock. listeners (fn()) are told after every change (the Memory page hops to the GUI thread itself).
"""
import json
import re
import threading
import time
import traceback
from pathlib import Path

from .memory import MAX_TEXT, similar, source_of
from .memory_profile import PROFILE_FIELDS, PROFILE_LABELS

# ---- debounce
EVERY_TURNS = 3
EVERY_S = 600
MIN_GAP_S = 60
MAX_EXCHANGES = 6          # per pass
MAX_FACTS = 5              # per pass
MIN_CONFIDENCE = 0.6
FEED_N = 6

# ---- context sizes
PROFILE_CHARS = 600
MEMORY_CHARS = 600
RECENT_CHARS = 420
CONTEXT_TOTAL = 1500
RECENT_N = 3
RECENT_KEEP = 12
RECENT_MAX_AGE_S = 3 * 86400

CATEGORIES = ("identity", "work", "project", "tool", "person", "preference", "routine", "interest", "place",
              "health", "finance", "other")
SENSITIVE_CATEGORIES = {"health", "finance"}

# Never learned automatically, whatever the settings: credentials and financial / government identifiers.
SECRET_RE = re.compile(
    r"pass(?:word|code|phrase)|\bpin\b(?:\s*(?:code|number))?\s*(?:is|:|=)|\bpwd\b|api[ _-]?key|secret key|"
    r"(?:access|auth|api|bearer|refresh) token|token (?:is|:|=)|"
    r"\b(?:\d[ -]?){13,19}\b|\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}\b|\b\d{3}-\d{2}-\d{4}\b|"
    r"social security|\bssn\b|routing number|account number|sort code|\biban\b|credit card|card number|\bcvv\b|"
    r"\b(?=[A-Za-z0-9_\-]{24,}\b)(?=\S*\d)(?=\S*[A-Za-z])[A-Za-z0-9_\-]+\b", re.I)
# Sensitive: only with memory.learn_sensitive, or when the user asked to remember it.
SENSITIVE_RE = re.compile(
    r"diagnos|medicat|prescri|therap|psychiatr|depress|anxiety|adhd|autis|bipolar|diabet|cancer|tumou?r|"
    r"pregnan|illness|disease|surgery|disorder|symptom|allerg|\bhiv\b|blood pressure|health|doctor|hospital|"
    r"salary|income|\bdebt|\bloan|mortgage|\bbank|credit score|net worth|savings|tax return|"
    r"religio|sexual orientation|\bgay\b|lesbian|transgender|political party|votes? for", re.I)
REMEMBER_RE = re.compile(r"\b(?:remember|don'?t forget|keep in mind|note that|make a note)\b", re.I)

EXTRACT_SYSTEM = """You read a few exchanges between a user and Merope, their desktop voice assistant, and pick out \
durable facts about the user worth remembering for weeks: who they are, their work and role, projects, tools and \
apps they use, people they mention (with the relation), places, preferences, recurring tasks, interests.
Rules:
- Only what the USER said or clearly implied about themselves. Ignore screen contents, one-off requests, \
what Merope said, guesses, and anything already in "Known memories" (unless it changes it).
- A one-off request is not a standing preference: "make this one shorter" is not "prefers short answers", unless \
they said always, from now on, in general or never.
- Write each fact in third person, short (max 120 characters), starting with a verb: "Works as a nurse in Leeds", \
"Uses Figma for UI work", "Has a daughter called Mia".
- category: one of identity, work, project, tool, person, preference, routine, interest, place, health, finance, other.
- confidence 0..1: how sure you are this is true and lasting.
- sensitive: true for health, money, religion, sexuality, politics, or anything private.
- explicit: true only if the user asked to remember it.
- updates: the id of a known memory this fact corrects or extends, else null.
- Never output passwords, codes, keys, card or account numbers.
Reply with JSON only: {"facts": [{"text": "...", "category": "...", "confidence": 0.9, "sensitive": false, \
"explicit": false, "updates": null}]}. Reply {"facts": []} when there is nothing durable."""

# ---- answer style
STYLE_WINDOW_S = 14 * 86400
STYLE_WEAK_WORDS = 12      # a bare cue counts only in a short message ("shorter please")
PERSIST_RE = re.compile(
    r"\b(?:always|from now on|in general|generally|every time|going forward|in future|in the future|stop|never|"
    r"don'?t|do not|i (?:prefer|like it when|want you|need you|'d like you|would like you)|please be|"
    r"your (?:answers?|replies|responses)|you (?:talk|speak|are|'re) (?:too|so)|you always|keep your)\b", re.I)
_CUES = [  # (dimension, value, regex); per dimension the first match wins, so the narrower cue comes first
    ("length", "detailed", r"more detail|in (?:more )?detail|go deeper|elaborate|longer (?:answers|replies)|"
                           r"too short|explain more|in more depth|more thorough|fuller answers|detailed answers"),
    ("length", "short", r"shorter|too long|too wordy|wordy|be (?:more )?(?:brief|concise)|keep it (?:short|brief)|"
                        r"less detail|rambl|get to the point|tl;? ?dr|short answers|brief answers|briefer|"
                        r"talk (?:too )?much|short and (?:quick|sweet|simple)|quick answers|just the answer"),
    ("format", "no_lists", r"(?:no|without|stop using|don'?t use|do not use|fewer|less|not in|avoid) "
                           r"(?:the )?(?:bullet(?: points?)?|bullets|lists|numbered lists|list form)"),
    ("format", "lists", r"use (?:bullet points|bullets|a list|lists)|as a list|in bullets|bullet points please"),
    ("pace", "slower", r"(?:talk|speak|go|read) (?:a (?:bit|little) |more )?slow(?:er|ly)|too fast|slow down"),
    ("pace", "faster", r"(?:talk|speak|go|read) (?:a (?:bit|little) |more )?(?:faster|quicker)|too slow|speed up"),
    ("tone", "formal", r"more (?:formal|professional)|less casual|too casual"),
    ("tone", "casual", r"more casual|less formal|too formal|(?:be|sound) (?:more )?(?:casual|relaxed|chill)|"
                       r"don'?t be so formal"),
    ("jargon", "technical", r"more technical|technical details|get technical|skip the basics"),
    ("jargon", "simple", r"simpler|plain (?:english|language|words)|less technical|too technical|"
                         r"like i'?m (?:five|5|a beginner)|no jargon|without jargon"),
    ("filler", "no_filler", r"(?:skip|no|stop|without|cut) (?:the )?(?:pleasantries|small talk|filler|preamble|intro)|"
                            r"(?:stop|don'?t|quit) (?:apologi[sz]ing|saying sorry)|stop saying (?:great|good) question|"
                            r"no need to apologi[sz]e"),
]
STYLE_CUES = [(d, v, re.compile(r"\b(?:" + rx + r")", re.I)) for d, v, rx in _CUES]
STYLE_LABELS = {
    ("length", "short"): ("Short answers", "keep answers short and to the point"),
    ("length", "detailed"): ("More detail", "give fuller, more detailed answers"),
    ("format", "no_lists"): ("No bullet points", "no bullet points or lists"),
    ("format", "lists"): ("Lists welcome", "use short lists when they help"),
    ("pace", "slower"): ("Speak slower", "short sentences, unhurried pace"),
    ("pace", "faster"): ("Speak faster", "brisk, compact sentences"),
    ("tone", "formal"): ("Formal tone", "a formal, professional tone"),
    ("tone", "casual"): ("Casual tone", "a relaxed, casual tone"),
    ("jargon", "simple"): ("Plain language", "plain words, no jargon"),
    ("jargon", "technical"): ("Technical detail", "technical detail is welcome"),
    ("filler", "no_filler"): ("No filler", "no pleasantries, apologies or filler"),
}
STYLE_DIMS = ("length", "format", "pace", "tone", "jargon", "filler")

# ---- interview (HeyClicky onboarding: "Four quick questions about you")
INTERVIEW = [
    {"key": "name", "q": "What should I call you?", "hint": "A first name or nickname",
     "memory": "Wants to be called {a}", "category": "identity"},
    {"key": "role", "q": "What do you do?", "hint": "Your job, studies or what fills your days",
     "memory": "Does: {a}", "category": "work"},
    {"key": "projects", "q": "What are you working on or learning right now?", "hint": "A project, a course, a goal",
     "memory": "Currently working on: {a}", "category": "project"},
    {"key": "preferences", "q": "How do you like answers: short and quick, or detailed?",
     "hint": "Anything about how I should talk to you", "memory": "Answer preference: {a}", "category": "preference"},
]
NAME_RE = re.compile(r"(?i:(?:first )?name is|(?:is |be )?called|goes by|call (?:me|them|him|her))"
                     r"\s+([A-Z][\w'-]{1,24}(?: [A-Z][\w'-]{1,24})?)")
NAME_STRICT_RE = re.compile(r"(?i:name is|goes by|call me|wants to be called)\s+([A-Z][\w'-]{1,24}(?: [A-Z][\w'-]{1,24})?)")
PERSON_RE = re.compile(r"\b(?:partner|wife|husband|son|daughter|mother|father|mum|mom|dad|brother|sister|friend|"
                       r"boss|colleague|cat|dog)\b", re.I)


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: max(n - 1, 0)].rstrip() + "…"


def _words(text: str) -> int:
    return len(str(text or "").split())


# ================================================================================================ parsing / filters
def parse_facts(raw: str) -> list[dict]:
    """The extraction reply -> clean fact dicts. Tolerates code fences, prose around the JSON, a bare list,
    "memories" instead of "facts", strings instead of objects, and bad fields."""
    if not raw:
        return []
    txt = re.sub(r"```(?:json)?", "", str(raw), flags=re.I).strip()
    data = None
    pairs = sorted((("{", "}"), ("[", "]")), key=lambda oc: (txt.find(oc[0]) < 0, txt.find(oc[0])))
    for opener, closer in pairs:
        a, b = txt.find(opener), txt.rfind(closer)
        if a >= 0 and b > a:
            try:
                data = json.loads(txt[a:b + 1])
                break
            except ValueError:
                continue
    if isinstance(data, dict):
        data = data.get("facts", data.get("memories", []))
    if not isinstance(data, list):
        return []
    out = []
    for f in data:
        if isinstance(f, str):
            f = {"text": f}
        if not isinstance(f, dict):
            continue
        text = " ".join(str(f.get("text") or f.get("fact") or "").split()).rstrip(".")
        if not (4 <= len(text) <= 200):
            continue
        cat = str(f.get("category") or "other").strip().lower()
        try:
            conf = float(f.get("confidence", 0.7))
        except (TypeError, ValueError):
            conf = 0.5
        upd = f.get("updates")
        out.append({"text": text, "category": cat if cat in CATEGORIES else "other",
                    "confidence": max(0.0, min(conf, 1.0)), "sensitive": bool(f.get("sensitive")),
                    "explicit": bool(f.get("explicit")),
                    "updates": str(upd).strip() if isinstance(upd, (str, int)) and str(upd).strip() else None})
    return out


def is_secret(text: str) -> bool:
    return bool(SECRET_RE.search(str(text or "")))


def is_sensitive(fact: dict) -> bool:
    return bool(fact.get("sensitive")) or fact.get("category") in SENSITIVE_CATEGORIES or \
        bool(SENSITIVE_RE.search(fact.get("text", "")))


def screen_facts(facts: list[dict], user_texts: list[str], learn_sensitive: bool = False) -> tuple[list, list]:
    """(kept, dropped [(fact, reason)]). Secrets never pass; sensitive facts need learn_sensitive or a user who
    asked to remember (a "remember ..." in what they said); low confidence is dropped."""
    asked = any(REMEMBER_RE.search(t or "") for t in user_texts)
    kept, dropped = [], []
    for f in facts:
        told = f["explicit"] and asked
        if is_secret(f["text"]):
            dropped.append((f, "secret"))
        elif f["confidence"] < MIN_CONFIDENCE and not told:
            dropped.append((f, "unsure"))
        elif is_sensitive(f) and not learn_sensitive and not told:
            dropped.append((f, "sensitive"))
        else:
            kept.append(f)
    return kept[:MAX_FACTS], dropped


# ================================================================================================ style
def detect_style(text: str) -> list[tuple[str, str, bool]]:
    """Style feedback in one user message -> [(dimension, value, explicit)]. explicit = phrased as a lasting
    preference ("from now on", "don't use", "your answers are too long"); else a one-off cue, which only counts
    in a short message (so "write a shorter version of this long email" is not feedback about Merope)."""
    text = str(text or "")
    if not text.strip():
        return []
    explicit = bool(PERSIST_RE.search(text))
    if not explicit and _words(text) > STYLE_WEAK_WORDS:
        return []
    out, seen = [], set()
    for dim, val, rx in STYLE_CUES:
        if dim not in seen and rx.search(text):
            seen.add(dim)
            out.append((dim, val, explicit))
    return out


class StyleProfile:
    """data/style.json = {"rules": {dim: {"value", "origin" said|noticed, "at"}}, "cues": {"dim:value": [ts..]}}"""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self.rules: dict = {}
        self.cues: dict = {}
        self.load()

    def load(self):
        if not self.path:
            return
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.rules = {k: v for k, v in (d.get("rules") or {}).items()
                          if k in STYLE_DIMS and isinstance(v, dict) and (k, v.get("value")) in STYLE_LABELS}
            self.cues = {k: [float(t) for t in v] for k, v in (d.get("cues") or {}).items() if isinstance(v, list)}
        except (OSError, ValueError, TypeError, AttributeError):
            self.rules, self.cues = {}, {}

    def save(self):
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"rules": self.rules, "cues": self.cues}, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            traceback.print_exc()

    def observe(self, text: str, now: float | None = None) -> list[tuple[str, str, str]]:
        """Feed one user message. Returns the rules that changed [(dim, value, origin)]."""
        now = now or time.time()
        found = detect_style(text)
        changed = []
        for dim, val, explicit in found:
            cur = self.rules.get(dim)
            key = f"{dim}:{val}"
            for k in [k for k in self.cues if k.startswith(dim + ":") and k != key]:
                del self.cues[k]  # an opposite cue resets the count
            if explicit:
                self.cues.pop(key, None)
                if not cur or cur.get("value") != val or cur.get("origin") != "said":
                    self.rules[dim] = {"value": val, "origin": "said", "at": now}
                    changed.append((dim, val, "said"))
                continue
            if cur and cur.get("value") == val:
                continue
            ts = [t for t in self.cues.get(key, []) if now - t <= STYLE_WINDOW_S] + [now]
            self.cues[key] = ts[-5:]
            if len(ts) >= 2:
                self.rules[dim] = {"value": val, "origin": "noticed", "at": now}
                self.cues.pop(key, None)
                changed.append((dim, val, "noticed"))
        if found:
            self.save()
        return changed

    def set_rule(self, dim: str, value: str, origin: str = "said"):
        if (dim, value) in STYLE_LABELS:
            self.rules[dim] = {"value": value, "origin": origin, "at": time.time()}
            self.save()

    def remove(self, dim: str) -> bool:
        hit = self.rules.pop(dim, None) is not None
        for k in [k for k in self.cues if k.startswith(dim + ":")]:
            del self.cues[k]
        self.save()
        return hit

    def reset(self):
        self.rules, self.cues = {}, {}
        self.save()

    def chips(self) -> list[dict]:
        out = []
        for dim in STYLE_DIMS:
            r = self.rules.get(dim)
            if r:
                out.append({"dim": dim, "value": r["value"], "label": STYLE_LABELS[(dim, r["value"])][0],
                            "origin": r.get("origin", "said")})
        return out

    def prompt_line(self) -> str:
        parts = [STYLE_LABELS[(d, self.rules[d]["value"])][1] for d in STYLE_DIMS if d in self.rules]
        return ("Answer style the user asked for: " + "; ".join(parts) + ".") if parts else ""


# ================================================================================================ profile
def auto_profile(items: list[dict]) -> tuple[dict, list[str]]:
    """Profile fields from memories by category (told first, then newest) -> ({field: text}, ids used)."""
    fields = {k: [] for k in PROFILE_FIELDS}
    used = []
    ordered = sorted(items, key=lambda m: (source_of(m) != "told", -float(m.get("created") or 0)))
    for m in ordered:
        if source_of(m) == "agent":
            continue
        cat, text = m.get("category"), m.get("text", "")
        name = (NAME_RE if cat == "identity" else NAME_STRICT_RE).search(text)
        if name and cat in ("identity", "other", None, "") and not PERSON_RE.search(text):
            if not fields["name"]:
                fields["name"].append(name.group(1))
            used.append(m["id"])
            continue
        field = {"identity": "role", "work": "role", "project": "projects", "preference": "preferences",
                 "place": "place"}.get(cat)
        if field and len(fields[field]) < 3:
            fields[field].append(text.rstrip("."))
            used.append(m["id"])
    return {k: "; ".join(v) for k, v in fields.items()}, used


def profile_text(fields: dict, cap: int = PROFILE_CHARS) -> str:
    parts = [f"{PROFILE_LABELS[k]}: {_clip(fields[k], 170)}" for k in PROFILE_FIELDS
             if str(fields.get(k) or "").strip()]
    return _clip(" | ".join(parts), cap) if parts and cap > 0 else ""


def _ago(s: float) -> str:
    s = max(0, int(s))
    if s < 3600:
        return f"{max(1, s // 60)} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    return f"{s // 86400} d ago"


# ================================================================================================ the learner
class Learner:
    def __init__(self, app, store, data_dir: Path | None = None, clock=time.time, threaded: bool = True,
                 learned_path: Path | None = None, tiers=None):
        self.app = app
        self.store = store
        self.tiers = tiers
        self.data = Path(data_dir) if data_dir else None
        self.clock = clock
        self.threaded = threaded
        self.learned_path = Path(learned_path) if learned_path else (
            self.data / "jobs" / "learned.json" if self.data else None)
        self.lock = threading.RLock()
        self.listeners = []
        self.style = StyleProfile(self.data / "style.json" if self.data else None)
        self.turns: dict = {}           # turn id -> {"user", "source", "reply": [..]}
        self.pending: list[dict] = []   # exchanges since the last pass
        self.recent: list[dict] = []    # [{"at", "user", "reply"}] newest last (persisted)
        self.feed: list[dict] = []      # recently learned [{"id", "at", "prev": text|None, "text"}]
        self.profile_user: dict = {}    # fields the user typed (win over auto)
        self.agent_ignored: list[str] = []
        self.agent_mtime = None
        self.last_pass = clock()
        self.running = False
        self.passes = 0
        self.last_note = ""
        self._timer = None
        self.interview = {"active": False, "step": 0, "mode": "typed", "answers": {}}
        self._load()

    # ---- persistence
    def _state_path(self):
        return self.data / "learn.json" if self.data else None

    def _load(self):
        p = self._state_path()
        if not p:
            return
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(d, dict):
            return
        self.recent = [r for r in d.get("recent", []) if isinstance(r, dict) and r.get("user")][-RECENT_KEEP:]
        self.feed = [f for f in d.get("feed", []) if isinstance(f, dict) and f.get("id")][-FEED_N * 2:]
        self.profile_user = {k: str(v) for k, v in (d.get("profile") or {}).items() if k in PROFILE_FIELDS}
        self.agent_ignored = [str(x) for x in d.get("agent_ignored", [])][-200:]

    def _save(self):
        p = self._state_path()
        if p:
            with self.lock:
                d = {"recent": self.recent[-RECENT_KEEP:], "feed": self.feed[-FEED_N * 2:],
                     "profile": dict(self.profile_user), "agent_ignored": self.agent_ignored[-200:]}
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
                tmp.replace(p)
            except OSError:
                traceback.print_exc()
        self._notify()

    def _notify(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    # ---- settings (config memory.auto_learn, memory.learn_sensitive)
    def _cfg(self) -> dict:
        return (getattr(self.app, "cfg", None) or {}).get("memory", {}) or {}

    @property
    def auto_learn(self) -> bool:
        return bool(self._cfg().get("auto_learn", True))

    @property
    def learn_sensitive(self) -> bool:
        return bool(self._cfg().get("learn_sensitive", False))

    def can_learn(self) -> bool:
        return self.auto_learn and getattr(self.app, "provider", None) is not None and \
            callable(getattr(self.app, "complete", None))

    # ---- chat events (any thread)
    def on_chat(self, kind=None, **kw):
        try:
            turn = kw.get("turn")
            if kind == "user" and turn is not None:
                with self.lock:
                    self.turns[turn] = {"user": str(kw.get("text") or ""), "source": kw.get("source"), "reply": []}
                    while len(self.turns) > 20:
                        self.turns.pop(next(iter(self.turns)))
            elif kind == "say" and turn is not None:
                with self.lock:
                    t = self.turns.get(turn)
                    if t is not None:
                        t["reply"].append(str(kw.get("text") or ""))
            elif kind == "end":
                self.on_end(turn, bool(kw.get("cancelled")))
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def on_end(self, turn, cancelled=False):
        with self.lock:
            t = self.turns.pop(turn, None)
        if not t or not t["user"].strip():
            return
        now = self.clock()
        reply = " ".join(x for x in t["reply"] if x).strip()
        user = t["user"].strip()
        from_user = t.get("source") != "app"   # app.ask texts (buttons, proactive) are not the user's words
        if self.interview["active"] and self.interview["mode"] == "voice" and from_user:
            self.interview_answer(user)
        if from_user and self.style.observe(user, now):
            self._notify()
        if not reply and cancelled:
            return
        with self.lock:
            self.recent.append({"at": now, "user": _clip(user, 160), "reply": _clip(reply, 200)})
            self.recent = self.recent[-RECENT_KEEP:]
            if from_user:
                self.pending.append({"at": now, "user": _clip(user, 600), "reply": _clip(reply, 600)})
                self.pending = self.pending[-MAX_EXCHANGES * 2:]
        self._save()
        self.import_agent_notes()
        self.maybe_learn(now)

    # ---- debounce
    def due(self, now: float | None = None) -> bool:
        now = self.clock() if now is None else now
        with self.lock:
            n = len(self.pending)
            if not n or self.running or now - self.last_pass < MIN_GAP_S:
                return False
            return n >= EVERY_TURNS or now - self.last_pass >= EVERY_S

    def maybe_learn(self, now: float | None = None) -> bool:
        """Start a pass when one is due (and learning is on and a model is set up). True when one started."""
        if not self.can_learn():
            return False
        if not self.due(now):
            self._arm_timer()
            return False
        with self.lock:
            if self.running:
                return False
            self.running = True
        if self.threaded:
            threading.Thread(target=self._run_safe, daemon=True, name="merope-learn").start()
        else:
            self._run_safe()
        return True

    def _arm_timer(self):
        """Catch the "10 minutes after the last pass" case when no further turn comes."""
        if not self.threaded:
            return
        with self.lock:
            if self._timer is not None or not self.pending:
                return
            delay = max(5.0, EVERY_S - (self.clock() - self.last_pass)) + 1
            self._timer = threading.Timer(delay, self._timer_fired)
            self._timer.daemon = True
            self._timer.start()

    def _timer_fired(self):
        with self.lock:
            self._timer = None
        self.maybe_learn()

    def _run_safe(self):
        try:
            self.run_pass()
        except Exception as e:  # noqa: BLE001
            self.last_note = f"Learning pass failed: {e}"
            traceback.print_exc()
        finally:
            with self.lock:
                self.running = False
            self._notify()

    # ---- the pass
    def build_request(self, exchanges: list[dict]) -> str:
        with self.store.lock:
            known = sorted(self.store.items, key=lambda m: -float(m.get("created") or 0))[:30]
            known = [f"- ({m['id']}) {_clip(m['text'], 140)}" for m in known if source_of(m) != "agent"]
        conv = []
        for ex in exchanges[-MAX_EXCHANGES:]:
            conv.append("User: " + _clip(ex["user"], 500))
            if ex.get("reply"):
                conv.append("Merope: " + _clip(ex["reply"], 220))
        return ("Known memories:\n" + ("\n".join(known) if known else "(none)") +
                "\n\nConversation:\n" + "\n".join(conv))

    def run_pass(self) -> list[dict]:
        """One extraction pass over the pending exchanges. Returns the memories stored (new or merged)."""
        with self.lock:
            batch, self.pending = self.pending[-MAX_EXCHANGES:], []
            self.last_pass = self.clock()
            self.passes += 1
        if not batch:
            return []
        raw = self.app.complete(EXTRACT_SYSTEM, self.build_request(batch), max_chars=4000)
        kept, dropped = screen_facts(parse_facts(raw), [ex["user"] for ex in batch], self.learn_sensitive)
        stored = []
        for f in kept:
            if not self.auto_learn:   # paused while the call ran
                break
            got = self.store_fact(f)
            if got:
                stored.append(got)
        n = len(stored)
        self.last_note = (f"Learned {n} thing{'s' if n != 1 else ''}" if n else "Nothing new to learn") + \
            (f" · skipped {len(dropped)}" if dropped else "")
        print(f"[learn] {self.last_note}", flush=True)
        self._save()
        return stored

    def store_fact(self, f: dict) -> dict | None:
        now = self.clock()
        target = self.store.get(f["updates"]) if f.get("updates") else None
        if target is not None and source_of(target) != "agent":
            if similar(target["text"], f["text"]) and len(f["text"]) <= len(target["text"]):
                return None   # nothing new
            prev = target["text"]
            m = self.store.update(target["id"], text=f["text"], by="merope",
                                  category=target.get("category") or f["category"],
                                  confidence=round(max(float(target.get("confidence") or 0), f["confidence"]), 2))
            self._feed(m, prev, now)
            return m
        with self.store.lock:
            dup = next((m for m in self.store.items if similar(m["text"], f["text"])), None)
            prev = dup["text"] if dup else None
        if dup is not None and len(f["text"]) <= len(dup["text"]):
            return None   # already known in as many words
        m, created = self.store.add(f["text"][:MAX_TEXT], now=now, source="learned", category=f["category"],
                                    confidence=f["confidence"])
        self._feed(m, None if created else prev, now)
        return m

    def _feed(self, m, prev, now):
        with self.lock:
            self.feed = [x for x in self.feed if x["id"] != m["id"]]
            self.feed.append({"id": m["id"], "at": now, "prev": prev, "text": m["text"]})
            self.feed = self.feed[-FEED_N * 2:]

    def recently_learned(self) -> list[dict]:
        """Newest first; entries whose memory was since forgotten or edited drop out."""
        with self.lock:
            feed = list(self.feed)
        out = []
        for f in reversed(feed):
            m = self.store.get(f["id"])
            if m is not None and m["text"] == f["text"]:
                out.append({**f, "merged": f.get("prev") is not None})
            if len(out) >= FEED_N:
                break
        return out

    def undo(self, mid: str) -> bool:
        """Undo a recently learned memory: a new one is forgotten, a merged one gets its old wording back."""
        with self.lock:
            f = next((x for x in reversed(self.feed) if x["id"] == mid), None)
            if f is None:
                return False
            self.feed.remove(f)
        if self.store.get(mid) is not None:
            if f.get("prev"):
                self.store.update(mid, text=f["prev"])
            else:
                self.store.remove(mid)
        self._save()
        return True

    # ---- agent notes (data/jobs/learned.json -> memories, source "agent")
    def import_agent_notes(self, force=False) -> int:
        p = self.learned_path
        if not p:
            return 0
        try:
            mtime = p.stat().st_mtime
        except OSError:
            return 0
        if not force and mtime == self.agent_mtime:
            return 0
        self.agent_mtime = mtime
        try:
            lines = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        if not isinstance(lines, list):
            return 0
        with self.store.lock:
            texts = [m["text"] for m in self.store.items]
        with self.lock:
            ignored = list(self.agent_ignored)
        n = 0
        for ln in lines:
            ln = " ".join(str(ln or "").split())
            if len(ln) < 4 or is_secret(ln) or any(similar(ln, x) for x in ignored) or \
                    any(similar(ln, t) for t in texts):
                continue
            self.store.add(ln, source="agent", category="howto")
            texts.append(ln)
            n += 1
        return n

    def forgot(self, m: dict | None):
        """The user forgot a memory: an agent note must not come back on the next import."""
        if m and source_of(m) == "agent":
            with self.lock:
                self.agent_ignored.append(m["text"])
            self._save()

    # ---- profile
    def profile_fields(self) -> tuple[dict, dict, list]:
        """(effective fields, auto fields, memory ids the auto fields came from)."""
        with self.store.lock:
            items = [dict(m) for m in self.store.items]
        auto, used = auto_profile(items)
        if self.tiers is not None:
            stored = self.tiers.profile.snapshot()["fields"]
            return {k: stored.get(k, "") for k in PROFILE_FIELDS}, auto, used
        with self.lock:
            user = dict(self.profile_user)
        eff = {k: (user[k] if k in user else auto.get(k, "")) for k in PROFILE_FIELDS}
        return eff, auto, used

    def profile_text(self) -> str:
        """The compact profile (<= PROFILE_CHARS; the stored two-tier profile when there is one), also used by job,
        companion and watch prompts."""
        if self.tiers is not None:
            return self.tiers.profile.text()
        return profile_text(self.profile_fields()[0])

    def set_profile_field(self, key: str, value: str | None):
        """value None = back to automatic; "" = keep it empty. With the stored profile, None and "" clear it."""
        if key not in PROFILE_FIELDS:
            return
        if self.tiers is not None:
            self.tiers.profile.set_field(key, value or "", by="user")
            self._notify()
            return
        with self.lock:
            if value is None:
                self.profile_user.pop(key, None)
            else:
                self.profile_user[key] = _clip(value, 220)
        self._save()

    # ---- context for each turn
    def recent_context(self, cap: int = RECENT_CHARS) -> str | None:
        """The last RECENT_N exchanges that are not in this session's history (HeyClicky's
        RECENT_COMPANION_CONTEXT), newest kept first when the cap bites."""
        if cap <= 0:
            return None
        now = self.clock()
        hist = [" ".join(str(h.get("content") or "").split())
                for h in (getattr(self.app, "history", None) or []) if h.get("role") == "user"]

        def in_session(u):
            u = " ".join(u.split())
            return any(h.startswith(u[:-1]) for h in hist) if u.endswith("…") else u in hist
        with self.lock:
            rows = [r for r in self.recent if now - float(r.get("at") or 0) <= RECENT_MAX_AGE_S
                    and not in_session(r["user"])][-RECENT_N:]
        lines, used = [], 0
        for r in reversed(rows):
            line = f"- {_ago(now - float(r['at']))}: they asked “{_clip(r['user'], 90)}”" + \
                   (f"; you said “{_clip(r['reply'], 90)}”" if r.get("reply") else "")
            if used + len(line) + 1 > cap:
                break
            lines.append(line)
            used += len(line) + 1
        if not lines:
            return None
        return "[Recent conversations with the user, earlier sessions]\n" + "\n".join(reversed(lines))

    def context(self, text, shot=None) -> str | None:
        """app.add_context: profile + relevant memories + recent companion context (<= CONTEXT_TOTAL chars)."""
        from .memory import format_context
        parts, left = [], CONTEXT_TOTAL
        if self.tiers is not None:   # profile: system prompt; log: recalled in front of the message
            prof, used = "", []
        else:
            eff, _, used = self.profile_fields()
            prof = profile_text(eff, min(PROFILE_CHARS, left - 20))
        if prof:
            parts.append("[About the user] " + prof)
            left -= len(parts[-1]) + 2
        rec = self.recent_context(cap=max(0, min(RECENT_CHARS, left - 60)))
        if rec:
            left -= len(rec) + 2
        mem = None
        if self.tiers is None:
            ms = self.store.relevant(text, cap=max(0, min(MEMORY_CHARS, left - 40)),
                                     exclude=set(used) if prof else ())
            self.store.touch(ms, text)
            mem = format_context(ms)
        if mem:
            parts.append(mem)
        if rec:
            parts.append(rec)
        if self.interview["active"] and self.interview["mode"] == "voice":
            q = INTERVIEW[self.interview["step"]]["q"]
            parts.append(f"[The user is answering your question “{q}”. Thank them in one short "
                         "sentence; don't ask anything else.]")
        return "\n\n".join(parts) or None

    def prompt_line(self) -> str:
        return self.style.prompt_line()

    # ---- interview
    def interview_state(self) -> dict:
        iv = self.interview
        step = iv["step"]
        q = INTERVIEW[step] if iv["active"] and step < len(INTERVIEW) else None
        return {"active": iv["active"], "step": step, "count": len(INTERVIEW), "mode": iv["mode"],
                "question": q["q"] if q else "", "hint": q["hint"] if q else ""}

    def interview_start(self, mode: str = "typed") -> dict:
        self.interview = {"active": True, "step": 0, "mode": "voice" if mode == "voice" else "typed", "answers": {}}
        if self.interview["mode"] == "voice":
            self._ask_aloud()
        self._notify()
        return self.interview_state()

    def _ask_aloud(self):
        speak = getattr(self.app, "speak", None)
        st = self.interview_state()
        if callable(speak) and st["active"]:
            prefix = "Four quick questions about you. " if st["step"] == 0 else ""
            speak(prefix + st["question"])

    def interview_answer(self, text: str) -> dict:
        """Save one answer as a "told" memory (empty = skip) and move on."""
        iv = self.interview
        if not iv["active"]:
            return self.interview_state()
        a = " ".join(str(text or "").split()).strip(" .")
        q = INTERVIEW[iv["step"]]
        if len(a) >= 2:
            iv["answers"][q["key"]] = a
            try:
                self.store.add(q["memory"].format(a=_clip(a, 200)), source="told", category=q["category"])
            except ValueError:
                pass
            if q["key"] == "name":
                self.set_profile_field("name", _clip(a, 40))
            elif self.tiers is not None:   # the stored profile is only ever set by the user (or approved)
                self.set_profile_field(q["key"], _clip(a, 200))
            if q["key"] == "preferences":
                self.style.observe("from now on " + a)
                if "length" not in self.style.rules:
                    if re.search(r"\b(?:short|brief|quick|concise)\b", a, re.I):
                        self.style.set_rule("length", "short")
                    elif re.search(r"\b(?:detail|long|thorough|depth|full)", a, re.I):
                        self.style.set_rule("length", "detailed")
        iv["step"] += 1
        if iv["step"] >= len(INTERVIEW):
            iv["active"] = False
        elif iv["mode"] == "voice":
            self._ask_aloud()
        self._notify()
        return self.interview_state()

    def interview_stop(self):
        self.interview["active"] = False
        self._notify()

    # ---- forget everything
    def forget_all(self):
        """Memories, profile edits, style, recent context, feed. Current agent notes are remembered as forgotten
        so the next import of data/jobs/learned.json doesn't bring them back."""
        with self.store.lock:
            agent = [m["text"] for m in self.store.items if source_of(m) == "agent"]
        self.store.clear()
        if self.tiers is not None:
            self.tiers.profile.clear(by="user")
        with self.lock:
            self.agent_ignored = (self.agent_ignored + agent)[-200:]
            self.recent, self.feed, self.pending, self.profile_user = [], [], [], {}
        self.style.reset()
        self._save()


# ================================================================================================ setup
learner: Learner | None = None


def setup(app, store, tiers=None) -> Learner:
    """Called by memory.setup. Subscribes to chat events and adds the style prompt line; memory adds the context."""
    global learner
    from .config import ROOT
    cfg = app.cfg.setdefault("memory", {})
    cfg.setdefault("auto_learn", True)
    cfg.setdefault("learn_sensitive", False)
    learner = Learner(app, store, ROOT / "data", tiers=tiers)
    app.learner = learner
    app.on("chat", learner.on_chat)
    app.add_prompt_extra(learner.prompt_line)
    threading.Thread(target=learner.import_agent_notes, daemon=True, name="merope-agent-notes").start()
    return learner
