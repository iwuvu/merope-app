"""QML `Login`: the one "Sign in to Claude" window (qml/ClaudeLogin.qml) used everywhere: the welcome tour's
Connect your AI step, Settings > Models > Account, and the "Sign in to Claude again" button on an expired-login
error. It drives merope.login.LoginSession: paste field first, a Terminal window as fallback.

    app.open_login("claude_cli")      any thread: show the window and start the sign-in
"""
from __future__ import annotations

import threading
import traceback
import webbrowser

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from .. import accounts
from ..login import LoginSession

POLL_MS = 700


class LoginBackend(QObject):
    changed = Signal()
    showRequested = Signal()
    closeRequested = Signal()
    finished = Signal(str, bool)          # kind, signed in

    def __init__(self, app, session_factory=None, parent=None):
        super().__init__(parent)
        self.app = app
        self._factory = session_factory or (lambda kind: LoginSession(kind, open_url=webbrowser.open))
        self.session = None
        self._snap = {"state": "idle", "url": "", "prompt": False, "error": "", "detail": "", "fallback": "",
                      "kind": "claude_cli"}
        self._busy = False
        self.timer = QTimer(self, interval=POLL_MS)
        self.timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------ properties
    def _get_snap(self):
        out = dict(self._snap)
        out["label"] = accounts.LABEL.get(out.get("kind"), "Claude")
        return out

    snap = Property("QVariantMap", _get_snap, notify=changed)

    # ------------------------------------------------------------------ API
    def open(self, kind: str = "claude_cli"):
        """Show the window and start (or keep) a sign-in for kind."""
        self.showRequested.emit()
        s = self.session
        if s is not None and s.kind == kind and s.state in ("starting", "waiting_code", "verifying", "terminal"):
            return
        self.start(kind)

    @Slot(str)
    def start(self, kind: str = "claude_cli"):
        if self.session is not None:
            self.session.cancel(quiet=True)
        self.session = self._factory(kind or "claude_cli")
        self._snap = {**self._snap, "state": "starting", "url": "", "error": "", "fallback": "", "kind": kind}
        self.changed.emit()
        self._run(self.session.start)
        self.timer.start()

    def _run(self, fn, *a):
        """Session calls that may block (status checks, starting a process) run off the GUI thread."""
        if self._busy:
            return
        self._busy = True

        def go():
            try:
                fn(*a)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            finally:
                self.app.ui(self._after)
        threading.Thread(target=go, daemon=True, name="claude-login").start()

    def _after(self):
        self._busy = False
        self._refresh()

    def _tick(self):
        if self.session is None:
            self.timer.stop()
            return
        self._run(self.session.poll)

    def _refresh(self):
        s = self.session
        if s is None:
            return
        snap = s.snapshot()
        if snap != {k: self._snap.get(k) for k in snap}:
            was = self._snap.get("state")
            self._snap = snap
            self.changed.emit()
            if snap["state"] == "done" and was != "done":
                self.timer.stop()
                self._signed_in(s.kind)
            elif snap["state"] in ("failed", "timeout", "cancelled"):
                self.timer.stop()

    def _signed_in(self, kind):
        try:
            from ..firstrun import use_account
            print("[login] " + use_account(self.app, kind), flush=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        self.app.claude_expired = False
        self.finished.emit(kind, True)
        QTimer.singleShot(1400, self.closeRequested.emit)

    # ------------------------------------------------------------------ buttons
    @Slot(str)
    def submit(self, code: str):
        s = self.session
        if s is None:
            return
        ok = s.submit(code)          # writes to the CLI's stdin; the code is not kept anywhere
        if not ok and s.state not in ("failed",):
            self.app.bridge.toast("Claude Code isn't waiting for a code right now. Try again.", "warning")
        self._refresh()
        self.timer.start()

    @Slot()
    def useTerminal(self):  # noqa: N802
        if self.session is None:
            self.session = self._factory(self._snap.get("kind") or "claude_cli")
        self._run(self.session.use_terminal, "you chose Terminal")
        self.timer.start()

    @Slot()
    def retry(self):
        self.start(self._snap.get("kind") or "claude_cli")

    @Slot()
    def openLink(self):  # noqa: N802
        if self._snap.get("url"):
            webbrowser.open(self._snap["url"])

    @Slot()
    def copyLink(self):  # noqa: N802
        try:
            from PySide6.QtGui import QGuiApplication
            QGuiApplication.clipboard().setText(self._snap.get("url") or "")
        except Exception:  # noqa: BLE001
            pass

    @Slot()
    def later(self):
        """Sign in later: stop the CLI, close the window; Merope keeps working (turns will ask again)."""
        if self._snap.get("state") == "done":
            self.closeRequested.emit()
            return
        if self.session is not None:
            self.session.cancel()
        self.timer.stop()
        self._snap = {**self._snap, "state": "idle"}
        self.changed.emit()
        self.finished.emit(self._snap.get("kind") or "claude_cli", False)
        self.closeRequested.emit()
