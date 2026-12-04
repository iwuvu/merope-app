"""Launch motion (qml/Droplet.qml): the starlit droplet that carries the main window out of the notch.

HeyClicky's window flight (findings/7-ui-constants.md), in Merope's night sky:
    open   a 224x46 droplet grows out of the notch rect (cover 0.09 s, ease-out), folds into a small window
           (0.25 s after 0.06 s, Bezier 0.55,0,0.3,1), then flies on the window-flight spring (0.5 s / 0.74) to the
           window rect with a stardust trail while the window fades in over 0.3 s
    close  the same path backwards at 60 % of the duration, into the notch
    star   the onboarding colour step: a small star flies from the tour panel to the notch (reveal earcon + hop)
Reduced motion: no droplet, a 0.12 s fade.

The controller is the QML context property `Launch`. The notch rect arrives with the overlay's notch_click event
as {"rect": {"x", "y", "w", "h"}} in physical pixels; without it the top-centre 60x8 of the primary screen is used.
"""
import threading
import time

from PySide6.QtCore import (Property, QEasingCurve, QObject, QPointF, QPropertyAnimation, QRectF, Signal, Slot,
                            QTimer)
from PySide6.QtGui import QGuiApplication

FADE_MS = 300          # reveal fade
REDUCED_MS = 120
CLOSE_SCALE = 0.6      # the close plays at 60 % of the open duration
NOTCH_FRESH_S = 1.5    # a notch_click this recent explains the next open
MARGIN = 90            # room around the flight for the trail and the overshoot


def physical_to_logical(x: float, y: float) -> QPointF:
    """A physical screen pixel to Qt's device-independent coordinates (per-monitor DPI, PassThrough scaling)."""
    for s in QGuiApplication.screens():
        g, dpr = s.geometry(), s.devicePixelRatio()
        if g.x() <= x < g.x() + g.width() * dpr and g.y() <= y < g.y() + g.height() * dpr:
            return QPointF(g.x() + (x - g.x()) / dpr, g.y() + (y - g.y()) / dpr)
    return QPointF(x, y)


def notch_logical_rect(rect: dict | None) -> QRectF:
    """The notch rect in logical coordinates: from an fx rect {x, y, w, h} (physical px) or the fallback."""
    if isinstance(rect, dict) and all(k in rect for k in ("x", "y", "w", "h")):
        try:
            tl = physical_to_logical(float(rect["x"]), float(rect["y"]))
            br = physical_to_logical(float(rect["x"]) + float(rect["w"]), float(rect["y"]) + float(rect["h"]))
            if br.x() > tl.x() and br.y() > tl.y():
                return QRectF(tl, br)
        except (TypeError, ValueError):
            pass
    scr = QGuiApplication.primaryScreen()
    g = scr.geometry() if scr is not None else None
    cx = g.x() + g.width() / 2 if g is not None else 960
    top = g.y() if g is not None else 0
    return QRectF(cx - 30, top, 60, 8)


class LaunchController(QObject):
    """QML name `Launch`. Owns the Droplet window's geometry and the main window's fade."""
    play = Signal(str)          # "open" | "close" | "star" -> Droplet.qml runs the timeline
    changed = Signal()

    def __init__(self, shell, parent=None):
        super().__init__(parent)
        self.shell = shell
        self.window = None                  # the Droplet QQuickWindow (set by the shell)
        self._from = QRectF()
        self._to = QRectF()
        self._tint = "#9DB8FF"
        self._mode = ""
        self._notch_lock = threading.Lock()
        self._notch: tuple[float, dict | None] | None = None
        self._opened_from_notch: QRectF | None = None
        self._fade: QPropertyAnimation | None = None
        self._landed = None
        self._last_rect = None              # the latest notch rect the overlay reported (physical px)
        self.log: list[str] = []            # modes played (tests)

    # ------------------------------------------------------------------------------------------ QML properties
    def _get_from(self):
        return self._from

    def _get_to(self):
        return self._to

    def _get_tint(self):
        return self._tint

    def _get_mode(self):
        return self._mode

    fromRect = Property(QRectF, _get_from, notify=changed)
    toRect = Property(QRectF, _get_to, notify=changed)
    tint = Property(str, _get_tint, notify=changed)
    mode = Property(str, _get_mode, notify=changed)

    @property
    def reduced(self) -> bool:
        try:
            return bool(self.shell.app.bridge.reducedMotion)
        except AttributeError:
            return False

    # ------------------------------------------------------------------------------------------ notch clicks
    def note_fx_event(self, ev: dict):
        """Any thread: remember the notch rect of a notch_click so the open that follows can fly from it."""
        if isinstance(ev, dict) and ev.get("event") == "notch_click":
            with self._notch_lock:
                self._notch = (time.monotonic(), ev.get("rect"))
                if ev.get("rect"):
                    self._last_rect = ev.get("rect")

    def take_notch(self):
        """The notch rect (logical) if a notch_click just happened, else None. Consumes it."""
        with self._notch_lock:
            n, self._notch = self._notch, None
        if n is None or time.monotonic() - n[0] > NOTCH_FRESH_S:
            return None
        return notch_logical_rect(n[1])

    # ------------------------------------------------------------------------------------------ main window
    def _stage(self, a: QRectF, b: QRectF, mode: str):
        """Place the droplet window over both rects (logical) and hand QML the rects in window coordinates."""
        w = self.window
        box = a.united(b).adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN)
        scr = QGuiApplication.screenAt(b.center().toPoint()) or QGuiApplication.primaryScreen()
        if scr is not None:
            box = box.intersected(QRectF(scr.geometry()))
        box = box.toAlignedRect()
        w.setGeometry(box)
        off = QPointF(box.x(), box.y())
        self._from = QRectF(a.topLeft() - off, a.size())
        self._to = QRectF(b.topLeft() - off, b.size())
        self._mode = mode
        self.log.append(mode)
        self.changed.emit()
        w.show()
        self.play.emit(mode)

    def open_main(self, notch: QRectF | None):
        """Show the main window: with the droplet flight when it opens from the notch, else a plain show."""
        sh = self.shell
        main = sh.main
        if main is None:
            return
        if self.window is None or notch is None:
            self._opened_from_notch = None
            main.setOpacity(1.0)
            sh.show()
            return
        self._opened_from_notch = QRectF(notch)
        if self.reduced:
            main.setOpacity(0.0)
            sh.show()
            self._fade_main(1.0, REDUCED_MS)
            self.log.append("fade")
            return
        main.setOpacity(0.0)
        sh.show()
        self._stage(QRectF(notch), QRectF(main.geometry()), "open")

    def hide_main(self) -> bool:
        """Hide with the reverse flight if the window came out of the notch. True when it handled the hide."""
        sh = self.shell
        main = sh.main
        notch = self._opened_from_notch
        if main is None or not main.isVisible() or notch is None or self.window is None:
            return False
        self._opened_from_notch = None
        if self.reduced:
            self._fade_main(0.0, REDUCED_MS, then=self._hidden)
            self.log.append("fade-out")
            return True
        self._fade_main(0.0, int(FADE_MS * CLOSE_SCALE), then=self._hidden)
        self._stage(QRectF(main.geometry()), notch, "close")
        return True

    def _hidden(self):
        main = self.shell.main
        if main is not None:
            self.shell.save_geometry()
            main.hide()
            main.setOpacity(1.0)

    def _fade_main(self, to: float, ms: int, then=None):
        main = self.shell.main
        if self._fade is not None:
            self._fade.stop()
        anim = QPropertyAnimation(main, b"opacity", self)
        anim.setDuration(max(1, ms))
        anim.setStartValue(main.opacity())
        anim.setEndValue(to)
        anim.setEasingCurve(QEasingCurve.OutCubic if to > 0 else QEasingCurve.InCubic)
        if then is not None:
            anim.finished.connect(then)
        self._fade = anim
        anim.start()

    # ------------------------------------------------------------------------------------------ star flight
    def fly_star(self, x: float, y: float, color: str, on_landed=None):
        """A small star from (x, y) (global logical) to the notch; on_landed() runs when it arrives."""
        self._landed = on_landed
        self._tint = str(color or "#9DB8FF")
        notch = notch_logical_rect(self._last_rect)
        if self.window is None or self.reduced:
            QTimer.singleShot(REDUCED_MS, self._star_landed)
            return
        self._stage(QRectF(x - 11, y - 11, 22, 22), notch, "star")

    def _star_landed(self):
        cb, self._landed = self._landed, None
        if cb is not None:
            cb()

    # ------------------------------------------------------------------------------------------ QML callbacks
    @Slot()
    def reveal(self):
        """QML: the flight is nearly home; fade the main window in."""
        if self._mode == "open":
            self._fade_main(1.0, FADE_MS)

    @Slot()
    def landed(self):
        """QML: the star reached the notch."""
        self._star_landed()

    @Slot(str)
    def finished(self, mode: str):
        if self.window is not None:
            self.window.hide()
        if mode == "open" and self.shell.main is not None and self.shell.main.opacity() < 1.0 \
                and (self._fade is None or self._fade.state() != QPropertyAnimation.Running):
            self.shell.main.setOpacity(1.0)
