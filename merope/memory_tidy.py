"""Nightly memory tidy, the review queue, and importing memories from another assistant.

- ProposalQueue (data/memory/proposals.json): Merope never edits memory on her own here. Every change the tidy pass
  or an import wants waits as a proposal {"id", "at", "kind", "summary", "change", "source"} until the user approves
  or rejects it, on the Memory page or by voice ("walk me through them": memory_review next -> read the one-line
  summary -> ask -> approve / reject). A rejected change is never proposed again. Approving applies it through
  MemoryTiers.apply (history by=user); rejecting is recorded too, so "undo" brings it back.
- Tidier: once a local day, in quiet hours (config proactive.quiet_hours, else 23:00-06:00) or after the user has been
  idle >= IDLE_S, one cheap model call (the soul's Haiku mind when it is there, else app.complete) reads the profile
  and the log and suggests: merges of duplicates, contradictions (the NEWEST note wins, whatever the model says),
  and repeated facts to promote into the profile. Everything it says is checked (ids exist, secrets dropped, the
  profile still fits) before it becomes a proposal. (Devin's nightly memory clean-up, Letta's background memory
  pass, Grok Bot's review queue; rea-grokbot/findings/3, 7, 8.)
- Import: EXPORT_PROMPT is copied into the other assistant; its answer pasted back (Memory page or memory_import)
  becomes proposals. Lines that look like secrets are dropped, never stored.
"""
import datetime as dt
import json
import re
import threading
import time
import traceback
from pathlib import Path

from . import memory_recall as R
from .memory_profile import PROFILE_FIELDS, PROFILE_LABELS, _clip, _read_json, _write_json

MAX_PENDING = 50
MAX_DECIDED = 500
IDLE_S = 1800
CHECK_S = 300
DEFAULT_QUIET = ("23:00", "06:00")
TIDY_ITEMS = 150
TIDY_CHARS = 14_000
MAX_PER_TIDY = 12
MAX_IMPORT = 100
PROMOTE_USES = 3      # one note used this often counts as "repeated"

TIDY_SYSTEM = """You tidy the long-term memory of Merope, a desktop voice assistant. You get the user's profile \
(always loaded) and the dated log of notes about them, one per line: id | day | source | text.
Suggest only clear wins:
- merge: notes that say the same thing; give the ids and one short merged wording.
- contradict: notes that cannot both be true now (moved city, changed job, changed preference); give the ids.
- promote: a fact the log repeats (two or more notes, or one note the user relies on) that belongs in the profile: \
field is one of name, place, role, projects, preferences, instruction (a standing instruction about how to work \
with the user); give the ids it comes from and the short text for the profile.
Never invent facts. Never include passwords, codes, keys, card or account numbers. Write in third person, short.
Reply with JSON only: {"merge": [{"ids": ["m1", "m4"], "text": "..."}], "contradict": [{"ids": ["m2", "m9"], \
"why": "..."}], "promote": [{"field": "place", "text": "...", "ids": ["m3", "m7"]}]}. Empty lists when nothing."""

EXPORT_PROMPT = """I'm moving to a new assistant. Please list everything you remember about me and the context \
you've learned from our conversations, so I can bring it along.
Write one fact per line in exactly this form:
[YYYY-MM-DD] Category: the fact
Categories: Instructions (how I want an assistant to work with me), Identity (my name, where I live, languages, \
family), Career (job, studies, skills), Projects (what I'm working on), Preferences (likes, dislikes, habits).
Use the date you learned it if you know it; otherwise leave the date out. Leave out passwords, codes, keys, card or \
account numbers and anything I asked you to keep private. Put the whole list in one code block and write nothing \
else."""

IMPORT_CATEGORIES = {"instructions": "instruction", "instruction": "instruction", "identity": "identity",
                     "career": "work", "work": "work", "projects": "project", "project": "project",
                     "preferences": "preference", "preference": "preference"}
_IMPORT_LINE = re.compile(r"^\s*(?:[-*•]|\d+[.)])?\s*(?:\[(?P<day>\d{4}-\d{2}-\d{2})\]\s*)?"
                          r"(?:(?P<cat>[A-Za-z ]{3,20}):\s+)?(?P<text>.+?)\s*$")


# ================================================================================================ queue
class ProposalQueue:
    def __init__(self, path: Path | None, tiers, clock=time.time):
        self.path = Path(path) if path else None
        self.tiers = tiers
        self.clock = clock
        self.lock = threading.RLock()
        self.items: list[dict] = []
        self.decided: list[str] = []
        self._n = 0
        self.listeners = []
        d = _read_json(self.path, {}) if self.path else {}
        if isinstance(d, dict):
            self.items = [p for p in d.get("items") or [] if isinstance(p, dict) and p.get("id")]
            self.decided = [str(x) for x in d.get("decided") or []]
            self._n = int(d.get("n") or 0)
        tiers.queue = self

    def _save(self):
        if self.path:
            try:
                _write_json(self.path, {"items": self.items, "decided": self.decided[-MAX_DECIDED:], "n": self._n})
            except OSError:
                traceback.print_exc()
        for fn in list(self.listeners) + list(getattr(self.tiers, "listeners", [])):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def key(change: dict) -> str:
        return json.dumps(change, sort_keys=True, ensure_ascii=False).lower()

    def pending(self) -> list[dict]:
        with self.lock:
            return [dict(p) for p in self.items]

    def add(self, kind: str, summary: str, change: dict, source: str = "tidy") -> dict | None:
        with self.lock:
            k = self.key(change)
            if k in self.decided or any(self.key(p["change"]) == k for p in self.items):
                return None
            if len(self.items) >= MAX_PENDING:
                return None
            self._n += 1
            p = {"id": f"p{self._n}", "at": self.clock(), "kind": kind, "summary": _clip(summary, 200),
                 "change": change, "source": source}
            self.items.append(p)
            self._save()
            return p

    def get(self, pid: str) -> dict | None:
        with self.lock:
            return next((p for p in self.items if p["id"] == str(pid)), None)

    def approve(self, pid: str, by: str = "user") -> tuple[bool, str]:
        with self.lock:
            p = self.get(pid)
            if p is None:
                return False, "That suggestion is gone."
            ok, msg = self.tiers.apply(p["change"], by=by, note=f"suggestion {p['id']}: {p['summary']}")
            self.items.remove(p)
            self.decided.append(self.key(p["change"]))
            self._save()
            return ok, msg

    def reject(self, pid: str, by: str = "user") -> tuple[bool, str]:
        with self.lock:
            p = self.get(pid)
            if p is None:
                return False, "That suggestion is gone."
            self.items.remove(p)
            self.decided.append(self.key(p["change"]))
            self.tiers.history.record("proposals", "reject", by, before=p, after=None)
            self._save()
            return True, "Okay, I won't suggest that again."

    def restore(self, before, after):
        """Undo a reject: the suggestion comes back."""
        with self.lock:
            if isinstance(before, dict) and before.get("id") and self.get(before["id"]) is None:
                self.items.append(before)
                k = self.key(before["change"])
                self.decided = [x for x in self.decided if x != k]
            self._save()


# ================================================================================================ tidy
def parse_json(raw: str) -> dict:
    txt = re.sub(r"```(?:json)?", "", str(raw or ""), flags=re.I)
    a, b = txt.find("{"), txt.rfind("}")
    if a < 0 or b <= a:
        return {}
    try:
        d = json.loads(txt[a:b + 1])
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _safe(text: str) -> str | None:
    """Clean text, or None when it is empty or looks like a secret."""
    text = " ".join(str(text or "").split()).strip()
    if len(text) < 2 or R.redact_secrets(text)[1]:
        return None
    try:
        from .learn import is_secret
        if is_secret(text):
            return None
    except Exception:  # noqa: BLE001
        pass
    return text


class Tidier:
    def __init__(self, tiers, queue: ProposalQueue, complete, state_path: Path | None = None, clock=time.time,
                 quiet_hours=None):
        self.tiers = tiers
        self.queue = queue
        self.complete = complete          # fn(system, text) -> str
        self.state_path = Path(state_path) if state_path else None
        self.clock = clock
        self.quiet_hours = quiet_hours    # fn() -> (start, end) or None
        self.running = False
        self.lock = threading.Lock()
        d = _read_json(self.state_path, {}) if self.state_path else {}
        self.last_day = str(d.get("last_day") or "") if isinstance(d, dict) else ""
        self.last_note = str(d.get("note") or "") if isinstance(d, dict) else ""

    def _today(self, now: float) -> str:
        return dt.date.fromtimestamp(now - 6 * 3600).isoformat()   # a "night" runs 06:00 to 06:00

    def due(self, now: float | None = None, idle_s: float = 0.0) -> bool:
        now = self.clock() if now is None else now
        if self.running or self.last_day == self._today(now):
            return False
        if len(self.tiers.store.items) < 2:
            return False
        from .proactive import in_window
        qh = (self.quiet_hours() if callable(self.quiet_hours) else None) or DEFAULT_QUIET
        quiet = in_window(dt.datetime.fromtimestamp(now), qh[0], qh[1])
        return quiet or idle_s >= IDLE_S

    def build_request(self) -> tuple[str, dict]:
        with self.tiers.store.lock:
            items = [dict(m) for m in self.tiers.store.items]
        items.sort(key=lambda m: float(m.get("created") or 0))
        lines, used = [], 0
        for m in reversed(items[-TIDY_ITEMS:]):
            ln = f"{m['id']} | {m.get('day') or ''} | {m.get('source') or 'told'} | {_clip(m.get('text'), 200)}"
            if used + len(ln) > TIDY_CHARS:
                break
            lines.append(ln)
            used += len(ln) + 1
        prof = self.tiers.profile.text() or "(empty)"
        return ("Profile:\n" + prof + "\n\nLog (oldest first):\n" + "\n".join(reversed(lines)),
                {m["id"]: m for m in items})

    def run(self, now: float | None = None) -> list[dict]:
        """One tidy pass. Returns the proposals it queued."""
        now = self.clock() if now is None else now
        with self.lock:
            if self.running:
                return []
            self.running = True
        try:
            self.last_day = self._today(now)
            req, byid = self.build_request()
            raw = self.complete(TIDY_SYSTEM, req)
            added = self.propose(parse_json(raw), byid)
            n = len(added)
            self.last_note = f"Tidied memory: {n} suggestion{'s' if n != 1 else ''} to review" if n else \
                "Tidied memory: nothing to change"
            print(f"[memory] {self.last_note}", flush=True)
            return added
        finally:
            self._save_state()
            self.running = False

    def _save_state(self):
        if self.state_path:
            try:
                _write_json(self.state_path, {"last_day": self.last_day, "note": self.last_note})
            except OSError:
                traceback.print_exc()

    def propose(self, d: dict, byid: dict) -> list[dict]:
        out = []

        def ids_of(x):
            ids = []
            for i in x.get("ids") or [] if isinstance(x, dict) else []:
                i = str(i).strip()
                if i in byid and i not in ids:
                    ids.append(i)
            return ids

        for x in (d.get("merge") or [])[:MAX_PER_TIDY]:
            ids, text = ids_of(x), _safe(x.get("text") if isinstance(x, dict) else "")
            if len(ids) < 2 or not text:
                continue
            p = self.queue.add("merge", f"Merge {len(ids)} notes into “{_clip(text, 120)}”",
                               {"op": "log_merge", "ids": ids, "text": text[:300]})
            out += [p] if p else []
        for x in (d.get("contradict") or [])[:MAX_PER_TIDY]:
            ids = ids_of(x)
            if len(ids) < 2:
                continue
            ids.sort(key=lambda i: float(byid[i].get("created") or 0))
            newest, older = ids[-1], ids[:-1]          # the newest note wins, whatever the model said
            p = self.queue.add("contradiction",
                               f"Forget “{_clip(byid[older[0]]['text'], 80)}”" +
                               (f" and {len(older) - 1} more" if len(older) > 1 else "") +
                               f"; newer: “{_clip(byid[newest]['text'], 80)}”",
                               {"op": "log_remove", "ids": older, "keep": newest})
            out += [p] if p else []
        prof = self.tiers.profile
        for x in (d.get("promote") or [])[:MAX_PER_TIDY]:
            if not isinstance(x, dict):
                continue
            field, text, ids = str(x.get("field") or "").lower(), _safe(x.get("text")), ids_of(x)
            repeated = len(ids) >= 2 or any(int(byid[i].get("uses") or 0) >= PROMOTE_USES for i in ids)
            if not text or not ids or not repeated:
                continue
            if field == "instruction":
                if any(R.identity(text) == R.identity(i) for i in prof.instructions):
                    continue
                if len(prof.render(prof.fields, prof.instructions + [text])) > prof.cap:
                    continue
                p = self.queue.add("promote", f"Add to your profile as a standing instruction: “{_clip(text, 120)}”",
                                   {"op": "profile_instruction", "text": text[:200]})
            elif field in PROFILE_FIELDS:
                if R.identity(prof.fields.get(field, "")) == R.identity(text):
                    continue
                if len(prof.render({**prof.fields, field: text}, prof.instructions)) > prof.cap:
                    continue
                p = self.queue.add("promote", f"Set your profile {PROFILE_LABELS[field].lower()} to "
                                              f"“{_clip(text, 120)}”",
                                   {"op": "profile_set", "field": field, "value": text[:220]})
            else:
                continue
            out += [p] if p else []
        return out


# ================================================================================================ import
def parse_import(text: str) -> list[dict]:
    """The other assistant's answer -> [{"category", "text", "day"}]. Secrets are dropped, never returned."""
    out, seen = [], set()
    for raw in str(text or "").splitlines():
        raw = raw.strip().strip("`")
        if not raw or raw.lower().startswith(("json", "text", "markdown")) and len(raw) < 10:
            continue
        m = _IMPORT_LINE.match(raw)
        if not m:
            continue
        body = _safe(m.group("text"))
        if not body or len(body) < 4:
            continue
        cat = IMPORT_CATEGORIES.get(str(m.group("cat") or "").strip().lower(), "other")
        if R.identity(body) in seen:
            continue
        seen.add(R.identity(body))
        out.append({"category": cat, "text": _clip(body, 300), "day": m.group("day") or ""})
        if len(out) >= MAX_IMPORT:
            break
    return out


def import_text(tiers, queue: ProposalQueue, text: str) -> tuple[int, int]:
    """Pasted answer -> proposals. Returns (queued, skipped)."""
    from .memory import similar
    facts = parse_import(text)
    with tiers.store.lock:
        known = [m["text"] for m in tiers.store.items]
    queued = skipped = 0
    for f in facts:
        if f["category"] == "instruction":
            if any(similar(f["text"], i) for i in tiers.profile.instructions):
                skipped += 1
                continue
            p = queue.add("import", f"Standing instruction from your other assistant: “{_clip(f['text'], 120)}”",
                          {"op": "profile_instruction", "text": f["text"][:200]}, source="import")
        else:
            if any(similar(f["text"], k) for k in known):
                skipped += 1
                continue
            p = queue.add("import", f"Remember (from your other assistant): “{_clip(f['text'], 120)}”",
                          {"op": "log_add", "text": f["text"], "category": None if f["category"] == "other"
                           else f["category"]}, source="import")
        if p:
            queued += 1
        else:
            skipped += 1
    return queued, skipped


# ================================================================================================ voice tools
def review_text(queue: ProposalQueue) -> str:
    items = queue.pending()
    if not items:
        return "No memory suggestions are waiting."
    p = items[0]
    return (f"{len(items)} suggestion{'s' if len(items) != 1 else ''} waiting. Next is {p['id']}: {p['summary']}. "
            f"Read it to the user in plain words, ask yes or no, then call memory_review with op approve or reject "
            f"and id {p['id']}; then op next for the following one. One at a time.")


def register_tools(app, tiers, queue: ProposalQueue):
    from .tools import Tool

    def memory_review(args, ctx):
        op = str(args.get("op") or "next").lower()
        pid = str(args.get("id") or "").strip()
        if op in ("next", "list"):
            if op == "list":
                items = queue.pending()
                return "\n".join(f"{p['id']}: {p['summary']}" for p in items) or "No memory suggestions are waiting."
            return review_text(queue)
        if op in ("approve", "reject"):
            if not pid:
                nxt = queue.pending()
                pid = nxt[0]["id"] if nxt else ""
            ok, msg = (queue.approve if op == "approve" else queue.reject)(pid, by="user")
            left = len(queue.pending())
            return msg + (f" {left} more waiting." if left else " That was the last one.")
        return "error: op is next, list, approve or reject"

    def memory_undo(args, ctx):
        return tiers.undo_last(by="user")[1]

    def memory_profile(args, ctx):
        field = str(args.get("field") or "").lower()
        text = str(args.get("text") or "")
        if field == "instruction":
            return tiers.profile.add_instruction(text, by="user")[1]
        if field == "remove_instruction":
            return tiers.profile.remove_instruction(text, by="user")[1]
        return tiers.profile.set_field(field, text, by="user")[1]

    def memory_import(args, ctx):
        q, s = import_text(tiers, queue, str(args.get("text") or ""))
        if not q:
            return "Nothing new to import" + (f" ({s} already known or skipped)." if s else ".")
        return (f"Queued {q} memor{'y' if q == 1 else 'ies'} for the user to review" +
                (f" ({s} skipped)" if s else "") + ". Offer to walk them through it (memory_review next).")

    def memory_export_prompt(args, ctx):
        return "Give the user this prompt to paste into their other assistant, then paste its answer back:\n\n" + \
            EXPORT_PROMPT

    reg = app.tools.register
    reg(Tool("memory_review", "walk the user through memory suggestions waiting for their OK, one at a time",
             '{"op": "next"|"list"|"approve"|"reject", "id"?: str}', "safe", memory_review))
    reg(Tool("memory_undo", "undo the last change to memory (profile or notes)", "{}", "safe", memory_undo))
    reg(Tool("memory_profile", "set the user's always-loaded profile when they tell you who they are or a standing "
             "instruction", '{"field": "name"|"place"|"role"|"projects"|"preferences"|"instruction"|'
             '"remove_instruction", "text": str}', "safe", memory_profile))
    reg(Tool("memory_import", "queue memories pasted from another assistant for the user's review",
             '{"text": str}', "safe", memory_import))
    reg(Tool("memory_export_prompt", "the prompt to copy into another assistant to bring its memories here", "{}",
             "safe", memory_export_prompt))


# ================================================================================================ scheduler
def cheap_complete(app):
    """The soul's Haiku mind when it is there (cheap), else the main model."""
    def call(system, text):
        soul = getattr(app, "soul", None)
        if soul is not None and callable(getattr(soul, "mind", None)):
            try:
                return soul.mind(system, text, max_chars=6000)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        return app.complete(system, text, max_chars=6000)
    return call


def start(app, tidier: Tidier):
    """Check every CHECK_S whether the nightly tidy is due (needs a model and memory.tidy on)."""
    def idle_s():
        try:
            from . import winutil  # Windows and macOS (winutil imports winutil_mac on darwin)
            return float(winutil.idle_seconds())
        except Exception:  # noqa: BLE001
            return max(0.0, time.time() - float(getattr(app, "last_activity", time.time())))

    def loop():
        while True:
            time.sleep(CHECK_S)
            try:
                if not (app.cfg.get("memory", {}) or {}).get("tidy", True) or getattr(app, "provider", None) is None:
                    continue
                if getattr(app, "is_idle", lambda: True)() and tidier.due(idle_s=idle_s()):
                    tidier.run()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    threading.Thread(target=loop, daemon=True, name="merope-memory-tidy").start()
