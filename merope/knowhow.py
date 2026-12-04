"""Know-how that compounds: general takeaways about working the computer, learned from every task.

After each task (a do_app recipe, a drive run, a use_api call, a take-over demo in data/demos/*.json) one cheap
background model call pulls out 0-3 GENERAL takeaways ("Chrome: Ctrl+L focuses the address bar", "Windows: Settings
pages open directly with ms-settings: URIs"), each tagged app / os (win, mac, any) / topic, and stored with the raw
finding it came from in data/knowhow/<topic>.jsonl.
  - the same takeaway again (similar words, same os) is merged: seen += 1; seen >= 3 = "solid".
  - a later failure that cites a takeaway lowers its weight (contradicted).
  - head start: before each turn (and at the start of a drive, and with a failed do_app) the top ~6 takeaways that
    match the request (app names, keywords, the foreground app) and this OS (or "any") are given to the model as
    "What you've learned about this before: ...", under 600 characters.
  - a takeaway that recurs across 3+ tasks for one app is written into that app's Hermes skill
    (merope/skills.py: data/skills/<app>-know-how/SKILL.md), appended when the skill exists.
Plain words for the user: merope/docs/self/compounding.md.
"""
import difflib
import json
import re
import sys
import threading
import time
from pathlib import Path

from .config import ROOT

DIR = ROOT / "data" / "knowhow"
SOLID = 3
PROMOTE_TASKS = 3
HEAD_N = 6
HEAD_CHARS = 600
RAW_KEEP = 5
SIMILAR = 0.78

EXTRACT = """You turn one finished computer task into GENERAL know-how for next time. Return ONLY JSON:
{"takeaways":[{"text":"<App or OS>: <one reusable fact or shortcut, under 20 words>","app":"<app name or empty>","os":"win|mac|any","topic":"<one word: the app or area, e.g. whatsapp, chrome, settings, files, windows, macos>"}],
 "contradicts":["<exact text of a KNOWN takeaway this run shows is wrong>"]}
0-3 takeaways. Only facts that help with OTHER tasks too (where a control is, a shortcut, a URI or command, a gotcha such as "Arabic names need Arabic search"), never this task's one-off details (names, messages, file names). os: win or mac when the fact is OS-specific, else any. Nothing general learned: {"takeaways":[]}."""

_STOP = {"the", "and", "for", "with", "you", "your", "this", "that", "from", "into", "open", "then", "what", "how",
         "can", "please", "need", "want", "use", "using", "are", "was", "its", "not", "but", "all", "any", "one"}


def os_tag(platform: str | None = None) -> str:
    p = platform or sys.platform
    return "win" if p == "win32" else "mac" if p == "darwin" else "linux"


def _words(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9؀-ۿ][a-z0-9؀-ۿ+._-]*", str(s or "").lower())
            if len(w) > 2 and w not in _STOP}


def _topic(s: str) -> str:
    t = re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")[:30]
    return t or "general"


def _json_obj(text: str) -> dict:
    m = re.search(r"\{.*\}", str(text or ""), re.S)
    if not m:
        return {}
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _same(a: str, b: str) -> bool:
    a, b = " ".join(a.lower().split()), " ".join(b.lower().split())
    if a == b:
        return True
    if difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR:
        return True
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.75


class KnowHow:
    def __init__(self, app=None, root=None, complete=None, skills_base=None, platform=None, foreground=None,
                 now=None):
        self.app = app
        self.root = Path(root or DIR)
        self._complete = complete
        self.skills_base = skills_base
        self.os = os_tag(platform)
        self.foreground = foreground
        self.now = now or time.time
        self.lock = threading.RLock()
        self.last_text = ""

    # ---- storage ----------------------------------------------------------------------------------------------
    def _file(self, topic: str) -> Path:
        return self.root / f"{_topic(topic)}.jsonl"

    def _read(self, topic: str) -> list[dict]:
        try:
            lines = self._file(topic).read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("text"):
                out.append(d)
        return out

    def _write(self, topic: str, rows: list[dict]):
        f = self._file(topic)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        tmp.replace(f)

    def all(self) -> list[dict]:
        rows = []
        if not self.root.is_dir():
            return rows
        for f in sorted(self.root.glob("*.jsonl")):
            rows += self._read(f.stem)
        return rows

    # ---- learning -------------------------------------------------------------------------------------------
    def add(self, text: str, app: str = "", os: str = "any", topic: str = "", raw: str = "", task: str = "") -> dict:
        """Store one takeaway, merging it with a similar one (seen += 1). Returns the stored row."""
        text = " ".join(str(text or "").split())[:200]
        os = os if os in ("win", "mac", "linux", "any") else "any"
        topic = _topic(topic or app or "general")
        task = str(task or "")[:120]
        with self.lock:
            rows = self._read(topic)
            row = next((r for r in rows if r.get("os", "any") == os and _same(r["text"], text)), None)
            if row is None:
                row = {"text": text, "app": str(app or "")[:40], "os": os, "topic": topic, "seen": 0, "weight": 1.0,
                       "raw": [], "tasks": [], "t": self.now()}
                rows.append(row)
            row["seen"] = int(row.get("seen", 0)) + 1
            row["weight"] = round(min(5.0, float(row.get("weight", 1.0)) + (0.5 if row["seen"] > 1 else 0.0)), 2)
            row["last"] = self.now()
            if raw:
                row["raw"] = (list(row.get("raw") or []) + [str(raw)[:240]])[-RAW_KEEP:]
            if task and task not in (row.get("tasks") or []):
                row["tasks"] = (list(row.get("tasks") or []) + [task])[-20:]
            row["solid"] = row["seen"] >= SOLID
            self._write(topic, rows)
        self._maybe_promote(row)
        return row

    def contradict(self, text: str, why: str = "") -> bool:
        """A failure that cites this takeaway: it loses weight (and stops being recalled below 0.2)."""
        with self.lock:
            for f in sorted(self.root.glob("*.jsonl")) if self.root.is_dir() else []:
                rows = self._read(f.stem)
                for r in rows:
                    if _same(r["text"], str(text or "")):
                        r["weight"] = round(max(0.0, float(r.get("weight", 1.0)) * 0.5 - 0.25), 2)
                        r["contradicted"] = int(r.get("contradicted", 0)) + 1
                        if why:
                            r["raw"] = (list(r.get("raw") or []) + [f"CONTRADICTED: {why}"[:240]])[-RAW_KEEP:]
                        self._write(f.stem, rows)
                        return True
        return False

    def complete(self, system, text) -> str:
        if self._complete is not None:
            return self._complete(system, text)
        return self.app.complete(system, text, max_chars=1500)

    def learn(self, kind: str, task: str, ok: bool, ending: str = "", trace: dict | None = None,
              app_name: str = "") -> list[dict]:
        """One model call over a finished task -> 0-3 stored takeaways (and contradictions applied)."""
        trace = trace or {}
        raw_bits = [str(x) for x in (trace.get("evidence") or [])][:6] + [str(x) for x in (trace.get("steps") or [])][-8:]
        if trace.get("why"):
            raw_bits.append(f"why: {trace['why']}")
        raw = "\n".join(b[:200] for b in raw_bits)[:1600]
        known = self.recall(f"{task} {app_name}", n=HEAD_N)
        prompt = (f"Task ({kind}, {'worked' if ok else 'did not work: ' + str(ending)}) on {self.os}: {task}\n"
                  f"App: {app_name or '?'}\nWhat happened:\n{raw or '(no trace)'}\n"
                  + ("KNOWN takeaways:\n" + "\n".join(f"- {k['text']}" for k in known) if known else ""))
        try:
            d = _json_obj(self.complete(EXTRACT, prompt))
        except Exception as e:  # noqa: BLE001
            print(f"[knowhow] {e}", flush=True)
            return []
        out = []
        for t in (d.get("takeaways") or [])[:3]:
            if not isinstance(t, dict) or not str(t.get("text") or "").strip():
                continue
            from .skills import scan
            if scan(str(t["text"])):
                continue
            out.append(self.add(t["text"], t.get("app") or app_name, str(t.get("os") or "any").lower(),
                                t.get("topic") or t.get("app") or app_name, raw=(raw.split("\n", 1)[0] or task),
                                task=task))
        if not ok:
            for c in (d.get("contradicts") or [])[:3]:
                self.contradict(str(c), why=f"{task}: {ending}")
        return out

    def learn_async(self, **kw):
        threading.Thread(target=self.learn, kwargs=kw, daemon=True, name="knowhow").start()

    # ---- head start -----------------------------------------------------------------------------------------
    def recall(self, text: str, fg_app: str = "", n: int = HEAD_N) -> list[dict]:
        """The takeaways that match this request (app names, keywords, foreground app) on this OS or any."""
        want = _words(text)
        fg = str(fg_app or "").lower()
        scored = []
        for r in self.all():
            if r.get("os", "any") not in (self.os, "any") or float(r.get("weight", 1.0)) < 0.2:
                continue
            words = _words(r["text"]) | _words(r.get("app", "")) | _words(r.get("topic", ""))
            hit = len(want & words)
            app = str(r.get("app") or "").lower()
            if app and (app in str(text or "").lower() or (fg and (app in fg or fg in app))):
                hit += 3
            if hit <= 0:
                continue
            score = hit * float(r.get("weight", 1.0)) + min(3, int(r.get("seen", 1))) * 0.5
            scored.append((score, r))
        scored.sort(key=lambda sr: -sr[0])
        return [r for _, r in scored[:n]]

    def head_start(self, text: str, fg_app: str | None = None) -> str:
        if fg_app is None and self.foreground is not None:
            try:
                fg_app = self.foreground() or ""
            except Exception:  # noqa: BLE001
                fg_app = ""
        rows = self.recall(text, fg_app or "")
        if not rows:
            return ""
        head = "What you've learned about this before: "
        out = head
        for r in rows:
            bit = r["text"] + (" (solid)" if r.get("solid") else "") + "; "
            if len(out) + len(bit) > HEAD_CHARS:
                break
            out += bit
        return out.rstrip("; ") if out != head else ""

    # ---- promotion into a Hermes skill ----------------------------------------------------------------------
    def _maybe_promote(self, row: dict):
        app = str(row.get("app") or "").strip()
        if not app or row.get("promoted") or len(row.get("tasks") or []) < PROMOTE_TASKS:
            return
        from . import skills
        name = skills.slug(f"{app}-know-how")
        line = f"- {row['text']}"
        try:
            if skills.view(name, base=self.skills_base, touch=False) is None:
                res = skills.create(name, f"What works in {app}, learned from repeated tasks",
                                    f"## Learned from tasks\n\nTakeaways seen in {PROMOTE_TASKS}+ tasks:\n\n{line}\n",
                                    by="knowhow", base=self.skills_base)
            else:
                res = skills.patch(name, "", line, base=self.skills_base)
        except Exception as e:  # noqa: BLE001
            res = f"error: {e}"
        print(f"[knowhow] promote '{row['text'][:60]}' -> {res}", flush=True)
        if str(res).startswith("ok"):
            with self.lock:
                rows = self._read(row["topic"])
                for r in rows:
                    if r["text"] == row["text"] and r.get("os") == row.get("os"):
                        r["promoted"] = name
                self._write(row["topic"], rows)


def head_start(app, text: str) -> str:
    """For drive / do_app: the head-start line, or '' (no know-how store on this app)."""
    kh = getattr(app, "knowhow", None)
    return kh.head_start(text) if kh is not None else ""


def note_api_call(app, api: str, ok: bool, detail: str = "", task: str = ""):
    """For a use_api tool (built elsewhere): learn from one API call like any other task. Never raises."""
    kh = getattr(app, "knowhow", None)
    if kh is not None:
        try:
            kh.learn_async(kind="use_api", task=task or api, ok=ok, ending="" if ok else "Failed",
                           trace={"evidence": [str(detail)[:300]]}, app_name=str(api).split(".", 1)[0])
        except Exception as e:  # noqa: BLE001
            print(f"[knowhow] {e}", flush=True)


def _foreground_app() -> str:
    try:
        from . import plat
        fg = plat.get().foreground()
        return str(getattr(fg, "app", "") or "")
    except Exception:  # noqa: BLE001
        return ""


def setup(app):
    kh = KnowHow(app, foreground=_foreground_app)
    app.knowhow = kh

    def remember_text(text, shot):   # the user's words, so the dynamic extra can match them
        kh.last_text = str(text or "")
        return None
    app.add_context(remember_text)
    app.add_prompt_extra(lambda: kh.head_start(kh.last_text), dynamic=True)
