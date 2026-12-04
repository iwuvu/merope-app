"""Jobs, routines and connections: the actions and row builders behind the Jobs page and the Agents / Routines /
Integrations settings pages (no Qt here; merope/ui/jobs_backend.py wraps these in QObjects).

Blocking helpers (approve, add_routine's approval) run off the GUI thread (they show a consent card).
`mgr` is a jobs.JobManager, or a CfgOnly adapter when the Claude Code CLI is missing (connections and routines
can still be edited; nothing runs).
"""
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import agents_cast as ac
from . import jobs_core as core

HOSTED_NOTE = ("Apps such as Gmail, Outlook, Jira or Slack: add them as a remote MCP server (type http, the "
               "server URL, and its API token; the token is encrypted in secrets.bin with Windows DPAPI and sent as "
               "\"Authorization: Bearer …\"), or add your own MCP server as a command (stdio). Hosted OAuth catalogs "
               "(e.g. Composio) give you such a URL. Jobs only see enabled connections.")

BROWSER_NOTE = ("Lets jobs open and read web pages in their own browser window (Playwright MCP). It downloads "
                "the package with npx the first time a job uses it, so Node.js needs to be installed.")

STATE_LABELS = {"Queued": "Queued", "Working": "Working", "NeedsYou": "Needs you", "Done": "Done",
                "Check": "Needs a look", "Failed": "Failed", "Stopped": "Stopped"}


def bg(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


class CfgOnly:
    """Stand-in for JobManager when the CLI is missing: same config views, nothing runs."""

    def __init__(self, app):
        self.app = app
        self.listeners = []
        self.exe = None
        self.cfg.setdefault("connections", [dict(core.BROWSER_DEFAULT)])

    @property
    def cfg(self) -> dict:
        return self.app.cfg.setdefault("jobs", {})

    @property
    def routines(self) -> list:
        return self.app.cfg.setdefault("routines", [])

    def save_cfg(self):
        try:
            self.app.save_config()
        except Exception:  # noqa: BLE001
            pass

    def changed(self, job=None, force=True):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def add_routine(self, req: dict, approved: bool) -> dict:
        r = core.normalize_routine(req)
        r["approved"] = bool(approved)
        self.routines.append(r)
        self.save_cfg()
        self.changed()
        return r

    def routine_busy(self, rid) -> bool:
        return False


# ------------------------------------------------------------------------------------------ time words
def _parse_time(value) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value))
        return datetime.fromisoformat(str(value))
    except (ValueError, OSError, OverflowError):
        return None


def ago(value, now: datetime | None = None) -> str:
    """'just now', '4 min ago', '3 h ago', 'yesterday', 'Mon 14:05', '12 Mar'."""
    t = _parse_time(value)
    if t is None:
        return ""
    now = now or datetime.now()
    s = (now - t).total_seconds()
    if s < 45:
        return "just now"
    if s < 3600:
        return f"{max(1, round(s / 60))} min ago"
    if s < 6 * 3600 or t.date() == now.date():
        return f"{round(s / 3600)} h ago"
    if t.date() == (now - timedelta(days=1)).date():
        return "yesterday"
    if s < 6 * 86400:
        return t.strftime("%a %H:%M")
    return f"{t.day} {t.strftime('%b')}"


def when_words(t: datetime | None, now: datetime | None = None) -> str:
    """A future moment: 'in 4 min', '14:30', 'tomorrow 09:00', 'Tue 09:00'."""
    if t is None:
        return ""
    now = now or datetime.now()
    s = (t - now).total_seconds()
    if s <= 60:
        return "any moment"
    if s < 3600:
        return f"in {round(s / 60)} min"
    if t.date() == now.date():
        return t.strftime("%H:%M")
    if t.date() == (now + timedelta(days=1)).date():
        return "tomorrow " + t.strftime("%H:%M")
    return t.strftime("%a %H:%M")


# ------------------------------------------------------------------------------------------ jobs
def job_agent(j: dict, cfg: dict | None = None) -> dict:
    """The job's persona (older jobs without an `agent` get one from the rules, for display)."""
    key = j.get("agent") or ac.classify_rules(j.get("task") or j.get("title") or "")[0]
    return ac.persona(cfg, key)


def job_row(j: dict, running=(), now: datetime | None = None, cfg: dict | None = None) -> dict:
    state = j.get("state") or "Working"
    agent = job_agent(j, cfg)
    keep_going = state == "NeedsYou" and bool(j.get("keep_going"))
    can_retry = state in ("Failed", "Stopped", "Check") and j["id"] not in running
    can_reply = bool(j.get("session_id")) and state not in ("Working", "Queued") and j["id"] not in running
    line = j.get("ask") or (j.get("error") if state == "Failed" else "") or \
        (j.get("check_reason") if state == "Check" else "") or j.get("detail") or ""
    if line.strip().lower() in (state.lower(), STATE_LABELS.get(state, state).lower(), "starting"):
        line = ""
    line = " ".join((line or j.get("task") or "").split())
    return {"id": j["id"], "title": j.get("title") or "Job", "state": state,
            "stateLabel": STATE_LABELS.get(state, state),
            "detail": line[:140],
            "task": j.get("task") or "", "summary": j.get("summary") or "", "answer": j.get("answer") or "",
            "ask": j.get("ask") or "", "error": j.get("error") or "", "progress": j.get("detail") or "",
            "created": ago(j.get("created"), now), "updated": ago(j.get("updated"), now),
            "runs": int(j.get("runs") or 0), "folder": str(Path(j.get("folder") or "") / "output") if j.get("folder") else "",
            "routine": bool(j.get("routine_id")), "canReply": can_reply and not keep_going,
            "active": state in ("Queued", "Working"),
            "agentKey": agent["key"], "agentName": agent["name"], "agentRole": agent["role"],
            "agentColor": agent["color"], "agentChosen": j.get("agent_source") == "user",
            "canRetry": can_retry, "keepGoing": keep_going,
            "doneWhen": j.get("done_when") or "", "evidence": j.get("evidence") or "",
            "checkReason": j.get("check_reason") or "", "canAccept": state == "Check",
            "retryLabel": "Retry" if not j.get("session_id") else "Retry from where it stopped"}


RECENT_DONE = 10    # finished one-off jobs kept in the list


def job_rows(mgr, now: datetime | None = None, archived: bool = False) -> list[dict]:
    """Newest first, for the Jobs list model. archived=True lists only archived jobs."""
    running = set(getattr(mgr, "running", ()) or ())
    cfg = getattr(getattr(mgr, "app", None), "cfg", None)
    jobs = [j for j in mgr.store.list(include_archived=True) if bool(j.get("archived")) == archived]
    if archived:
        return [job_row(j, running, now, cfg) for j in reversed(jobs)]
    # Running, waiting and recurring jobs on top; finished one-off jobs below, newest first, at most RECENT_DONE.
    live = ("Queued", "Working", "NeedsYou")
    top = [j for j in reversed(jobs) if j.get("state") in live or j.get("routine_id")]
    done = [j for j in reversed(jobs) if not (j.get("state") in live or j.get("routine_id"))][:RECENT_DONE]
    return [job_row(j, running, now, cfg) for j in top + done]


def archived_count(mgr) -> int:
    return sum(1 for j in mgr.store.list(include_archived=True) if j.get("archived"))


def unarchive(mgr, jid) -> str:
    """Bring an archived job back to the Jobs list."""
    if not mgr.store.get(jid):
        return f"error: no job {jid}"
    mgr.store.update(jid, archived=False)
    mgr.changed()
    return "ok"


def set_agent(mgr, jid, key) -> str:
    """The user picks the agent for a job (JobManager.set_agent, or the store directly for stand-ins)."""
    if hasattr(mgr, "set_agent"):
        return mgr.set_agent(jid, key)
    if key not in ac.KEYS or not mgr.store.get(jid):
        return "error: no such job or agent"
    mgr.store.update(jid, agent=key, agent_source="user")
    mgr.changed()
    return "ok"


def retry(mgr, jid) -> str:
    if hasattr(mgr, "retry"):
        return mgr.retry(jid)
    job = mgr.store.get(jid)
    if not job:
        return f"error: no job {jid}"
    going = job.get("state") == "NeedsYou" and job.get("keep_going")
    mgr.store.update(jid, state="Queued", error="", ask="", keep_going=False, retryable=False,
                     detail="Keeping going" if going else "Retrying")
    mgr.changed()
    return "ok: " + ("keeping going" if going else "retrying")


# ------------------------------------------------------------------------------------------ the cast
def cast_rows(cfg: dict | None, default_voice: str = "") -> list[dict]:
    from .ui.voices import describe
    rows = []
    for p in ac.cast(cfg):
        v = describe(p["voice"])
        rows.append({"id": p["key"], "key": p["key"], "name": p["name"], "role": p["role"], "color": p["color"],
                     "voice": p["voice"], "voiceLabel": f"{v['name']} · {v['accent']} {v['gender'].lower()}".strip(),
                     "speed": p["speed"], "personality": p["personality"], "edited": p["edited"],
                     "sameAsMerope": p["voice"] == default_voice})
    return rows


def preview_agent(app, key: str) -> str:
    """Speak the agent's hello in its own voice (the Speaker's default voice is untouched)."""
    p = ac.persona(app.cfg, key)
    line = ac.preview_line(p)
    soul = getattr(app, "soul", None)
    if soul is not None:      # her character voice (blend, pitch, room effect: merope/soul/voicefx.py)
        try:
            k = soul.key_for(p["name"]) or {"writing": "maia", "research": "electra", "plan": "alcyone",
                                            "shopping": "taygete", "data": "celaeno", "web": "asterope"}.get(key)
            if k:
                soul.speak(k, line)
                return line
        except Exception:  # noqa: BLE001
            pass
    sp = getattr(app, "speaker", None)
    try:
        if sp is not None:
            sp.say(line, voice=p["voice"], speed=p["speed"])
            return line
    except TypeError:
        pass
    app.speak(line)
    return line


def voice_options(available=None) -> list[dict]:
    from .ui.voices import voice_list
    return [{"value": v["id"], "label": f"{v['name']} · {v['accent']} {v['gender'].lower()}"}
            for v in voice_list(available)]


def open_output(mgr, jid):
    out = mgr.output_dir(jid)
    if out:
        out.mkdir(parents=True, exist_ok=True)
        from .oshelp import startfile
        startfile(out)   # os.startfile on Windows, `open` on macOS


# ------------------------------------------------------------------------------------------ routines
def routine_status(mgr, r: dict, now: datetime | None = None) -> tuple[str, str]:
    """(chip text, tone) for a routine."""
    if mgr.routine_busy(r.get("id")):
        return "Running now", "success"
    if not r.get("approved"):
        return "Needs your OK", "gold"
    if r.get("paused_reason"):
        if "nobody" in str(r["paused_reason"]):
            return "Paused: results unread", "gold"
        n = int(r.get("failures") or core.MAX_FAILURES)
        return f"Paused after {n} failed runs", "danger"
    if not r.get("enabled"):
        return "Off", "neutral"
    if int(r.get("failures") or 0) > 0:
        return "Last run failed", "danger"
    if r.get("watch_error"):
        return "Can't look at its source", "danger"
    if r.get("watch"):
        return "Watching", "accent"
    nxt = core.next_due(r, now)
    return (f"Next {when_words(nxt, now)}" if nxt else "Off"), "accent"


def describe_when(r: dict) -> str:
    """'Daily at 07:30', 'Every 3 hours', 'Every 7 days', 'Every 45 minutes', 'Weekdays at 08:00', 'When ...'."""
    if r.get("watch") or r.get("cron") or r.get("days") or r.get("tz") or r.get("once_at"):
        d = core.describe_routine(r)
        return d[:1].upper() + d[1:]
    if r.get("at"):
        return f"Daily at {r['at']}"
    try:
        m = float(r.get("every_minutes"))
    except (TypeError, ValueError):
        return "Not scheduled"
    for size, unit in ((1440, "day"), (60, "hour")):
        if m >= size and m % size == 0:
            n = int(m // size)
            return f"Every {unit}" if n == 1 else f"Every {n} {unit}s"
    return f"Every {m:g} minutes"


def routine_rows(mgr, now: datetime | None = None) -> list[dict]:
    rows = []
    for x in mgr.routines:
        chip, tone = routine_status(mgr, x, now)
        state = "on" if x.get("enabled") else ("paused" if x.get("paused_reason") else "off")
        when = describe_when(x)
        rows.append({"id": x["id"], "title": x.get("title") or "Routine", "task": x.get("task", ""),
                     "when": when, "state": state, "chip": chip, "tone": tone,
                     "approved": bool(x.get("approved")), "enabled": bool(x.get("enabled")),
                     "failures": int(x.get("failures", 0)), "paused_reason": x.get("paused_reason", ""),
                     "lastRun": ago(x.get("last_run"), now), "busy": chip == "Running now"})
    return rows


def find_routine(mgr, rid):
    return next((r for r in mgr.routines if r.get("id") == rid), None)


def approve(app, mgr, r):
    """Blocking (consent card). Approves and enables the routine, or leaves it disabled."""
    detail = (f"Title: {r['title']}\nTask: {r['task']}\nWhen: {core.describe_routine(r)}\n\n"
              f"Each run starts a background job (Claude Code, your subscription) without asking again.")
    ok = app.consent(f"Create routine: {r['title']}", detail, allow_label="Create routine", can_always=False) == "allow"
    if ok:
        r["approved"], r["enabled"] = True, True
        r["failures"], r["paused_reason"] = 0, ""
    else:
        r["enabled"] = False
    mgr.save_cfg()
    mgr.changed()
    return ok


_approve = approve  # old name


def toggle_routine(app, mgr, rid):
    """Enable/disable; an unapproved routine asks for approval instead (in a thread)."""
    r = find_routine(mgr, rid)
    if not r:
        return
    if not r.get("approved"):
        return bg(approve, app, mgr, r)
    r["enabled"] = not r.get("enabled")
    if r["enabled"]:
        r["failures"], r["paused_reason"] = 0, ""
    mgr.save_cfg()
    mgr.changed()


def delete_routine(mgr, rid):
    r = find_routine(mgr, rid)
    if r:
        mgr.routines.remove(r)
        mgr.save_cfg()
        mgr.changed()


def run_routine_now(mgr, rid) -> bool:
    r = find_routine(mgr, rid)
    if r and r.get("approved") and hasattr(mgr, "start"):
        bg(mgr.start, r["task"], r["title"], r["id"], False)
        return True
    return False


def check_routine(title: str, task: str, mode: str, value: str) -> tuple[dict | None, dict]:
    """Friendly validation for the New routine form: (request or None, {field: message})."""
    errors = {}
    task = (task or "").strip()
    value = str(value or "").strip()
    if len(task) < 3:
        errors["task"] = "Say what the job should do each time."
    req = {"title": (title or "").strip()[:80], "task": task}
    if mode == "daily":
        if not core.valid_at(value):
            errors["when"] = "Use a 24-hour time like 07:30."
        else:
            req["at"] = value
    else:
        try:
            n = float(value)
        except ValueError:
            n = -1
        if n < 5:
            errors["when"] = "Use a number of minutes, 5 or more."
        elif n > 7 * 24 * 60:
            errors["when"] = "Use at most a week (10080 minutes)."
        else:
            req["every_minutes"] = int(n) if n == int(n) else n
    if errors:
        return None, errors
    try:
        core.normalize_routine(req)
    except ValueError as e:
        return None, {"when": str(e)}
    return req, {}


def add_routine(app, mgr, title: str, task: str, when: str) -> str | None:
    """Validate, add (unapproved) and ask for approval in a thread. Returns an error message or None.
    when: "HH:MM" (daily) or a number of minutes."""
    when = (when or "").strip()
    req, errors = check_routine(title, task, "daily" if ":" in when else "every", when)
    if errors:
        return " ".join(errors.values())

    def go():
        r = mgr.add_routine(req, approved=False)
        approve(app, mgr, r)
    bg(go)
    return None


# ------------------------------------------------------------------------------------------ connections
def _has_token(name) -> bool:
    try:
        from . import jobs
        return bool(jobs._secret_get(core.safe_name(name)))
    except Exception:  # noqa: BLE001
        return False


def connection_rows(mgr, has_token=_has_token) -> list[dict]:
    rows = []
    for i, x in enumerate(mgr.cfg.get("connections", [])):
        http = x.get("type") == "http"
        target = x.get("url") if http else " ".join([x.get("command", "")] + list(x.get("args") or []))
        name = x.get("name") or "server"
        browser = name == "browser" and "playwright" in (target or "").lower()
        rows.append({"id": name, "index": i, "name": name, "title": "Browser" if browser else name, "type": x.get("type", "stdio"),
                     "kind": "Remote server" if http else "Command on this PC", "enabled": bool(x.get("enabled")),
                     "target": target or "", "note": BROWSER_NOTE if browser else x.get("note", ""),
                     "browser": browser, "hasToken": bool(has_token(name)),
                     "headers": ", ".join(sorted((x.get("headers") or {}).keys())),
                     "env": ", ".join(sorted((x.get("env") or {}).keys()))})
    return rows


def _conns(mgr):
    return mgr.cfg.setdefault("connections", [])


def set_connection(mgr, name, enabled: bool):
    c = next((x for x in _conns(mgr) if x.get("name") == name), None)
    if c:
        c["enabled"] = bool(enabled)
        mgr.save_cfg()


def toggle_connection(mgr, name):
    c = next((x for x in _conns(mgr) if x.get("name") == name), None)
    if c:
        set_connection(mgr, name, not c.get("enabled"))


def remove_connection(mgr, name):
    c = next((x for x in _conns(mgr) if x.get("name") == name), None)
    if c:
        _conns(mgr).remove(c)
        try:
            from . import jobs
            jobs._secret_set(core.safe_name(c.get("name")), "")
        except Exception:  # noqa: BLE001
            pass
        mgr.save_cfg()


_HEADER = re.compile(r"^\s*([A-Za-z0-9!#$%&'*+.^_`|~-]+)\s*:\s*(.*?)\s*$")
_ENV = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def parse_pairs(text: str, kind: str) -> tuple[dict, str]:
    """Lines "Name: value" (kind "headers") or "NAME=value" (kind "env") -> (dict, error message or "")."""
    out = {}
    pat = _HEADER if kind == "headers" else _ENV
    for n, line in enumerate((text or "").splitlines(), 1):
        if not line.strip() or line.strip().startswith("#"):
            continue
        m = pat.match(line)
        if not m:
            hint = "Name: value" if kind == "headers" else "NAME=value"
            return {}, f"Line {n} should look like {hint}."
        out[m.group(1)] = m.group(2)
    return out, ""


def add_connection(mgr, name: str, kind: str, target: str, token: str = "", enabled: bool = True,
                   headers: dict | None = None, env: dict | None = None) -> tuple[bool, str]:
    """kind "http" (target = URL) or "stdio" (target = command line). headers (http) / env (stdio) are passed
    through to the MCP config as given (not secret: put secrets in token). Returns (ok, message for the user)."""
    n = core.safe_name(name)
    tgt = (target or "").strip()
    if not (name or "").strip():
        return False, "Give the connector a name."
    if not tgt:
        return False, "Give a server URL." if kind == "http" else "Give the command that starts the server."
    if any(core.safe_name(c.get("name")) == n for c in _conns(mgr)):
        return False, f"A connector named {n} exists already."
    if kind == "http":
        if not re.match(r"^https?://[^\s/]+", tgt):
            return False, "The URL should start with https:// (or http:// for a server on this PC)."
        entry = {"name": n, "enabled": bool(enabled), "type": "http", "url": tgt}
        if headers:
            entry["headers"] = {str(k): str(v) for k, v in headers.items()}
    else:
        parts = tgt.split()
        if parts[0].lower() in ("npx", "npm", "uvx", "pnpm") or parts[0].lower().endswith(".cmd"):
            parts = ["cmd", "/c"] + parts  # Windows needs cmd /c for .cmd launchers
        entry = {"name": n, "enabled": bool(enabled), "type": "stdio", "command": parts[0], "args": parts[1:],
                 "env": {str(k): str(v) for k, v in (env or {}).items()}}
    tok = (token or "").strip()
    if tok:
        try:
            from . import jobs
            jobs._secret_set(n, tok)
        except Exception as e:  # noqa: BLE001
            return False, f"Couldn't store the token: {e}"
        if entry["type"] == "stdio":
            entry["token_env"] = "API_TOKEN"
    entry["added"] = time.time()
    _conns(mgr).append(entry)
    mgr.save_cfg()
    return True, f"Added {n}." + (" The token is stored encrypted." if tok else "")
