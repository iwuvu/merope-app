"""IntegrationsBackend: the QObject behind components/IntegrationsList.qml (click-to-connect apps).

Registered as `Pages.backend("integrations-catalog")` (merope/ui/__init__.py create_shell -> register(app)); the
manager (merope/integrations.py, app.integrations) starts with it and keeps OAuth tokens fresh in the background.

    connected   DictListModel: id name category description monogram color auth status statusLabel tone account
                detail busy error step docs url token_hint token_url
    available   DictListModel: same roles (status "available" | "connecting")
    query       search text (search(text) sets it); both models are filtered and ranked by it
    connectApp(id) -> {"ok", "needsToken", "message"}   OAuth: opens the browser; token apps: the page asks for a key
    connectToken(id, key) -> {"ok", "message"}, cancel(id), disconnectApp(id), test(id), openDocs(id), openTokenPage(id)
(Not connect/disconnect: those names are QObject's own methods.)
"""
import time
import webbrowser

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .. import integrations as ig
from .models import DictListModel

BACKEND_ID = "integrations-catalog"

ROLES = ["id", "name", "category", "description", "monogram", "color", "auth", "status", "statusLabel", "tone",
         "account", "detail", "busy", "error", "step", "docs", "url", "token_hint", "token_url", "icon", "glyph",
         "fields", "setupSteps", "firstOfCategory"]

STATUS = {"connected": ("Connected", "success"), "needs_sign_in": ("Needs sign-in", "warning"),
          "expired": ("Token expired", "warning"), "error": ("Error", "danger"),
          "needs_more_access": ("Sign in again for Docs & Sheets", "warning"),
          "connecting": ("Connecting", "info"), "available": ("", "neutral")}

CATEGORY_ORDER = ["Email & calendar", "Notes & docs", "This PC", "Project management", "Tasks", "Meetings",
                  "Developer", "Websites", "Design", "Databases", "Payments", "Customer support", "Automation",
                  "Search", "AI"]

STEPS = {"discover": "Finding the sign-in page…", "register": "Registering Merope…",
         "browser": "Waiting for your browser…", "exchange": "Almost there…"}


def ago(t: float, now: float) -> str:
    if not t:
        return ""
    d = max(0, now - t)
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    return time.strftime("%d %b", time.localtime(t)).lstrip("0")


def decorate(r: dict, now: float) -> dict:
    label, tone = STATUS.get(r["status"], ("", "neutral"))
    bits = []
    if r["testing"]:
        bits.append("Checking…")
    elif r["tools"] >= 0:
        bits.append(f"{r['tools']} tool{'s' if r['tools'] != 1 else ''}")
    if r["status"] == "connected" and r["connectedAt"] and not r["testing"]:
        bits.append("connected " + ago(r["connectedAt"], now))
    if r["auth"] == "token":
        bits.append("API key")
    elif r["auth"] == "none":
        bits.append("no sign-in needed")
    elif r["auth"] in ("google", "setup"):
        bits.append("runs on this PC · your own sign-in")
    out = {k: r.get(k, "") for k in ROLES}
    out["fields"] = list(r.get("fields") or [])
    out["setupSteps"] = list(r.get("setupSteps") or [])
    out.update({"statusLabel": label, "tone": tone, "detail": "  ·  ".join(bits),
                "busy": bool(r["testing"] or r["status"] == "connecting"), "step": STEPS.get(r["step"], r["step"])})
    return out


class IntegrationsBackend(QObject):
    changed = Signal()

    def __init__(self, app, parent=None, manager=None):
        super().__init__(parent)
        self.app = app
        self.mgr = manager or ig.install(app)
        self._query = ""
        self._on = DictListModel(roles=ROLES, parent=self)
        self._off = DictListModel(roles=ROLES, parent=self)
        self._timer = QTimer(self, singleShot=True, interval=40)
        self._timer.timeout.connect(self.refresh)
        self._tick = QTimer(self, interval=30_000)
        self._tick.timeout.connect(self.refresh)
        self._tick.start()
        self.mgr.listeners.append(self._on_change)
        self.refresh()

    def _on_change(self):
        ui = getattr(self.app, "ui", None)
        if ui is not None:
            ui(self._timer.start)

    def toast(self, text, tone="info"):
        bridge = getattr(self.app, "bridge", None)
        if bridge is not None:
            bridge.toast(text, tone)

    @Slot()
    def refresh(self):
        now = time.time()
        rows = self.mgr.rows()
        q = self._query
        scored = [(ig.search_score(r, q), i, r) for i, r in enumerate(rows)]
        keep = [r for s, i, r in sorted(scored, key=lambda x: (-x[0] if q else 0, x[1])) if s > 0]
        on = [decorate(r, now) for r in keep if r["status"] not in ("available", "connecting")]
        off = [decorate(r, now) for r in keep if r["status"] in ("available", "connecting")]
        if not q:   # browse by category (search keeps its ranking)
            order = {c: i for i, c in enumerate(CATEGORY_ORDER)}
            off.sort(key=lambda r: (order.get(r["category"], len(order)), r["category"], r["name"].lower()))
        prev = None
        for r in off:
            r["firstOfCategory"] = (not q) and r["category"] != prev
            prev = r["category"]
        self._on.set_items(on)
        self._off.set_items(off)
        self._off_items = off
        self._rev = getattr(self, "_rev", 0) + 1
        self._total_on = sum(1 for r in rows if r["status"] not in ("available", "connecting"))
        self.changed.emit()

    # ---- properties
    def _get_on(self):
        return self._on

    connected = Property(QObject, _get_on, constant=True)

    def _get_off(self):
        return self._off

    available = Property(QObject, _get_off, constant=True)

    def _get_query(self):
        return self._query

    query = Property(str, _get_query, notify=changed)

    def _get_total(self):
        return len(self.mgr.catalog)

    total = Property(int, _get_total, notify=changed)

    def _get_total_on(self):
        return getattr(self, "_total_on", 0)

    connectedTotal = Property(int, _get_total_on, notify=changed)

    def _get_rev(self):
        return getattr(self, "_rev", 0)

    revision = Property(int, _get_rev, notify=changed)

    def _get_cats(self):
        seen = []
        for r in getattr(self, "_off_items", []):
            if r["category"] not in seen:
                seen.append(r["category"])
        return seen

    categories = Property("QVariantList", _get_cats, notify=changed)

    @Slot(str, result="QVariantList")
    def availableIn(self, category: str):
        """The available apps of one category (the page lays out one titled grid per category)."""
        return [r for r in getattr(self, "_off_items", []) if not category or r["category"] == category]

    # ---- slots
    @Slot(str)
    def search(self, text: str):
        text = str(text or "")
        if text != self._query:
            self._query = text
            self.refresh()

    @Slot(str, result=bool)
    def isIntegration(self, name: str) -> bool:
        return self.mgr.is_integration(name)

    @Slot(str, result="QVariantMap")
    def connectApp(self, iid: str):
        item = self.mgr.by_id.get(iid)
        if item is None:
            return {"ok": False, "needsToken": False, "message": "Unknown integration"}
        if item.get("auth") == "token":
            return {"ok": False, "needsToken": True, "message": ""}
        if item.get("auth") == "setup" and item.get("fields"):
            return {"ok": False, "needsToken": False, "needsSetup": True, "message": ""}
        if item.get("auth") == "google" and not self.mgr.google_client().get("client_id"):
            return {"ok": False, "needsToken": False, "needsGoogle": True, "message": ""}

        def done(ok, msg):
            self.app.ui(self.toast, msg, "success" if ok else ("info" if msg == "Sign-in cancelled." else "danger"))
        ok, msg = self.mgr.connect(iid, on_done=done)
        self.refresh()
        return {"ok": ok, "needsToken": False, "message": msg}

    @Slot(str, str, result="QVariantMap")
    def connectToken(self, iid: str, key: str):
        ok, msg = self.mgr.connect_token(iid, key)
        self.refresh()
        if ok:
            self.toast(msg, "success")
        return {"ok": ok, "message": msg}

    @Slot(str, "QVariantMap", result="QVariantMap")
    def connectSetup(self, iid: str, values):
        ok, msg = self.mgr.connect_setup(iid, dict(values or {}))
        self.refresh()
        if ok:
            self.toast(msg, "success")
        return {"ok": ok, "message": msg}

    @Slot(str, str, str, result="QVariantMap")
    def connectGoogle(self, iid: str, client_id: str, client_secret: str):
        def done(ok, msg):
            self.app.ui(self.toast, msg, "success" if ok else ("info" if msg == "Sign-in cancelled." else "danger"))
        ok, msg = self.mgr.connect_google(iid, client_id, client_secret, on_done=done)
        self.refresh()
        return {"ok": ok, "message": "" if ok else msg}

    @Slot(result=str)
    def pickFolder(self) -> str:
        from PySide6.QtWidgets import QFileDialog
        return QFileDialog.getExistingDirectory(None, "Choose a folder") or ""

    @Slot(str)
    def cancel(self, iid: str):
        self.mgr.cancel(iid)
        self.refresh()

    @Slot(str)
    def disconnectApp(self, iid: str):
        name = self.mgr.by_id.get(iid, {}).get("name", iid)
        if self.mgr.disconnect(iid):
            self.toast(f"Disconnected {name}", "info")
        self.refresh()

    @Slot(str)
    def test(self, iid: str):
        self.mgr.test(iid)
        self.refresh()

    @Slot(str)
    def openDocs(self, iid: str):
        url = self.mgr.by_id.get(iid, {}).get("docs", "")
        if url.startswith("https://"):
            webbrowser.open(url)

    @Slot(str)
    def openTokenPage(self, iid: str):
        e = self.mgr.by_id.get(iid, {})
        url = e.get("token_url") or e.get("docs", "")
        if url.startswith("https://"):
            webbrowser.open(url)


def factory(app):
    return IntegrationsBackend(app, parent=getattr(app, "pages", None))


def register(app):
    """Make the backend reachable as Pages.backend("integrations-catalog") (lazy) and start the manager. Idempotent."""
    pages = getattr(app, "pages", None)
    if pages is None or BACKEND_ID in getattr(pages, "_backends", {}) or BACKEND_ID in getattr(pages, "_factories", {}):
        return
    pages._set_backend(BACKEND_ID, factory)
    ig.install(app)   # token refresh runs from startup, not only once the page has been opened
