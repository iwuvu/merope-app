"""The tray menu's recent chats and jobs (Grok Bot style: up to 5, a dot when something is new, "working…" while a
helper works on it). The menu lives in the overlay process (fx.py Tray); this pushes fx op "tray_recent" whenever
the list changes. Clicking a row comes back as fx event tray_item {page, args} (main.App._on_fx_event).

New ("unread"): a chat that got a reply since you last had Merope's window or island open, a job that finished or
needs you since then. Opening the window or the island marks everything you can see there as read.
"""
from __future__ import annotations

import time
import traceback

from PySide6.QtCore import QObject, QTimer

RECENT_MAX = 5
POLL_MS = 4000
LIVE = ("Working", "Queued")


def build_items(chats: list[dict], jobs: list[dict], seen_at: float, busy_session: str = "",
                limit: int = RECENT_MAX) -> list[dict]:
    """chats: [{id, title, updated}], jobs: [{id, title, state, updated}] -> tray rows, newest first. Pure (tests)."""
    rows = []
    for c in chats or []:
        try:
            upd = float(c.get("updated") or 0)
        except (TypeError, ValueError):
            upd = 0.0
        rows.append({"kind": "chat", "id": str(c.get("id") or ""), "title": c.get("title") or "Conversation",
                     "unread": upd > seen_at and c.get("id") != busy_session,
                     "working": bool(busy_session) and c.get("id") == busy_session, "_t": upd})
    for j in jobs or []:
        st = str(j.get("state") or "")
        try:
            upd = float(j.get("updated") or 0)
        except (TypeError, ValueError):
            upd = 0.0
        rows.append({"kind": "job", "id": str(j.get("id") or ""), "title": j.get("title") or "A job",
                     "unread": st == "NeedsYou" or (st not in LIVE and upd > seen_at),
                     "working": st in LIVE, "_t": max(upd, time.time() if st in LIVE + ("NeedsYou",) else 0)})
    rows = [r for r in rows if r["id"]]
    rows.sort(key=lambda r: r["_t"], reverse=True)
    return [{k: v for k, v in r.items() if k != "_t"} for r in rows[:limit]]


class TrayRecent(QObject):
    def __init__(self, shell, parent=None):
        super().__init__(parent)
        self.shell = shell
        self.app = shell.app
        self.seen_at = time.time()      # everything before Merope started counts as read
        self._last = None
        self.timer = QTimer(self, interval=POLL_MS)
        self.timer.timeout.connect(self.push)
        self.timer.start()
        QTimer.singleShot(1500, self.push)

    def _looking(self) -> bool:
        for w in (getattr(self.shell, "main", None), getattr(self.shell, "island_window", None)):
            try:
                if w is not None and w.isVisible():
                    return True
            except RuntimeError:
                pass
        return False

    def _sources(self):
        chats, jobs, busy = [], [], ""
        try:
            cb = self.app.pages.backend("chat") if "chat" in self.app.pages.ids("main") else None
        except Exception:  # noqa: BLE001
            cb = None
        store = getattr(cb, "store", None)
        if store is not None:
            chats = [{"id": s["id"], "title": s.get("title"), "updated": s.get("updated", 0)}
                     for s in store.sessions()[:RECENT_MAX]]
            if getattr(store, "active_turn", None) is not None:
                busy = store.session.get("id", "")
        try:
            jb = self.app.pages.backend("jobs") if "jobs" in self.app.pages.ids("main") else None
        except Exception:  # noqa: BLE001
            jb = None
        mgr = getattr(jb, "mgr", None)
        store = getattr(mgr, "store", None)
        if store is not None:
            from ..jobs_ui import _parse_time
            for j in store.list(include_archived=False)[-20:]:
                t = _parse_time(j.get("updated") or j.get("created"))
                jobs.append({"id": j.get("id"), "title": j.get("title"), "state": j.get("state"),
                             "updated": t.timestamp() if t is not None else 0})
        return chats, jobs, busy

    def push(self):
        try:
            if self._looking():
                self.seen_at = time.time()
            chats, jobs, busy = self._sources()
            items = build_items(chats, jobs, self.seen_at, busy)
            try:
                from .onboarding import pretty_key
                from .quickask import HOTKEY
                ask_key = pretty_key(self.app.hotkey(HOTKEY))
            except Exception:  # noqa: BLE001
                ask_key = ""
            msg = {"items": items, "ask_key": ask_key}
            if msg != self._last:
                self._last = msg
                fx = getattr(self.app, "fx", None)
                if fx is not None and hasattr(fx, "send"):
                    fx.send(op="tray_recent", **msg)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
