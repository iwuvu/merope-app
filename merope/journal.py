"""Merope's journal: at the end of each day with activity she writes 3-6 lines in data/journal/<date>.md, in her
own plain voice: what she did with the user, what she learned, what went wrong and what she'll do differently.

    # 2026-12-04

    - Today we did 6 things together, starting with “the renal flashcards” and ending with “mute the mic”.
    - My sisters finished 2 jobs for you, including “flight prices to Muscat”.
    - You corrected me once; the one to remember: “no, the blue folder”.
    - What went wrong: the model ran into a problem.
    - Next time I'll ask one short question before I start, instead of guessing.

Private: written by this module from what happened (no model call), kept on this computer, never put in a prompt,
never sent anywhere (not to the model, not to Telegram). Read it on the Memory page, or ask "what did you write in
your journal today?": the read_journal tool says it aloud on this computer and tells the model only that it did.
The morning brief may open with yesterday's "Next time ..." line (merope/morning_brief.py).

The day's facts wait in data/journal/.today.json (survives a restart). The page is written at JOURNAL_AT (23:30) or,
when Merope wasn't running then, at the next start / first tick of a new day.

config.json "inner": {"journal": true}. Off: nothing is noted or written; old pages stay until the user deletes them.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
import traceback
from pathlib import Path

from . import fence

JOURNAL_AT = "23:30"
TICK_S = 10 * 60
MAX_FACTS = 60
QUOTE = 70
NUMS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine"}
NEXT_FIX = "Next time I'll ask one short question before I start, instead of guessing."
NEXT_FAIL = "Next time I'll check the result on screen before I say it's done."
NEXT_PREFIX = "Next time"


def _n(n: int) -> str:
    return NUMS.get(n, str(n))


def _q(text, limit=QUOTE) -> str:
    """A short quote of the user's words: one line, secrets redacted."""
    s = fence.line(text, 400)
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _sig(notes: dict) -> int:
    """How much happened (a page is rewritten when this grew since it was written)."""
    return sum(len(notes.get(k) or []) for k in ("asks", "fails", "fixes", "jobs"))


def _empty(day: str) -> dict:
    return {"day": day, "asks": [], "fails": [], "fixes": [], "jobs": [], "learned": []}


def compose(notes: dict) -> list[str]:
    """3-6 lines in her voice from one day's facts ([] when nothing happened)."""
    asks, jobs = notes.get("asks") or [], notes.get("jobs") or []
    fails, fixes, learned = notes.get("fails") or [], notes.get("fixes") or [], notes.get("learned") or []
    if not asks and not jobs:
        return []
    out = []
    if asks:
        n = len(asks)
        first = f"Today we did {_n(n)} thing{'s' if n != 1 else ''} together"
        if n == 1:
            out.append(f"{first}: “{_q(asks[0])}”.")
        else:
            out.append(f"{first}, starting with “{_q(asks[0])}” and ending with “{_q(asks[-1])}”.")
    done = [j for j in jobs if str(j.get("outcome", "")).lower() == "done"]
    if done:
        k = len(done)
        out.append(f"My sisters finished {_n(k)} job{'s' if k != 1 else ''} for you"
                   + (f", including “{_q(done[0].get('title'))}”." if done[0].get("title") else "."))
    if learned:
        out.append(f"I learned something about you: {_q(learned[0], 120).rstrip('.')}.")
    if fixes:
        out.append(("You corrected me once" if len(fixes) == 1 else f"You corrected me {_n(len(fixes))} times")
                   + f"; the one to remember: “{_q(fixes[-1])}”.")
    failed_jobs = [j for j in jobs if str(j.get("outcome", "")).lower() == "failed"]
    if fails:
        out.append(f"What went wrong: {_q(fails[0], 120).rstrip('.')}.")
    elif failed_jobs:
        out.append(f"What went wrong: “{_q(failed_jobs[0].get('title'))}” didn't finish.")
    else:
        out.append("Nothing went wrong that I noticed.")
    if fixes:
        out.append(NEXT_FIX)
    elif fails or failed_jobs:
        out.append(NEXT_FAIL)
    if len(out) < 3:
        out.append("A quiet day." if len(asks) <= 2 else "A steady day.")
    return out[:6]


class Journal:
    """data/journal/<date>.md pages + the day's facts. Thread-safe; every method is quick (no model, no network)."""

    def __init__(self, base: Path, enabled=lambda: True, clock=time.time, learned=None):
        self.base = Path(base)
        self.enabled = enabled
        self.clock = clock
        self.learned = learned or (lambda day: [])     # day -> memories the user taught her that day
        self.lock = threading.RLock()
        self.notes_path = self.base / ".today.json"
        self.notes = self._load()

    # ---- facts
    def on(self) -> bool:
        try:
            return bool(self.enabled())
        except Exception:  # noqa: BLE001
            return False

    def today(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self.clock()))

    def _load(self) -> dict:
        try:
            d = json.loads(self.notes_path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("day"):
                return {**_empty(d["day"]), **d}
        except (OSError, ValueError):
            pass
        return _empty(self.today())

    def _save(self):
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            tmp = self.notes_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.notes, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.notes_path)
        except OSError:
            traceback.print_exc()

    def _add(self, key: str, value):
        if not self.on():
            return
        with self.lock:
            self.roll()
            lst = self.notes.setdefault(key, [])
            lst.append(value)
            del lst[:-MAX_FACTS]
            self._save()

    def note_ask(self, text: str):
        s = fence.line(text, 200)
        if s:
            self._add("asks", s)

    def note_failure(self, text: str):
        self._add("fails", fence.line(text, 200) or "something failed")

    def note_correction(self, text: str):
        s = fence.line(text, 200)
        if s:
            self._add("fixes", s)

    def note_job(self, title: str, outcome: str):
        self._add("jobs", {"title": fence.line(title, 120), "outcome": str(outcome or "")})

    # ---- pages
    def path(self, day: str) -> Path:
        return self.base / f"{day}.md"

    def _facts(self, notes: dict) -> dict:
        try:
            learned = [fence.line(x, 200) for x in (self.learned(notes["day"]) or [])][:3]
        except Exception:  # noqa: BLE001
            learned = []
        return {**notes, "learned": (notes.get("learned") or []) + learned}

    def write(self, notes: dict | None = None) -> Path | None:
        """Write (or rewrite) the page for the notes' day. None when nothing happened or the journal is off."""
        if not self.on():
            return None
        with self.lock:
            notes = notes or self.notes
            lines = compose(self._facts(notes))
            if not lines:
                return None
            p = self.path(notes["day"])
            self.base.mkdir(parents=True, exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(f"# {notes['day']}\n\n" + "".join(f"- {ln}\n" for ln in lines))
            notes["written_sig"] = _sig(notes)
            if notes is self.notes:
                self._save()
            print(f"[journal] wrote {p.name} ({len(lines)} lines)", flush=True)
            return p

    def roll(self) -> Path | None:
        """A new day: write the old day's page if it wasn't, then start fresh notes."""
        with self.lock:
            if self.notes.get("day") == self.today():
                return None
            old = self.notes
            p = self.write(old) if _sig(old) and old.get("written_sig") != _sig(old) else None
            self.notes = _empty(self.today())
            self._save()
            return p

    def tick(self, now: dt.datetime | None = None) -> Path | None:
        """Called every few minutes: roll over a new day; at JOURNAL_AT write today's page (again if more happened)."""
        if not self.on():
            return None
        p = self.roll()
        now = now or dt.datetime.fromtimestamp(self.clock())
        h, m = (int(x) for x in JOURNAL_AT.split(":"))
        if (now.hour, now.minute) >= (h, m):
            with self.lock:
                if _sig(self.notes) and self.notes.get("written_sig") != _sig(self.notes):
                    p = self.write() or p
        return p

    def read(self, day: str) -> list[str]:
        try:
            text = self.path(day).read_text(encoding="utf-8")
        except OSError:
            return []
        return [ln[2:].strip() for ln in text.splitlines() if ln.startswith("- ")]

    def draft_today(self) -> list[str]:
        """Today's lines so far (the page itself is written tonight)."""
        with self.lock:
            notes = self.notes if self.notes.get("day") == self.today() else _empty(self.today())
            return compose(self._facts(notes))

    def entries(self, n: int = 7) -> list[dict]:
        """The newest pages for the Memory page: [{day, lines}]."""
        try:
            files = sorted((p for p in self.base.glob("????-??-??.md")), reverse=True)[:n]
        except OSError:
            return []
        return [{"day": p.stem, "lines": self.read(p.stem)} for p in files]

    def morning_line(self, today: dt.date | None = None) -> str:
        """One useful line from yesterday's page for the morning brief: its "Next time ..." line, else ""."""
        if not self.on():
            return ""
        today = today or dt.date.fromtimestamp(self.clock())
        y = (today - dt.timedelta(days=1)).isoformat()
        nxt = next((ln for ln in self.read(y) if ln.startswith(NEXT_PREFIX)), "")
        if not nxt:
            return ""
        return "From my journal last night: " + nxt[0].lower() + nxt[1:]

    def spoken(self, day: str = "today") -> str:
        """What read_journal says aloud."""
        d = str(day or "today").strip().lower()
        today = self.today()
        if d in ("", "today"):
            key = today
        elif d == "yesterday":
            key = (dt.date.fromisoformat(today) - dt.timedelta(days=1)).isoformat()
        else:
            try:
                key = dt.date.fromisoformat(d).isoformat()
            except ValueError:
                key = today
        lines = self.read(key)
        if lines:
            return " ".join(lines)
        if key == today:
            draft = self.draft_today()
            if draft:
                return "I haven't written today's page yet; so far: " + " ".join(draft)
            return "Nothing in my journal yet today."
        return f"I didn't write anything on {key}."


class Facts:
    """Chat events (merope/ui/chat.py) -> journal facts: the user's asks, corrections and failures."""

    def __init__(self, journal: Journal):
        self.j = journal

    def __call__(self, kind="", **kw):
        if kind == "user":
            text = str(kw.get("text") or "")
            from .mood import is_correction
            if is_correction(text):
                self.j.note_correction(text)
            else:
                self.j.note_ask(text)
        elif kind == "error":
            self.j.note_failure(kw.get("text") or "")


def _learned_from(app):
    def learned(day: str) -> list[str]:
        st = getattr(app, "memory_store", None)
        if st is None:
            return []
        with st.lock:
            items = [dict(m) for m in st.items]
        out = []
        for m in items:
            if m.get("source") != "told":
                continue
            try:
                d = time.strftime("%Y-%m-%d", time.localtime(float(m.get("created") or 0)))
            except (TypeError, ValueError):
                continue
            if d == day:
                out.append(str(m.get("text") or ""))
        return out
    return learned


def enabled_for(app) -> bool:
    return bool(((app.cfg or {}).get("inner") or {}).get("journal", True))


def setup(app):
    from .config import ROOT
    from .tools import Tool
    j = Journal(ROOT / "data" / "journal", enabled=lambda: enabled_for(app), learned=_learned_from(app))
    app.journal = j
    app.on("chat", Facts(j))

    def hook_jobs():
        jm = getattr(app, "jobs", None)
        if jm is None or getattr(jm, "_journal_hooked", False):
            return
        seen: dict = {}

        def changed():
            try:
                for job in jm.store.list():
                    st = job.get("state")
                    old = seen.get(job.get("id"))
                    seen[job.get("id")] = st
                    if old in ("Queued", "Working", "NeedsYou") and st in ("Done", "Failed"):
                        j.note_job(job.get("title") or "", st)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        try:
            jm.listeners.append(changed)
            jm._journal_hooked = True
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def loop():
        while True:
            try:
                hook_jobs()
                j.tick()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            time.sleep(TICK_S)
    threading.Thread(target=loop, daemon=True, name="journal").start()

    def read_journal(args, ctx):
        if not j.on():
            return "ok: the journal is switched off (Memory page). Tell the user in one short line."
        text = j.spoken((args or {}).get("day") or "today")
        try:
            app.speak(text)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return "error: couldn't read it aloud"
        return ("ok: you are reading the journal aloud to the user now, on this computer. It is private, so its text "
                "is not given to you. Add nothing, or at most one very short SAY line.")

    app.tools.register(Tool(
        "read_journal", "read Merope's own private journal aloud (\"what did you write in your journal today?\", "
        "\"read me yesterday's journal\"); day: today, yesterday or YYYY-MM-DD", '{"day"?: str}', "safe",
        read_journal))
