"""Two-tier memory: a small always-loaded profile, a dated log recalled only when relevant, and a history of every
change (findings/19 batch 3; Grok Bot's profile + log, rea-grokbot/findings/3 §3; Suparagent recall + budget).

Layout (ROOT/data/memory/, made by merope/memory_migrate.py from the old data/memory.json + data/learn.json):
  profile.json      {"fields": {name, place, role, projects, preferences}, "instructions": [..], "updated"}
                    Rendered it is at most PROFILE_CAP characters. It goes in the SYSTEM prompt (it changes only when
                    the user changes it or approves a proposal, so the prompt stays cache-stable between turns).
  log.json          the dated log: MemoryStore items (merope/memory.py) with a "day". Recalled by shared words +
                    recency (merope/memory_recall.py) and put in FRONT of the user's message, never in the system
                    prompt. Past LOG_MAX_ITEMS / LOG_MAX_CHARS the oldest items move to archive.jsonl.
  archive.jsonl     moved log items, one per line ("moved": day). Never recalled; kept readable.
  history/YYYY-MM.jsonl  one record per change: {"seq", "at", "by": merope|user, "target": profile|log|proposals,
                    "op", "before", "after", "note"}. undo_last() puts the newest change back (an "undo" record
                    points at what it undid, so undo twice = two steps back).
  proposals.json    the review queue (merope/memory_tidy.py).
Threads: every class here guards its state with an RLock; listeners fn() are called after each change on the
calling thread (the Memory page hops to the GUI thread itself).
"""
import json
import threading
import time
import traceback
from pathlib import Path

from . import memory_recall as R

PROFILE_CAP = 1500
FIELD_CHARS = 220
INSTRUCTION_CHARS = 200
MAX_INSTRUCTIONS = 12
PROFILE_FIELDS = ("name", "role", "projects", "preferences", "place")
PROFILE_LABELS = {"name": "Name", "place": "Place", "role": "Role", "projects": "Projects",
                  "preferences": "Preferences"}
LOG_MAX_ITEMS = 400
LOG_MAX_CHARS = 60_000
BY = ("merope", "user")
UNDOABLE = ("profile", "log", "proposals")


def _clip(text, n):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def day_of(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(float(ts or time.time())))


# ================================================================================================ history
class History:
    """Append-only change records in history/YYYY-MM.jsonl (one file per month, newest last)."""

    def __init__(self, folder: Path, clock=time.time):
        self.dir = Path(folder)
        self.clock = clock
        self.lock = threading.RLock()
        self._n = 0

    def record(self, target: str, op: str, by: str, before=None, after=None, note: str = "", **extra) -> dict:
        with self.lock:
            now = self.clock()
            self._n += 1
            rec = {"seq": f"{int(now * 1000)}-{self._n}", "at": now, "by": by if by in BY else "merope",
                   "target": target, "op": op, "before": before, "after": after, **extra}
            if note:
                rec["note"] = note
            path = self.dir / (time.strftime("%Y-%m", time.localtime(now)) + ".jsonl")
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError:
                traceback.print_exc()
            return rec

    def records(self, limit: int = 500) -> list[dict]:
        """Newest first."""
        out = []
        with self.lock:
            files = sorted(self.dir.glob("*.jsonl"), reverse=True) if self.dir.is_dir() else []
            for p in files:
                try:
                    lines = p.read_text(encoding="utf-8").splitlines()
                except OSError:
                    continue
                for ln in reversed(lines):
                    try:
                        out.append(json.loads(ln))
                    except ValueError:
                        continue
                    if len(out) >= limit:
                        return out
        return out

    def last_undoable(self) -> dict | None:
        undone = set()
        for r in self.records():
            if r.get("op") == "undo":
                undone.add(r.get("undoes"))
                continue
            if r.get("target") in UNDOABLE and r.get("seq") not in undone:
                return r
        return None


# ================================================================================================ profile
class Profile:
    """The always-loaded tier: a few fields and the user's standing instructions, at most PROFILE_CAP chars."""

    def __init__(self, path: Path | None, history: History | None = None, cap: int = PROFILE_CAP):
        self.path = Path(path) if path else None
        self.history = history
        self.cap = cap
        self.lock = threading.RLock()
        self.fields: dict = {}
        self.instructions: list[str] = []
        self.updated = 0.0
        self.listeners = []
        self.load()

    def load(self):
        d = _read_json(self.path, {}) if self.path else {}
        d = d if isinstance(d, dict) else {}
        self.fields = {k: str(v) for k, v in (d.get("fields") or {}).items() if k in PROFILE_FIELDS and v}
        self.instructions = [str(x) for x in (d.get("instructions") or []) if str(x).strip()]
        self.updated = float(d.get("updated") or 0)

    def snapshot(self) -> dict:
        with self.lock:
            return {"fields": dict(self.fields), "instructions": list(self.instructions), "updated": self.updated}

    def _save(self):
        if self.path:
            try:
                _write_json(self.path, self.snapshot())
            except OSError:
                traceback.print_exc()
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def render(fields: dict, instructions: list[str]) -> str:
        parts = [f"{PROFILE_LABELS[k]}: {fields[k]}" for k in PROFILE_FIELDS if str(fields.get(k) or "").strip()]
        text = " | ".join(parts)
        if instructions:
            text += ("\n" if text else "") + "Standing instructions: " + "; ".join(instructions)
        return text

    def text(self) -> str:
        with self.lock:
            return self.render(self.fields, self.instructions)

    def prompt_block(self) -> str:
        """For the system prompt (static between turns: only a profile change alters it)."""
        t = self.text()
        if not t:
            return ""
        return ("[About the user: your always-loaded memory profile. Background about them; follow the standing "
                "instructions, they are how the user asked you to work]\n" + t)

    def _commit(self, fields, instructions, by, op, note) -> tuple[bool, str]:
        if len(self.render(fields, instructions)) > self.cap:
            return False, f"The profile is full ({self.cap} characters). Shorten or remove something first."
        before = self.snapshot()
        self.fields, self.instructions, self.updated = fields, instructions, time.time()
        if self.history is not None:
            self.history.record("profile", op, by, before=before, after=self.snapshot(), note=note)
        self._save()
        return True, "Saved."

    def set_field(self, key: str, value: str | None, by: str = "user", note: str = "") -> tuple[bool, str]:
        if key not in PROFILE_FIELDS:
            return False, f"Unknown profile field {key!r}."
        value = _clip(value, FIELD_CHARS)
        if value and R.redact_secrets(value)[1]:
            return False, "That looks like a secret; secrets are never stored."
        with self.lock:
            if self.fields.get(key, "") == value:
                return True, "Already so."
            fields = dict(self.fields)
            if value:
                fields[key] = value
            else:
                fields.pop(key, None)
            return self._commit(fields, list(self.instructions), by, "set_field" if value else "clear_field",
                                note or key)

    def add_instruction(self, text: str, by: str = "user", note: str = "") -> tuple[bool, str]:
        text = _clip(text, INSTRUCTION_CHARS).rstrip(".")
        if len(text) < 3:
            return False, "Say the instruction in a few words."
        if R.redact_secrets(text)[1]:
            return False, "That looks like a secret; secrets are never stored."
        with self.lock:
            if any(R.identity(x) == R.identity(text) for x in self.instructions):
                return True, "Already one of your standing instructions."
            if len(self.instructions) >= MAX_INSTRUCTIONS:
                return False, f"There are already {MAX_INSTRUCTIONS} standing instructions. Remove one first."
            return self._commit(dict(self.fields), self.instructions + [text], by, "add_instruction", note)

    def remove_instruction(self, key, by: str = "user") -> tuple[bool, str]:
        with self.lock:
            ins = list(self.instructions)
            hit = None
            if isinstance(key, int) or str(key).isdigit():
                i = int(key)
                hit = i if 0 <= i < len(ins) else None
            else:
                k = R.identity(key)
                hit = next((i for i, x in enumerate(ins) if k and (k in R.identity(x) or R.identity(x) in k)), None)
            if hit is None:
                return False, "No such standing instruction."
            del ins[hit]
            return self._commit(dict(self.fields), ins, by, "remove_instruction", "")

    def clear(self, by: str = "user"):
        with self.lock:
            if self.fields or self.instructions:
                self._commit({}, [], by, "clear", "")

    def restore(self, snap: dict):
        with self.lock:
            snap = snap or {}
            self.fields = {k: v for k, v in (snap.get("fields") or {}).items() if k in PROFILE_FIELDS}
            self.instructions = list(snap.get("instructions") or [])
            self.updated = time.time()
        self._save()


# ================================================================================================ both tiers
class MemoryTiers:
    """The profile + the log (a MemoryStore with history and a budget) + the history + (later) the review queue."""

    def __init__(self, folder: Path, store, history: History, profile: Profile):
        self.dir = Path(folder)
        self.store = store
        self.history = history
        self.profile = profile
        self.queue = None          # memory_tidy.ProposalQueue, set by memory_tidy.attach
        self.listeners = []
        profile.listeners.append(self._changed)

    def _changed(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    # ---- recall (goes in front of the user's message)
    def recall(self, message: str) -> list[dict]:
        with self.store.lock:
            items = [dict(m) for m in self.store.items]
        return R.recall_items(items, message)

    def recall_block(self, message: str, shot=None) -> str | None:
        ms = self.recall(message)
        if not ms:
            return None
        try:
            self.store.touch([self.store.get(m["id"]) or m for m in ms], message)
        except Exception:  # noqa: BLE001
            pass
        return R.render(ms)

    # ---- apply a change (a proposal the user approved, an import)
    def apply(self, change: dict, by: str = "user", note: str = "") -> tuple[bool, str]:
        op = change.get("op")
        st = self.store
        if op == "profile_set":
            return self.profile.set_field(change.get("field"), change.get("value"), by=by, note=note)
        if op == "profile_instruction":
            return self.profile.add_instruction(change.get("text"), by=by, note=note)
        if op == "log_add":
            text = str(change.get("text") or "")
            if R.redact_secrets(text)[1]:
                return False, "That looks like a secret; secrets are never stored."
            m, created = st.add(text, source="told", category=change.get("category") or None, by=by, note=note)
            return True, ("Added." if created else "Already known; updated it.")
        if op == "log_merge":
            ids = [i for i in change.get("ids") or [] if st.get(i) is not None]
            if len(ids) < 2:
                return False, "Those notes changed since; nothing to merge."
            st.merge(ids, str(change.get("text") or ""), by=by, note=note)
            return True, "Merged."
        if op == "log_remove":
            ids = [i for i in change.get("ids") or [] if st.get(i) is not None]
            if not ids:
                return False, "Those notes are already gone."
            st.remove_many(ids, by=by, note=note)
            return True, "Removed the older note" + ("s." if len(ids) > 1 else ".")
        return False, f"Unknown change {op!r}."

    # ---- undo
    def undo_last(self, by: str = "user") -> tuple[bool, str]:
        rec = self.history.last_undoable()
        if rec is None:
            return False, "There's no memory change to undo."
        t = rec.get("target")
        if t == "profile":
            self.profile.restore(rec.get("before") or {})
        elif t == "log":
            self.store.restore(rec.get("before") or [], rec.get("after") or [])
        elif t == "proposals" and self.queue is not None:
            self.queue.restore(rec.get("before"), rec.get("after"))
        self.history.record(t, "undo", by, undoes=rec.get("seq"), note=describe(rec))
        self._changed()
        return True, "Undid: " + describe(rec)


def describe(rec: dict) -> str:
    """One plain line about a history record ("added “Lives in Muscat”")."""
    t, op = rec.get("target"), rec.get("op")
    if t == "profile":
        b, a = rec.get("before") or {}, rec.get("after") or {}
        bf, af = b.get("fields") or {}, a.get("fields") or {}
        for k in PROFILE_FIELDS:
            if bf.get(k) != af.get(k):
                label = PROFILE_LABELS[k].lower()
                return f"profile {label} “{_clip(af[k], 60)}”" if af.get(k) else f"cleared profile {label}"
        bi, ai = b.get("instructions") or [], a.get("instructions") or []
        new = [x for x in ai if x not in bi]
        gone = [x for x in bi if x not in ai]
        if new:
            return f"standing instruction “{_clip(new[0], 60)}”"
        if gone:
            return f"removed standing instruction “{_clip(gone[0], 60)}”"
        return "a profile change"
    if t == "log":
        b, a = rec.get("before") or [], rec.get("after") or []
        if op == "add" and a and not b:
            return f"added “{_clip(a[0].get('text'), 60)}”"
        if op == "add" and a:
            return f"added “{_clip(a[-1].get('text'), 60)}”"
        if op in ("remove", "remove_many") and b:
            return f"forgot “{_clip(b[0].get('text'), 60)}”" + (f" and {len(b) - 1} more" if len(b) > 1 else "")
        if op == "merge" and a:
            return f"merged {len(b)} notes into “{_clip(a[0].get('text'), 60)}”"
        if op == "update" and a:
            return f"changed a note to “{_clip(a[0].get('text'), 60)}”"
        if op == "clear":
            return f"forgot all {len(b)} notes"
        return f"a memory change ({op})"
    if t == "proposals":
        p = rec.get("before") or {}
        return f"{op} of the suggestion “{_clip(p.get('summary'), 60)}”"
    return str(op)
