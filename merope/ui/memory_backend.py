"""Backend for pages/Memory.qml: profile, answer style, recently learned, the interview, and the memories list
(filter by source, search, add, edit, forget, forget everything, pause learning). With the two-tier layout
(app.memory_tiers / app.memory_queue, merope/memory_profile.py + memory_tidy.py) also: standing instructions,
suggestions waiting for the user's OK (approve / reject each), undo the last memory change, and importing memories
from another assistant (copy the prompt, paste its answer).

MemoryStore.listeners and Learner.listeners (called after every change, on any thread) hop to the GUI thread with
app.ui and refresh (coalesced). No polling. Without app.learner (tests, preview) a memory-only Learner is used.
"""
from datetime import datetime

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from ..jobs_ui import ago
from .models import DictListModel

SOURCE_LABELS = {"told": "You told me", "learned": "Learned", "agent": "From a job"}
FILTERS = ("all", "told", "learned", "agent")


def _norm(s: str) -> str:
    return " ".join(str(s or "").lower().split())


def _source(m: dict) -> str:
    s = m.get("source")
    return s if s in SOURCE_LABELS else "told"


class MemoryBackend(QObject):
    changed = Signal()

    def __init__(self, app, store, parent=None, learner=None):
        super().__init__(parent)
        self.app = app
        self.store = store
        self.learner = learner or getattr(app, "learner", None)
        if self.learner is None and store is not None:
            from ..learn import Learner
            self.learner = Learner(app, store, data_dir=None, threaded=False)
        self._query = ""
        self._filter = "all"
        self._total = 0
        self._counts = {k: 0 for k in FILTERS}
        self._profile, self._chips, self._feed, self._interview = [], [], [], {}
        self._profile_text = ""
        self.tiers = getattr(app, "memory_tiers", None)
        self.queue = getattr(app, "memory_queue", None)
        self._proposals, self._instructions, self._last_change = [], [], ""
        self._journal, self._journal_on = [], True
        self._model = DictListModel(roles=["id", "text", "when", "uses", "created", "source", "sourceLabel",
                                           "category", "confidence"], parent=self)
        self._timer = QTimer(self, singleShot=True, interval=40)
        self._timer.timeout.connect(self.refresh)
        if store is not None:
            store.listeners.append(self._on_change)
        if self.learner is not None:
            self.learner.listeners.append(self._on_change)
        if self.tiers is not None:
            self.tiers.listeners.append(self._on_change)
        self.skills = getattr(app, "skill_hygiene", None)     # skill tidy suggestions (merope/skill_hygiene.py)
        if self.skills is not None:
            self.skills.queue.listeners.append(self._on_change)
        self.refresh()

    # ---- store / learner -> UI
    def _on_change(self):
        self.app.ui(self._timer.start)  # any thread -> GUI thread, coalesced

    @Slot()
    def refresh(self):
        items = []
        if self.store is not None:
            with self.store.lock:
                items = [dict(m) for m in self.store.items]
        self._total = len(items)
        self._counts = {k: 0 for k in FILTERS}
        self._counts["all"] = len(items)
        for m in items:
            self._counts[_source(m)] += 1
        q = _norm(self._query)
        now = datetime.now()
        rows = []
        for m in sorted(items, key=lambda m: float(m.get("created") or 0), reverse=True):
            src = _source(m)
            if self._filter != "all" and src != self._filter:
                continue
            if q and not all(w in _norm(m.get("text")) for w in q.split()):
                continue
            uses = int(m.get("uses") or 0)
            when = ago(m.get("created"), now)
            verb = {"told": "Added ", "learned": "Learned ", "agent": "Noted "}[src]
            rows.append({"id": str(m.get("id")), "text": m.get("text", ""), "created": float(m.get("created") or 0),
                         "uses": uses, "source": src, "sourceLabel": SOURCE_LABELS[src],
                         "category": str(m.get("category") or ""),
                         "confidence": float(m.get("confidence") or 0),
                         "when": (verb + when if when else "") + (f" · used {uses}×" if uses else "")})
        self._model.set_items(rows)
        lr = self.learner
        if lr is not None:
            eff, auto, _ = lr.profile_fields()
            from ..learn import PROFILE_FIELDS, PROFILE_LABELS, INTERVIEW
            hints = {q["key"]: q["hint"] for q in INTERVIEW}
            with lr.lock:
                edited = set(lr.profile_user)
            if self.tiers is not None:
                edited = {k for k, v in eff.items() if v}
            self._profile = [{"key": k, "label": PROFILE_LABELS[k], "value": eff.get(k, ""), "auto": auto.get(k, ""),
                              "edited": k in edited, "hint": hints.get(k, "")} for k in PROFILE_FIELDS]
            self._profile_text = lr.profile_text()
            self._chips = lr.style.chips()
            self._feed = [{"id": f["id"], "text": f["text"], "merged": bool(f.get("merged")),
                           "when": ago(f.get("at"), now)} for f in lr.recently_learned()]
            self._interview = lr.interview_state()
        if self.tiers is not None:
            from ..memory_profile import describe
            self._instructions = list(self.tiers.profile.snapshot()["instructions"])
            rec = self.tiers.history.last_undoable()
            self._last_change = describe(rec) if rec else ""
        j = getattr(self.app, "journal", None)
        if j is not None:
            self._journal_on = j.on()
            self._journal = [{"day": e["day"], "text": "\n".join(e["lines"])} for e in j.entries(7) if e["lines"]]
        if self.queue is not None:
            self._proposals = [{"id": p["id"], "summary": p["summary"], "kind": p.get("kind", ""),
                                "source": p.get("source", ""), "when": ago(p.get("at"), now)}
                               for p in self.queue.pending()]
        if getattr(self, "skills", None) is not None:   # skill cards ("s1", ...) after the memory ones ("p1", ...)
            self._proposals = [p for p in self._proposals if p.get("source") != "skills"] + [
                {"id": p["id"], "summary": p["summary"], "kind": p.get("kind", ""), "source": "skills",
                 "when": ago(p.get("at"), now)} for p in self.skills.queue.pending()]
        self.changed.emit()

    # ---- properties
    def _get_items(self):
        return self._model

    items = Property(QObject, _get_items, constant=True)

    def _get_total(self):
        return self._total

    total = Property(int, _get_total, notify=changed)

    def _get_counts(self):
        return dict(self._counts)

    counts = Property("QVariantMap", _get_counts, notify=changed)

    def _get_query(self):
        return self._query

    query = Property(str, _get_query, notify=changed)

    def _get_filter(self):
        return self._filter

    filter = Property(str, _get_filter, notify=changed)  # noqa: A003

    def _get_available(self):
        return self.store is not None

    available = Property(bool, _get_available, constant=True)

    def _get_learning(self):
        return bool(self.learner and self.learner.auto_learn)

    learning = Property(bool, _get_learning, notify=changed)

    def _get_sensitive(self):
        return bool(self.learner and self.learner.learn_sensitive)

    learnSensitive = Property(bool, _get_sensitive, notify=changed)

    def _get_note(self):
        lr = self.learner
        if lr is None:
            return ""
        if not lr.auto_learn:
            return "Learning is paused. Merope only keeps what you tell it."
        if getattr(self.app, "provider", None) is None:
            return "Learning starts once a model is set up."
        return lr.last_note or "Merope picks up lasting facts from your conversations every few turns."

    learnNote = Property(str, _get_note, notify=changed)

    def _get_profile(self):
        return list(self._profile)

    profile = Property("QVariantList", _get_profile, notify=changed)

    def _get_profile_text(self):
        return self._profile_text

    profileText = Property(str, _get_profile_text, notify=changed)

    def _get_chips(self):
        return list(self._chips)

    styleChips = Property("QVariantList", _get_chips, notify=changed)

    def _get_feed(self):
        return list(self._feed)

    feed = Property("QVariantList", _get_feed, notify=changed)

    def _get_interview(self):
        return dict(self._interview)

    interview = Property("QVariantMap", _get_interview, notify=changed)

    def _get_tiered(self):
        return self.tiers is not None

    tiered = Property(bool, _get_tiered, constant=True)

    def _get_proposals(self):
        return list(self._proposals)

    proposals = Property("QVariantList", _get_proposals, notify=changed)

    def _get_instructions(self):
        return list(self._instructions)

    instructions = Property("QVariantList", _get_instructions, notify=changed)

    def _get_journal(self):
        return self._journal

    journal = Property("QVariantList", _get_journal, notify=changed)

    def _get_journal_available(self):
        return getattr(self.app, "journal", None) is not None

    journalAvailable = Property(bool, _get_journal_available, constant=True)

    def _get_journal_on(self):
        return self._journal_on

    journalOn = Property(bool, _get_journal_on, notify=changed)

    @Slot(bool)
    def setJournalOn(self, on: bool):
        """Merope's private journal (merope/journal.py), config inner.journal."""
        cb = getattr(self.app, "config_bridge", None)
        if cb is not None:
            cb.set("inner.journal", bool(on))
        else:
            self.app.cfg.setdefault("inner", {})["journal"] = bool(on)
            save = getattr(self.app, "save_config", None)
            if callable(save):
                save()
        self.refresh()

    def _get_last_change(self):
        return self._last_change

    lastChange = Property(str, _get_last_change, notify=changed)

    # ---- two-tier: suggestions, undo, instructions, import
    @Slot(str, result=str)
    def approve(self, pid: str) -> str:
        if self._skill_card(pid):
            msg = self.skills.approve(pid)[1]
        else:
            msg = self.queue.approve(pid, by="user")[1] if self.queue is not None else ""
        self.refresh()
        return msg

    @Slot(str, result=str)
    def reject(self, pid: str) -> str:
        if self._skill_card(pid):
            msg = self.skills.reject(pid)[1]
        else:
            msg = self.queue.reject(pid, by="user")[1] if self.queue is not None else ""
        self.refresh()
        return msg

    def _skill_card(self, pid: str) -> bool:
        sk = getattr(self, "skills", None)
        return sk is not None and str(pid).startswith("s") and sk.queue.get(pid) is not None

    @Slot(result=str)
    def undoLast(self) -> str:
        msg = self.tiers.undo_last(by="user")[1] if self.tiers is not None else ""
        self.refresh()
        return msg

    @Slot(str, result="QVariantMap")
    def addInstruction(self, text: str):
        if self.tiers is None:
            return {"ok": False, "message": "Memory is off."}
        ok, msg = self.tiers.profile.add_instruction(text, by="user")
        self.refresh()
        return {"ok": ok, "message": msg}

    @Slot(int)
    def removeInstruction(self, i: int):
        if self.tiers is not None:
            self.tiers.profile.remove_instruction(int(i), by="user")
            self.refresh()

    @Slot(result=str)
    def exportPrompt(self) -> str:
        from ..memory_tidy import EXPORT_PROMPT
        return EXPORT_PROMPT

    @Slot(result=bool)
    def copyExportPrompt(self) -> bool:
        try:
            from PySide6.QtGui import QGuiApplication
            QGuiApplication.clipboard().setText(self.exportPrompt())
            return True
        except Exception:  # noqa: BLE001
            return False

    @Slot(str, result="QVariantMap")
    def importText(self, text: str):
        if self.tiers is None or self.queue is None:
            return {"ok": False, "message": "Memory import needs the new memory layout."}
        from ..memory_tidy import import_text
        q, s = import_text(self.tiers, self.queue, text)
        self.refresh()
        if not q:
            return {"ok": False, "message": "Nothing new to import." + (f" {s} skipped." if s else "")}
        return {"ok": True, "message": f"{q} waiting for your OK below." + (f" {s} skipped." if s else "")}

    # ---- memories (GUI thread; the store writes a small JSON file)
    @Slot(str)
    def setQuery(self, q: str):
        q = str(q or "")
        if q != self._query:
            self._query = q
            self.refresh()

    @Slot(str)
    def setFilter(self, f: str):
        f = f if f in FILTERS else "all"
        if f != self._filter:
            self._filter = f
            self.refresh()

    @Slot(str, result="QVariantMap")
    def add(self, text: str):
        text = " ".join(str(text or "").split())
        if self.store is None:
            return {"ok": False, "message": "Memory is off."}
        if len(text) < 3:
            return {"ok": False, "message": "Write a few words to remember."}
        try:
            m, created = self.store.add(text, source="told")
        except ValueError as e:
            return {"ok": False, "message": str(e)}
        self.refresh()
        return {"ok": True, "id": m["id"], "created": created,
                "message": "Remembered." if created else "Already remembered, so I updated it."}

    @Slot(str, str, result="QVariantMap")
    def edit(self, mid: str, text: str):
        """The user rewords a memory: it becomes theirs (source told)."""
        text = " ".join(str(text or "").split())
        if self.store is None or self.store.get(mid) is None:
            return {"ok": False, "message": "That memory is gone."}
        if len(text) < 3:
            return {"ok": False, "message": "Write a few words to remember."}
        self.store.update(mid, text=text, source="told")
        self.refresh()
        return {"ok": True, "message": "Saved."}

    @Slot(str, result=bool)
    def remove(self, mid: str) -> bool:
        if self.store is None:
            return False
        hit = self.store.get(mid)
        if hit is None:
            return False
        self.store.remove(hit["id"])  # exact id match
        if self.learner is not None:
            self.learner.forgot(hit)
        self.refresh()
        return True

    @Slot()
    def clear(self):
        """Forget everything: memories, profile edits, answer style, recent conversations."""
        if self.learner is not None:
            self.learner.forget_all()
        elif self.store is not None:
            self.store.clear()
        self.refresh()

    # ---- learning switches (config memory.auto_learn / memory.learn_sensitive)
    def _set_cfg(self, key, value):
        cb = getattr(self.app, "config_bridge", None)
        if cb is not None:
            cb.set("memory." + key, bool(value))
        else:
            self.app.cfg.setdefault("memory", {})[key] = bool(value)
            save = getattr(self.app, "save_config", None)
            if callable(save):
                save()
        self.refresh()

    @Slot(bool)
    def setLearning(self, on: bool):
        self._set_cfg("auto_learn", on)

    @Slot(bool)
    def setLearnSensitive(self, on: bool):
        self._set_cfg("learn_sensitive", on)

    @Slot(str, result=bool)
    def undo(self, mid: str) -> bool:
        ok = bool(self.learner and self.learner.undo(mid))
        self.refresh()
        return ok

    # ---- profile
    @Slot(str, str)
    def setProfile(self, key: str, value: str):
        if self.learner is None:
            return
        value = " ".join(str(value or "").split())
        eff, auto, _ = self.learner.profile_fields()
        if value == eff.get(key, ""):
            return
        self.learner.set_profile_field(key, None if value == auto.get(key, "") and value else value)
        self.refresh()

    @Slot(str)
    def resetProfile(self, key: str):
        if self.learner is not None:
            self.learner.set_profile_field(key, None)
            self.refresh()

    # ---- style
    @Slot(str)
    def removeStyle(self, dim: str):
        if self.learner is not None:
            self.learner.style.remove(dim)
            self.refresh()

    @Slot()
    def resetStyle(self):
        if self.learner is not None:
            self.learner.style.reset()
            self.refresh()

    # ---- interview
    @Slot(str)
    def startInterview(self, mode: str):
        if self.learner is not None:
            self.learner.interview_start(mode)
            self.refresh()

    @Slot(str)
    def answerInterview(self, text: str):
        if self.learner is not None:
            self.learner.interview_answer(text)
            self.refresh()

    @Slot()
    def stopInterview(self):
        if self.learner is not None:
            self.learner.interview_stop()
            self.refresh()
