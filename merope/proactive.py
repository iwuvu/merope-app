"""Proactive moments (HeyClicky's ProactiveCoordinator lanes, re-created locally), all behind a quiet-context check.

  - morning greeting: once a day, on the first keyboard/mouse activity inside the morning window, a short spoken
    greeting with a small drawn "good morning" flourish
  - meeting countdown: an ICS calendar feed (any private iCal URL), fetched every 10 min; 2 minutes before a
    meeting Merope says "<title> starts in 2 minutes" and draws a note (+ a Join button for Teams/Zoom/Meet links)
  - morning brief (merope/morning_brief.py, on by default): at the first activity after 06:00, at most three
    sentences and a small card with what needs the user (approvals, sister questions, failed or unread routines,
    today's Google Calendar). It carries the morning greeting when both are on.
  - idle check-in (off by default): a short "need a hand?" after N minutes without talking to Merope
  - morning task ideas (config jobs.suggest_tasks, default off; Settings > Agents > Suggest agent tasks): once each
    morning, after the greeting and under the same quiet rules, the model suggests 2-4 background jobs from the
    user's memories and recent chat titles (no screenshot). They wait in the Jobs page's Suggestions section (Do it /
    Dismiss); no buttons are drawn on the screen. Cached per day in data/proactive.json ("suggestions").
    Every Do it / Dismiss is recorded per kind of idea ("suggestion_stats": acted / hidden); a kind hidden twice
    is not suggested again (Grok Bot's suggestion cards record ACTED / HIDDEN).

Quiet context (QuietContext.IsQuiet in HeyClicky): skip when a fullscreen app is in front, when Windows reports
busy / presentation / quiet time / Focus assist, when another app is using the microphone (on a call), or when
Merope itself is busy.

config.json "proactive": {"morning": true, "morning_window": ["05:00", "11:30"], "ics_url": "",
                          "lead_minutes": 2, "checkin_minutes": 0, "respect_focus_assist": true}
"""
import datetime as dt
import json
import os
import random
import re
import threading
import time
import traceback
import webbrowser

from . import snap, winutil
from .config import ROOT

STATE_PATH = ROOT / "data" / "proactive.json"
TICK_S = 5
FETCH_EVERY_S = 600
ARM_DELAY_S = 10        # HeyClicky's "greeting armed (10 s)"
FRESH_INPUT_S = 5       # input within this many seconds counts as "the user is here now"
STARTUP_GRACE_S = 20
SUGGEST_DELAY_S = 45    # task ideas come this long after the greeting
SUGGEST_PREFIX = "Start a background job: "
SUGGEST_DEFAULT = False  # jobs.suggest_tasks: off unless the user turns it on (Settings > Agents)
CHATS_DIR = ROOT / "data" / "chats"

GREETINGS = ["Good morning. I'm here whenever you need me.",
             "Morning. Hope today goes smoothly. Hold the key if you need a hand.",
             "Good morning. Ready when you are.",
             "Hey, good morning. Let's have a good day."]
CHECKINS = ["Need a hand with anything?", "Anything I can help with?"]
MEETING_HOSTS = ("teams.microsoft.com", "teams.live.com", "zoom.us", "meet.google.com", "webex.com",
                 "whereby.com", "gotomeeting.com", "meet.jit.si", "chime.aws")
OPEN_SCHEMES = ("http://", "https://", "msteams:", "zoommtg:", "zoomus:")


# ================================================================================================ quiet context
def quiet_reason(app=None, cfg=None, meeting=False) -> str | None:
    """Why Merope should stay quiet right now, or None. meeting=True lets Focus assist / quiet time through
    (a calendar reminder is something the user asked for), but never a fullscreen app or a call."""
    comp = getattr(app, "companions", None) if app is not None else None
    if not meeting and comp is not None and getattr(comp, "quiet", lambda: False)():
        return "user_quiet"   # the user asked Merope and Atlas to be quiet (merope/companions.py, builder V)
    if os.environ.get("MEROPE_IGNORE_QUIET_CONTEXT"):
        return None
    cfg = cfg if cfg is not None else (app.cfg.get("proactive", {}) if app else {})
    qh = cfg.get("quiet_hours") or []
    if not meeting and len(qh) == 2 and in_window(dt.datetime.now(), qh[0], qh[1]):
        return "quiet_hours"      # e.g. ["23:00", "07:00"]: only reminders and meetings speak
    if app is not None and not app.is_idle():
        return "busy"
    if winutil.is_fullscreen_foreground(snap.skip_pids):
        return "fullscreen"
    st = winutil.notification_state()
    if st in ("busy", "d3d_fullscreen", "presentation", "app"):
        return st
    if st in ("not_present", "quiet_time") and not meeting:
        return st
    if not meeting and cfg.get("respect_focus_assist", True):
        fa = winutil.focus_assist_profile()
        if fa:
            return "focus_assist"
    if winutil.mic_in_use_by_other():
        return "on_call"
    return None


# ================================================================================================ morning
def _hm(s: str) -> dt.time:
    h, m = (int(x) for x in str(s).split(":")[:2])
    return dt.time(h, m)


def in_window(now: dt.datetime, start="05:00", end="11:30") -> bool:
    """start <= now < end; a window past midnight (23:00-07:00) wraps."""
    s, e, t = _hm(start), _hm(end), now.time().replace(tzinfo=None)
    if s > e:
        return t >= s or t < e
    return s <= t < e


class Morning:
    """step() -> True when the greeting should fire now. Pure logic so it can be tested."""

    def __init__(self):
        self.armed_at = None

    def step(self, now: dt.datetime, idle_s: float, quiet: str | None, last_day: str | None,
             window=("05:00", "11:30")) -> bool:
        today = now.date().isoformat()
        if last_day == today or not in_window(now, *window):
            self.armed_at = None
            return False
        if idle_s > 120:                     # the user left again: wait for the next first moment
            self.armed_at = None
            return False
        if self.armed_at is None:
            if idle_s <= FRESH_INPUT_S:
                self.armed_at = now
            return False
        if (now - self.armed_at).total_seconds() < ARM_DELAY_S or quiet:
            return False
        self.armed_at = None
        return True


def morning_marks():
    return [{"type": "text", "x": 438, "y": 92, "text": "good morning"},
            {"type": "underline", "x1": 432, "x2": 566, "y": 124},
            {"type": "ring", "x": 590, "y": 84, "r": 9}]


# ================================================================================================ task ideas
SUGGEST_SYSTEM = (
    "You suggest background tasks for Merope's agents. An agent works on its own for 5-30 minutes with web search, "
    "reading and writing files in its own folder, and writing documents. Suggest 2 to 4 concrete, useful tasks for "
    "today for this person, based on what you know about them. Nothing that sends, posts, buys or signs in. "
    "Reply with one line per idea, exactly:\n"
    "IDEA: <the task, imperative, at most 10 words> | PLAN: <one short sentence: what the agent does and delivers>")

_IDEA = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])?\s*(?:\*\*)?IDEA(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.+?)\s*"
                   r"(?:\|\s*(?:\*\*)?PLAN(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.+?))?\s*$", re.I)
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+(.+?)\s*$")


def chat_titles(folder=None, n: int = 8) -> list[str]:
    """Titles of the most recent saved chats (data/chats/<id>.json)."""
    folder = folder or CHATS_DIR
    try:
        files = sorted(folder.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out = []
    for f in files[:40]:
        try:
            t = str(json.loads(f.read_text(encoding="utf-8")).get("title") or "").strip()
        except (OSError, ValueError, AttributeError):
            continue
        if t and t not in out:
            out.append(t[:80])
        if len(out) >= n:
            break
    return out


def memory_texts(app, n: int = 12) -> list[str]:
    store = getattr(app, "memory_store", None)
    items = list(getattr(store, "items", None) or [])
    items.sort(key=lambda m: m.get("last_used") or m.get("created") or 0, reverse=True)
    return [str(m.get("text"))[:160] for m in items[:n] if m.get("text")]


def suggestion_prompt(memories, titles, today: dt.date) -> str:
    lines = [f"Today: {today.strftime('%A %d %B %Y')}"]
    if memories:
        lines += ["What I know about the user:"] + [f"- {m}" for m in memories]
    else:
        lines.append("What I know about the user: not much yet.")
    if titles:
        lines += ["Recent conversation topics:"] + [f"- {t}" for t in titles]
    return "\n".join(lines)


def parse_suggestions(text: str, limit: int = 4) -> list[dict]:
    """IDEA: ... | PLAN: ... lines (bullets / numbers / bold tolerated) -> [{id, title, plan, status, agent}]."""
    from . import agents_cast as ac
    out, seen = [], set()
    for line in (text or "").splitlines():
        m = _IDEA.match(line)
        if m:
            title, plan = m.group(1), m.group(2) or ""
        else:
            b = _BULLET.match(line)
            if not b or len(b.group(1)) < 8:
                continue
            title, plan = b.group(1), ""
            parts = re.split(r"\s+[-\u2014]\s+", title, maxsplit=1)
            if len(parts) == 2:
                title, plan = parts
        title = title.strip().strip("*").strip().rstrip(".")[:80]
        plan = plan.strip().strip("*").strip()[:200]
        if len(title) < 4 or title.lower() in seen:
            continue
        seen.add(title.lower())
        out.append({"id": f"s{len(out) + 1}", "title": title, "plan": plan, "status": "new",
                    "agent": ac.classify_rules(f"{title}. {plan}")[0]})
        if len(out) >= limit:
            break
    return out


def suggestion_task(item: dict) -> str:
    return item["title"] + (f". {item['plan']}" if item.get("plan") else "")


def suggestion_card(items: list[dict]) -> tuple[str, str]:
    a = "\n".join(f"\u2022 {it['title']}" + (f": {it['plan']}" if it.get("plan") else "") for it in items)
    return "Ideas for today", a


def _short(t: str, n: int) -> str:
    return t if len(t) <= n else t[:n - 1].rstrip() + "\u2026"


def suggest_enabled(app) -> bool:
    return bool((app.cfg.get("jobs") or {}).get("suggest_tasks", SUGGEST_DEFAULT))


class SuggestionBox:
    """Today's task ideas inside the proactive state dict (shared with the runner, saved with it).
    state["suggestions"] = {"day": "YYYY-MM-DD", "items": [...], "shown_day": ...}. listeners: fn() after changes."""

    def __init__(self, state: dict | None = None, save=None, clock=dt.date.today):
        self.state = state if state is not None else {}
        self._save = save or (lambda: None)
        self.clock = clock
        self.lock = threading.RLock()
        self.listeners: list = []

    @property
    def data(self) -> dict:
        return self.state.setdefault("suggestions", {})

    def day(self) -> str:
        return self.clock().isoformat()

    def has_today(self) -> bool:
        return self.data.get("day") == self.day()

    def set_today(self, items: list[dict], error: str = ""):
        with self.lock:
            self.state["suggestions"] = {"day": self.day(), "items": [dict(i) for i in items], "error": error,
                                         "shown_day": self.data.get("shown_day")}
            self._save()
        self._changed()

    def items(self, include_done=False) -> list[dict]:
        with self.lock:
            if not self.has_today():
                return []
            return [dict(i) for i in self.data.get("items", []) if include_done or i.get("status") == "new"]

    def get(self, sid) -> dict | None:
        return next((i for i in self.items(True) if i["id"] == sid), None)

    def mark(self, sid: str, status: str) -> bool:
        with self.lock:
            hit = next((i for i in (self.data.get("items", []) if self.has_today() else []) if i["id"] == sid), None)
            if hit is None:
                return False
            if hit.get("status") == "new" and status in ("started", "dismissed"):
                self.record(suggestion_kind(hit), "acted" if status == "started" else "hidden")
            hit["status"] = status
            self._save()
        self._changed()
        return True

    def mark_value(self, value: str, status="started") -> bool:
        """A "Do it" button (ask value) was clicked."""
        title = value[len(SUGGEST_PREFIX):] if value.startswith(SUGGEST_PREFIX) else value
        hit = next((i for i in self.items() if i["title"] == title), None)
        return self.mark(hit["id"], status) if hit else False

    # ---- what the user did with suggestions, per kind (kept across days)
    def record(self, kind: str, what: str):
        with self.lock:
            st = self.state.setdefault("suggestion_stats", {}).setdefault(kind, {"acted": 0, "hidden": 0})
            st[what] = int(st.get(what) or 0) + 1
            st["last"] = time.time()
            self._save()

    def blocked_kinds(self) -> set:
        """Kinds of suggestion the user hid twice: not suggested again."""
        return {k for k, v in (self.state.get("suggestion_stats") or {}).items()
                if int(v.get("hidden") or 0) >= HIDDEN_LIMIT}

    def shown_today(self) -> bool:
        return self.data.get("shown_day") == self.day()

    def set_shown(self):
        with self.lock:
            self.data["shown_day"] = self.day()
            self._save()

    def _changed(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                traceback.print_exc()


HIDDEN_LIMIT = 2


def suggestion_kind(item: dict) -> str:
    """'routine' for a make-this-a-routine offer, else the sister's line of work the idea was given to."""
    if item.get("routine"):
        return "routine"
    return str(item.get("kind") or item.get("agent") or "idea")


def due_reminders(state: dict, now: float) -> list[dict]:
    return [r for r in state.get("reminders", []) if not r.get("done") and float(r.get("at", 0)) <= now]


def add_reminder(state: dict, text: str, at: float) -> dict:
    r = {"id": f"m{int(at)}{len(state.get('reminders', []))}", "text": " ".join(str(text).split())[:200], "at": at}
    state.setdefault("reminders", []).append(r)
    return r


def habit_routines(jobs: list[dict], offered: dict, now: float | None = None, days=14, min_times=3) -> list[dict]:
    """Jobs the user started by hand >= min_times in the last days on much the same task (Hermes' usage-based
    automation suggestions): [{key, title, task, times, at}]. Not offered again for 30 days once offered."""
    now = time.time() if now is None else now
    recent = []
    for j in jobs:
        if j.get("routine_id") or j.get("kind") == "task":
            continue
        try:
            t = dt.datetime.fromisoformat(str(j.get("created"))).timestamp()
        except ValueError:
            continue
        if now - t <= days * 86400:
            recent.append((t, j, set(re.findall(r"[a-z0-9]+", str(j.get("task", "")).lower()))))
    out, used = [], set()
    for i, (t, j, w) in enumerate(recent):
        if i in used or len(w) < 2:
            continue
        group = [(t, j)]
        for k in range(i + 1, len(recent)):
            w2 = recent[k][2]
            if k not in used and w2 and len(w & w2) / len(w | w2) >= 0.6:
                group.append(recent[k][:2])
                used.add(k)
        if len(group) < min_times:
            continue
        key = " ".join(sorted(w))[:120]
        if now - float(offered.get(key, 0)) < 30 * 86400:
            continue
        hours = sorted(dt.datetime.fromtimestamp(x[0]).hour for x in group)
        out.append({"key": key, "title": j["title"], "task": j["task"], "times": len(group),
                    "at": f"{hours[len(hours) // 2]:02d}:00"})
    return out


def generate_suggestions(app, box: SuggestionBox, chats_dir=None) -> list[dict]:
    """Ask the model (short, no screenshot) and cache today's ideas in the box."""
    prompt = suggestion_prompt(memory_texts(app), chat_titles(chats_dir), box.clock())
    blocked = box.blocked_kinds()
    if blocked - {"routine"}:
        prompt += ("\nThe user dismissed these kinds of ideas twice; don't suggest them: "
                   + ", ".join(sorted(blocked - {"routine"})) + ".")
    try:
        try:
            reply = app.complete(SUGGEST_SYSTEM, prompt, max_chars=1500)
        except TypeError:
            reply = app.complete(SUGGEST_SYSTEM, prompt)
    except Exception as e:  # noqa: BLE001 - no model / offline: no ideas today
        box.set_today([], error=f"{type(e).__name__}: {e}")
        return []
    items = [i for i in parse_suggestions(reply) if suggestion_kind(i) not in blocked]
    for n, i in enumerate(items, 1):
        i["id"] = f"s{n}"
    try:   # plus "make this a routine?" for work the user keeps asking for (never more than one a day)
        mgr = getattr(app, "jobs", None)
        offered = box.state.setdefault("routine_offered", {})
        habits = [] if mgr is None or "routine" in blocked else habit_routines(mgr.store.list(), offered)
        for h in habits[:1]:
            offered[h["key"]] = time.time()
            items.append({"id": f"s{len(items) + 1}", "title": f"Make '{h['title'][:40]}' a routine",
                          "plan": f"You asked for this {h['times']} times lately; daily at {h['at']}?",
                          "status": "new", "agent": "plan",
                          "routine": {"title": h["title"], "task": h["task"], "at": h["at"]}})
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    box.set_today(items, error="" if items else "no ideas in the reply")
    return items


def box(app) -> SuggestionBox:
    """The shared SuggestionBox: the runner's (real app), else one kept on the app (in memory: previews, tests)."""
    b = getattr(app, "suggestion_box", None)
    if b is None:
        b = _runner.box if _runner is not None and _runner.app is app else SuggestionBox()
        try:
            app.suggestion_box = b
        except AttributeError:
            pass
    return b


def do_suggestion(app, sid: str) -> bool:
    """Start a background job for idea sid (shows the job's consent card; blocking: call off the GUI thread)."""
    b = box(app)
    item = b.get(sid)
    mgr = getattr(app, "jobs", None)
    if not item or mgr is None or not hasattr(mgr, "start"):
        return False
    if item.get("routine") and hasattr(mgr, "offer_routine"):   # a habit: offer the routine (consent card)
        mgr.offer_routine(item["routine"], item["title"])
        b.mark(sid, "started")
        return True
    job = mgr.start(suggestion_task(item), item["title"])
    if job:
        b.mark(sid, "started")
    return bool(job)


# ================================================================================================ ICS
def _unfold(text: str) -> list[str]:
    out = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and out:
            out[-1] += raw[1:]
        elif raw:
            out.append(raw)
    return out


def _prop(line: str):
    """'DTSTART;TZID=Europe/Paris:20261128T100000' -> ('DTSTART', {'TZID': 'Europe/Paris'}, '20261128T100000')"""
    m = re.match(r'^([^:;]+)((?:;[^:;=]+=(?:"[^"]*"|[^:;]*))*):(.*)$', line)
    if not m:
        return None, {}, ""
    params = {}
    for pm in re.finditer(r';([^:;=]+)=("[^"]*"|[^:;]*)', m.group(2)):
        params[pm.group(1).upper()] = pm.group(2).strip('"')
    return m.group(1).upper(), params, m.group(3)


def _text(v: str) -> str:
    return re.sub(r"\\([nN])", "\n", v).replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\").strip()


def _local_tz():
    return dt.datetime.now().astimezone().tzinfo


def parse_dt(value: str, params: dict):
    """-> aware datetime in local time, or None for all-day dates / garbage.
    UTC 'Z' -> converted; TZID -> zoneinfo when available, else treated as local time; floating -> local."""
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        return None
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z?)", value)
    if not m:
        return None
    y, mo, d, h, mi = (int(m.group(i)) for i in range(1, 6))
    s = int(m.group(6) or 0)
    naive = dt.datetime(y, mo, d, h, mi, s)
    if m.group(7):
        return naive.replace(tzinfo=dt.timezone.utc).astimezone(_local_tz())
    tzid = params.get("TZID")
    if tzid:
        try:
            from zoneinfo import ZoneInfo
            return naive.replace(tzinfo=ZoneInfo(tzid)).astimezone(_local_tz())
        except Exception:  # noqa: BLE001  (no tzdata on Windows, or an Outlook name like "W. Europe Standard Time")
            pass
    return naive.astimezone(_local_tz())  # local wall time


def meeting_url(*texts) -> str:
    for t in texts:
        for u in re.findall(r"https?://[^\s<>\"'\\)\]]+", t or ""):
            host = re.sub(r"^https?://", "", u).split("/")[0].lower()
            if any(host == h or host.endswith("." + h) for h in MEETING_HOSTS):
                return u.rstrip(".,;")
    return ""


_DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _expand(start: dt.datetime, rrule: str, exdates: set, lo: dt.datetime, hi: dt.datetime) -> list:
    """Occurrences of a simple DAILY/WEEKLY rule (INTERVAL, COUNT, UNTIL, BYDAY) inside [lo, hi].
    Other frequencies return [] (skipped: acceptable for a reminder)."""
    r = dict(p.split("=", 1) for p in rrule.upper().split(";") if "=" in p)
    freq = r.get("FREQ")
    if freq not in ("DAILY", "WEEKLY"):
        return []
    interval = max(int(r.get("INTERVAL", 1) or 1), 1)
    count = int(r["COUNT"]) if r.get("COUNT", "").isdigit() else None
    until = None
    if r.get("UNTIL"):
        u = r["UNTIL"]
        until = parse_dt(u, {}) or (dt.datetime.strptime(u[:8], "%Y%m%d").replace(hour=23, minute=59)
                                    .astimezone(_local_tz()) if re.match(r"\d{8}", u) else None)
    days = {_DAYS[d[-2:]] for d in r.get("BYDAY", "").split(",") if d[-2:] in _DAYS}
    if freq == "WEEKLY" and not days:
        days = {start.weekday()}
    wall = start.replace(tzinfo=None)  # step in local wall time so DST doesn't shift the meeting
    week0 = (wall.date() - dt.timedelta(days=wall.weekday()))
    out, n, day = [], 0, wall
    for _ in range(20000):
        if freq == "DAILY":
            ok = ((day.date() - wall.date()).days % interval == 0) and (not days or day.weekday() in days)
        else:
            weeks = ((day.date() - dt.timedelta(days=day.weekday())) - week0).days // 7
            ok = weeks % interval == 0 and day.weekday() in days
        if ok:
            occ = day.astimezone(_local_tz())
            if until and occ > until:
                break
            n += 1
            if count and n > count:
                break
            if occ > hi:
                break
            if occ >= lo and occ.replace(second=0) not in exdates:
                out.append(occ)
        day += dt.timedelta(days=1)
    return out


def parse_ics(text: str, now: dt.datetime | None = None, horizon_h: float = 36) -> list[dict]:
    """Upcoming timed events within [now - 1 h, now + horizon]: {key, title, start, location, url}.
    All-day events, cancelled events and unsupported recurrences are skipped."""
    now = now or dt.datetime.now().astimezone()
    lo, hi = now - dt.timedelta(hours=1), now + dt.timedelta(hours=horizon_h)
    events, cur = [], None
    for line in _unfold(text):
        if line.upper() == "BEGIN:VEVENT":
            cur = {"exdates": set()}
            continue
        if line.upper() == "END:VEVENT":
            if cur is not None:
                events.append(cur)
            cur = None
            continue
        if cur is None:
            continue
        name, params, value = _prop(line)
        if name == "DTSTART":
            cur["start"] = parse_dt(value, params)
            cur["all_day"] = cur["start"] is None
        elif name == "SUMMARY":
            cur["title"] = _text(value)
        elif name == "LOCATION":
            cur["location"] = _text(value)
        elif name == "URL":
            cur["url"] = value.strip()
        elif name == "DESCRIPTION":
            cur["desc"] = _text(value)
        elif name == "UID":
            cur["uid"] = value.strip()
        elif name == "RRULE":
            cur["rrule"] = value.strip()
        elif name == "EXDATE":
            for v in value.split(","):
                d = parse_dt(v, params)
                if d:
                    cur["exdates"].add(d.replace(second=0))
        elif name == "RECURRENCE-ID":
            cur["recurrence_id"] = parse_dt(value, params)
        elif name == "STATUS":
            cur["status"] = value.strip().upper()
        elif name and name.startswith("X-") and ("MEETING" in name or "CONFERENCE" in name or "TEAMS" in name):
            cur.setdefault("xurl", value.strip())
    overridden = {(e.get("uid"), e["recurrence_id"].replace(second=0)) for e in events if e.get("recurrence_id")}
    out = []
    for e in events:
        if e.get("status") == "CANCELLED" or not e.get("start"):
            continue
        starts = [e["start"]]
        if e.get("rrule") and not e.get("recurrence_id"):
            starts = [s for s in _expand(e["start"], e["rrule"], e["exdates"], lo, hi)
                      if (e.get("uid"), s.replace(second=0)) not in overridden]
        title = e.get("title") or "Your meeting"
        url = meeting_url(e.get("url", ""), e.get("xurl", ""), e.get("location", ""), e.get("desc", ""))
        for s in starts:
            if lo <= s <= hi:
                out.append({"key": f"{e.get('uid') or title}@{s.isoformat()}", "title": title, "start": s,
                            "location": e.get("location", ""), "url": url})
    out.sort(key=lambda x: x["start"])
    return out


def due_meetings(events, now: dt.datetime, announced: dict, lead_s: float = 120) -> list[dict]:
    """Meetings starting within lead_s (and not started yet) that haven't been announced."""
    return [e for e in events if e["key"] not in announced and 0 < (e["start"] - now).total_seconds() <= lead_s]


def meeting_line(e, now) -> str:
    mins = max(1, round((e["start"] - now).total_seconds() / 60))
    return f"{e['title'][:80]} starts in {mins} minute{'s' if mins != 1 else ''}."


def meeting_marks(e) -> list[dict]:
    marks = [{"type": "note", "x": 760, "y": 70, "text": f"{e['title'][:40]} · {e['start'].strftime('%H:%M')}"}]
    if e.get("url"):
        marks.append({"type": "button", "x": 760, "y": 170, "text": "Join", "action": "open_url", "value": e["url"]})
    return marks


# ================================================================================================ state
def load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(st: dict):
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(st, indent=1), encoding="utf-8")
    except OSError:
        traceback.print_exc()


def fetch_ics(url: str) -> str:
    import requests
    url = re.sub(r"^webcal://", "https://", url.strip(), flags=re.I)
    r = requests.get(url, timeout=15, headers={"User-Agent": "Merope calendar reader"})
    r.raise_for_status()
    return r.text


# ================================================================================================ plugin
class Proactive:
    def __init__(self, app):
        self.app = app
        self.stop = threading.Event()
        self.state = load_state()
        self.morning = Morning()
        self.started = time.time()
        self.events: list[dict] = []
        self.fetched_url, self.fetched_at = None, 0.0
        self.last_checkin = time.time()
        self.wake = threading.Event()
        self.box = SuggestionBox(self.state, self._save)
        self.greeted_at = 0.0
        self._gen = None
        from .morning_brief import Brief
        self.brief = Brief(app, self.state, self._save)
        self.brief_arm = Morning()

    @property
    def cfg(self) -> dict:
        return self.app.cfg.get("proactive", {})

    def _save(self):
        b = getattr(self, "box", None)
        if b is None:
            save_state(self.state)
            return
        with b.lock:
            save_state(self.state)

    def refetch(self):
        self.fetched_at = 0.0
        self.wake.set()

    def run(self):
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            self.wake.wait(TICK_S)
            self.wake.clear()

    def tick(self):
        now = dt.datetime.now().astimezone()
        if time.time() - self.started < STARTUP_GRACE_S:
            return
        self._calendar(now)
        self._reminders()
        self._brief(now)
        self._morning(now)
        self._suggest(now)
        self._checkin()
        self._idle_tasks()

    # ---- reminders ("remind me in 20 minutes to call mum": spoken, no job)
    def _reminders(self):
        due = due_reminders(self.state, time.time())
        if not due:
            return
        if quiet_reason(self.app, meeting=True):   # like a meeting: passes Focus assist and quiet hours, not a call
            return
        for r in due:
            line = "Reminder: " + r["text"]
            print(f"[proactive] {line}", flush=True)
            try:
                self.app.earcon("reveal")
                self.app.speak(line)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            r["done"] = True
        self.state["reminders"] = [r for r in self.state.get("reminders", []) if not r.get("done")][-50:]
        self._save()

    # ---- idle-time maintenance (Hermes' curator): when the user has been away a while
    def _idle_tasks(self):
        if winutil.idle_seconds() < 1800 or not self.app.is_idle():
            return
        last = float(self.state.get("idle_tasks_at", 0) or 0)
        if time.time() - last < 7 * 86400:
            return
        self.state["idle_tasks_at"] = time.time()
        self._save()
        try:
            from . import skills
            moved = skills.archive_stale()
            print(f"[proactive] weekly tidy: archived skills {moved or 'none'}", flush=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    # ---- morning brief ("what needs you"); it carries the greeting when both are on
    def _brief(self, now):
        b = self.brief
        if not b.enabled():
            return
        if "extras" in getattr(self.app, "plugins", {}) and not self.app.cfg.get("onboarding_done"):
            return
        if b.spoken_today(now):
            b.refresh(now)
            return
        if b.firing:
            return
        idle = winutil.idle_seconds()
        quiet = quiet_reason(self.app) if self.brief_arm.armed_at else None
        if self.brief_arm.step(now, idle, quiet, self.state.get("brief_day"), b.window()):
            today = now.date().isoformat()
            greet = bool(self.cfg.get("morning", True)) and self.state.get("morning_last_day") != today
            if greet:
                self.greeted_at = time.time()
            b.firing = True
            threading.Thread(target=b.fire, args=(now, greet), daemon=True, name="brief").start()

    # ---- morning
    def _morning(self, now):
        if not self.cfg.get("morning", True) or self.brief.enabled():
            return
        if "extras" in getattr(self.app, "plugins", {}) and not self.app.cfg.get("onboarding_done"):
            return  # the onboarding tour is today's hello
        idle = winutil.idle_seconds()
        quiet = quiet_reason(self.app) if self.morning.armed_at else None
        if self.morning.step(now, idle, quiet, self.state.get("morning_last_day"),
                             tuple(self.cfg.get("morning_window", ("05:00", "11:30")))):
            self.state["morning_last_day"] = now.date().isoformat()
            self._save()
            self.greeted_at = time.time()
            print("[proactive] morning greeting", flush=True)
            self.app.speak(random.choice(GREETINGS), marks=morning_marks())

    # ---- task ideas
    def suggest_due(self, now, idle_s: float) -> bool:
        """Should today's ideas come now? (Generated first on a thread; shown on a later tick when not quiet.)"""
        if not suggest_enabled(self.app) or getattr(self.app, "jobs", None) is None:
            return False
        if "extras" in getattr(self.app, "plugins", {}) and not self.app.cfg.get("onboarding_done"):
            return False
        window = tuple(self.cfg.get("morning_window", ("05:00", "11:30")))
        if self.box.shown_today() or not in_window(now, *window):
            return False
        if self.cfg.get("morning", True) and self.state.get("morning_last_day") != now.date().isoformat():
            return False  # the greeting comes first
        if time.time() - self.greeted_at < SUGGEST_DELAY_S:
            return False
        return idle_s <= 60

    def _suggest(self, now):
        if not self.suggest_due(now, winutil.idle_seconds()):
            return
        if not self.box.has_today():
            if self._gen is None or not self._gen.is_alive():
                self._gen = threading.Thread(target=generate_suggestions, args=(self.app, self.box), daemon=True,
                                             name="suggest")
                self._gen.start()
            return
        if quiet_reason(self.app):
            return
        self.show_suggestions()

    def show_suggestions(self):
        """Today's ideas are ready: they wait in the Jobs page's Suggestions section. No "Do it" buttons on the
        screen (2026-12-04: no suggestion chips over the user's work); the notch card only with ui.notch_cards."""
        items = self.box.items()
        self.box.set_shown()
        if not items:
            return
        print(f"[proactive] {len(items)} task idea(s)", flush=True)
        q, a = suggestion_card(items)
        try:
            if ((self.app.cfg or {}).get("ui") or {}).get("notch_cards", False):   # notch dock: off by default
                self.app.earcon("reveal")
                self.app.fx.card(q, a)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    # ---- calendar
    def _calendar(self, now):
        url = (self.cfg.get("ics_url") or "").strip()
        if not url:
            self.events = []
            return
        if url != self.fetched_url or time.time() - self.fetched_at > FETCH_EVERY_S:
            self.fetched_url, self.fetched_at = url, time.time()
            try:
                self.events = parse_ics(fetch_ics(url), now)
                print(f"[proactive] calendar: {len(self.events)} upcoming event(s)", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"[proactive] calendar fetch failed: {type(e).__name__}: {e}", flush=True)
        announced = self.state.setdefault("announced", {})
        lead = float(self.cfg.get("lead_minutes", 2)) * 60
        for e in due_meetings(self.events, now, announced, lead + TICK_S):
            q = quiet_reason(self.app, meeting=True)
            if q:
                print(f"[proactive] meeting not announced yet: quiet ({q})", flush=True)
                continue  # try again next tick until it starts
            announced[e["key"]] = time.time()
            cutoff = time.time() - 2 * 86400
            self.state["announced"] = {k: v for k, v in announced.items() if v > cutoff}
            self._save()
            self.app.earcon("question")
            self.app.speak(meeting_line(e, now), marks=meeting_marks(e))
            break

    # ---- check-in
    def _checkin(self):
        mins = float(self.cfg.get("checkin_minutes", 0) or 0)
        if mins <= 0:
            return
        since = time.time() - max(self.app.last_activity, self.last_checkin)
        if since < mins * 60 or winutil.idle_seconds() > 30 or quiet_reason(self.app):
            return
        self.last_checkin = time.time()
        self.app.speak(random.choice(CHECKINS))


def handle_button(app, ev: dict):
    """Overlay button marks: {"event":"button","action":"open_url"|"ask","value":...}."""
    if ev.get("event") != "button":
        return
    action, value = ev.get("action"), str(ev.get("value") or "")
    if action == "open_url" and value.lower().startswith(OPEN_SCHEMES):
        threading.Thread(target=webbrowser.open, args=(value,), daemon=True).start()
    elif action == "ask" and value:
        if value.startswith(SUGGEST_PREFIX):
            try:
                box(app).mark_value(value)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        app.ask(value)


_runner: Proactive | None = None


def remind_tool(args, ctx):
    """remind {text, in_minutes | at "HH:MM" | on "YYYY-MM-DD HH:MM"}: a spoken reminder (no job)."""
    from . import jobs_core
    text = str(args.get("text") or "").strip()
    if not text:
        return "error: what should I remind them about?"
    r = dict(args)
    if r.get("at") and not r.get("on"):
        r["on"] = r.pop("at")
    try:
        at = jobs_core.once_time(r)
    except ValueError as e:
        return f"error: {e}"
    if at is None:
        return "error: when? give in_minutes or at HH:MM"
    if _runner is None:
        return "error: reminders aren't running"
    with _runner.box.lock:
        add_reminder(_runner.state, text, at)
    _runner._save()
    return f"ok: I'll remind them at {dt.datetime.fromtimestamp(at).strftime('%a %H:%M')}"


def reminders_line(app) -> str:
    st = _runner.state if _runner is not None else {}
    up = sorted((r for r in st.get("reminders", []) if not r.get("done")), key=lambda r: r["at"])[:5]
    if not up:
        return ""
    return "Upcoming reminders: " + "; ".join(
        f"{dt.datetime.fromtimestamp(r['at']).strftime('%a %H:%M')} {r['text'][:60]}" for r in up)


def what_needs_me_tool(args, ctx):
    """what_needs_me: the morning brief's list, now (approvals, sister questions, routines, today's calendar)."""
    from . import morning_brief as mb
    app = ctx.get("app") if isinstance(ctx, dict) else None
    app = app or (_runner.app if _runner is not None else None)
    if app is None:
        return "error: not running"
    now = dt.datetime.now().astimezone()
    events = _runner.brief.events_now(now) if _runner is not None else []
    return mb.text(mb.collect(app, events))


def prompt_line(app) -> str:
    up = []
    line = ("Being proactive: you can set spoken reminders (remind), have a sister do something later or on repeat "
            "(create_routine with in_minutes/on/at/every_minutes), and notice when the user keeps asking for the "
            "same thing (offer a routine once). Updates that come while the user is busy are kept and said later.")
    if up:
        line += " Upcoming reminders: " + "; ".join(
            f"{dt.datetime.fromtimestamp(r['at']).strftime('%a %H:%M')} {r['text'][:60]}" for r in up)
    return line


def setup(app):
    global _runner
    app.cfg.setdefault("proactive", {})
    _runner = Proactive(app)  # extras' General tab calls proactive._runner.refetch() after the ICS URL changes
    app.on_fx_event(lambda ev: handle_button(app, ev))
    try:
        from .tools import Tool
        app.tools.register(Tool("remind", "a spoken reminder later ('remind me in 20 minutes to stretch'): text plus "
                                "in_minutes, at HH:MM or on 'YYYY-MM-DD HH:MM'",
                                '{"text": str, "in_minutes"?: int, "at"?: "HH:MM", "on"?: str}', "safe", remind_tool))
        app.tools.register(Tool("what_needs_me", "what needs the user now: approvals and questions from sisters, "
                                "failed, paused or unread routines, and today's calendar ('what needs me?', "
                                "'anything waiting on me?')", "{}", "safe", what_needs_me_tool))
        app.add_prompt_extra(lambda: prompt_line(app))
        app.add_prompt_extra(lambda: reminders_line(app), dynamic=True)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    threading.Thread(target=_runner.run, daemon=True, name="proactive").start()


def shutdown(app):
    if _runner:
        _runner.stop.set()
        _runner.wake.set()
