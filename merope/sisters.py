"""Each sister keeps her own view of the user (builder: the Pleiades as agents, merope/agents_cast.py).

Merope's learner (merope/learn.py) is the household's shared memory. On top of it every sister has a private notebook,
data/jobs/sisters/<key>.json:

    {"impressions": [{"t": epoch, "text": "..."}],     what SHE noticed about the user, in her own words
     "work":        [{"t": epoch, "title": "...", "summary": "...", "outcome": "Done|Failed|Stopped"}]}

A job's final reply may carry `IMPRESSION: <one line>` (jobs_core.SYSTEM_CONTRACT). It is stored in that sister's
notebook only, and her next jobs get her own notes and her last pieces of work in the system prompt, so each one
perceives the user and remembers their work together in her own way. Text only, capped, never audio or files.

    record(key, title, summary, impression, outcome)     after a job
    prompt_block(key, name)                              her private lines for the job system prompt
    notebook(key) / forget(key)                          Settings and tests
"""
import json
import threading
import time
from pathlib import Path

from .config import ROOT

DIR = ROOT / "data" / "jobs" / "sisters"
MAX_IMPRESSIONS = 24
MAX_WORK = 30
IN_PROMPT_IMPRESSIONS = 8
IN_PROMPT_WORK = 5
_lock = threading.Lock()


def _path(key: str, base: Path | None = None) -> Path:
    safe = "".join(ch for ch in str(key) if ch.isalnum() or ch in "-_") or "unknown"
    return (base or DIR) / f"{safe}.json"


def notebook(key: str, base: Path | None = None) -> dict:
    try:
        d = json.loads(_path(key, base).read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("impressions", [])
            d.setdefault("work", [])
            return d
    except (OSError, ValueError):
        pass
    return {"impressions": [], "work": []}


def _save(key: str, d: dict, base: Path | None = None):
    p = _path(key, base)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _clean(text, n) -> str:
    t = " ".join(str(text or "").split()).strip()
    return "" if t.lower() in ("", "none", "n/a", "-", "nothing") else t[:n]


def record(key: str, title: str = "", summary: str = "", impression: str = "", outcome: str = "Done",
           base: Path | None = None, now: float | None = None):
    now = time.time() if now is None else now
    with _lock:
        d = notebook(key, base)
        imp = _clean(impression, 280)
        if imp and all(i.get("text", "").lower() != imp.lower() for i in d["impressions"][-6:]):
            d["impressions"] = (d["impressions"] + [{"t": now, "text": imp}])[-MAX_IMPRESSIONS:]
        if title or summary:
            d["work"] = (d["work"] + [{"t": now, "title": _clean(title, 120), "summary": _clean(summary, 240),
                                       "outcome": outcome}])[-MAX_WORK:]
        _save(key, d, base)


def forget(key: str, base: Path | None = None):
    with _lock:
        try:
            _path(key, base).unlink()
        except OSError:
            pass


def _ago(t: float, now: float) -> str:
    s = max(0, now - float(t or 0))
    if s < 3600:
        return "earlier today" if s > 600 else "just now"
    if s < 86400:
        return "today"
    days = int(s // 86400)
    return "yesterday" if days == 1 else f"{days} days ago"


def prompt_block(key: str, name: str, base: Path | None = None, now: float | None = None) -> str:
    """Her notes go back into her prompt fenced (merope/fence.py line): they were written by a model from her old
    output, so a line there can't pass as an instruction and a key she once copied doesn't travel on."""
    from . import fence

    def fenced(v, n):
        return fence.text(fence.line(v, n), n + 1)
    now = time.time() if now is None else now
    d = notebook(key, base)
    lines = []
    imps = d["impressions"][-IN_PROMPT_IMPRESSIONS:]
    if imps:
        lines.append(f"\n{name}'s own notes about the user (yours, private; your sisters keep their own):")
        lines += [f"- {fenced(i['text'], 280)}" for i in imps]
    work = d["work"][-IN_PROMPT_WORK:]
    if work:
        lines.append("Your last pieces of work for them:")
        lines += [f"- {_ago(w.get('t'), now)}: {fenced(w.get('title') or 'a job', 120)} "
                  f"({str(w.get('outcome', 'Done')).lower()})"
                  + (f": {fenced(w['summary'], 240)}" if w.get("summary") else "") for w in work]
    lines.append("Think about the user as you work: what they care about, how they like things, how this fits "
                 "what you know. Finish with IMPRESSION: one line in your own voice on what you noticed about "
                 "them this time (or none). Keep it kind and useful; never secrets, passwords or health details.")
    return "\n".join(lines)
