"""Loud failures: nothing fails silently (Nod's "a run that doesn't happen tells you why", findings/12 idea D).

A routine that fails, a job stopped because Claude Code is signed out or out of credits, or a watch that keeps
erroring raises ONE clear notice, in three places at once:
  - a card (the consent card, non-blocking) whose button is the Fix: Sign in / Retry / Pause routine / Resume;
  - the face's error state (app.set_state("error", ...)): the island, notch and cursor all show it;
  - Telegram, when it is set up (app.telegram.notify), with the same words.
Repeats are grouped: the same problem (kind + routine or job) while its notice is open only counts up
("3 times since 08:10") and is not announced again. clear() closes it when the thing works again.

data/jobs/alarms.json: {key: {kind, title, reason, fix, fix_label, count, first, last, open, job_id, routine_id,
                              told}}
Kinds: signed_out, credits, routine, watch, job.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import traceback
from pathlib import Path

GROUP_S = 12 * 3600           # an open notice older than this is announced again on the next failure
FIX_LABEL = {"sign_in": "Sign in", "retry": "Retry", "pause": "Pause routine", "resume": "Resume routine",
             "open": "Open Jobs"}
CREDITS_RE = re.compile(r"(?i)credit balance (?:is )?too low|out of (?:credits|extra usage)|insufficient (?:credit|"
                        r"balance|quota)|usage limit (?:reached|exceeded)|(?:5-hour|weekly|session) limit reached|"
                        r"limit reached\b.*\b(?:resets?|upgrade)|billing|payment required|402\b")


def classify(err: str) -> str | None:
    """signed_out | credits for a Claude Code failure that only the user can fix, else None."""
    e = str(err or "")
    try:
        from .login import is_expired_error
        if is_expired_error(e):
            return "signed_out"
    except Exception:  # noqa: BLE001
        if re.search(r"(?i)not logged in|please run /login|authentication_error", e):
            return "signed_out"
    if CREDITS_RE.search(e):
        return "credits"
    return None


class Alarms:
    def __init__(self, app, path, clock=time.time):
        self.app = app
        self.path = Path(path)
        self.clock = clock
        self.lock = threading.RLock()
        self.fixes: dict = {}          # fix name -> fn(alarm) -> str   (jobs.py registers retry / pause / resume)

    # ---- store
    def load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, d: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def open(self) -> list[dict]:
        return [dict(a, key=k) for k, a in self.load().items() if a.get("open")]

    # ---- raise / clear
    def raise_(self, kind: str, title: str, reason: str, fix: str = "open", *, key: str | None = None,
               job_id: str | None = None, routine_id: str | None = None) -> dict:
        """Record a failure; the first one of a group is announced loudly, repeats only count up."""
        key = key or f"{kind}:{routine_id or job_id or 'all'}"
        now = self.clock()
        with self.lock:
            d = self.load()
            a = d.get(key)
            fresh = a is None or not a.get("open") or now - float(a.get("told") or 0) > GROUP_S
            if a is None or not a.get("open"):
                a = {"kind": kind, "first": now, "count": 0}
            a.update(title=str(title)[:120], reason=str(reason)[:400], fix=fix, fix_label=FIX_LABEL.get(fix, "Open"),
                     last=now, open=True, job_id=job_id, routine_id=routine_id)
            a["count"] = int(a.get("count") or 0) + 1
            if fresh:
                a["told"] = now
            d[key] = a
            self._save(d)
        out = dict(a, key=key, announced=fresh)
        if fresh:
            self._tell(out)
        return out

    def clear(self, key: str | None = None, *, kind: str | None = None, routine_id=None, job_id=None) -> int:
        """The problem is gone (signed in again, the routine ran fine): close its notice. -> how many closed."""
        n = 0
        with self.lock:
            d = self.load()
            for k, a in d.items():
                if not a.get("open"):
                    continue
                if key is not None and k != key:
                    continue
                if kind is not None and a.get("kind") != kind:
                    continue
                if routine_id is not None and a.get("routine_id") != routine_id:
                    continue
                if job_id is not None and a.get("job_id") != job_id:
                    continue
                a["open"] = False
                a["closed"] = self.clock()
                n += 1
            if n:
                self._save(d)
        return n

    @staticmethod
    def text(a: dict) -> str:
        times = ""
        if int(a.get("count") or 1) > 1:
            times = f" ({a['count']} times since {time.strftime('%H:%M', time.localtime(a.get('first') or 0))})"
        return f"{a['title']}{times}: {a['reason']}"

    # ---- the three places
    def _tell(self, a: dict):
        line = self.text(a)
        try:
            self.app.set_state("error", a["title"][:40])
        except Exception:  # noqa: BLE001
            pass
        try:
            self.app.log("sys", line)
        except Exception:  # noqa: BLE001
            pass
        self._telegram(a, line)
        threading.Thread(target=self._card, args=(a,), daemon=True, name=f"alarm-{a['key']}").start()

    def _telegram(self, a: dict, line: str):
        link = getattr(self.app, "telegram", None)
        if link is None or not getattr(link, "bot", None):
            return
        try:
            if not (link.cfg.get("owner") and link.cfg.get("notify", True)):
                return
            link.notify(f"⚠️ {line}\nFix: {a.get('fix_label', 'Open')} (on the computer, or tell me here)")
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _card(self, a: dict):
        detail = f"{a['reason']}\n\nFix: {a['fix_label']}."
        try:
            cq = getattr(self.app, "consents", None)
            if cq is not None and hasattr(cq, "request_async"):
                try:
                    _card, done, box = cq.request_async(a["title"], detail, a["fix_label"], False)
                except TypeError:
                    _card, done, box = cq.request_async(a["title"], detail, a["fix_label"])
                done.wait()
                verdict = box.get("r")
            else:
                verdict = self.app.consent(a["title"], detail, allow_label=a["fix_label"], can_always=False)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return
        if verdict in ("allow", "always"):
            self.fix(a["key"])

    def fix(self, key: str) -> str:
        a = self.load().get(key)
        if not a:
            return "error: that notice is gone"
        name = a.get("fix")
        try:
            if name == "sign_in":
                opener = getattr(self.app, "open_login", None)
                if opener is not None:
                    opener("claude_cli")
                msg = "ok: opened the Claude sign-in"
            elif name in self.fixes:
                msg = str(self.fixes[name](dict(a, key=key)))
            elif name == "open":
                op = getattr(self.app, "open_page", None)
                if op is not None:
                    op("jobs")
                msg = "ok: opened Jobs"
            else:
                return f"error: no fix for {name}"
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return f"error: {e}"
        if not msg.startswith("error"):
            self.clear(key)
        return msg


def get(app, data_dir) -> Alarms:
    a = app.__dict__.get("alarms") if hasattr(app, "__dict__") else None
    if a is None or Path(getattr(a, "path", "")).parent != Path(data_dir):
        a = Alarms(app, Path(data_dir) / "alarms.json")
        try:
            app.alarms = a
        except AttributeError:
            pass
    return a
