"""The island (qml/Island.qml): HeyClicky's notch "peek" panel in Merope's night sky (findings/9-island.md).

A frameless, transparent, always-on-top window hidden from capture and anchored to the notch on the notch's monitor.
It grows out of the 60x8 notch into a 536-wide night panel with a capsule tab switcher (Home, Chat, Jobs, Memory,
Integrations | model pill | Settings, Help) and the same pages as the window. The controller is the QML context
property `Peek` (the name `Island` is taken by Island.qml).

Opening and closing (HeyClicky's NotchPresenter / NotchView numbers):
    click      a notch_click (or tray click) while config ui.surface == "island" (the default) opens it with focus;
               it closes on a click elsewhere, when another window takes focus, on Esc or on a second notch click
    hover      with ui.island_hover (default on) resting the pointer on the notch for 0.45 s opens it without
               taking focus; it closes 0.35 s after the pointer leaves the panel + a 24 DIP margin (a held mouse
               button keeps it open), on a click outside, or on Esc. Clicking into it pins it like a click-open.
               After it closes the pointer has to leave the notch before the next dwell (re-arm).
    fold       "Open in a window" folds it into the full window with the droplet flight.
The fx overlay owns the notch (merope/fx.py) and reports clicks only, so hover is polled here: the cursor against the
notch rect every 100 ms while closed (50 ms while hover-open), QCursor + GetAsyncKeyState, nothing else.
"""
import ctypes
import threading
import time
from pathlib import Path

from PySide6.QtCore import Property, QObject, QPointF, QRect, QRectF, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QCursor, QGuiApplication, QRegion

from .bridge import QML_DIR

DWELL_S = 0.45           # NotchPresenter.HoverDwell
EXIT_DELAY_S = 0.35      # NotchGeometry HoverExitCloseDelay
KEEP_OPEN = 24.0         # KeepOpenMarginDip
IDLE_POLL_MS = 100
OPEN_POLL_MS = 50
INTENT_FRESH_S = 1.5     # a notch/tray click this recent routes the next open_page to the island
REMEMBER_S = 90.0        # NotchTabs remembers the last place for a while (RememberedPlaceLifetime)
TOP_GAP = 4.0            # IslandTopGap
ENVELOPE_W = 960         # NotchGeometry EnvelopeWidth 820 + the 140 side rail
NOTCH_W, NOTCH_H = 60.0, 8.0
STRIP_HALF = 110.0       # half the fx voice strip (StripMinWidth 220): the dwell keeps counting over it
MASK_PAD = (6, 2, 6, 10)  # left, top, right, bottom: room for the soft shadow (HeyClicky holds 1.03 * size + 4)

TABS = ["home", "chat", "jobs", "memory", "integrations", "settings", "help"]
CLAUDE_MODELS = [("haiku", "Haiku"), ("sonnet", "Sonnet"), ("opus", "Opus")]
CLAUDE_SUB = "Claude subscription (Claude Code)"
DEFAULTS = {"ui.surface": "island", "ui.island_hover": True}

try:
    _user32 = ctypes.windll.user32
except (AttributeError, OSError):  # pragma: no cover - not Windows
    _user32 = None


def _key_down(vk: int) -> bool:
    if _user32 is None:   # macOS: Quartz key / button state (oshelp.vk_down maps the virtual key)
        from ..oshelp import vk_down
        return vk_down(vk)
    try:
        return bool(_user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:  # noqa: BLE001
        return False


def _buttons_down() -> bool:
    return _key_down(0x01) or _key_down(0x02) or _key_down(0x04)


def _escape_down() -> bool:
    return _key_down(0x1B)


def cfg_value(cfg: dict, key: str):
    node = cfg
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return DEFAULTS.get(key)
        node = node[part]
    return node


def tab_for_page(page: str | None) -> tuple[str, dict]:
    """open_page ids -> (island tab, page args). "settings/voice" -> ("settings", {"sub": "voice"})."""
    page = str(page or "")
    head, _, rest = page.partition("/")
    if head == "settings" and rest == "integrations":
        return "integrations", {}
    if head in TABS:
        return head, ({"sub": rest} if rest else {})
    return "home" if not head else "chat", {}


def page_for_tab(tab: str) -> str:
    """The window page that shows the same thing as an island tab."""
    return {"home": "chat", "integrations": "settings/integrations"}.get(tab, tab)


def short_model(provider: str, model: str) -> str:
    """Pill label: "sonnet" -> "Sonnet", "claude-opus-5-5" -> "Opus", "qwen/qwen3-vl-32b" -> "qwen3-vl-32b"."""
    m = (model or "").strip().split("/")[-1]
    low = m.lower()
    for fam in ("opus", "sonnet", "haiku"):
        if fam in low:
            return fam.capitalize()
    if not m:
        return provider.split(" (")[0] or "Model"
    return m if len(m) <= 18 else m[:17] + "…"


def greeting(hour: int) -> str:
    """NotchGreeting: before 12 morning, before 17 afternoon, else evening."""
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"


class IslandController(QObject):
    """QML name `Peek` (not `Island`: that name is Island.qml)."""
    changed = Signal()                     # open / tab / openedBy / surface
    homeChanged = Signal()
    modelChanged = Signal()
    play = Signal(str)                     # "open" | "close" -> Island.qml runs the motion
    tabArgs = Signal(str, "QVariantMap")   # (tab, args) for the page shown in that tab

    def __init__(self, shell, parent=None):
        super().__init__(parent if parent is not None else shell)
        self.shell = shell
        self.app = shell.app
        self.window = None                 # the Island QQuickWindow (set by the shell)
        self._open = False
        self._by = ""                      # "click" | "hover" while open
        self._tab = "home"
        self._closing = False
        self._dwell0 = None
        self._exit0 = None
        self._rearm = False                # the pointer must leave the notch before the next hover open
        self._panel = QRectF()             # the panel in global logical coordinates
        self._intent = None                # (time, event) of the last notch/tray click
        self._closed_at = -1e9
        self._lock = threading.Lock()
        self._home = {}
        self.cursor = lambda: QPointF(QCursor.pos())
        self.clock = time.monotonic
        self.buttons = _buttons_down
        self.escape = _escape_down
        self.log: list[tuple] = []         # ("open", by) / ("close", reason) / ("fold", page) (tests)
        self._home_timer = QTimer(self, singleShot=True, interval=150)
        self._home_timer.timeout.connect(self.refresh_home)
        self._hide_timer = QTimer(self, singleShot=True, interval=1200)   # fallback if QML never reports closed
        self._hide_timer.timeout.connect(self.closed)
        self.timer = QTimer(self, interval=IDLE_POLL_MS)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self._watched = False
        try:
            self.app.config_bridge.changed.connect(self._cfg_changed)
        except AttributeError:
            pass
        self.app.bridge.stateChanged.connect(self._schedule_home)
        self.app.bridge.pausedChanged.connect(self.modelChanged)

    # ------------------------------------------------------------------------------------------ properties
    def _get_open(self):
        return self._open

    def _get_by(self):
        return self._by

    def _get_tab(self):
        return self._tab

    def _get_surface(self):
        return str(cfg_value(self.app.cfg, "ui.surface") or "island")

    def _get_hover(self):
        return bool(cfg_value(self.app.cfg, "ui.island_hover"))

    isOpen = Property(bool, _get_open, notify=changed)
    openedBy = Property(str, _get_by, notify=changed)
    tab = Property(str, _get_tab, notify=changed)
    surface = Property(str, _get_surface, notify=changed)
    hoverOpens = Property(bool, _get_hover, notify=changed)

    def _get_home(self):
        return self._home

    home = Property("QVariantMap", _get_home, notify=homeChanged)

    def _current(self):
        cfg = self.app.cfg
        name = cfg.get("provider", "Local (Ollama)")
        model = (cfg.get("providers", {}).get(name, {}) or {}).get("model", "")
        if not model:
            try:
                from ..providers import PRESETS
                model = PRESETS.get(name, {}).get("model", "")
            except Exception:  # noqa: BLE001
                model = ""
        return name, model

    def _get_model_label(self):
        return short_model(*self._current())

    def _get_models(self):
        cur_name, cur_model = self._current()
        out = []
        names = list((self.app.cfg.get("providers") or {}).keys())
        if cur_name not in names:
            names.insert(0, cur_name)
        if CLAUDE_SUB not in names:
            names.append(CLAUDE_SUB)
        for name in names:
            if name == CLAUDE_SUB:
                for mid, label in CLAUDE_MODELS:
                    out.append({"provider": name, "model": mid, "label": label, "section": "Claude subscription",
                                "current": name == cur_name and cur_model.lower() == mid})
                continue
            model = (self.app.cfg.get("providers", {}).get(name, {}) or {}).get("model", "")
            if name == cur_name:
                model = cur_model
            if not model:
                continue
            out.append({"provider": name, "model": model, "label": short_model(name, model),
                        "section": name.split(" (")[0], "current": name == cur_name})
        return out

    modelLabel = Property(str, _get_model_label, notify=modelChanged)
    models = Property("QVariantList", _get_models, notify=modelChanged)

    def _get_paused(self):
        return bool(getattr(self.app, "paused", False))

    paused = Property(bool, _get_paused, notify=modelChanged)

    def _get_integrations_url(self):
        p = QML_DIR / "components" / "IntegrationsList.qml"
        return QUrl.fromLocalFile(str(p)).toString() if p.exists() else ""

    integrationsListUrl = Property(str, _get_integrations_url, notify=changed)

    def _cfg_changed(self, key):
        if key.startswith("provider"):
            self.modelChanged.emit()
        elif key.startswith("ui.surface") or key.startswith("ui.island_hover"):
            if key.startswith("ui.surface") and self._get_surface() != "island" and self._open:
                self.close_island("surface")
            self.changed.emit()

    # ------------------------------------------------------------------------------------------ geometry
    def notch_rect(self, screen=None) -> QRectF:
        """The idle notch in global logical coordinates on `screen` (default: the cursor's; fx follows it)."""
        scr = screen or QGuiApplication.screenAt(self.cursor().toPoint()) or QGuiApplication.primaryScreen()
        g = scr.geometry() if scr is not None else QRect(0, 0, 1920, 1080)
        return QRectF(g.x() + g.width() / 2 - NOTCH_W / 2, g.y() + TOP_GAP, NOTCH_W, NOTCH_H)

    def panel_rect(self) -> QRectF:
        return QRectF(self._panel)

    def _place(self, screen=None):
        w = self.window
        if w is None:
            return
        scr = screen or QGuiApplication.screenAt(self.cursor().toPoint()) or QGuiApplication.primaryScreen()
        g = scr.geometry()
        h = int(min(900, max(120, g.height() - 80)))
        if w.screen() is not scr:
            w.setScreen(scr)
        w.setGeometry(QRect(int(g.x() + g.width() / 2 - ENVELOPE_W / 2), g.y(), ENVELOPE_W, h))

    @Slot(float, float, float, float)
    def setPanelRect(self, x, y, w, h):  # noqa: N802
        """QML: the panel moved (window coordinates). Keeps the input mask on the drawn island only."""
        win = self.window
        if win is None:
            return
        self._panel = QRectF(win.x() + x, win.y() + y, w, h)
        l, t, r, b = MASK_PAD
        rect = QRect(int(x - l), int(max(0, y - t)), int(w + l + r), int(h + t + b))
        try:
            win.setMask(QRegion(rect))
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------------------------------ routing
    def note_fx_event(self, ev: dict):
        """Any thread: a notch or tray click while the island is the surface makes the next open_page open it."""
        if isinstance(ev, dict) and ev.get("event") in ("notch_click", "tray_open") \
                and self._get_surface() == "island":
            with self._lock:
                self._intent = (time.monotonic(), dict(ev))

    def take_intent(self):
        """The fresh notch/tray click event (consumed) or None."""
        with self._lock:
            n, self._intent = self._intent, None
        if n is None or time.monotonic() - n[0] > INTENT_FRESH_S:
            return None
        return n[1]

    def route(self, page: str | None, args: dict | None = None) -> bool:
        """Shell: open the island for this notch/tray click. Returns False when the window should open instead."""
        ev = self.take_intent()
        if self.window is None:
            return False
        if ev is None:
            if self._open and page:   # a page inside the island (or a plugin) asked for another page: stay here
                tab, extra = tab_for_page(page)
                extra.update(args or {})
                self.open_island(tab, "click", extra)
                return True
            return False
        if self._get_surface() != "island":
            return False
        if self._open and self._by == "click" and ev.get("event") == "notch_click":
            self.close_island("notch")   # a second notch click folds it
            return True
        if page and page != "chat":
            tab, extra = tab_for_page(page)
        else:
            tab, extra = (self._tab if self._open or self.clock() - self._closed_at < REMEMBER_S else "home"), {}
        extra.update(args or {})
        self.open_island(tab, "click", extra)
        return True

    # ------------------------------------------------------------------------------------------ open / close
    def open_island(self, tab: str | None = None, by: str = "click", args: dict | None = None):
        from .. import web_shell
        if web_shell.take(self.app, "island"):       # the web shell's island while it is live (QML stays hidden)
            return
        if self.window is None:
            return
        if tab in TABS:
            self._tab = tab
        if self._open:
            if by == "click" and self._by != "click":
                self._by = "click"
                self._activate()
            self.changed.emit()
            if args:
                self.tabArgs.emit(self._tab, dict(args))
            return
        self._hide_timer.stop()
        self._place()
        self._open, self._by, self._closing = True, by, False
        self._exit0 = self._dwell0 = None
        self.refresh_home()
        self._watch_backends()
        w = self.window
        w.setProperty("_q_showWithoutActivating", by == "hover")
        self.changed.emit()
        self.modelChanged.emit()
        self.log.append(("open", by))
        w.show()
        self.play.emit("open")
        if args:
            self.tabArgs.emit(self._tab, dict(args))
        if by == "click":
            self._activate()
        self.timer.setInterval(OPEN_POLL_MS if by == "hover" else IDLE_POLL_MS)

    def _activate(self):
        w = self.window
        w.raise_()
        w.requestActivate()
        if getattr(self.shell, "native", False):
            threading.Thread(target=self.shell._force_front, args=(int(w.winId()),), daemon=True).start()
        elif getattr(self.shell, "mac", False):
            from ..plat import mac
            mac.activate_self()

    def close_island(self, reason: str = ""):
        if not self._open:
            return
        self._open, self._closing = False, True
        self._by = ""
        self._exit0 = self._dwell0 = None
        self._rearm = True
        self._closed_at = self.clock()
        self.log.append(("close", reason))
        self.timer.setInterval(IDLE_POLL_MS)
        self.changed.emit()
        self.play.emit("close")
        self._hide_timer.start()

    @Slot()
    def closed(self):
        """QML: the close motion finished (or the fallback timer fired). Hides the window."""
        self._hide_timer.stop()
        if self._open:
            return
        self._closing = False
        if self.window is not None:
            self.window.hide()

    def _active_changed(self):
        w = self.window
        if w is None or not self._open:
            return
        if not w.isActive() and self._by == "click":
            QTimer.singleShot(0, self._maybe_fold_on_blur)

    def _maybe_fold_on_blur(self):
        fw = QGuiApplication.focusWindow()
        if not self._open or (self.window is not None and self.window.isActive()):
            return
        if fw is not None and fw is not self.window and fw in getattr(self.shell, "windows", []):
            return   # one of Merope's own windows (consent card) took focus: stay
        self.close_island("blur")

    # ------------------------------------------------------------------------------------------ hover poll
    def _own_window_at(self, p: QPointF) -> bool:
        for w in getattr(self.shell, "windows", []):
            if w is not self.window and w.isVisible() and QRectF(w.geometry()).contains(p):
                return True
        return False

    @Slot()
    def tick(self):
        """Every 100 ms (50 ms while hover-open): hover dwell, hover exit, click outside, Esc."""
        now, p = self.clock(), self.cursor()
        if self._open:
            panel = self._panel if not self._panel.isEmpty() else self._fallback_panel()
            if self._by == "hover" and self.escape():
                self.close_island("escape")
                return
            pressed = self.buttons()
            if pressed and not panel.adjusted(-6, -6, 6, 10).contains(p) and not self._own_window_at(p):
                self.close_island("click-outside")
                return
            if self._by != "hover":
                return
            if pressed or panel.adjusted(-KEEP_OPEN, -KEEP_OPEN, KEEP_OPEN, KEEP_OPEN).contains(p):
                self._exit0 = None
            else:
                self._exit0 = self._exit0 or now
                if now - self._exit0 >= EXIT_DELAY_S:
                    self.close_island("hover-exit")
            return
        if self._closing or self._get_surface() != "island" or not self._get_hover() or self.window is None:
            self._dwell0 = None
            return
        n = self.notch_rect()
        start = n.adjusted(-6, -TOP_GAP, 6, 6)
        strip = QRectF(n.center().x() - STRIP_HALF - KEEP_OPEN, n.y() - TOP_GAP, 2 * (STRIP_HALF + KEEP_OPEN),
                       TOP_GAP + 32 + KEEP_OPEN)
        if self._rearm:
            if not strip.contains(p):
                self._rearm = False
            return
        if start.contains(p) or (self._dwell0 is not None and strip.contains(p)):
            if self.buttons() or not self._hover_allowed():
                self._dwell0 = None
                return
            self._dwell0 = self._dwell0 or now
            if now - self._dwell0 >= DWELL_S:
                self._dwell0 = None
                self.open_island(None, "hover")
        else:
            self._dwell0 = None

    def _hover_allowed(self) -> bool:
        """No hover opening while the user talks, or while they work in Merope's window."""
        if self.app.bridge.state in ("listening", "transcribing"):
            return False
        main = getattr(self.shell, "main", None)
        return not (main is not None and main.isVisible() and main.isActive())

    def _fallback_panel(self) -> QRectF:
        n = self.notch_rect()
        return QRectF(n.center().x() - 268, n.y(), 536, 452)

    # ------------------------------------------------------------------------------------------ QML actions
    @Slot(str)
    def showTab(self, tab):  # noqa: N802
        if tab in TABS and tab != self._tab:
            self._tab = tab
            self.changed.emit()
            if tab == "home":
                self.refresh_home()

    @Slot(str, "QVariantMap")
    def showTabWith(self, tab, args):  # noqa: N802
        self.showTab(tab)
        self.tabArgs.emit(self._tab, dict(args or {}))

    @Slot()
    def pin(self):
        """QML: a press on a hover-opened island pins it (then it folds like a click-open: click elsewhere, Esc)."""
        if self._open and self._by == "hover":
            self._by = "click"
            self._exit0 = None
            self.timer.setInterval(IDLE_POLL_MS)
            self.changed.emit()

    @Slot()
    def openNow(self):  # noqa: N802
        """Settings button: open the island (on the cursor's monitor)."""
        self.open_island(None, "click")

    @Slot()
    @Slot(str)
    def close(self, reason="button"):  # noqa: A003
        self.close_island(reason or "button")

    @Slot()
    def escapePressed(self):  # noqa: N802
        self.close_island("escape")

    @Slot()
    def foldToWindow(self):  # noqa: N802
        """'Open in a window': the island folds and the full window flies out of it (droplet)."""
        page = page_for_tab(self._tab)
        rect = QRectF(self._panel) if not self._panel.isEmpty() else self._fallback_panel()
        notch = self.notch_rect()
        self.log.append(("fold", page))
        self.close_island("fold")
        opener = getattr(self.shell, "open_window_from", None)
        if opener is not None:
            opener(rect, notch, page)

    @Slot(str)
    def ask(self, text):
        """Send a typed question from the island (next steps, suggestions): it shows in the Chat tab."""
        text = (text or "").strip()
        if not text:
            return
        chat = self.app.pages.backend("chat")
        if chat is not None and hasattr(chat, "send"):
            chat.send(text)
        else:
            self.app.ask(text)
        self.showTab("chat")

    @Slot(str, str)
    def pickModel(self, provider, model):  # noqa: N802
        """Quick switch from the model pill: the provider + model become the current ones."""
        cfg = self.app.cfg
        cfg.setdefault("providers", {}).setdefault(provider, {})["model"] = model
        cfg["provider"] = provider
        try:
            self.app.save_config()
        except Exception:  # noqa: BLE001
            pass
        reload = getattr(self.app, "reload_provider", None)
        if reload is not None:
            threading.Thread(target=reload, daemon=True, name="island-model").start()
        try:
            self.app.config_bridge.notify("provider")
        except AttributeError:
            pass
        self.modelChanged.emit()
        self.app.bridge.toast(f"Using {short_model(provider, model)}", "info")

    @Slot(str, result="QVariant")
    def backend(self, pid):
        """A page backend if one is registered (Pages.backend(x) for an unknown x returns None through a QObject
        result, which crashes PySide 6.12; this returns null instead)."""
        reg = self.app.pages
        if pid in getattr(reg, "_backends", {}) or pid in getattr(reg, "_factories", {}):
            return reg.backend(pid)
        return None

    @Slot()
    def resume(self):
        self.app.bridge.setPaused(False)

    # ------------------------------------------------------------------------------------------ Home data
    def _schedule_home(self):
        if self._open:
            self._home_timer.start()

    def _watch_backends(self):
        if self._watched:
            return
        self._watched = True
        try:
            jb = self.app.pages.backend("jobs")
            if jb is not None and hasattr(jb, "changed"):
                jb.changed.connect(self._schedule_home)
        except Exception:  # noqa: BLE001
            pass
        try:
            cb = self.app.pages.backend("chat")
            if cb is not None:
                cb.busyChanged.connect(self._schedule_home)
                cb.messages.countChanged.connect(self._schedule_home)
                cb.sessions.countChanged.connect(self._schedule_home)
        except Exception:  # noqa: BLE001
            pass

    @Slot()
    def refresh_home(self):
        self._home = self.home_data()
        self.homeChanged.emit()

    def home_data(self) -> dict:
        """What's happening now: state, running jobs (with agents), ideas, next steps, recent answer and chats."""
        app = self.app
        out = {"greeting": greeting(time.localtime().tm_hour), "running": [], "needsYou": 0, "ideas": [],
               "next": [], "question": "", "answer": "", "recent": [], "jobs": False, "busy": False}
        try:
            jb = app.pages.backend("jobs") if "jobs" in app.pages.ids("main") else None
        except Exception:  # noqa: BLE001
            jb = None
        if jb is not None and hasattr(jb, "jobs"):
            out["jobs"] = bool(getattr(jb, "cliFound", True))
            rows = jb.jobs.items()
            live = [r for r in rows if r.get("state") in ("Working", "Queued", "NeedsYou")]
            live.sort(key=lambda r: (r.get("state") != "NeedsYou", r.get("state") != "Working"))
            out["running"] = [{k: r.get(k, "") for k in ("id", "title", "state", "stateLabel", "detail",
                                                          "agentName", "agentColor", "agentRole")} for r in live[:3]]
            out["runningCount"] = len(live)
            out["needsYou"] = sum(1 for r in rows if r.get("state") == "NeedsYou")
            try:
                out["ideas"] = [dict(i) for i in jb.ideas.items()[:2]]
            except Exception:  # noqa: BLE001
                pass
        cb = None
        try:
            cb = app.pages.backend("chat")
        except Exception:  # noqa: BLE001
            pass
        if cb is not None:
            out["busy"] = bool(getattr(cb, "busy", False))
            msgs = cb.messages.items()
            last = next((m for m in reversed(msgs) if m.get("role") == "assistant" and m.get("text")), None)
            if last is not None:
                out["answer"] = " ".join(str(last.get("text", "")).split())[:220]
                out["next"] = [str(x) for x in (last.get("next") or [])][:3]
                i = msgs.index(last)
                q = next((m for m in reversed(msgs[:i]) if m.get("role") == "user"), None)
                out["question"] = " ".join(str(q.get("text", "")).split())[:120] if q else ""
            out["recent"] = [{"id": s["id"], "title": s.get("title") or "Conversation", "when": s.get("when", ""),
                              "current": bool(s.get("current"))} for s in cb.sessions.items()[:3]]
        out["status"] = self._status_line(out)
        return out

    def _status_line(self, d: dict) -> str:
        st = self.app.bridge.state
        if getattr(self.app, "paused", False):
            return "Listening is paused"
        names = {"listening": "Listening…", "transcribing": "Got it…", "thinking": "Thinking it through…",
                 "speaking": "Speaking", "error": "Something went wrong"}
        if st in names:
            return names[st] + (f" · {self.app.bridge.stateDetail}" if self.app.bridge.stateDetail else "")
        parts = []
        n = d.get("runningCount", 0) - d.get("needsYou", 0)
        if n:
            parts.append(f"{n} job{'s' if n != 1 else ''} running")
        if d.get("needsYou"):
            parts.append(f"{d['needsYou']} need{'s' if d['needsYou'] == 1 else ''} you")
        if parts:
            return " · ".join(parts)
        from .onboarding import pretty_key
        try:
            key = self.app.hotkey("push_to_talk")
        except Exception:  # noqa: BLE001
            key = "right ctrl"
        return f"Hold {pretty_key(key)} to talk, or type to me"


# ================================================================================================ settings
SCHEMA = [
    {"title": "The notch", "rows": [
        {"type": "choice", "key": "ui.surface", "default": "island", "style": "segmented", "icon": "open",
         "title": "Clicking the notch or the tray star opens",
         "subtitle": "The island hangs from the notch with every tab; the window is the full Merope window",
         "options": [{"value": "island", "label": "Island"}, {"value": "window", "label": "Window"}]},
        {"type": "toggle", "key": "ui.island_hover", "default": True, "icon": "cursor",
         "title": "Open the island when the pointer rests on the notch",
         "subtitle": "After 0.45 s; it folds again 0.35 s after the pointer leaves"},
        {"type": "button", "label": "Show the island", "variant": "secondary", "action": "openNow",
         "title": "Try it", "subtitle": "Esc or a click elsewhere folds it"},
    ]},
]


def register_settings(app, controller):
    """Settings > Island & window (after General). Idempotent."""
    if getattr(app, "_island_settings", False):
        return
    app._island_settings = True
    ids = app.pages.ids("settings")
    app.pages.add_settings_page("appearance", "Island & window", "What the notch opens", None, SCHEMA, controller,
                                "general" if "general" in ids else None, "open")


def qml_path() -> Path:
    return QML_DIR / "Island.qml"
