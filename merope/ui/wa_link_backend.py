"""WhatsAppLinkBackend: the QObject behind components/WhatsAppLink.qml (Settings > Integrations > WhatsApp and the
island's Integrations tab). Pages.backend("whatsapp-link").

    state     "off" | "installing" | "starting" | "needs_qr" | "linked" | "error"
    qr        data:image/png;base64,... while a QR waits to be scanned, else ""
    message   one plain line for under the title
    link()    install on first use (data/wa-bridge), start the bridge, show the QR
    unlink()  log this linked device out and forget the session
    refresh()
The work runs on a thread; results come back on the GUI thread through app.ui.
"""
import threading

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .. import wa_bridge

BACKEND_ID = "whatsapp-link"

MESSAGES = {
    "off": "Not linked. Merope uses WhatsApp on screen.",
    "installing": "Installing the WhatsApp bridge (one time, about 25 MB)…",
    "starting": "Starting…",
    "needs_qr": "On your phone: WhatsApp > Settings > Linked devices > Link a device, then scan this code.",
    "linked": "Linked. Messages and files go straight through WhatsApp, with the screen as the fallback.",
}


class WhatsAppLinkBackend(QObject):
    changed = Signal()

    def __init__(self, app, parent=None, bridge=None):
        super().__init__(parent)
        self.app = app
        self.b = bridge or getattr(app, "wa_bridge", None) or wa_bridge.get()
        self._state, self._qr, self._msg = "off", "", MESSAGES["off"]
        self._busy = False
        self._tick = QTimer(self, interval=2000)
        self._tick.timeout.connect(self.refresh)
        self.refresh()

    def _ui(self, fn, *a):
        ui = getattr(self.app, "ui", None)
        if ui is not None:
            ui(fn, *a)
        else:
            fn(*a)

    def _set(self, state, qr="", msg=None):
        self._state, self._qr = state, qr
        self._msg = msg if msg is not None else MESSAGES.get(state, "")
        if state in ("needs_qr", "starting", "installing"):
            self._tick.start()
        else:
            self._tick.stop()
        self.changed.emit()

    def toast(self, text, tone="info"):
        bridge = getattr(self.app, "bridge", None)
        if bridge is not None:
            bridge.toast(text, tone)

    def _bg(self, fn):
        def run():
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                self._ui(self._set, "error", "", f"Something went wrong: {e}")
            finally:
                self._busy = False
        self._busy = True
        threading.Thread(target=run, name="wa-link", daemon=True).start()

    @Slot()
    def refresh(self):
        if self._busy:
            return
        if self.b.installing:
            return self._set("installing")
        st = self.b.status()
        if st == "needs_qr":
            q = self.b.qr()
            return self._set("needs_qr" if q else "starting", q.get("png", ""))
        if st == "off" and self.b.wanted and self.b.last_error:
            return self._set("error", "", self.b.last_error)
        if st == "linked" and self._state != "linked" and self._state != "off":
            self.toast("WhatsApp is linked", "success")
        self._set(st)

    @Slot()
    def link(self):
        if self._busy:
            return
        self._set("installing" if not self.b.installed() else "starting")

        def work():
            ok, msg = self.b.link()
            self._busy = False
            if ok:
                self._ui(self.refresh)
            else:
                self._ui(self._set, "error", "", msg)
        self._bg(work)

    @Slot()
    def unlink(self):
        if self._busy:
            return

        def work():
            ok, msg = self.b.unlink()
            self._busy = False
            self._ui(self._set, "off", "", MESSAGES["off"] if msg == "unlinked" else msg)
            self._ui(self.toast, "WhatsApp unlinked", "info")
        self._bg(work)

    def _g_state(self):
        return self._state

    state = Property(str, _g_state, notify=changed)

    def _g_qr(self):
        return self._qr

    qr = Property(str, _g_qr, notify=changed)

    def _g_msg(self):
        return self._msg

    message = Property(str, _g_msg, notify=changed)

    def _g_busy(self):
        return self._busy or self._state in ("installing", "starting")

    busy = Property(bool, _g_busy, notify=changed)


def factory(app):
    return WhatsAppLinkBackend(app, parent=getattr(app, "pages", None))


def register(app):
    pages = getattr(app, "pages", None)
    if pages is None or BACKEND_ID in getattr(pages, "_backends", {}) or BACKEND_ID in getattr(pages, "_factories", {}):
        return
    pages._set_backend(BACKEND_ID, factory)
