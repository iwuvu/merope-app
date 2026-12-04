"""Each sister's diary: a dated "what I did" log the user can open from the sister dock (Grok Bot's dated diary per
Bot, rea-grokbot findings/1).

data/jobs/sisters/<key>-diary.md, one line per finished job, under a heading per day:

    # Electra's diary

    ## 2026-12-04
    - 14:05 · Flight prices to Muscat (done): Cheapest is Oman Air on the 12th, 182 OMR.

Merope's code writes it (the sister never picks the path or the words around her summary, findings/17); the summary
is fenced (merope/fence.py line: one line, secrets redacted). A job is written once per finished run
(job["diary_runs"]), so a retried job that finishes again gets a second line.
"""
import threading
import time
from pathlib import Path

from . import fence

FINISHED = ("Done", "Check", "Failed", "Stopped")
_lock = threading.RLock()


def _safe(key: str) -> str:
    return "".join(ch for ch in str(key) if ch.isalnum() or ch in "-_") or "unknown"


def path(key: str, base: Path) -> Path:
    return Path(base) / f"{_safe(key)}-diary.md"


def ensure(key: str, name: str, base: Path) -> Path:
    """The diary file, made with its title when it doesn't exist yet (so the dock can always open it)."""
    p = path(key, base)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"# {fence.line(name, 40) or 'Her'}'s diary\n\nOne line per finished job, newest at the bottom.\n")
    return p


def add(key: str, name: str, title: str, outcome: str, summary: str, base: Path, now: float | None = None) -> str:
    """Append one line (and the day's heading when the day changed). Returns the line written."""
    now = time.time() if now is None else now
    lt = time.localtime(now)
    day, clock = time.strftime("%Y-%m-%d", lt), time.strftime("%H:%M", lt)
    what = fence.line(title, 80) or "a job"
    said = fence.line(summary, 240)
    entry = f"- {clock} · {what} ({str(outcome or 'done').lower()})" + (f": {said}" if said else "")
    with _lock:
        p = ensure(key, name, base)
        try:
            old = p.read_text(encoding="utf-8")
        except OSError:
            old = ""
        head = f"## {day}"
        lines = old.rstrip("\n").splitlines()
        last_day = next((ln for ln in reversed(lines) if ln.startswith("## ")), "")
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            if not old.endswith("\n") and old:
                f.write("\n")
            if last_day != head:
                f.write(f"\n{head}\n")
            f.write(entry + "\n")
    return entry


def read(key: str, base: Path, last: int = 10) -> list[str]:
    """The last entry lines (for a quick spoken answer: "what did Electra do today?")."""
    try:
        lines = path(key, base).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out, day = [], ""
    for ln in lines:
        if ln.startswith("## "):
            day = ln[3:].strip()
        elif ln.startswith("- "):
            out.append(f"{day} {ln[2:]}".strip())
    return out[-last:]


def record_job(mgr, job: dict) -> bool:
    """A finished sister job -> one diary line, once per finished run. False when nothing was written."""
    job = (mgr.store.get(job["id"]) if job and job.get("id") else None) or job
    if not job or job.get("kind") == "task" or job.get("state") not in FINISHED:
        return False
    try:   # an old finished job replayed at start-up is not news (and may predate the diary)
        from datetime import datetime
        if time.time() - datetime.fromisoformat(str(job.get("updated") or "")).timestamp() > 300:
            return False
    except ValueError:
        return False
    runs = int(job.get("runs") or 0)
    with _lock:
        cur = mgr.store.get(job["id"]) or job
        if cur.get("diary_runs") is not None and int(cur["diary_runs"]) == runs:
            return False
        mgr.store.update(job["id"], diary_runs=runs)
    p = mgr.persona_for(job)
    said = job.get("summary") if job.get("state") == "Done" else (job.get("error") or job.get("detail") or "")
    add(p["key"], p["name"], job.get("title") or "", job.get("state"), said or "", mgr._sisters_dir())
    return True
