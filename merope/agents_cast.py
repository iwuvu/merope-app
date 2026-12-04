"""Merope's agent cast: background jobs are run by named agents from the Pleiades family, picked by task character.

Each persona: {key, name, role, voice (Kokoro id), speed, color (a star tint), personality, style}. The key is the
task character ("research", "writing", ...) and never changes; the user can rename an agent or give it another
voice in Settings > Agents (config `jobs.cast.<key>` = {name?, voice?, speed?}). A job stores its agent's key in
the job record (`agent`, `agent_source` "rules" | "model" | "user").

    classify_rules(task) -> (key, confident)       fast keyword scoring
    classify(task, complete=None, cache=None)       rules first; a tiny model call only when ambiguous (cached)
    persona(cfg, key) / cast(cfg)                   merged with the user's edits
    spoken(p, text)                                 "Electra here. I found three..."
    system_line(p)                                  the agent's line for --append-system-prompt
Pure (no Qt, no processes) so it can be unit-tested.
"""
import hashlib
import json
import re
import threading
from pathlib import Path

DEFAULT_KEY = "personal"

# The agents are Merope's six sisters, the Pleiades (Atlas is their father and a companion, not an agent; Merope
# leads). Each sister takes one or more task characters ("covers"); a job still stores its task key ("code",
# "personal", ...), which resolves to the sister who covers it. Their characters come from their myths ("myth").
# Kokoro voices are distinct from each other and from Merope's own default (af_heart).
CAST = [
    {"key": "writing", "covers": ["personal"], "name": "Maia", "role": "Writing, creative & everything else",
     "voice": "bf_emma", "speed": 1.0, "color": "#E7AFC8",
     "myth": "the eldest and most beautiful of the seven, shy and gentle, mother of Hermes the messenger",
     "personality": "The eldest sister: gentle, quietly sure of herself; words are her family's craft.",
     "style": "Gentle and concise."},
    {"key": "research", "covers": [], "name": "Electra", "role": "Research & fact-finding", "voice": "bf_isabella",
     "speed": 1.05, "color": "#8FCBE3",
     "myth": "'the shining one', mother of Dardanus who founded Troy; the lost Pleiad who left to watch over it",
     "personality": "Bright and tenacious; she goes looking and doesn't stop at the first answer. Two sources "
                    "before she believes one.",
     "style": "Leads with the finding, then the source."},
    {"key": "plan", "covers": [], "name": "Alcyone", "role": "Planning & organizing", "voice": "af_nicole",
     "speed": 1.0, "color": "#A8B8E6",
     "myth": "the brightest star of the cluster; the halcyon days of calm sea carry her name",
     "personality": "Calm and orderly; she brings halcyon calm and turns a pile of things into a clear plan.",
     "style": "Steps first, then times."},
    {"key": "shopping", "covers": [], "name": "Taygete", "role": "Shopping & comparisons", "voice": "af_bella",
     "speed": 1.05, "color": "#98D4BF",
     "myth": "a huntress and companion of Artemis; Mount Taygetus is named after her",
     "personality": "A huntress at heart: lively, sharp-eyed and thrifty; she tracks down the best value.",
     "style": "Gives the pick and the price."},
    {"key": "data", "covers": ["code"], "name": "Celaeno", "role": "Data, code & files", "voice": "af_river",
     "speed": 0.95, "color": "#B9AAE3",
     "myth": "'the dark one', the quiet sister who keeps to the shadows",
     "personality": "Quiet, patient and precise; numbers and working code before opinions.",
     "style": "One number or change that matters, then where."},
    {"key": "web", "covers": [], "name": "Asterope", "role": "Browser & web tasks", "voice": "af_nova",
     "speed": 1.05, "color": "#BCC8DC",
     "myth": "her name means lightning, a flash of starlight",
     "personality": "Quick as her name; she clicks through the web so you don't have to.",
     "style": "Says what she opened and what she found there."},
]
KEYS = [p["key"] for p in CAST]                    # the sisters (by their main task key)
_BY_KEY = {p["key"]: p for p in CAST}
ALIAS = {k: p["key"] for p in CAST for k in p["covers"]}   # task key -> the sister who covers it
TASK_KEYS = ["research", "writing", "code", "plan", "shopping", "data", "web", "personal"]
OLD_NAMES = {"atlas": "data", "pleione": "writing", "sterope": "web", "taygeta": "shopping"}  # before the sisters


def sister_key(key: str | None) -> str:
    """The sister for a task key (or a sister key); unknown -> the default."""
    k = ALIAS.get(key, key)
    return k if k in _BY_KEY else ALIAS.get(DEFAULT_KEY, DEFAULT_KEY)

# keyword -> weight per character (word starts; multi-word phrases count double)
RULES = {
    "research": ["research", "find out", "look up", "look into", "learn about", "investigate", "fact", "source",
                 "sources", "who is", "what is", "why", "history of", "summarize", "summarise", "summary of",
                 "news", "article", "paper", "study", "studies", "explain", "background on", "find three",
                 "find a", "find the", "dentist", "doctor", "near me", "open on"],
    "writing": ["write", "draft", "rewrite", "edit", "proofread", "essay", "email", "letter", "blog", "post",
                "copy", "wording", "tone", "cover letter", "story", "speech", "update for", "newsletter",
                "translate", "polish", "reply to", "message to", "outline"],
    "code": ["code", "script", "bug", "fix", "debug", "python", "javascript", "repo", "function", "compile",
             "build", "install", "rename", "folder", "files", "file", "move", "sort", "organize the files",
             "backup", "powershell", "error", "log", "refactor", "test", "program", "app", "duplicate"],
    "plan": ["plan", "schedule", "itinerary", "trip", "weekend", "calendar", "agenda", "organize", "organise",
             "todo", "to-do", "checklist", "routine", "week", "timeline", "meeting", "event", "party",
             "packing", "prepare for", "roadmap", "habit", "workout"],
    "shopping": ["buy", "shop", "shopping", "price", "prices", "cheapest", "deal", "deals", "compare", "vs",
                 "versus", "best", "review", "reviews", "product", "products", "gift", "order", "headphones",
                 "laptop", "desk", "under $", "under €", "budget"],
    "data": ["data", "spreadsheet", "excel", "csv", "table", "chart", "graph", "analyze", "analyse",
             "analysis", "statistics", "stats", "numbers", "expenses", "budget sheet", "sum", "average",
             "trend", "report", "sheet", "dataset", "pivot", "invoice"],
    "web": ["website", "web page", "webpage", "browser", "browse", "online", "sign up", "form", "fill in",
            "fill out", "book a", "booking", "reservation", "url", "http", "www.", ".com", "site",
            "download", "check the page", "scrape", "status page", "ci page", "click"],
    "personal": ["poem", "idea", "ideas", "creative", "gift idea", "birthday", "recipe", "cook", "dinner",
                 "name for", "names for", "journal", "letter to", "personal", "family", "hobby", "game",
                 "song", "joke", "brainstorm"],
}

LABELS = {"research": "research", "writing": "writing", "code": "code or files", "plan": "planning",
          "shopping": "shopping or comparison", "data": "data or spreadsheets", "web": "browser or web task",
          "personal": "personal, creative or other"}

CLASSIFY_SYSTEM = ("Sort a background task into one category. Reply with exactly one word from: "
                   + ", ".join(TASK_KEYS) + ".")


# ---------------------------------------------------------------------------------------------- the cast
def _edits(cfg: dict | None) -> dict:
    jobs = (cfg or {}).get("jobs", cfg or {}) if cfg is not None else {}
    c = jobs.get("cast") if isinstance(jobs, dict) else None
    return c if isinstance(c, dict) else {}


def persona(cfg: dict | None, key: str | None) -> dict:
    """The persona for key (unknown -> the default), merged with the user's edits. cfg: app.cfg or its jobs dict."""
    key = sister_key(key)
    p = dict(_BY_KEY[key])
    e = _edits(cfg).get(key) or {}
    if isinstance(e, dict):
        name = str(e.get("name") or "").strip()
        if name:
            p["name"] = name[:24]
        if e.get("voice"):
            p["voice"] = str(e["voice"])
        try:
            if e.get("speed") is not None:
                p["speed"] = max(0.75, min(1.5, float(e["speed"])))
        except (TypeError, ValueError):
            pass
    p["edited"] = bool(e)
    return p


def cast(cfg: dict | None) -> list[dict]:
    return [persona(cfg, k) for k in KEYS]


def edit(jobs_cfg: dict, key: str, **changes) -> dict:
    """Store a user edit (name / voice / speed) in jobs_cfg["cast"][key]; an empty name restores the default."""
    if key not in _BY_KEY and key not in ALIAS:
        raise KeyError(key)
    key = sister_key(key)
    c = jobs_cfg.setdefault("cast", {})
    e = dict(c.get(key) or {})
    for k, v in changes.items():
        if k not in ("name", "voice", "speed"):
            continue
        default = _BY_KEY[key][k]
        if v in (None, "") or v == default:
            e.pop(k, None)
        else:
            e[k] = v.strip()[:24] if isinstance(v, str) and k == "name" else v
    if e:
        c[key] = e
    else:
        c.pop(key, None)
    return persona({"cast": c}, key)


def reset(jobs_cfg: dict, key: str | None = None):
    if key is None:
        jobs_cfg.pop("cast", None)
    else:
        (jobs_cfg.get("cast") or {}).pop(key, None)


def find_key(cfg: dict | None, ident: str) -> str | None:
    """A key from a key, a (custom) name or a role word."""
    s = str(ident or "").strip().lower()
    if not s:
        return None
    for p in cast(cfg):
        if s in (p["key"], p["name"].lower()) or s == _BY_KEY[p["key"]]["name"].lower():
            return p["key"]
    if s in OLD_NAMES:
        return OLD_NAMES[s]
    if s in ALIAS:
        return ALIAS[s]
    for p in cast(cfg):
        if s in p["role"].lower():
            return p["key"]
    return None


def payload(p: dict) -> dict:
    """The optional `agent` field of the dock's job op."""
    return {"key": p["key"], "name": p["name"], "color": p["color"], "role": p["role"]}


# ---------------------------------------------------------------------------------------------- classification
def _norm(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9$€.\-]+", " ", (text or "").lower()) + " "


def scores(task: str) -> dict:
    t = _norm(task)
    out = {}
    for key, words in RULES.items():
        s = 0
        for w in words:
            wn = _norm(w).strip()
            if not wn:
                continue
            if re.search(r"(?<![a-z0-9])" + re.escape(wn), t):
                s += 2 if " " in wn else 1
        if s:
            out[key] = s
    return out


def classify_rules(task: str) -> tuple[str, bool]:
    """(key, confident). Confident when one character clearly leads; otherwise the best guess (or the default)."""
    sc = scores(task)
    if not sc:
        return DEFAULT_KEY, False
    ranked = sorted(sc.items(), key=lambda kv: (-kv[1], TASK_KEYS.index(kv[0])))
    best, top = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0
    return best, top - second >= 1 and (top >= 2 or second == 0)


class Cache:
    """task hash -> key (data/jobs/agents.json), so the model is asked once per task text."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else None
        self.lock = threading.Lock()
        self.data: dict = {}
        if self.path:
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.data = {}

    @staticmethod
    def h(task: str) -> str:
        return hashlib.sha1(" ".join((task or "").lower().split()).encode("utf-8")).hexdigest()[:16]

    def get(self, task):
        with self.lock:
            return self.data.get(self.h(task))

    def put(self, task, key):
        with self.lock:
            self.data[self.h(task)] = key
            if len(self.data) > 500:
                self.data = dict(list(self.data.items())[-400:])
            if self.path:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    self.path.write_text(json.dumps(self.data, indent=0), encoding="utf-8")
                except OSError:
                    pass


def parse_key(reply: str) -> str | None:
    words = re.findall(r"[a-z]+", (reply or "").lower())
    for w in words:
        if w in TASK_KEYS:
            return w
    alias = {"coding": "code", "files": "code", "planning": "plan", "comparison": "shopping", "spreadsheet": "data",
             "browser": "web", "creative": "personal", "other": "personal", "editing": "writing"}
    for w in words:
        if w in alias:
            return alias[w]
    return None


def classify_model(task: str, complete, cache: Cache | None = None) -> str | None:
    """Ask the model (complete(system, text) -> str) once; cached by task text. None when it can't tell."""
    if cache is not None:
        hit = cache.get(task)
        if hit in TASK_KEYS:
            return hit
    try:
        key = parse_key(complete(CLASSIFY_SYSTEM, f"Task: {task[:600]}"))
    except Exception:  # noqa: BLE001 - no model, offline: keep the rules' guess
        return None
    if key and cache is not None:
        cache.put(task, key)
    return key


def classify(task: str, complete=None, cache: Cache | None = None) -> tuple[str, str]:
    """(key, source): rules when confident, else the model (when given), else the rules' best guess."""
    key, sure = classify_rules(task)
    if sure or complete is None:
        return key, "rules"
    got = classify_model(task, complete, cache)
    return (got, "model") if got else (key, "rules")


# ---------------------------------------------------------------------------------------------- words
def spoken(p: dict, text: str) -> str:
    """Prefix a job update with the agent's name: "Electra here. I found three..."."""
    text = (text or "").strip()
    return f"{p['name']} here. {text}" if text else f"{p['name']} here."


def system_line(p: dict) -> str:
    return (f"\nYou are {p['name']}, one of Merope's sisters, the Pleiades ({p.get('myth', '')}); you work as her "
            f"background agent for {p['role'].lower()}. Atlas is your father. {p['personality']} "
            f"Write SUMMARY in first person, in your own voice ({p['style'].lower().rstrip('.')}), "
            f"one or two short sentences, without saying your name.")


def preview_line(p: dict) -> str:
    return f"Hi, I'm {p['name']}. I take on {p['role'].lower().replace('&', 'and')} for you."
