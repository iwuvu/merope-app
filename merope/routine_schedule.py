# Copyright 2026 the Suparagent authors
#
# Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
# with the License. You may obtain a copy of the License at merope/third_party/suparagent/LICENSE or
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software distributed under the License is distributed
# on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the License for
# the specific language governing permissions and limitations under the License.
#
# Modified from Suparagent backend/app/services/routine_schedule.py (Merope changes: a small five-field cron reader
# replaces APScheduler's CronTrigger; the spec is Merope's routine dict (days + at, cron, tz); "no zone" means the
# computer's own clock; parse_when reads plain English ("weekdays at 8", "Mon/Wed 18:00"); summary says it in
# plain words; the interval/once/manual/limit_reset kinds stay in merope/jobs_core.py).
"""When a routine runs: weekday and cron schedules in a time zone, the next run, the runs missed while the computer
slept, and a plain-English summary. Pure: no clock (callers pass `after` / `now`).

A routine dict may carry (besides jobs_core's every_minutes / at / once_at):

    days  [1, 2, 3, 4, 5]   with "at": "08:00"     Sunday = 0 ... Saturday = 6
    cron  "0 8 * * 1-5"                            minute hour day-of-month month weekday (Sunday = 0 or 7)
    tz    "Asia/Muscat"                            IANA zone; missing = this computer's local time

Wall-clock times inside a spring-forward gap fire just after the gap; a time in the repeated autumn hour fires once
(its first occurrence).
"""
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc
DAY_NAMES = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
FULL_DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
WEEKDAYS = [1, 2, 3, 4, 5]
WEEKENDS = [0, 6]
EVERY_DAY = [0, 1, 2, 3, 4, 5, 6]
_SEARCH_DAYS = 366 * 8 + 2        # far enough for "29 Feb on a Monday"
_MAX_MISSED = 999

_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"), 1)}
_DOWS = {d: i for i, d in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))}


class InvalidSchedule(ValueError):
    pass


# ============================================================================================== zones
def zone(name):
    """A ZoneInfo, or None for "this computer's clock". Raises InvalidSchedule for an unknown name."""
    if name in (None, "", "local"):
        return None
    try:
        return ZoneInfo(str(name).strip())
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise InvalidSchedule(f"Unknown time zone: {name!r} (use a name like Asia/Muscat or Europe/London)") from None


def _to_utc(naive: datetime, tz) -> datetime:
    if tz is None:              # the OS's own rules (DST included) for a naive local time
        return naive.astimezone(UTC)
    return naive.replace(tzinfo=tz, fold=0).astimezone(UTC)


def _wall(moment: datetime, tz) -> datetime:
    """Naive wall-clock time of an aware moment in tz (None = local)."""
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return (moment.astimezone() if tz is None else moment.astimezone(tz)).replace(tzinfo=None)


def aware(moment) -> datetime:
    """datetime (naive = local) or epoch seconds -> aware UTC."""
    if isinstance(moment, (int, float)):
        return datetime.fromtimestamp(float(moment), UTC)
    if moment.tzinfo is None:
        return moment.astimezone(UTC)
    return moment.astimezone(UTC)


# ============================================================================================== cron
def _field(text: str, lo: int, hi: int, names: dict | None = None) -> tuple[set, bool]:
    """One cron field -> (values, was '*')."""
    if text == "*":
        return set(range(lo, hi + 1)), True
    out = set()
    for part in text.split(","):
        m = re.fullmatch(r"(\*|[a-z0-9]+(?:-[a-z0-9]+)?)(?:/(\d+))?", part.strip().lower())
        if not m:
            raise InvalidSchedule(f"Can't read the cron part {part!r}")
        rng, step = m.group(1), int(m.group(2) or 1)
        if step < 1:
            raise InvalidSchedule("A cron step must be at least 1")

        def num(s):
            if names and s in names:
                return names[s]
            if not s.isdigit():
                raise InvalidSchedule(f"Can't read the cron value {s!r}")
            return int(s)
        if rng == "*":
            a, b = lo, hi
        elif "-" in rng:
            a, b = (num(x) for x in rng.split("-"))
        else:
            a = num(rng)
            b = hi if m.group(2) else a
        if not (lo <= a <= hi and lo <= b <= hi) or a > b:
            raise InvalidSchedule(f"The cron value {part!r} is out of range {lo}-{hi}")
        out.update(range(a, b + 1, step))
    return out, False


def parse_cron(expression: str) -> dict:
    """'0 8 * * 1-5' -> {minute, hour, dom, month, dow (sets), dom_any, dow_any}. Sunday is 0 (7 also works)."""
    parts = str(expression or "").split()
    if len(parts) != 5:
        raise InvalidSchedule("A cron schedule has five parts: minute hour day month weekday")
    minute, _ = _field(parts[0], 0, 59)
    hour, _ = _field(parts[1], 0, 23)
    dom, dom_any = _field(parts[2], 1, 31)
    month, _ = _field(parts[3], 1, 12, _MONTHS)
    dow, dow_any = _field(parts[4], 0, 7, _DOWS)
    if 7 in dow:
        dow = (dow - {7}) | {0}
    return {"minute": sorted(minute), "hour": sorted(hour), "dom": dom, "month": month, "dow": dow,
            "dom_any": dom_any, "dow_any": dow_any}


def _day_matches(c: dict, d: date) -> bool:
    if d.month not in c["month"]:
        return False
    dow = (d.weekday() + 1) % 7
    if c["dom_any"] and c["dow_any"]:
        return True
    if c["dom_any"]:
        return dow in c["dow"]
    if c["dow_any"]:
        return d.day in c["dom"]
    return d.day in c["dom"] or dow in c["dow"]      # classic cron: either restricted field may match


def cron_of(r: dict) -> str | None:
    """The cron expression for a weekday/cron routine (days + at becomes 'M H * * d,d'), or None."""
    if r.get("cron"):
        return " ".join(str(r["cron"]).split())
    if r.get("days") and r.get("at"):
        h, m = str(r["at"]).split(":")
        return f"{int(m)} {int(h)} * * {','.join(str(d) for d in r['days'])}"
    if r.get("tz") and r.get("at"):                  # daily at a time in another zone
        h, m = str(r["at"]).split(":")
        return f"{int(m)} {int(h)} * * *"
    return None


def has_calendar(r: dict) -> bool:
    """True for routines this module schedules (weekdays, cron, or a zoned daily time)."""
    return cron_of(r) is not None


def next_after(r: dict, after) -> datetime | None:
    """The first run strictly after `after` (aware, naive-local or epoch), as aware UTC. None when it never runs."""
    expr = cron_of(r)
    if expr is None:
        return None
    c = parse_cron(expr)
    tz = zone(r.get("tz"))
    after = aware(after)
    start = _wall(after, tz).date()
    for i in range(_SEARCH_DAYS):
        d = start + timedelta(days=i)
        if not _day_matches(c, d):
            continue
        for h in c["hour"]:
            for m in c["minute"]:
                at = _to_utc(datetime(d.year, d.month, d.day, h, m), tz)
                if at > after:
                    return at
    return None


def next_dates(r: dict, after, count: int = 3) -> list[datetime]:
    out, cursor = [], after
    while len(out) < count:
        nxt = next_after(r, cursor)
        if nxt is None:
            break
        out.append(nxt)
        cursor = nxt
    return out


def latest_due(r: dict, first_due, now, limit: int = _MAX_MISSED) -> tuple[datetime, int]:
    """The newest run at or before `now`, starting from `first_due` (which must be due), and how many runs before it
    were passed over (missed while the computer slept or Merope was closed). Only the newest one runs."""
    latest, passed = aware(first_due), 0
    now = aware(now)
    while passed < limit:
        nxt = next_after(r, latest)
        if nxt is None or nxt > now:
            break
        latest, passed = nxt, passed + 1
    return latest, passed


# ============================================================================================== days and words
def parse_days(value) -> list[int]:
    """[1,2] / ["mon","wed"] / "weekdays" / "Mon/Wed" / "mon-fri" / "every day" -> sorted Sunday=0 numbers."""
    if value is None or value == "" or value == []:
        raise InvalidSchedule("Choose at least one day")
    if isinstance(value, (list, tuple, set)):
        out = set()
        for v in value:
            if isinstance(v, bool):
                raise InvalidSchedule("Days are names (mon, tue...) or numbers 0 (Sunday) to 6")
            if isinstance(v, int):
                if not 0 <= v <= 7:
                    raise InvalidSchedule("Days are numbers from 0 (Sunday) to 6 (Saturday)")
                out.add(v % 7)
            else:
                out.update(parse_days(str(v)))
        return sorted(out)
    found = _days_in(str(value))
    if not found:
        raise InvalidSchedule(f"Can't tell which days from {value!r}")
    return found


_DAY_WORD = re.compile(r"\b(sun|mon|tue|tues|wed|thu|thur|thurs|fri|sat)(?:day|nesday|rsday|urday|sday)?s?\b")


def _days_in(text: str) -> list[int]:
    t = text.lower()
    if re.search(r"\b(every ?day|daily|each day|all days)\b", t):
        return list(EVERY_DAY)
    out = set()
    if re.search(r"\bweek ?days?\b|\bworkdays?\b|\bworking days?\b", t):
        out.update(WEEKDAYS)
    if re.search(r"\bweek ?ends?\b", t):
        out.update(WEEKENDS)
    for a, b in re.findall(r"\b([a-z]{3})[a-z]*\s*(?:-|to|through|thru|–)\s*([a-z]{3})[a-z]*\b", t):
        if a in _DOWS and b in _DOWS:
            x, y = _DOWS[a], _DOWS[b]
            out.update(range(x, y + 1) if x <= y else list(range(x, 7)) + list(range(0, y + 1)))
    for m in _DAY_WORD.finditer(t):
        out.add(_DOWS[m.group(1)[:3]])
    return sorted(out)


_TIME = re.compile(r"\b(?:at\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?![\d/])")


def parse_time(text: str) -> str | None:
    """'8', '8am', '6:30 pm', '18:00', 'noon', 'midnight' -> 'HH:MM' (the first time in the text), else None."""
    t = text.lower()
    if re.search(r"\bnoon\b|\bmidday\b", t):
        return "12:00"
    if re.search(r"\bmidnight\b", t):
        return "00:00"
    for m in _TIME.finditer(t):
        h, mi, ampm = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
        before = t[:m.start()].rstrip()
        if before.endswith("every") or re.match(r"\s*(min|minute|hour|hr|day|week)", t[m.end():]):
            continue                                   # "every 2 hours" is not a time
        if ampm == "pm" and h < 12:
            h += 12
        elif ampm == "am" and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"
    return None


def parse_when(text: str) -> dict:
    """Plain English -> routine fields. 'every weekday at 8' -> {days: [1..5], at: '08:00'}; 'Mon/Wed 18:00' ->
    {days: [1, 3], at: '18:00'}; 'daily at 7:30' -> {at: '07:30'}; 'every 2 hours' -> {every_minutes: 120};
    'cron 0 8 * * 1-5' (or a bare five-part cron) -> {cron: ...}. Raises InvalidSchedule."""
    t = " ".join(str(text or "").split())
    low = t.lower()
    if not t:
        raise InvalidSchedule("Say when, like 'weekdays at 8' or 'every 2 hours'")
    m = re.fullmatch(r"(?:cron\s*:?\s*)?((?:\S+\s+){4}\S+)", t, re.I)
    if m and (low.startswith("cron") or re.fullmatch(r"[\d*/,\-]+(\s+[\w*/,\-]+){4}", t)):
        parse_cron(m.group(1))
        return {"cron": " ".join(m.group(1).split())}
    m = re.search(r"\bevery\s+(\d+(?:\.\d+)?|an?|one|other)?\s*(minutes?|mins?|hours?|hrs?)\b", low)
    if m:
        n = {"a": 1, "an": 1, "one": 1, "other": 2, None: 1}.get(m.group(1))
        n = float(m.group(1)) if n is None else n
        mins = n * (60 if m.group(2).startswith("h") else 1)
        return {"every_minutes": int(mins) if mins == int(mins) else mins}
    at = parse_time(low)
    days = _days_in(low)
    if at is None:
        raise InvalidSchedule("Say a time too, like 'weekdays at 8' or 'Mon/Wed 18:00'")
    if not days or days == EVERY_DAY:
        return {"at": at}
    return {"days": days, "at": at}


# ============================================================================================== summary
def day_list(days: list[int]) -> str:
    days = sorted(set(days))
    if days == EVERY_DAY:
        return "Every day"
    if days == WEEKDAYS:
        return "Weekdays"
    if days == WEEKENDS:
        return "Weekends"
    names = [FULL_DAYS[d] + "s" for d in days]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _cron_words(expression: str) -> str | None:
    minute, hour, day, month, weekday = expression.split()
    if expression == "* * * * *":
        return "Every minute"
    step = re.fullmatch(r"\*/(\d+)", minute)
    if step and hour == day == month == weekday == "*":
        return f"Every {int(step.group(1))} minutes"
    if minute.isdigit() and hour == day == month == weekday == "*":
        return f"Every hour at :{int(minute):02d}"
    if not (minute.isdigit() and hour.isdigit()):
        return None
    at = f"{int(hour):02d}:{int(minute):02d}"
    if day == month == "*":
        if weekday == "*":
            return f"Every day at {at}"
        try:
            c = parse_cron(expression)
        except InvalidSchedule:
            return None
        return f"{day_list(sorted(c['dow']))} at {at}"
    if day.isdigit() and month == "*" and weekday == "*":
        n = int(day)
        suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        return f"Monthly on the {n}{suffix} at {at}"
    return None


def summary(r: dict) -> str:
    """One line a person can read: 'Weekdays at 08:00', 'Mondays and Wednesdays at 18:00 (Asia/Muscat time)'."""
    tz = f" ({r['tz']} time)" if r.get("tz") else ""
    if r.get("cron"):
        words = _cron_words(" ".join(str(r["cron"]).split()))
        return (words or f"On the schedule {r['cron']}") + tz
    if r.get("days") and r.get("at"):
        return f"{day_list(r['days'])} at {r['at']}{tz}"
    if r.get("at"):
        return f"Every day at {r['at']}{tz}"
    return ""
