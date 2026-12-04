"""The morning brief: "what needs you" (Suparagent's Needs-you card, team/needs_you.py, re-made for Merope; the
design is imitated, no code copied).

Once a day, at the first keyboard/mouse activity after proactive.brief_after (06:00) and never in quiet hours, a
call, a full-screen app or mid-turn, Merope says at most three sentences and shows a small card listing:

  - approvals a sister is waiting on (live approval cards, merope/live_approval.py)
  - sister questions (jobs waiting on the user)
  - routines that failed, can't look at their source, or were paused
  - unread routine results (merope/routine_log.py)
  - today's remaining calendar events, when Google is connected (merope/mcp_google.py)

The card is computed from live state, so an item leaves only when something resolved it (the approval was
answered, the question was answered, the routine ran fine again, the result was opened or heard), never because
time passed. It is rewritten only when its content changed, and never while Merope is mid-turn.

The morning greeting may follow "Good morning." with one line from yesterday's journal (its "Next time ..." lesson,
merope/journal.py) when there is one.

config.json "proactive": {"brief": true, "brief_after": "06:00"}
"""
import datetime as dt
import hashlib
import json
import time
import traceback

KIND_ORDER = {"approval": 0, "question": 1, "routine_failed": 2, "routine_paused": 3, "unread": 4, "calendar": 5}
CARD_ROWS = 8
CAL_EVERY_S = 30 * 60
REFRESH_EVERY_S = 30
EMPTY = "Nothing needs you right now."
TITLE = "What needs you"


# ============================================================================================== collecting
def google_connected() -> bool:
    try:
        from .integrations import SecretsStore, meta_key
        return bool(SecretsStore().get(meta_key("google")))
    except Exception:  # noqa: BLE001
        return False


def calendar_today(now: dt.datetime | None = None, call=None) -> list[dict]:
    """Today's events that haven't ended yet, from the primary Google Calendar: [{title, start (aware), key}].
    [] when Google isn't connected or can't be reached."""
    now = (now or dt.datetime.now()).astimezone()
    if call is None:
        if not google_connected():
            return []
        from .mcp_google import Google
        call = Google().call
    from .mcp_google import CAL
    end = now.replace(hour=23, minute=59, second=59, microsecond=0)
    try:
        r = call("GET", f"{CAL}/calendars/primary/events",
                 {"timeMin": now.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
                  "orderBy": "startTime", "maxResults": 20})
    except Exception as e:  # noqa: BLE001
        print(f"[brief] calendar: {type(e).__name__}: {e}", flush=True)
        return []
    out = []
    for e in r.get("items", []):
        if e.get("status") == "cancelled":
            continue
        s = (e.get("start") or {})
        start = None
        if s.get("dateTime"):
            try:
                start = dt.datetime.fromisoformat(s["dateTime"].replace("Z", "+00:00")).astimezone()
            except ValueError:
                start = None
        out.append({"title": str(e.get("summary") or "An event")[:80], "start": start,
                    "key": f"cal:{e.get('id') or e.get('summary')}"})
    return out


def collect(app, events=None) -> list[dict]:
    """Everything that needs the user now, most blocking first: [{kind, key, title}]."""
    items = []
    broker = app.__dict__.get("live_approvals") if hasattr(app, "__dict__") else None
    for p in list(getattr(broker, "open", {}).values()) if broker is not None else []:
        what = "run a command" if str(p.tool) in ("Bash", "PowerShell") else f"use {p.tool}"
        items.append({"kind": "approval", "key": f"approval:{p.id}", "title": f"{p.name} wants to {what}",
                      "who": p.name})
    mgr = getattr(app, "jobs", None)
    if mgr is not None and hasattr(mgr, "store"):
        for j in mgr.store.list():
            if j.get("state") == "NeedsYou":
                who = mgr.persona_for(j)["name"] if hasattr(mgr, "persona_for") else "A sister"
                items.append({"kind": "question", "key": f"job:{j['id']}", "who": who,
                              "title": f"{who} asks: {str(j.get('ask') or j.get('title'))[:100]}"})
    routines = (app.cfg or {}).get("routines") or []
    unread = {}
    if mgr is not None and hasattr(mgr, "rlog"):
        try:
            unread = mgr.rlog.unread_all()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    for r in routines:
        rid, title = r.get("id"), r.get("title") or "A routine"
        reason = str(r.get("paused_reason") or "")
        if reason and "nobody" in reason:
            items.append({"kind": "routine_paused", "key": f"paused:{rid}", "name": title,
                          "title": f"{title} is paused: nobody was reading it"})
        elif reason or (r.get("enabled") and int(r.get("failures") or 0) > 0):
            items.append({"kind": "routine_failed", "key": f"failed:{rid}", "name": title,
                          "title": f"{title} " + ("was paused after failing" if reason else "failed last time")})
        elif r.get("enabled") and r.get("watch_error"):
            items.append({"kind": "routine_failed", "key": f"watch:{rid}", "name": title,
                          "title": f"{title} can't look at its source"})
        if unread.get(rid) and r.get("enabled"):
            n = unread[rid]
            items.append({"kind": "unread", "key": f"unread:{rid}", "name": title,
                          "title": f"{title}: {n} result{'s' if n != 1 else ''} you haven't seen"})
    for e in events or []:
        when = e["start"].strftime("%H:%M") if e.get("start") else "all day"
        items.append({"kind": "calendar", "key": e["key"], "title": f"{when} {e['title']}", "start": e.get("start"),
                      "name": e["title"]})
    items.sort(key=lambda x: KIND_ORDER.get(x["kind"], 9))
    return items


# ============================================================================================== words
def _n(n: int, one: str, many: str) -> str:
    return f"{'one' if n == 1 else n} {one if n == 1 else many}"


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def speech(items: list[dict], greet: bool = True, hour: int = 8) -> str:
    """At most three sentences: a greeting, what needs the user, and the calendar."""
    out = []
    if greet:
        out.append("Good morning." if hour < 12 else "Hi, welcome back.")
    by = {}
    for it in items:
        by.setdefault(it["kind"], []).append(it)
    parts = []
    if by.get("approval"):
        parts.append(_n(len(by["approval"]), "approval", "approvals"))
    if by.get("question"):
        q = by["question"]
        parts.append(f"a question from {q[0]['who']}" if len(q) == 1 else f"{len(q)} questions from your sisters")
    if by.get("routine_failed"):
        f = by["routine_failed"]
        parts.append(f"{f[0]['name']} failed" if len(f) == 1 else f"{len(f)} routines that failed")
    if by.get("routine_paused"):
        p = by["routine_paused"]
        parts.append(f"I paused {p[0]['name']}" if len(p) == 1 else f"I paused {len(p)} unread routines")
    if by.get("unread"):
        u = by["unread"]
        parts.append(f"unread results from {u[0]['name']}" if len(u) == 1 else f"unread results from {len(u)} routines")
    if parts:
        need = len([i for i in items if i["kind"] != "calendar"])
        out.append(f"{'One thing needs' if need == 1 else f'{need} things need'} you: {_and(parts)}.")
    cal = by.get("calendar") or []
    if cal:
        first = cal[0]
        at = f" at {first['start'].strftime('%H:%M')}" if first.get("start") else ""
        out.append(f"Today you have {_n(len(cal), 'event', 'events')}, the first{at}: {first['name']}.")
    if not parts and not cal:
        out.append(EMPTY)
    return " ".join(out[:3])


def card(items: list[dict]) -> tuple[str, str]:
    if not items:
        return TITLE, EMPTY
    rows = [f"• {it['title']}" for it in items[:CARD_ROWS]]
    if len(items) > CARD_ROWS:
        rows.append(f"• and {len(items) - CARD_ROWS} more")
    return TITLE, "\n".join(rows)


def digest(items: list[dict]) -> str:
    return hashlib.sha1(json.dumps([(i["kind"], i["key"], i["title"]) for i in items]).encode()).hexdigest()[:16]


def text(items: list[dict]) -> str:
    """For the what_needs_me tool."""
    return "\n".join(f"- {i['title']}" for i in items) if items else EMPTY


def journal_line(app, now: dt.datetime) -> str:
    """One line from yesterday's journal (merope/journal.py), only when it holds a lesson; "" otherwise."""
    j = app.__dict__.get("journal") if hasattr(app, "__dict__") else None
    if j is None:
        return ""
    try:
        return str(j.morning_line(now.date()) or "")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return ""


# ============================================================================================== the daily brief
class Brief:
    """Owned by proactive.Proactive. state is its saved dict: brief_day (spoken), brief_hash (card on screen)."""

    def __init__(self, app, state: dict, save, calendar=calendar_today, clock=time.time):
        self.app = app
        self.state = state
        self._save = save
        self.calendar = calendar
        self.clock = clock
        self.events, self.cal_at = [], 0.0
        self.refreshed_at = 0.0
        self.firing = False

    @property
    def cfg(self) -> dict:
        return (self.app.cfg or {}).get("proactive", {})

    def enabled(self) -> bool:
        return bool(self.cfg.get("brief", True))

    def window(self) -> tuple[str, str]:
        return str(self.cfg.get("brief_after", "06:00")), "23:59"

    def spoken_today(self, now: dt.datetime) -> bool:
        return self.state.get("brief_day") == now.date().isoformat()

    def events_now(self, now: dt.datetime, force=False) -> list[dict]:
        if force or self.clock() - self.cal_at > CAL_EVERY_S:
            self.cal_at = self.clock()
            try:
                self.events = self.calendar(now)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                self.events = []
        cut = now.astimezone()
        return [e for e in self.events if e.get("start") is None or e["start"] >= cut - dt.timedelta(minutes=30)]

    def fire(self, now: dt.datetime, greet: bool):
        """Say the brief and show the card (call off the UI thread: it may read the calendar)."""
        try:
            items = collect(self.app, self.events_now(now, force=True))
            self.state["brief_day"] = now.date().isoformat()
            if greet:
                self.state["morning_last_day"] = now.date().isoformat()
            if not items and not greet:
                self._save()
                return ""
            line = speech(items, greet, now.hour)
            if greet:
                opener = journal_line(self.app, now)
                if opener:
                    line = f"{line.split('. ', 1)[0].rstrip('.')}. {opener}" +                         (f" {line.split('. ', 1)[1]}" if ". " in line else "")
            self.state["brief_hash"] = digest(items)
            self._save()
            print(f"[brief] {len(items)} item(s)", flush=True)
            if items:
                self._show(items)
            marks = ()
            if greet:
                from .proactive import morning_marks
                marks = morning_marks()
            self.app.speak(line, marks=marks)
            return line
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return ""
        finally:
            self.firing = False

    def _show(self, items):
        q, a = card(items)
        try:
            self.app.earcon("reveal")
            self.app.fx.card(q, a)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def refresh(self, now: dt.datetime, force=False) -> bool:
        """After today's brief: rewrite the card when what needs the user changed, never mid-turn.
        True when it was rewritten."""
        if not self.spoken_today(now) or self.firing:
            return False
        if not force and self.clock() - self.refreshed_at < REFRESH_EVERY_S:
            return False
        self.refreshed_at = self.clock()
        try:
            if not self.app.is_idle():
                return False
        except Exception:  # noqa: BLE001
            return False
        items = collect(self.app, self.events_now(now))
        h = digest(items)
        if h == self.state.get("brief_hash"):
            return False
        had = self.state.get("brief_hash") != digest([])
        self.state["brief_hash"] = h
        self._save()
        if items or had:
            self._show(items)
            return True
        return False
