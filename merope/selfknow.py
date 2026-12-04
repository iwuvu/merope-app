"""Merope knows herself (plugin): search her own docs (merope/docs/self/*.md) and answer "where is…", "how do I…",
"why doesn't…" about Merope from them, with the place in her UI and, when asked, the page opened.

    merope_help {"query": str, "topic"?: str, "open"?: bool | page id}

Index: every `## ` section of every file in docs/self (plus each file's intro) is one document. Ranking is Okapi
BM25 (k1 1.5, b 0.75; title words count three times, plus a bonus when a query word is in the heading), standard library only. The result is at most RESULT_CAP
characters: the best sections, each with its `Where:` lines (the section's own, else its file's), so the answer can
name the exact place ("Settings › Voice & listening › Voice › ..."). The bracketed part of a Where line is a page id
for app.open_page ("settings/voice", "jobs", "chat"); open=true opens the best match's page, open="settings/x"
opens that page.

Background jobs: a job about Merope herself (her code, settings, how she works) gets one system-prompt line that
points at the docs folder (JobManager.system_prompt is wrapped on the instance; jobs.py has no prompt hook).

Pure text and paths: the same on Windows and macOS.
"""
from __future__ import annotations

import math
import re
import threading
from pathlib import Path

DOCS = Path(__file__).resolve().parent / "docs" / "self"
RESULT_CAP = 2500
TOP = 3
K1, B = 1.5, 0.75
TITLE_WEIGHT = 3
TITLE_BONUS = 1.0
HINT = ("Questions about Merope herself (where a setting is, how a feature works, why something doesn't work, her "
        "shortcuts and voice commands): call merope_help first and answer from it, naming the Where place; "
        "open: true shows that page.")
DESC = ("search Merope's own docs (settings and where they are, features, shortcuts, voice commands, troubleshooting, "
        "files); returns the best sections with their Where lines; open: true also opens that page for the user")
ARGS = '{"query": str, "topic"?: "settings|how-to-talk|jobs-and-agents|troubleshooting|...", "open"?: bool}'
WHERE = re.compile(r"^Where:\s*(.+?)\s*$", re.M)
PAGE = re.compile(r"\[([a-z][a-z0-9/_-]*)\]")
STOP = frozenset("""a an the and or of to in on at for with by from is are was be it its this that these those i you
me my your we our do does did can could how what where why when which who whom whose will would should there here
not no yes if then than so as about into out up down over under again just only also very too much many more most
some any each every all both she her he his him they them their there's it's don't doesn't isn't merope""".split())
ALIASES = {"setting": "settings", "preferences": "settings", "prefs": "settings", "options": "settings",
           "hotkey": "shortcut", "hotkeys": "shortcut", "keybinding": "shortcut", "keys": "shortcut",
           "key": "shortcut", "mic": "microphone", "approve": "approval", "approvals": "approval",
           "permission": "permissions", "job": "jobs", "task": "jobs", "tasks": "jobs", "agent": "agents",
           "sister": "agents", "sisters": "agents", "helper": "agents", "helpers": "agents", "log": "logs",
           "broken": "troubleshooting", "fix": "troubleshooting", "problem": "troubleshooting",
           "doesnt": "troubleshooting", "wont": "troubleshooting", "error": "troubleshooting"}


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[^\W_]+", str(text or "").lower()):
        if w in STOP or len(w) < 2:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def _query_words(q: str) -> list[str]:
    raw = words(q)
    extra = [words(ALIASES[w])[0] for w in re.findall(r"[^\W_]+", str(q or "").lower())
             if w in ALIASES and words(ALIASES[w])]
    return raw + [w for w in extra if w not in raw]


class Section:
    __slots__ = ("topic", "file_title", "title", "body", "where", "tokens", "tf", "length", "title_words")

    def __init__(self, topic, file_title, title, body, where):
        self.topic, self.file_title, self.title, self.body, self.where = topic, file_title, title, body, where
        self.tokens = words(title) * TITLE_WEIGHT + words(file_title) + words(body)
        self.tf: dict[str, int] = {}
        for t in self.tokens:
            self.tf[t] = self.tf.get(t, 0) + 1
        self.length = len(self.tokens)
        self.title_words = set(words(title))

    def page(self) -> str:
        for w in self.where:
            m = PAGE.search(w)
            if m:
                return m.group(1)
        return ""


def parse(path: Path) -> list[Section]:
    """One file -> its intro (if it has text) and one Section per `## ` heading."""
    text = path.read_text(encoding="utf-8")
    topic = path.stem
    lines = text.replace("\r\n", "\n").split("\n")
    file_title = topic.replace("-", " ").capitalize()
    if lines and lines[0].startswith("# "):
        file_title = lines[0][2:].strip()
        lines = lines[1:]
    parts, cur_title, cur = [], file_title, []
    fence = False
    for ln in lines:
        if ln.lstrip().startswith("```"):
            fence = not fence
        if not fence and ln.startswith("## "):
            parts.append((cur_title, "\n".join(cur).strip()))
            cur_title, cur = ln[3:].strip(), []
        else:
            cur.append(ln)
    parts.append((cur_title, "\n".join(cur).strip()))
    intro_where = WHERE.findall(parts[0][1]) if parts else []
    out = []
    for i, (title, body) in enumerate(parts):
        if not body:
            continue
        own = WHERE.findall(body)
        clean = WHERE.sub("", body).strip()
        out.append(Section(topic, file_title, title if i else file_title, clean, own or intro_where))
    return out


class Index:
    def __init__(self, folder: Path = DOCS):
        self.folder = Path(folder)
        self.sections: list[Section] = []
        self.df: dict[str, int] = {}
        self.avg = 1.0
        self._sig = None
        self.lock = threading.Lock()

    def _signature(self):
        try:
            return tuple(sorted((p.name, p.stat().st_mtime_ns) for p in self.folder.glob("*.md")))
        except OSError:
            return ()

    def load(self):
        """(Re)read the docs when a file changed (cheap: one stat per file)."""
        sig = self._signature()
        with self.lock:
            if sig == self._sig:
                return self
            secs = []
            for p in sorted(self.folder.glob("*.md")):
                try:
                    secs += parse(p)
                except (OSError, UnicodeDecodeError):
                    continue
            df: dict[str, int] = {}
            for s in secs:
                for t in s.tf:
                    df[t] = df.get(t, 0) + 1
            self.sections, self.df, self._sig = secs, df, sig
            self.avg = (sum(s.length for s in secs) / len(secs)) if secs else 1.0
        return self

    def topics(self) -> list[str]:
        return sorted({s.topic for s in self.sections})

    def _in_topic(self, s: Section, topic: str) -> bool:
        t = str(topic or "").strip().lower().replace(" ", "-")
        return not t or t in s.topic or t in s.file_title.lower().replace(" ", "-")

    def search(self, query: str, topic: str = "", k: int = TOP) -> list[tuple[float, Section]]:
        self.load()
        q = _query_words(query)
        n = len(self.sections) or 1
        pool = [s for s in self.sections if self._in_topic(s, topic)] or self.sections
        scored = []
        for s in pool:
            score = 0.0
            for t in set(q):
                f = s.tf.get(t)
                if not f:
                    continue
                df = self.df.get(t, 0)
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                score += idf * f * (K1 + 1) / (f + K1 * (1 - B + B * s.length / self.avg))
                if t in s.title_words:      # a heading that names the thing beats a long page that mentions it
                    score += idf * TITLE_BONUS
            if score > 0:
                scored.append((score, s))
        scored.sort(key=lambda x: (-x[0], x[1].topic, x[1].title))
        return scored[:k]


def _block(s: Section, room: int) -> str:
    head = f"## {s.title} ({s.topic})"
    where = "\n".join("Where: " + w for w in s.where)
    fixed = head + ("\n" + where if where else "") + "\n"
    body = s.body
    left = room - len(fixed)
    if left < 80:
        return (fixed.strip())[:room]
    if len(body) > left:
        cut = body[:left - 1]
        nl = cut.rfind("\n")
        body = (cut[:nl] if nl > left * 0.6 else cut).rstrip() + "…"
    return fixed + body


def answer(index: Index, query: str, topic: str = "", cap: int = RESULT_CAP) -> tuple[str, list[Section]]:
    """The text the model gets (<= cap characters) and the sections it came from (best first)."""
    hits = index.search(query, topic)
    if not hits:
        tops = ", ".join(index.topics())
        return (f"Nothing in my docs matches '{query}'. Topics: {tops}."[:cap]), []
    secs = [s for _, s in hits]
    shares = [0.55, 0.27, 0.18][:len(secs)]
    total = sum(shares)
    parts, used = [], 0
    for i, s in enumerate(secs):
        room = int((cap - 4 * len(secs)) * shares[i] / total) if i < len(secs) - 1 else cap - used - 4
        b = _block(s, max(room, 0))
        if b:
            parts.append(b)
            used += len(b) + 2
    return "\n\n".join(parts)[:cap], secs


def _truthy(v) -> bool:
    return v is True or str(v).strip().lower() in ("true", "yes", "1", "open")


def run(app, index: Index, args: dict) -> str:
    args = args if isinstance(args, dict) else {}
    query = str(args.get("query") or args.get("q") or "").strip()
    topic = str(args.get("topic") or "").strip()
    if not query and not topic:
        return "error: give a query (what to look up), e.g. {\"query\": \"where is the talk key setting\"}"
    if not query:
        index.load()
        secs = [s for s in index.sections if index._in_topic(s, topic)]
        if not secs:
            return f"No topic '{topic}'. Topics: {', '.join(index.topics())}."
        return ("Sections in " + topic + ": " + "; ".join(s.title for s in secs))[:RESULT_CAP]
    text, secs = answer(index, query, topic)
    opn = args.get("open")
    pid = ""
    if isinstance(opn, str) and PAGE.fullmatch("[" + opn.strip() + "]"):
        pid = opn.strip()
    elif _truthy(opn) and secs:
        pid = next((s.page() for s in secs if s.page()), "")
    if pid and hasattr(app, "open_page"):
        try:
            app.open_page(pid)
            note = f"\n\n(Opened {pid} for the user.)"
        except Exception as e:  # noqa: BLE001
            note = f"\n\n(Couldn't open {pid}: {e})"
        text = text[:RESULT_CAP - len(note)] + note
    elif _truthy(opn) and secs:
        text = text[:RESULT_CAP - 40] + "\n\n(No page to open for this one.)"
    return text


def job_line(job: dict | None) -> str:
    """The extra system-prompt line for a job about Merope herself, else ''."""
    t = " ".join(str((job or {}).get(k) or "") for k in ("task", "title")).lower()
    if not re.search(r"\bmerope\b|\byour (own )?(code|settings?|docs|app)\b|\byourself\b", t):
        return ""
    return (f"\nMerope's own docs (what each feature does, where every setting is, troubleshooting): {DOCS}. Read the "
            "matching file before changing or explaining Merope, and keep it true when you change behaviour.")


def _wrap_jobs(app):
    mgr = getattr(app, "jobs", None)
    if mgr is None or getattr(mgr, "_selfknow_wrapped", False) or not hasattr(mgr, "system_prompt"):
        return
    orig = mgr.system_prompt

    def system_prompt(job=None):
        return orig(job) + job_line(job)
    mgr.system_prompt = system_prompt
    mgr._selfknow_wrapped = True


def setup(app):
    from .tools import Tool
    index = Index()
    threading.Thread(target=index.load, daemon=True, name="selfknow-index").start()
    app.selfknow = index
    app.tools.register(Tool("merope_help", DESC, ARGS, "safe", lambda a, c: run(app, index, a),
                            max_result=RESULT_CAP + 100))
    app.add_prompt_extra(lambda: HINT)
    try:
        _wrap_jobs(app)
    except Exception:  # noqa: BLE001
        pass
