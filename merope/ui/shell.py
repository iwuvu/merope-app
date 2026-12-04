"""The Qt Quick shell: owns the QML engine and Merope's windows (Main, Consent, Onboarding, Droplet; later TextMode).

- Windows are hidden from screen capture (SetWindowDisplayAffinity WDA_EXCLUDEFROMCAPTURE) unless config
  ui.capturable is true or MEROPE_UI_CAPTURABLE=1. `excluded_from_capture()` hides them for the length of a
  screenshot even when they are capturable, so the model never sees Merope itself.
- Win11 rounded corners + DWM shadow + an indigo border on the frameless windows.
- macOS (self.mac): capture exclusion is NSWindow sharingType through merope.plat (exclude_from_capture), shown
  windows are brought forward with activateIgnoringOtherApps, hidden windows are simply ordered out by Qt (no
  DWM ghosts, so no parking), and the consent card hands focus back to the app that had it (plat.focus_window).
  Rounded corners and the shadow come from the QML itself / the window server.
- Main window geometry is kept in data/ui.json.
- Onboarding (ui/onboarding.py) is the welcome tour; Droplet (ui/droplet.py) is the launch motion: opening the main
  window from a notch_click flies a starlit droplet out of the notch, and hiding it flies back.
- Island (ui/island.py, qml/Island.qml): with config ui.surface = "island" (the default) a notch or tray click opens
  the island at the notch instead of the window (and a hover dwell opens it too, ui.island_hover); the island's
  "Open in a window" folds it into this window. ui.surface = "window" keeps the window-only behaviour.
- QuickAsk (ui/quickask.py, qml/QuickAsk.qml): the Ask Merope bar, opened by the quick_ask hotkey or the tray; parked
  off-screen while hidden like the other panels.
"""
import contextlib
import ctypes
import ctypes.wintypes as wt
import json
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QRectF, QTimer, QUrl
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow

from .bridge import QML_DIR, capturable
from .droplet import LaunchController
from .imageprovider import MeropeImages
from .island import IslandController, register_settings as register_island_settings
from .onboarding import OnboardingBackend

WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x0, 0x11
DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND, DWMWA_BORDER_COLOR = 33, 2, 34

try:
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
except (AttributeError, OSError):  # pragma: no cover - not Windows
    user32 = dwmapi = None


class _Margins(ctypes.Structure):
    _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]


def _dwm_style(hwnd: int):
    """Rounded corners, a hairline indigo border and the system shadow on a frameless window."""
    if not dwmapi or not hwnd:
        return
    try:
        pref = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(wt.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), 4)
        border = ctypes.c_uint(0x00663A2A)  # COLORREF 0x00BBGGRR of #2A3A66 (an indigo hairline)
        dwmapi.DwmSetWindowAttribute(wt.HWND(hwnd), DWMWA_BORDER_COLOR, ctypes.byref(border), 4)
        m = _Margins(0, 0, 1, 0)  # a 1 px frame extension brings back the DWM shadow on WS_POPUP windows
        dwmapi.DwmExtendFrameIntoClientArea(wt.HWND(hwnd), ctypes.byref(m))
    except Exception:  # noqa: BLE001
        pass


def _dwm_unstyle(hwnd: int):
    """Take the extended DWM frame (shadow + border) off again: a hidden window that keeps it leaves a ghost outline."""
    if not dwmapi or not hwnd:
        return
    try:
        m = _Margins(0, 0, 0, 0)
        dwmapi.DwmExtendFrameIntoClientArea(wt.HWND(hwnd), ctypes.byref(m))
    except Exception:  # noqa: BLE001
        pass


def _set_affinity(hwnd: int, exclude: bool) -> bool:
    if not user32 or not hwnd:
        return False
    return bool(user32.SetWindowDisplayAffinity(wt.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE))


class Shell(QObject):
    def __init__(self, app, geometry_path: Path | None = None, native: bool = True):
        super().__init__()
        self.app = app
        self.native = native and user32 is not None and QGuiApplication.platformName() == "windows"
        self.mac = native and sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa"
        self.geometry_path = geometry_path
        self._prev_hwnd = None
        self._capture_lock = threading.Lock()
        self.engine = QQmlApplicationEngine()
        self.engine.addImageProvider("merope", MeropeImages())
        ctx = self.engine.rootContext()
        ctx.setContextProperty("Merope", app.bridge)
        ctx.setContextProperty("Config", app.config_bridge)
        ctx.setContextProperty("Consents", app.consents)
        ctx.setContextProperty("Pages", app.pages)
        if getattr(app, "settings_search", None) is None:   # the search box in Settings (settings_search.py)
            from .settings_search import SettingsSearch
            app.settings_search = SettingsSearch(app.pages, app)
        ctx.setContextProperty("SettingsSearch", app.settings_search)
        self.tour = OnboardingBackend(app)
        self.launch = LaunchController(self)
        ctx.setContextProperty("Tour", self.tour)   # not "Onboarding": that name is Onboarding.qml
        ctx.setContextProperty("Launch", self.launch)
        from .login_backend import LoginBackend
        self.login = LoginBackend(app)
        ctx.setContextProperty("Login", self.login)
        self.island = IslandController(self)
        ctx.setContextProperty("Peek", self.island)   # not "Island": that name is Island.qml
        from .quickask import QuickAskController, register as register_quick_ask
        self.quick_ask = QuickAskController(app)
        ctx.setContextProperty("QuickAsk", self.quick_ask)
        self.main: QQuickWindow = self._load("Main.qml")
        self.consent: QQuickWindow = self._load("Consent.qml")
        self.onboarding: QQuickWindow = self._load("Onboarding.qml")
        self.droplet: QQuickWindow = self._load("Droplet.qml")
        self.login_window: QQuickWindow = self._load("ClaudeLogin.qml")
        self.launch.window = self.droplet
        self.island_window: QQuickWindow = self._load("Island.qml")
        self.island.window = self.island_window
        self.quick_window: QQuickWindow = self._load("QuickAsk.qml")   # Ask Merope from anywhere (quickask.py)
        self.quick_ask.window = self.quick_window
        self.windows = [w for w in (self.main, self.consent, self.onboarding, self.droplet, self.island_window,
                                    self.login_window, self.quick_window)
                        if w is not None]
        for w in self.windows:      # a hidden window can leave its frame outline on screen (DWM): clear it
            w.visibleChanged.connect(lambda vis, w=w: self._visible_changed(w, vis))
        if self.island_window is not None:
            self.island_window.activeChanged.connect(self.island._active_changed)
        if self.quick_window is not None:
            self.quick_window.activeChanged.connect(self.quick_ask.active_changed)
        register_quick_ask(app, self.quick_ask)
        from .tray_recent import TrayRecent   # the tray menu's recent chats and jobs (fx op tray_recent)
        self.tray_recent = TrayRecent(self, self)
        register_island_settings(app, self.island)
        self.tour.showRequested.connect(self._show_onboarding)
        self.login.showRequested.connect(self._show_login)
        self.login.closeRequested.connect(lambda: self.login_window is not None and self.login_window.hide())
        self.tour.closeRequested.connect(lambda: self.onboarding is not None and self.onboarding.hide())
        try:
            app.on_fx_event(self.launch.note_fx_event)   # notch_click {rect} -> the droplet's starting point
            app.on_fx_event(self.island.note_fx_event)   # notch/tray click -> the island (ui.surface)
        except Exception:  # noqa: BLE001
            pass
        self._opening = False
        app.bridge.hideRequested.connect(self.hide)
        app.consents.started.connect(self._consent_started)
        app.consents.finished.connect(self._consent_finished)
        self._geo_timer = QTimer(self, singleShot=True, interval=600)
        self._geo_timer.timeout.connect(self.save_geometry)
        if self.main is not None:
            self.restore_geometry()
            for sig in (self.main.xChanged, self.main.yChanged, self.main.widthChanged, self.main.heightChanged):
                sig.connect(lambda *_: self._geo_timer.start())
        for w in self.windows:
            w.winId()  # create the native window now so the capture affinity applies before the first show
            # the DWM frame (shadow + border) is applied only while a window is shown (_visible_changed): a hidden
            # window with an extended DWM frame leaves a ghost border + shadow on the desktop
        self.apply_capture()
        if self.native:
            for w in self._parkable():   # never-shown panels can paint a black box on the desktop: keep them away
                _park(w)
        if app.consents.count:
            self._consent_started()

    def _style_late(self, w):
        if self.native and w not in (self.droplet, self.island_window, self.quick_window):
            _dwm_style(int(w.winId()))

    def _visible_changed(self, w, vis):
        if vis:
            self._style_late(w)
        else:
            if self.native and w not in (self.droplet, self.island_window, self.quick_window):
                _dwm_unstyle(int(w.winId()))
            _clear_ghost(w, park=self.native and w in self._parkable())

    def _parkable(self):
        """Panels whose show path always sets their position (onboarding: _show_onboarding, consent:
        _consent_started, sign-in: _show_login), so they can wait off-screen while hidden. Main keeps its saved
        geometry; the droplet and island animate from their own rects. (2026-12-04: the never-shown "Sign in to
        Claude" window sat mid-screen as a blank white box until it was parked too. The Ask Merope bar is parked
        too: quickask.open positions it every time.)"""
        return [w for w in (self.onboarding, self.consent, self.login_window, getattr(self, "quick_window", None))
                if w is not None]

    def _load(self, name: str):
        before = len(self.engine.rootObjects())
        self.engine.load(QUrl.fromLocalFile(str(QML_DIR / name)))
        roots = self.engine.rootObjects()
        # only accept a root object created by THIS load; a failed load must not hand back an older window
        objs = [o for o in roots[before:] if isinstance(o, QQuickWindow)]
        if not objs:
            print(f"[ui] {name} failed to load", flush=True)
            return None
        return objs[-1]

    # ------------------------------------------------------------------------------------------ capture
    def apply_capture(self):
        exclude = not capturable(self.app.cfg)
        if self.native:
            for w in self.windows:
                _set_affinity(int(w.winId()), exclude)
        elif self.mac:
            from .. import plat
            for w in self.windows:
                plat.get().exclude_from_capture(w, exclude)
        self.app.bridge.capturableChanged.emit()

    @contextlib.contextmanager
    def excluded_from_capture(self):
        """Hide Merope's windows from screenshots while the block runs (no-op when they're excluded anyway)."""
        if self.mac and capturable(self.app.cfg):
            with self._capture_lock:
                from ..plat import mac
                hwnds = [int(w.winId()) for w in self.windows if w.isVisible()]
                if not hwnds or not mac.set_sharing(hwnds, True):
                    yield
                    return
                time.sleep(0.03)   # the window server composes the next frame without them
                try:
                    yield
                finally:
                    mac.set_sharing(hwnds, False)
            return
        if not self.native or not capturable(self.app.cfg):
            yield
            return
        with self._capture_lock:
            hwnds = [int(w.winId()) for w in self.windows if w.isVisible()]
            if not hwnds:
                yield
                return
            for h in hwnds:
                _set_affinity(h, True)
            try:
                dwmapi.DwmFlush()
            except Exception:  # noqa: BLE001
                time.sleep(0.03)
            try:
                yield
            finally:
                for h in hwnds:
                    _set_affinity(h, False)

    # ------------------------------------------------------------------------------------------ main window
    def open(self, page: str | None = None, **args):
        if self.main is None:
            return
        if not self.main.isVisible() and self.island.route(page, args):   # notch/tray click -> the island
            self.launch.take_notch()
            return
        from .. import web_shell
        if page == "chat" and not self.main.isVisible() and web_shell.take(self.app, "chat"):   # the web chat
            return
        if page:
            self.app.bridge.pageRequested.emit(page, args)
        if self.main.isVisible():
            self.island.take_intent()
            self.show()
        elif not self._opening:
            # the overlay's notch_click handler (which records the notch rect) runs just after open_page is
            # queued; give it a moment so the window can fly out of the notch
            self._opening = True
            self._open_args = (page, args)
            QTimer.singleShot(40, self._open_now)

    def _open_now(self):
        self._opening = False
        page, args = getattr(self, "_open_args", (None, {}))
        if self.island.route(page, args):   # the click's fx event arrived during the 40 ms
            self.launch.take_notch()
            return
        self.launch.open_main(self.launch.take_notch())

    def open_window_from(self, rect: QRectF, notch: QRectF, page: str | None = None, **args):
        """The island folds into the window: the droplet grows out of the island's rect, and closing the window
        later flies back into the notch."""
        if self.main is None:
            return
        if page:
            self.app.bridge.pageRequested.emit(page, args)
        if self.main.isVisible():
            self.show()
            return
        self.launch.open_main(QRectF(rect))
        if self.launch._opened_from_notch is not None:
            self.launch._opened_from_notch = QRectF(notch)

    def show(self):
        w = self.main
        if w is None:
            return
        if w.visibility() == QQuickWindow.Minimized:
            w.showNormal()
        w.show()
        w.raise_()
        w.requestActivate()
        if self.native:
            hwnd = int(w.winId())
            threading.Thread(target=self._force_front, args=(hwnd,), daemon=True).start()
        elif self.mac:
            from ..plat import mac
            mac.activate_self()

    @staticmethod
    def _force_front(hwnd):
        try:
            from .. import winput
            winput.focus_window(hwnd, 0.4)
        except Exception:  # noqa: BLE001
            pass

    def hide(self):
        if self.main is not None and self.main.isVisible():
            self.save_geometry()
            if self.launch.hide_main():   # flies back into the notch, then hides
                return
            self.main.hide()

    def toggle(self):
        if self.main is None:
            return
        if self.main.isVisible() and self.main.isActive():
            self.hide()
        else:
            self.show()

    # ------------------------------------------------------------------------------------------ geometry
    def restore_geometry(self):
        w = self.main
        g = {}
        if self.geometry_path and self.geometry_path.exists():
            try:
                g = json.loads(self.geometry_path.read_text(encoding="utf-8")).get("main", {})
            except (OSError, ValueError):
                g = {}
        width = max(int(g.get("w", 1040)), w.minimumWidth())
        height = max(int(g.get("h", 700)), w.minimumHeight())
        rect = QRect(int(g.get("x", 0)), int(g.get("y", 0)), width, height)
        screens = QGuiApplication.screens()
        on_screen = "x" in g and any(s.availableGeometry().intersects(rect.adjusted(40, 40, -40, -40)) for s in screens)
        if not on_screen:
            avail = QGuiApplication.primaryScreen().availableGeometry()
            rect.setWidth(min(width, avail.width() - 80))
            rect.setHeight(min(height, avail.height() - 80))
            rect.moveCenter(avail.center())
        w.setGeometry(rect)

    def save_geometry(self):
        w = self.main
        if not self.geometry_path or w is None or w.visibility() in (QQuickWindow.Minimized, QQuickWindow.Hidden):
            return
        if w.visibility() in (QQuickWindow.Maximized, QQuickWindow.FullScreen):
            return
        g = w.geometry()
        try:
            data = {}
            if self.geometry_path.exists():
                data = json.loads(self.geometry_path.read_text(encoding="utf-8"))
            data["main"] = {"x": g.x(), "y": g.y(), "w": g.width(), "h": g.height()}
            self.geometry_path.parent.mkdir(parents=True, exist_ok=True)
            self.geometry_path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        except (OSError, ValueError):
            traceback.print_exc()

    # ------------------------------------------------------------------------------------------ consent card
    def _consent_started(self):
        w = self.consent
        if w is None:
            return
        if self.native or self.mac:   # winput.foreground on macOS: hwnd = the app's pid (winput_mac.py)
            try:
                from .. import winput
                fg = winput.foreground()
                self._prev_hwnd = None if winput.is_own_window(fg) else fg.get("hwnd")
            except Exception:  # noqa: BLE001
                self._prev_hwnd = None
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        a = screen.availableGeometry()
        w.setScreen(screen)
        w.setX(a.x() + (a.width() - w.width()) // 2)
        w.setY(a.y() + a.height() // 5)
        self._style_late(w)
        w.show()
        w.raise_()
        w.requestActivate()
        if self.native:
            threading.Thread(target=self._force_front, args=(int(w.winId()),), daemon=True).start()
        elif self.mac:
            from ..plat import mac
            mac.activate_self()

    def _consent_finished(self):
        if self.consent is not None:
            self.consent.hide()
        prev, self._prev_hwnd = self._prev_hwnd, None
        if prev and (self.native or self.mac):
            def back():
                from .. import winput
                winput.focus_window(prev)
            threading.Thread(target=back, daemon=True).start()

    # ------------------------------------------------------------------------------------------ Claude sign-in
    def open_login(self, kind: str = "claude_cli"):
        self.login.open(kind)

    def _show_login(self):
        w = self.login_window
        if w is None:
            return
        if not w.isVisible():
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            a = screen.availableGeometry()
            w.setScreen(screen)
            w.setX(a.x() + (a.width() - w.width()) // 2)
            w.setY(a.y() + max(40, (a.height() - w.height()) // 3))
        w.show()
        w.raise_()
        w.requestActivate()

    # ------------------------------------------------------------------------------------------ welcome tour
    def open_onboarding(self, start: str | None = None):
        """Start the welcome tour (first run, Help, Settings > General)."""
        self.tour.open(start)

    def _show_onboarding(self):
        w = self.onboarding
        if w is None:
            return
        if not w.isVisible():
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            a = screen.availableGeometry()
            w.setScreen(screen)
            w.setX(a.x() + (a.width() - w.width()) // 2)
            w.setY(a.y() + max(40, (a.height() - w.height()) // 2))
        self._style_late(w)
        w.show()
        w.raise_()
        w.requestActivate()
        if self.native:
            threading.Thread(target=self._force_front, args=(int(w.winId()),), daemon=True).start()
        elif self.mac:
            from ..plat import mac
            mac.activate_self()

    def close(self):
        self.save_geometry()
        for w in self.windows:
            w.hide()


PARK_XY = (-32000, -32000)


def _park(win):
    """Move a hidden window far off-screen (Win32, no activation, no z-order change).

    Why: on Windows 11 a hidden Qt Quick window can keep its last (or never-painted, i.e. black) DWM surface on
    screen. 2026-11-29 the never-opened "Welcome to Merope" (500x600) and "Merope needs your OK" windows sat on the
    desktop as solid black boxes while IsWindowVisible() said False; SW_SHOWNA+SW_HIDE did not clear them, moving
    them off-screen did. So hidden panels live off-screen; every caller that shows one positions it first."""
    if not user32 or win is None or win.isVisible():
        return
    try:
        user32.SetWindowPos(wt.HWND(int(win.winId())), None, PARK_XY[0], PARK_XY[1], 0, 0,
                            0x0001 | 0x0004 | 0x0010)   # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
    except Exception:  # noqa: BLE001
        pass


def _clear_ghost(win, park=False):
    """After a window hides: parkable windows move off-screen (see _park); the rest get the old show-without-
    activating then hide, which drops a stale frame outline."""
    def go():
        try:
            if win.isVisible() or sys.platform == "darwin":   # macOS: Qt's hide is orderOut, nothing lingers
                return
            if park:
                _park(win)
                return
            import ctypes
            hwnd = int(win.winId())
            ctypes.windll.user32.ShowWindow(hwnd, 8)    # SW_SHOWNA
            ctypes.windll.user32.ShowWindow(hwnd, 0)    # SW_HIDE
        except Exception:  # noqa: BLE001
            pass
    from PySide6.QtCore import QTimer
    QTimer.singleShot(250, go)


def create_shell(app, geometry_path: Path | None = None, native: bool = True) -> Shell:
    return Shell(app, geometry_path=geometry_path, native=native)
