"""Check after update: a new build must stay up 2 minutes, or Merope goes back by herself.

  1. An archive update is applied (merope/updater.py apply_blob): mark_applied() writes data/update_applied.json
     {to, from, version}.
  2. The first start after that (main() calls startup() early, before the plugins): the build running is checked
     against "to" (verify-after-relaunch, MER-E0107 if it differs) and data/update_probation.json starts {sha,
     starts: 1}.
  3. A start that stays up GOOD_AFTER_S (120 s) marks the build good: the probation file goes.
  4. Every later start while on probation counts one more start. A start that never reached 120 s crashed or was
     quit. After MAX_FAILED_STARTS (2) such starts, startup() says "rollback": the caller runs updater.rollback(),
     calls rolled_back(), and restarts into the old code. The bad build's sha goes into data/update_bad.json so it
     is never installed again (a newer build is), and data/update_rollback_notice.json makes her tell the user on
     the next start (take_notice()).

Git checkouts (the dev PC) never write the applied marker, so none of this runs there.
"""
import json
import threading
import time
from pathlib import Path

GOOD_AFTER_S = 120
MAX_FAILED_STARTS = 2


class Guard:
    def __init__(self, data: Path, clock=time.time):
        self.data = Path(data)
        self.clock = clock
        self.applied = self.data / "update_applied.json"
        self.probation = self.data / "update_probation.json"
        self.notice = self.data / "update_rollback_notice.json"
        self.bad_file = self.data / "update_bad.json"

    # ---- files
    def _read(self, p: Path):
        try:
            v = json.loads(p.read_text(encoding="utf-8"))
            return v if isinstance(v, (dict, list)) else None
        except (OSError, ValueError):
            return None

    def _write(self, p: Path, obj):
        self.data.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(obj), encoding="utf-8")
        tmp.replace(p)

    def _drop(self, p: Path):
        try:
            p.unlink()
        except OSError:
            pass

    # ---- the steps
    def mark_applied(self, to_sha: str, from_sha: str = "", version: str = "", from_version: str = ""):
        self._write(self.applied, {"to": to_sha, "from": from_sha, "version": version,
                                   "from_version": from_version, "at": self.clock()})

    def on_start(self, running_sha: str) -> str:
        """'none', 'probation', 'not_loaded' or 'rollback' (the caller rolls back)."""
        a = self._read(self.applied)
        if isinstance(a, dict):
            self._drop(self.applied)
            if a.get("to") and a["to"] != running_sha:
                return "not_loaded"
            self._write(self.probation, {"sha": running_sha, "from": a.get("from", ""),
                                         "version": a.get("version", ""), "from_version": a.get("from_version", ""),
                                         "starts": 1, "at": self.clock()})
            return "probation"
        p = self._read(self.probation)
        if not isinstance(p, dict):
            return "none"
        if p.get("sha") != running_sha:      # another build runs now (a manual rollback, a reinstall)
            self._drop(self.probation)
            return "none"
        p["starts"] = int(p.get("starts", 1)) + 1
        p["at"] = self.clock()
        self._write(self.probation, p)
        return "rollback" if p["starts"] - 1 >= MAX_FAILED_STARTS else "probation"

    def on_probation(self) -> dict | None:
        p = self._read(self.probation)
        return p if isinstance(p, dict) else None

    def mark_good(self) -> bool:
        if self.probation.exists():
            self._drop(self.probation)
            return True
        return False

    def rolled_back(self, to_name: str = "") -> dict:
        p = self.on_probation() or {}
        bad = self.bad()
        if p.get("sha"):
            bad.add(p["sha"])
            self._write(self.bad_file, sorted(bad))
        note = {"bad_version": p.get("version", ""), "bad_sha": p.get("sha", ""), "to": to_name,
                "to_version": p.get("from_version", ""), "starts": p.get("starts", 0), "at": self.clock()}
        self._write(self.notice, note)
        self._drop(self.probation)
        return note

    def take_notice(self) -> dict | None:
        n = self._read(self.notice)
        self._drop(self.notice)
        return n if isinstance(n, dict) else None

    def bad(self) -> set:
        v = self._read(self.bad_file)
        return {str(x) for x in v} if isinstance(v, list) else set()


def guard(root: Path | None = None) -> Guard:
    from .config import ROOT
    return Guard((root or ROOT) / "data")


def startup(root: Path | None = None, running_sha: str | None = None, timer=threading.Timer) -> str:
    """Called once, early in main(). Rolls back (and asks for a restart) when the build failed twice; otherwise
    starts the 120 s timer that marks a build on probation good. Returns on_start's verdict."""
    from . import errors, updater
    from .config import ROOT
    root = root or ROOT
    g = Guard(root / "data")
    sha = running_sha if running_sha is not None else updater.read_build(root / "BUILD")[0]
    verdict = g.on_start(sha)
    if verdict == "not_loaded":
        errors.log("MER-E0107", f"running {sha[:7] or '?'} after an update restart", prefix="[update]")
    elif verdict == "rollback":
        msg = updater.rollback(root)
        if msg.startswith("rolled back"):
            n = g.rolled_back(msg.split()[-1])
            errors.log("MER-E0106", f"{n['bad_version'] or n['bad_sha'][:7]} failed {n['starts'] - 1} starts; {msg}",
                       prefix="[update]")
        else:
            g.mark_good()     # nothing to go back to: stop counting
            verdict = "probation"
    if verdict == "probation":
        t = timer(GOOD_AFTER_S, lambda: g.mark_good() and print("[update] new build stayed up 2 minutes: good",
                                                                 flush=True))
        t.daemon = True
        t.start()
    return verdict
