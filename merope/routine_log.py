"""What routines remember between runs, kept out of config.json (it changes every few minutes): the watcher's last
look per routine, whether each routine's recent results were opened or heard, the open "Keep running?" questions,
and notices to say when the user is back. data/jobs/routine_state.json.

Unread routines (Grok Bot's spend guard): when the last UNREAD_LIMIT results of a routine were never opened or heard,
Merope asks once "Keep running <routine>?". No answer (by the routine's next run, or ASK_WAIT_S) or "no" pauses it,
and she says so the next time the user is back.
"""
import json
import threading
import time
import traceback
from pathlib import Path

UNREAD_LIMIT = 3
KEEP_RESULTS = 6
ASK_WAIT_S = 12 * 3600
UNREAD_REASON = "paused: nobody opened its last results"


class RoutineLog:
    def __init__(self, path: Path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self.lock = threading.RLock()
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.data, dict):
                self.data = {}
        except (OSError, ValueError):
            self.data = {}

    def save(self):
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                traceback.print_exc()

    def _sec(self, name) -> dict:
        return self.data.setdefault(name, {})

    # ---- watcher memory
    def watch_state(self, rid) -> dict:
        with self.lock:
            return dict(self._sec("watch").get(rid) or {})

    def set_watch_state(self, rid, st: dict):
        with self.lock:
            self._sec("watch")[rid] = st
            self.save()

    # ---- results opened or heard
    def add_result(self, rid, job_id, title=""):
        with self.lock:
            rows = [x for x in self._sec("results").get(rid, []) if x.get("job") != job_id]
            rows.append({"job": job_id, "at": self.clock(), "seen": False, "title": title})
            self._sec("results")[rid] = rows[-KEEP_RESULTS:]
            self.save()

    def mark_seen(self, job_id) -> str | None:
        """A result was opened or heard. Returns its routine id (None if the job wasn't a routine result)."""
        if not job_id:
            return None
        with self.lock:
            for rid, rows in self._sec("results").items():
                for x in rows:
                    if x.get("job") == job_id and not x.get("seen"):
                        x["seen"] = True
                        self.save()
                        return rid
        return None

    def unread(self, rid) -> int:
        """Results in a row (newest backwards) nobody opened or heard."""
        n = 0
        with self.lock:
            for x in reversed(self._sec("results").get(rid, [])):
                if x.get("seen"):
                    break
                n += 1
        return n

    def unread_all(self) -> dict:
        with self.lock:
            return {rid: sum(1 for x in rows if not x.get("seen")) for rid, rows in self._sec("results").items()
                    if any(not x.get("seen") for x in rows)}

    def clear_results(self, rid):
        with self.lock:
            for x in self._sec("results").get(rid, []):
                x["seen"] = True
            self.save()

    # ---- the one "Keep running?" question
    def asked(self, rid) -> dict | None:
        with self.lock:
            return self._sec("asked").get(rid)

    def set_asked(self, rid, card=None):
        with self.lock:
            self._sec("asked")[rid] = {"at": self.clock(), "card": card}
            self.save()

    def clear_asked(self, rid):
        with self.lock:
            self._sec("asked").pop(rid, None)
            self.save()

    # ---- things to say when the user is back
    def add_notice(self, text):
        with self.lock:
            rows = self.data.setdefault("notices", [])
            if text not in [x["text"] for x in rows]:
                rows.append({"text": text, "at": self.clock()})
            self.data["notices"] = rows[-10:]
            self.save()

    def notices(self) -> list:
        with self.lock:
            return [x["text"] for x in self.data.get("notices", [])]

    def take_notices(self) -> list:
        with self.lock:
            rows = self.data.pop("notices", [])
            if rows:
                self.save()
            return [x["text"] for x in rows]

    def forget(self, rid):
        with self.lock:
            for sec in ("watch", "results", "asked"):
                self._sec(sec).pop(rid, None)
            self.save()
