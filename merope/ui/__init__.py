"""Merope's Qt Quick UI (replaces the Tk panel). See PLUGINS.md "UI" and merope/ui/qml/components/README.md.

    create_shell(app)      build the QML engine and windows (call on the GUI thread after plugins registered pages)
    UiHost                 mixin used by App (and the preview/test stub app): ui(), on()/emit(), add_page(), ...
"""
import os
import sys
import threading
import traceback

from .bridge import AppBridge, ConfigBridge, ConsentQueue, Invoker, PageRegistry  # noqa: F401

CORE_PAGES = [  # (id, title, icon, qml, order)
    ("chat", "Chat", "chat", "Chat.qml", 10),
    ("settings", "Settings", "settings", "Settings.qml", 90),
    ("help", "Help", "help", "Help.qml", 95),
]


def make_qt_app():
    """The QGuiApplication (Basic style, pass-through DPI scaling). Returns the existing one if there is one."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtQuickControls2 import QQuickStyle
    app = QGuiApplication.instance()
    if app is None:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen" and not os.environ.get("QT_QPA_FONTDIR"):
            os.environ["QT_QPA_FONTDIR"] = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        app = QGuiApplication(sys.argv[:1])
        app.setApplicationName("Merope")
        app.setOrganizationName("Merope")
        app.setQuitOnLastWindowClosed(False)
        if sys.platform == "darwin":
            # translucent frameless QML windows (island, droplet, consent) need an alpha buffer on macOS, and the
            # Windows font names map to Mac fonts
            from PySide6.QtQuick import QQuickWindow
            from ..oshelp import install_font_substitutes
            QQuickWindow.setDefaultAlphaBuffer(True)
            install_font_substitutes()
        from ..config import ROOT
        try:   # Fluent System Icons (MIT): Glyph's icons where Segoe Fluent Icons is missing (macOS)
            from PySide6.QtGui import QFontDatabase
            QFontDatabase.addApplicationFont(str(ROOT / "merope" / "ui" / "qml" / "fonts" / "FluentSystemIcons-Regular.ttf"))
        except Exception:  # noqa: BLE001
            pass
        ico = ROOT / "merope" / "assets" / "merope.ico"
        if ico.exists():
            app.setWindowIcon(QIcon(str(ico)))
    QQuickStyle.setStyle("Basic")
    return app


class UiHost:
    """UI-facing part of the app object. Call init_ui() after self.cfg exists and the QGuiApplication is created."""

    def init_ui(self):
        self._invoker = Invoker()
        self._bus: dict[str, list] = {}
        self._bus_lock = threading.Lock()
        self.shell = None
        self.bridge = AppBridge(self)
        self.config_bridge = ConfigBridge(self)
        self.consents = ConsentQueue(self._invoker)
        self.pages = PageRegistry(self)
        from .settings_search import SettingsSearch
        self.settings_search = SettingsSearch(self.pages, self)
        self.panel = PanelShim(self)
        # chat sessions (merope/ui/chat.py): subscribed now so no turn is missed; data/chats when chat_dir is set
        from . import chat, doctor
        chat.install(self, getattr(self, "chat_dir", None))
        backends = {"chat": chat.backend_factory, "help": doctor.backend_factory}
        for pid, title, icon, qml, order in CORE_PAGES:
            self.pages.add_page(pid, title, icon, qml, backend=backends.get(pid), order=order)

    # ---- threading
    def ui(self, fn, *args):
        """Run fn(*args) on the GUI thread (safe from any thread; in order per calling thread)."""
        self._invoker(fn, *args)

    # ---- event bus
    def on(self, event: str, fn, ui: bool = False):
        """Subscribe fn(**kw) to event. ui=True delivers on the GUI thread; otherwise on the emitting thread."""
        with self._bus_lock:
            self._bus.setdefault(event, []).append((fn, ui))

    def off(self, event: str, fn):
        with self._bus_lock:
            self._bus[event] = [x for x in self._bus.get(event, []) if x[0] is not fn]

    def emit(self, event: str, **kw):
        with self._bus_lock:
            subs = list(self._bus.get(event, []))
        for fn, on_ui in subs:
            if on_ui:
                self.ui(_safe, fn, kw)
            else:
                _safe(fn, kw)

    def chat(self, kind: str, **kw):
        """A structured chat event (user, activity, say, marks, error, end, note; see merope/ui/chat.py)."""
        self.emit("chat", kind=kind, **kw)

    # ---- pages
    def add_page(self, pid, title, icon="", qml=None, backend=None, order=50):
        """A sidebar page. qml: file name in merope/ui/qml/pages, or an absolute path. backend: QObject or fn(app)."""
        _now_or_ui(self, self.pages.add_page, pid, title, icon, qml, backend, order)

    def add_settings_page(self, pid, title, subtitle="", qml=None, schema=None, backend=None, after=None, icon=""):
        """A Settings sub-page: qml (merope/ui/qml/settings/<file> or absolute) or a declarative schema."""
        _now_or_ui(self, self.pages.add_settings_page, pid, title, subtitle, qml, schema, backend, after, icon)

    def add_settings_search(self, pid, entries, replace=False):
        """Searchable entries for Settings sub-page pid (the search box at the top of Settings). Each entry:
        {title, subtitle, section, keywords: [...], anchor}; anchor is the title of the row or group to scroll to
        (default: title; "" = top of the page). Schema pages are indexed from their schema without this."""
        def go():
            self.settings_search.register(pid, entries, replace)
        _now_or_ui(self, go)

    def open_page(self, pid, **args):
        """Show the main window on page pid ("settings/voice" opens a settings sub-page). args reach the page."""
        def go():
            if self.shell is not None:
                self.shell.open(pid, **args)
        self.ui(go)

    def open_login(self, kind: str = "claude_cli"):
        """Any thread: the "Sign in to Claude" window (merope/ui/login_backend.py)."""
        def go():
            if self.shell is not None and hasattr(self.shell, "open_login"):
                self.shell.open_login(kind)
        self.ui(go)

    def quit(self):
        """Leave the event loop (GUI thread). Not QGuiApplication.quit(): in Qt 6 that first asks every window to
        close, and Merope's windows refuse (closing hides them), which would cancel the quit."""
        from PySide6.QtGui import QGuiApplication
        self.bridge.set_quitting()
        try:   # a restart helper (an update) started just before this must not bring her back
            from ..restart import mark_user_quit
            mark_user_quit()
        except Exception:  # noqa: BLE001
            pass
        QGuiApplication.exit(0)

    def install_quit_hooks(self, qt_app):
        """Dock Quit / Cmd+Q / logout reach Qt as a Quit event (or commitDataRequest), and Qt then asks every window
        to close; Merope's windows refuse a close (they hide, the tour asks "skip?"), which cancelled the quit and
        left her running. Catch the request first: mark quitting (QML accepts closes from then on) and leave the
        event loop the same way the tray Quit does."""
        from PySide6.QtCore import QEvent, QObject

        host = self

        class _QuitFilter(QObject):
            def eventFilter(self, obj, ev):  # noqa: N802 - Qt API
                if obj is qt_app and ev.type() == QEvent.Type.Quit:
                    host.quit()
                    return True
                return False

        self._quit_filter = _QuitFilter(qt_app)
        qt_app.installEventFilter(self._quit_filter)
        try:
            qt_app.commitDataRequest.connect(lambda *_: self.bridge.set_quitting())
        except (AttributeError, RuntimeError):
            pass

    def capture_guard(self):
        import contextlib
        return self.shell.excluded_from_capture() if self.shell is not None else contextlib.nullcontext()


def _now_or_ui(app, fn, *args):
    from .bridge import _on_gui_thread
    if _on_gui_thread():
        fn(*args)
    else:
        app.ui(fn, *args)


def _safe(fn, kw):
    try:
        fn(**kw)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


class PanelShim:
    """Compatibility for plugins written for the old Tk panel (app.panel). Deprecated: use add_page."""

    def __init__(self, app):
        self.app = app

    def add_tab(self, title, builder=None):
        print(f"[ui] panel.add_tab({title!r}) was removed with the Tk panel; use app.add_page / "
              f"app.add_settings_page (PLUGINS.md)", flush=True)
        return None

    def add_line(self, who, text):
        self.app.log(who, text)

    def set_stats(self, text):
        self.app.emit("chat", kind="stats", text=text)

    def toggle(self):
        if self.app.shell is not None:
            self.app.shell.toggle()


def create_shell(app, geometry_path=None, native=True):
    from .settings_backend import register as register_settings  # builder B: Merope's own settings pages
    register_settings(app)
    from .integrations_backend import register as register_integrations  # builder N: click-to-connect apps
    try:
        register_integrations(app)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    from .wa_link_backend import register as register_whatsapp  # WhatsApp as a linked device (merope/wa_bridge.py)
    try:
        register_whatsapp(app)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    from .shell import Shell
    app.shell = Shell(app, geometry_path=geometry_path, native=native)
    return app.shell
