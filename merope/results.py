"""Receipt now, result later: the voice hand-off (Grok Bot's send_task pattern, findings/18-grok-bot-and-coworkers.md).

A voice turn that hands work to a sister says a short receipt naming the job ("Electra's on flight prices to
London.") and never "done". The sister's real news (the result, a question she can't go on without, a failure) is
kept in a durable queue, one JSON file per item in data/pending/results/, so a restart never loses it. At the next
quiet moment (proactive.quiet_reason, nothing playing, the user not talking) it is spoken as an aside: a bridge
("About flight prices to London:"), the verdict first in at most 30 words, then "Want the details?".

Results are never dropped: an item leaves the queue only once its line has been heard (played to the end, or at
least 85% of it before the user talked over it; merope/bargein.py). Chatter ("I'm on it", reminders) is not kept
here: it lives in memory (JobManager.held) and is dropped when the user barges in.
"""
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from .config import ROOT

DIR = ROOT / "data" / "pending" / "results"
KINDS = ("result", "question", "error")    # durable kinds; anything else is chatter
VERDICT_WORDS = 30
INFLIGHT_S = 180.0      # an item handed to the speaker this long ago without being heard is due again
EARCON = {"result": "result-arriving", "question": "needs-decision", "error": "error"}


def verdict(text: str, max_words: int = VERDICT_WORDS) -> str:
    """The gist, verdict first: whole sentences while they fit in max_words, else the first max_words words."""
    t = " ".join(str(text or "").split())
    if not t:
        return ""
    sentences = [x for x in re.split(r"(?<=[.!?])\s+", t) if x]
    out, n = [], 0
    for snt in sentences:
        w = len(snt.split())
        if n + w > max_words:
            break
        out.append(snt)
        n += w
    if out:
        return " ".join(out)
    words = t.split()[:max_words]
    return " ".join(words).rstrip(",;:-") + "..."


def phrase(title: str) -> str:
    """A job title as words in a sentence: "Flight prices to London" -> "flight prices to London"."""
    t = " ".join(str(title or "").split()).strip(" .'\"")
    if len(t) > 1 and t[0].isupper() and t[1].islower():
        t = t[0].lower() + t[1:]
    return t


def receipt(who: str, title: str, self_task: bool = False) -> str:
    """The short line said now when work is handed off: names who and what, never says it's done."""
    what = phrase(title) or "it"
    if self_task or not who or who.lower() == "merope":
        return f"I'm on {what}."
    return f"{who}'s on {what}."


def bridge(title: str) -> str:
    what = phrase(title)
    return f"About {what}:" if what else "About that earlier thing:"


def spoken_line(item: dict) -> str:
    """The aside for one queued item: bridge, verdict (<= 30 words), and an offer to go deeper."""
    kind = item.get("kind", "result")
    v = verdict(item.get("text", ""))
    b = bridge(item.get("title", ""))
    if kind == "question":
        return f"{b} I need you. {v}".strip()
    if kind == "error":
        return f"{b} {v}".strip()
    return f"{b} {v} Want the details?".strip()


class ResultQueue:
    """data/pending/results/<time>-<id>.json, oldest first. Thread-safe; tests pass their own folder and clock."""

    def __init__(self, folder: Path = DIR, clock=time.time):
        self.folder = Path(folder)
        self.clock = clock
        self.lock = threading.RLock()
        self.inflight: dict[str, float] = {}     # id -> when its line went to the speaker

    # ---- storage
    def _path(self, item) -> Path:
        return self.folder / f"{int(item['t'] * 1000):014d}-{item['id']}.json"

    def add(self, kind: str, text: str, job_id: str = "", title: str = "", who: str = "") -> dict:
        kind = kind if kind in KINDS else "result"
        item = {"id": uuid.uuid4().hex[:10], "t": float(self.clock()), "kind": kind, "text": str(text or "").strip(),
                "job_id": str(job_id or ""), "title": str(title or ""), "who": str(who or "")}
        with self.lock:
            if job_id:   # one item per job: a newer report about the same job replaces the older one
                for old in self.items():
                    if old.get("job_id") == job_id:
                        self._remove(old)
            self.folder.mkdir(parents=True, exist_ok=True)
            p = self._path(item)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8", newline="\n")
            os.replace(tmp, p)
        return item

    def items(self) -> list[dict]:
        out = []
        try:
            files = sorted(self.folder.glob("*.json"))
        except OSError:
            return out
        for f in files:
            try:
                it = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(it, dict) and it.get("id"):
                    it["_file"] = f.name
                    out.append(it)
            except (OSError, ValueError):
                continue
        return out

    def _remove(self, item):
        name = item.get("_file") or self._path(item).name
        try:
            (self.folder / name).unlink()
        except OSError:
            pass
        self.inflight.pop(item.get("id"), None)

    def done(self, item_id: str):
        """Heard: the item leaves the queue for good."""
        with self.lock:
            for it in self.items():
                if it["id"] == item_id:
                    self._remove(it)
            self.inflight.pop(item_id, None)

    def drop_job(self, job_id: str):
        """The user already dealt with this job (answered it, opened it, archived it): nothing left to say."""
        with self.lock:
            for it in self.items():
                if it.get("job_id") == job_id:
                    self._remove(it)

    # ---- delivery bookkeeping
    def ready(self) -> list[dict]:
        """Items to speak now: not already handed to the speaker (or handed long ago and never heard)."""
        now = self.clock()
        with self.lock:
            return [it for it in self.items() if now - self.inflight.get(it["id"], -1e9) > INFLIGHT_S]

    def sent(self, item_id: str):
        with self.lock:
            self.inflight[item_id] = self.clock()

    def settle(self, heard: list, unheard: list | None = None):
        """After a barge-in: items whose line was heard are done; the rest are due again at the next quiet moment."""
        def norm(x):
            return " ".join(str(x).split())

        def touches(piece, line):   # a spoken piece is part of the line (split lines), or the line plus a prefix
            return bool(piece) and (piece in line or line in piece)

        heard_n = [norm(h) for h in heard or []]
        unheard_n = [norm(u) for u in unheard or []]
        with self.lock:
            for it in self.items():
                if it["id"] not in self.inflight:
                    continue
                line = norm(spoken_line(it))
                if any(touches(h, line) for h in heard_n) and not any(touches(u, line) for u in unheard_n):
                    self._remove(it)
                else:
                    self.inflight.pop(it["id"], None)

    def requeue_inflight(self):
        with self.lock:
            self.inflight.clear()
