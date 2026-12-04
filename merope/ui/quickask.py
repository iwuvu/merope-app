"""Ask Merope from anywhere: a small floating bar (QuickAsk.qml, ~620 wide, always on top) like Grok Bot's Point and
Chat. A global shortcut opens it (hotkey "quick_ask": Ctrl+Alt+Space on Windows, Option+Space on a Mac; Settings >
Shortcuts), as does the tray's "Ask Merope…". Enter sends the text to Merope exactly like the chat composer
(app.ask(text, typed=True)) and hides the bar; Esc or clicking elsewhere hides it. Focus goes back to the window
that had it.

While hidden the bar never takes focus and lives off-screen (shell._parkable / _park: a never-shown Qt Quick window
can paint a black or white box on Windows 11). It is positioned on the screen under the pointer every time it opens.

QML name `QuickAsk`: send(text), close(), visible-state signals for tests.
"""
from __future__ import annotations

import sys
import threading
import traceback

from PySide6.QtCore import Property, QObject, Signal, Slot
from PySide6.QtGui import QCursor, QGuiApplication

HOTKEY = "quick_ask"
WIDTH = 620


def default_key(sys_platform: str = sys.platform) -> str:
    """Grok Bot's choice: Alt+Space on a Mac (Option+Space), Ctrl+Alt+Space elsewhere (Alt+Space opens the window
    menu on Windows)."""
    return "option+space" if sys_platform == "darwin" else "ctrl+alt+space"


class QuickAskController(QObject):
    openedChanged = Signal()
    sent = Signal(str)

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.window = None          # QuickAsk.qml (set by the shell)
        self.native = sys.platform == "win32"
        self.mac = sys.platform == "darwin"
        self._prev = None           # the window that had focus before the bar opened
        self._was_active = False

    def _get_opened(self):
        return bool(self.window is not None and self.window.isVisible())

    opened = Property(bool, _get_opened, notify=openedChanged)

    def _get_key(self):
        try:
            from .onboarding import pretty_key
            return pretty_key(self.app.hotkey(HOTKEY))
        except Exception:  # noqa: BLE001
            return ""

    keyLabel = Property(str, _get_key, notify=openedChanged)

    # ---- open / close (GUI thread)
    def toggle(self):
        from .. import web_shell
        if web_shell.take_toggle(self.app, "ask"):   # the web shell's Ask bar (merope/web_shell.py)
            return
        if self._get_opened():
            self.close()
        else:
            self.open()

    def open(self):
        from .. import web_shell
        if web_shell.take(self.app, "ask"):          # the web shell's Ask bar while it is live
            return
        w = self.window
        if w is None:
            return
        if w.isVisible():
            self._activate(w)
            return
        if self.native or self.mac:
            try:
                from .. import winput
                fg = winput.foreground()
                self._prev = None if winput.is_own_window(fg) else fg.get("hwnd")
            except Exception:  # noqa: BLE001
                self._prev = None
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        a = screen.availableGeometry()
        w.setScreen(screen)
        w.setX(a.x() + (a.width() - w.width()) // 2)
        w.setY(a.y() + int(a.height() * 0.22))
        self._was_active = False
        w.show()
        self._activate(w)
        self.openedChanged.emit()

    def _activate(self, w):
        w.raise_()
        w.requestActivate()
        if self.native:
            hwnd = int(w.winId())

            def front():
                try:
                    from .. import winput
                    winput.focus_window(hwnd, 0.4)
                except Exception:  # noqa: BLE001
                    pass
            threading.Thread(target=front, daemon=True, name="quickask-front").start()
        elif self.mac:
            try:
                from ..plat import mac
                mac.activate_self()
            except Exception:  # noqa: BLE001
                pass

    @Slot()
    def close(self, give_back: bool = True):
        w = self.window
        if w is None or not w.isVisible():
            return
        w.hide()
        self.openedChanged.emit()
        prev, self._prev = self._prev, None
        if give_back and prev and (self.native or self.mac):
            def back():
                try:
                    from .. import winput
                    winput.focus_window(prev)
                except Exception:  # noqa: BLE001
                    pass
            threading.Thread(target=back, daemon=True, name="quickask-back").start()

    def active_changed(self):
        """Clicking elsewhere folds the bar (only after it was really active once: showing it must not close it)."""
        w = self.window
        if w is None or not w.isVisible():
            return
        if w.isActive():
            self._was_active = True
        elif self._was_active:
            self.close(give_back=False)

    @Slot(str)
    def send(self, text: str):
        """Enter in the bar: the same path as the chat composer (ChatBackend.send)."""
        text = " ".join(str(text or "").split()) if "\n" not in str(text or "") else str(text).strip()
        if not text:
            return
        self.close()
        self.sent.emit(text)
        try:
            self.app.ask(text, typed=True)
        except TypeError:   # an app without typed turns (the preview stub)
            self.app.ask(text)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    @Slot()
    def openWindow(self):  # noqa: N802
        """The bar's "Open Merope" link: the full window on Chat."""
        self.close(give_back=False)
        self.app.open_page("chat")


def register(app, controller: QuickAskController):
    """The global shortcut (Settings > Shortcuts lists it). on_press runs on the hotkey thread: hop to the GUI."""
    app.quick_ask = controller
    titles = app.__dict__.setdefault("_hotkey_titles", {}) if hasattr(app, "__dict__") else {}
    titles.setdefault(HOTKEY, "Ask Merope")
    hk = getattr(app, "_hotkeys", None)
    if isinstance(hk, dict) and HOTKEY in hk:
        return
    press = lambda: app.ui(controller.toggle)   # noqa: E731
    if hasattr(app, "add_hotkey"):
        app.add_hotkey(HOTKEY, default_key(), press)
    elif isinstance(hk, dict):   # the preview / test stubs keep a plain dict
        hk[HOTKEY] = (default_key(), press, None)
