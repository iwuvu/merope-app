"""Long-term memory across sessions (HeyClicky keeps this server-side behind save_memory; Merope keeps it local).

Store: ROOT/data/memory.json = [{"id", "text", "created", "last_used", "uses",
                                 "source" told|learned|agent, "category"?, "confidence"?, "updated"?}]
  told    = the user said it (save_memory tool, the Memory page, the interview); legacy items without source
  learned = picked up in the background from conversations (merope/learn.py)
  agent   = a LEARNED: line from a background job (data/jobs/learned.json, imported by merope/learn.py)
Tools: save_memory {"text"}, forget_memory {"id" | "text"}, list_memories {}
Per-turn context (profile + relevant memories + recent companion context) is built by merope/learn.py.
"""
import json
import re
import threading
import time
from pathlib import Path

from .config import ROOT
from .tools import Tool

CONTEXT_CHARS = 800
MAX_TEXT = 300
SOURCES = ("told", "learned", "agent")
SOURCE_RANK = {"agent": 0, "learned": 1, "told": 2}  # a merge keeps the strongest source
STOP = set("""a an the and or but if then so to of in on at for with from by as is are was were be been being am i me my
mine we us our you your he she it its they them their this that these those there here do does did have has had not no
yes can could would should will just also very really please about like want wants wanted into over than too what
which who whom when where why how all any some more most much many user users user's prefers likes""".split())


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def _tokens(text: str) -> set[str]:
    out = set()
    for w in _norm(text).split():
        if w in STOP or len(w) < 2:
            continue
        out.add(w[:-1] if len(w) > 4 and w.endswith("s") else w)  # crude plural folding
    return out


def similar(a: str, b: str) -> bool:
    """Near-duplicate: same normalized text, one contains the other, or token Jaccard >= 0.75."""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    if na == nb or (min(len(na), len(nb)) >= 12 and (na in nb or nb in na)):
        return True
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= 0.75


class MemoryStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.items: list[dict] = []
        self.version = 0  # bumps on every change
        self.listeners = []  # fn() called after every save (any thread; UI code should hop with app.ui)
        self.load()

    # ---- persistence
    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.items = [m for m in data if isinstance(m, dict) and m.get("text")] if isinstance(data, list) else []
        except (OSError, ValueError):
            self.items = []

    def save(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.items, indent=1, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
            self.version += 1
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def _next_id(self) -> str:
        n = max((int(m["id"][1:]) for m in self.items if re.fullmatch(r"m\d+", str(m.get("id", "")))), default=0)
        return f"m{n + 1}"

    # ---- operations
    def add(self, text: str, now: float | None = None, source: str = "told", category: str | None = None,
            confidence: float | None = None) -> tuple[dict, bool]:
        """Returns (item, created). A near-duplicate updates the existing memory instead (keeping the fuller
        wording and the stronger source: told > learned > agent)."""
        text = " ".join(str(text).split())[:MAX_TEXT]
        if not text:
            raise ValueError("empty memory")
        source = source if source in SOURCES else "told"
        now = now or time.time()
        with self.lock:
            for m in self.items:
                if similar(m["text"], text):
                    if len(text) >= len(m["text"]):  # keep the newer / fuller wording
                        m["text"] = text
                    m["last_used"] = now
                    if SOURCE_RANK[source] > SOURCE_RANK.get(source_of(m), 2):
                        m["source"] = source
                    if category and not m.get("category"):
                        m["category"] = category
                    if confidence is not None:
                        m["confidence"] = round(max(float(m.get("confidence") or 0), float(confidence)), 2)
                    self.save()
                    return m, False
            m = {"id": self._next_id(), "text": text, "created": now, "last_used": now, "uses": 0, "source": source}
            if category:
                m["category"] = category
            if confidence is not None:
                m["confidence"] = round(float(confidence), 2)
            self.items.append(m)
            self.save()
            return m, True

    def get(self, mid: str) -> dict | None:
        with self.lock:
            return next((m for m in self.items if str(m.get("id")) == str(mid)), None)

    def update(self, mid: str, text: str | None = None, **fields) -> dict | None:
        """Edit one memory by id (text and/or fields such as source, category). Returns it or None."""
        with self.lock:
            m = self.get(mid)
            if m is None:
                return None
            if text is not None:
                text = " ".join(str(text).split())[:MAX_TEXT]
                if not text:
                    raise ValueError("empty memory")
                m["text"] = text
            for k, v in fields.items():
                if v is None:
                    m.pop(k, None)
                else:
                    m[k] = v
            m["updated"] = time.time()
            self.save()
            return m

    def remove(self, id_or_text: str) -> dict | None:
        key = str(id_or_text).strip()
        with self.lock:
            hit = next((m for m in self.items if m["id"] == key), None)
            if hit is None and key:
                nk, tk = _norm(key), _tokens(key)
                best, best_s = None, 0.0
                for m in self.items:
                    nm = _norm(m["text"])
                    if nk and (nk in nm or nm in nk):
                        s = 1.0
                    else:
                        tm = _tokens(m["text"])
                        s = len(tk & tm) / max(len(tk | tm), 1)
                    if s > best_s:
                        best, best_s = m, s
                hit = best if best_s >= 0.5 else None
            if hit:
                self.items.remove(hit)
                self.save()
            return hit

    def clear(self):
        with self.lock:
            self.items = []
            self.save()

    def relevant(self, query: str, cap: int = CONTEXT_CHARS, now: float | None = None,
                 exclude=()) -> list[dict]:
        """Memories for this turn: all if they fit in cap, else ranked by keyword overlap then recency.
        Agent how-tos (source "agent") only come along when they share 2+ keywords with the question.
        exclude: ids already sent another way (the profile)."""
        now = now or time.time()
        q = _tokens(query)
        with self.lock:
            items = [m for m in self.items if m.get("id") not in exclude
                     and (source_of(m) != "agent" or len(q & _tokens(m["text"])) >= 2)]
        if sum(len(m["text"]) + 8 for m in items) <= cap:
            return sorted(items, key=lambda m: m.get("created", 0))

        def score(m):
            overlap = len(q & _tokens(m["text"]))
            days = max(now - float(m.get("last_used") or m.get("created") or 0), 0) / 86400
            recency = 1.0 / (1.0 + days)  # 1 today, 0.5 yesterday, ...
            told = 0.3 if source_of(m) == "told" else 0.0
            return overlap * 2.0 + recency + told + min(int(m.get("uses", 0)), 20) * 0.02

        out, used = [], 0
        for m in sorted(items, key=score, reverse=True):
            n = len(m["text"]) + 8
            if used + n > cap:
                continue
            out.append(m)
            used += n
        return out

    def touch(self, ms: list[dict], query: str, now: float | None = None):
        """Count a use for memories that actually matched the question (keeps ranking fresh)."""
        q = _tokens(query)
        now = now or time.time()
        changed = False
        with self.lock:
            for m in ms:
                if q & _tokens(m["text"]):
                    m["uses"] = int(m.get("uses", 0)) + 1
                    m["last_used"] = now
                    changed = True
            if changed:
                self.save()


def source_of(m: dict) -> str:
    s = m.get("source")
    return s if s in SOURCES else "told"


def format_context(ms: list[dict]) -> str | None:
    if not ms:
        return None
    return "[What you remember about the user]\n" + "\n".join(f"- ({m['id']}) {m['text']}" for m in ms)


# ------------------------------------------------------------------------------------------------ plugin
store: MemoryStore | None = None


def setup(app):
    global store
    store = MemoryStore(ROOT / "data" / "memory.json")
    app.memory_store = store

    def save_memory(args, ctx):
        text = str(args.get("text", "")).strip()
        if not text:
            return "error: give the memory as text"
        m, created = store.add(text, source="told")
        return f"saved as {m['id']}" if created else f"already remembered ({m['id']}), updated"

    def forget_memory(args, ctx):
        key = str(args.get("id") or args.get("text") or "").strip()
        if not key:
            return "error: give an id or the text to forget"
        m = store.remove(key)
        if m is not None and getattr(app, "learner", None) is not None:
            app.learner.forgot(m)
        return f"forgot {m['id']}: {m['text']}" if m else "no matching memory"

    def list_memories(args, ctx):
        if not store.items:
            return "no memories yet"
        return "\n".join(f"{m['id']} ({source_of(m)}): {m['text']}" for m in store.items)

    app.tools.register(Tool("save_memory", "remember a lasting fact or preference about the user", '{"text": str}',
                            "safe", save_memory))
    app.tools.register(Tool("forget_memory", "delete a memory", '{"id": str} or {"text": str}', "safe", forget_memory))
    app.tools.register(Tool("list_memories", "list everything you remember", "{}", "safe", list_memories))
    app.add_prompt_extra(lambda: "Memory: if the user shares a lasting fact or preference worth keeping "
                                 "(not small talk), call save_memory; never save secrets.")

    learner = None
    try:  # proactive learning, style profile, user profile, recent companion context, agent notes
        from . import learn
        learner = learn.setup(app, store)
    except Exception:  # noqa: BLE001  never take memory down with it
        import traceback
        traceback.print_exc()

    if learner is not None:
        app.add_context(learner.context, label="Remembered something")
    else:
        def context(text, shot):
            ms = store.relevant(text)
            store.touch(ms, text)
            return format_context(ms)
        app.add_context(context, label="Remembered something")
    register_ui(app)


def register_ui(app):
    """Sidebar page Memory (merope/ui/memory_backend.py; MemoryStore.listeners drive refreshes, no polling).
    The backend uses app.memory_store (set by setup, or by the preview/test stub app)."""
    from .ui.memory_backend import MemoryBackend

    def make(a):
        return MemoryBackend(a, getattr(a, "memory_store", None) or store, parent=getattr(a, "pages", None))
    app.add_page("memory", "Memory", "memory", "Memory.qml", backend=make, order=30)
