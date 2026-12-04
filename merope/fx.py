"""Merope's on-screen layer (PySide6): the star cursor, stardust, ink, orbit rings, notes, buttons, charts,
the night-sky notch and its dock, the highlighter trail, earcons and the tray icon. See BRAND.md for the look.

Run by the main app as `python -m merope.fx`. Commands arrive as JSON lines on stdin; events go out as JSON lines
on stdout. `python -m merope.fx --assets` only writes merope/assets/ (icon PNGs + .ico) and exits.

    {"op":"monitor","left":0,"top":0,"w":2560,"h":1440}   monitor of the current turn (physical px)
    {"op":"draw","mark":{...}}                             mark on the 0-1000 grid; may carry "frame"
    {"op":"clear"}
    {"op":"state","state":"listening","label":"..."}      notch + cursor voice state
    {"op":"level","v":0.3}                                 microphone level 0..1 (the star breathes with it)
    {"op":"say","text":"..."}                              line being spoken (cursor bubble)
    {"op":"card","q":"...","a":"..."}                      add a turn to the dock
    {"op":"job","id":"j1","title":"...","state":"Working","detail":"..."}   background job card in the dock
    {"op":"job_remove","id":"j1"}
    {"op":"task","id":"j1","title":"...","who":"Merope","state":"Working","line":"...","steps":[...],"msgs":[...]}
                                                           helpers dock + chat panel (merope/fx_tasks.py)
    {"op":"earcon","name":"agent-done"}                    short synthesized chime
    {"op":"ptt","down":true}                               push-to-talk held: left-drag draws a highlighter trail
    {"op":"hop"}                                           make the star hop
    {"op":"tray_recent","items":[{"kind":"chat","id":"s1","title":"...","unread":true,"working":false}],
     "ask_key":"Ctrl+Alt+Space"}                          the tray menu's recent chats and jobs (5 at most)
    {"op":"caption","text":"...","dur":2.4}                 audio length of the line being spoken (captions)
    {"op":"config","color":"#9DB8FF","clear_after_s":12,"pen_sounds":true,"earcons":true,"volume":1.0,
     "captions":true,"cursor_updates":true,"hide_cursor":false,"shake_detach":true,"highlight":true,
     "hand_font":false,"capturable":false,"device":"","scroll_follow":true,"multi_color":true,
     "cursor_when_acting":true,"reduce_motion":false}  (every key optional)
    {"op":"act","on":true} / {"op":"act","kind":"click"|"type","dur":1.2}   drive / macros: the buddy turns into an
                                                           arrow while she acts (merope/fx_cursor.py)
    {"op":"draw","mark":{"type":"figure","preset":"atom"}}  3D figure (merope/fx3d.py); see PLUGINS.md

Events: notch_click {rect: {x,y,w,h} physical px of the island}, card_click {index}, target_clicked {label, step, wait, x, y}
(a click on a click ring; wait: the ring was a walkthrough step that waits for it, merope/guided.py),
job_click {id}, sister_reply {id, text}, sister_answer {id, text}, button {action, value}, cleared (Clear pill), highlight_pending, highlight {strokes, bbox} (physical screen px),
tray_open {page?}, tray_item {page, args} (a recent chat/job), tray_ask (Ask Merope…), tray_tour, tray_pause {paused}, tray_quit, card_closed {id} (a card's red dot),
figure_pick {part, figure, id, x, y} (the user clicked a labelled or named part of a 3D figure, or a named node of a
real model; main.py starts a short turn), paper_save {id, title, text, markdown} (a paper card's Save as note),
paper_closed {id}, paper_pinned {id, pinned}.

Marks persist: no timeout (clear_after_s is ignored); they go when the user clears them (Clear pill, Esc, a card's
red dot), Merope replaces them, or a new turn starts. The canvas is click-through except over cards, charts,
notes and 3D figures (hover hit test each frame): drag those around, close a card, drag a figure to orbit it, wheel
to zoom (or pinch), double-click to reset; a flick keeps it turning for a moment. Papers (fx_paper.py) and photos
drag too; a paper scrolls, copies, saves as a note, pins (a pinned paper outlives the next turn's clear) and closes,
and it follows the window it was drawn over (fx_owner.py). Why marks went away is logged to data/merope-fx.log.

Spoken lines show as captions at the bottom of the screen, word by word (HeyClicky LiveCaption numbers, below);
the companion cursor's bubble is only for short pointing labels and job updates.

Every timing and size from HeyClicky below comes from the REA teardown of HeyClicky 1.1.7
(rea-heyclicky/findings/7-ui-constants.md). The drawing code, shapes, colours and sounds are Merope's own; no
HeyClicky code, images or sounds are used.
"""
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import random
import sys
import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QBrush, QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QIcon, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient,
                           QRegion)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from . import brand
from .brand import draw_pinpoint, draw_star, qc
from . import fx3d
from .fx_audio import Sounds
from .fx_dust import Dust
from .fx_scroll import Follower
from .fx_tasks import TaskRail
from .fx_halo import Halo
from . import fx_cursor
from . import fx_board
from . import fx_owner
from . import fx_paper
from .oshelp import IS_MAC, nowin_dll

user32 = nowin_dll("user32")   # a stub off Windows: the macOS paths below go through merope.plat instead
GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x11
ASSETS = Path(__file__).resolve().parent / "assets"

# ---------------------------------------------------------------------------------------------- constants
K = dict(
    # companion cursor (CursorLayer / OverlayCursorSpring / CursorClusterRenderer)
    tri_side=16.0, tri_corner=1.44, rest_rot=-35.0, follow_off=(35.0, 25.0),
    follow_spring=(0.2, 0.6), bubble_spring=(0.4, 0.6), settle_d=0.3, settle_v=4.0, dt_max=0.1,
    glow=8.0, fade_first=2.0, fade_in=0.22, fade_out=0.4, rot_return=0.3, cursor_probe=0.1,
    surface=(480, 240), anchor=(64, 56),
    # flight (OverlayCursorFlightPath, PointAt)
    flight_speed=800.0, flight_min=0.6, flight_max=1.4, arc_f=0.2, arc_max=80.0, scale_peak=0.3,
    land_off=(8.0, 12.0), edge=20.0, type_min=0.03, type_rand=0.03, hold=3.0, bubble_fade=0.5,
    return_after=0.5, return_cancel=100.0,
    # click ring (ClickTargetLayer + CompanionSession)
    ring_min=20.0, ring_pad=5.0, ring_corner_max=12.0, ring_stroke=2.5, dash=(7.0, 5.0), ring_stroke_op=0.95,
    ring_fill_op=0.08, ring_glow=12.0, ring_glow_op=0.65, ring_spring=(0.42, 0.78), label_at=0.72,
    pulse_at=0.82, pulse_gap=9.0, pulse_w=2.0, pulse_scale=1.16, pulse_grow=8.0, pulse_op=(0.72, 0.28),
    pulse_half=0.9, ring_delay=0.45, ring_r_min=28.0, ring_r_max=180.0, ring_hit=8.0, sight_fade=0.16,
    # pen ride (PenRideTrajectory)
    pen_off=(8.0, 12.0), pen_flight_min=40.0, pen_gap=0.12, park_release=40.0, pen_tail=3.0,
    # shake to detach
    shake_window=0.5, shake_samples=4, shake_noise=2.0, shake_rev=6, shake_path=260.0, shake_cool=1.0,
    det_scale=1.55, det_glow_amp=5.0, det_glow_per=1.6, det_bob=4.0, det_bob_per=2.4, reattach=3.0,
    # voice visuals
    wave_w=(0.4, 0.7, 1.0, 0.7, 0.4), dots_dist=8.2, dots_r=2.3, dots_beat=0.72, dots_move=0.44,
    # message bubble (CursorMessageBubble)
    bub_max_w=300.0, bub_pad=(8.0, 4.0), bub_corner=6.0, bub_font=11, bub_line=15.0, bub_gap=12.0,
    # notch (NotchGeometry / NotchSprings / NotchSilhouette)
    n_collapsed=(60.0, 8.0), n_gap=4.0, n_strip_h=32.0, n_strip_min=220.0, n_max_w=532.0,
    n_open=(0.48, 0.76), n_close=(0.40, 0.86), n_hover_margin=24.0, n_exit_delay=0.35, n_hairline=0.24,
    # dock (App.Dock)
    d_card=(494.0, 314.0), d_scales=(0.7, 0.27, 0.2, 0.16), d_spreads=(0.0, 275.0, 400.0, 510.0),
    d_lifts=(0.0, 8.0, 15.0, 22.0), d_opac=(1.0, 1.0, 1.0, 0.0), d_tilt=4.5, d_title_h=34.0,
    d_spring=(0.36, 0.86), d_top_gap=20.0,
    # highlighter trail (HighlightLayer)
    hl_interval=0.014667, hl_activate=8.0, hl_spacing=1.5, hl_width=8.0, hl_alpha=0.55, hl_fade=1.0, hl_step=2.5,
    # working sweep (NotchWorkingSweep)
    sw_band=30.0, sw_cross=1.1, sw_loop=1.6, sw_delay=0.3,
)
# captions while Merope talks (HeyClicky.Drawing LiveCaption, REA of 1.1.7: consts BottomGap, FontSize, PaddingX/Y,
# LineSpacing, UnspokenAlpha, WordFadeSeconds, ShowSeconds, WordsOut/InSeconds, SpringStiffness/Damping, plus
# literals in Show/BuildWords/EnsurePlateRoom: max width min(780, 0.7 W), corner min(18, h/2), plate alpha 0.82,
# border white 0.11, shadow black 0.32 blur 16 dy 6, rise 8, hide fade 0.208, hold max(1.5, reveal + 1)).
# Merope's: a night plate (alpha 0.87, a touch over HeyClicky's 0.82 for light pages) instead of near-black,
# star-core text, at most 2 lines at a time (longer lines
# page through), SemiBold so it reads over anything.
CAP = dict(bottom=48.0, font=18, weight=QFont.DemiBold, pad=(22.0, 13.0), line_gap=4.0, max_w=780.0, max_frac=0.7,
           unspoken=0.34, word_fade=0.32, show=0.26, words_out=0.14, words_in=0.22, words_in_delay=0.084,
           hide=0.208, hold_min=1.5, hold_extra=1.0, rise=8.0, corner=brand.BUBBLE_RADIUS,
           spring=(2 * math.pi / math.sqrt(280.0), 26.0 / (2 * math.sqrt(280.0))), max_lines=2, wps=2.6)
# cursor bubble: pointing labels and job updates only (readable: Segoe UI Variable SemiBold 13; HeyClicky's is 11)
B = dict(font=13, line=18.0, pad=(9.0, 5.0), corner=brand.BUBBLE_RADIUS, max_w=260.0)
# Merope's own motion numbers (BRAND.md): hop, twinkle, glints, Pleiades orbit
M = dict(hop_dur=0.35, hop_h=9.0, tw_period=2.7, tw_amp=0.06, glint_every=(3.5, 8.0), glint_dur=0.55,
         orbit_period=2.6, orbit_rx=14.0, orbit_ry=5.5, orbit_tilt=-22.0, ring_star_period=2.4)
C = dict(bg="#191A1F", surface1="#1F2025", surface2="#26272D", text="#ECECEF", text2="#9093A0", text3="#5C5E6A",
         ink=brand.INK, border_strong=QColor(255, 255, 255, 36))
# constellation paper: cool ice, warm vellum, lilac, sea-glass, blush, dusk blue, parchment
PAPER = ["#EEF3FF", "#FFF4DC", "#ECE6FF", "#E2F5F2", "#FBE9F0", "#DDE8FF", "#F5ECD8"]
NOTE_PAPER = ["#FFE9A8", "#FFF1C9", "#DCE8FF", "#E9E2FF"]
# corner glow per state: (primary, secondary, tertiary RGB 0-1, opacity, style, cycle, amplitude, pulse
# cycle/centre/amp). Styles, cycles, amplitudes and pulses are HeyClicky's; the colours are the Merope Nebula's.
GLOW_STATE = {
    "listening": ((.32, .84, 1), (.38, .55, 1), (.62, .72, 1), .6, "wave", 6, 8, (3, .92, .18)),
    "transcribing": ((.32, .84, 1), (.38, .55, 1), (.62, .72, 1), .6, "wave", 6, 8, (3, .92, .18)),
    "thinking": ((.55, .42, 1), (.78, .4, 1), (.42, .62, 1), .6, "orbit", 11, 10, (5.5, .92, .18)),
    "speaking": ((.62, .72, 1), (1, .79, .36), (.32, .84, 1), .6, "pulse", 6, 10, (3, .92, .14)),
    "dictation": ((.129, .773, .369), (.05, .6, .4), (.55, .95, .65), .6, "wave", 5, 8, (2.6, .92, .18)),
    "peek": ((.38, .55, 1), (.32, .84, 1), (.62, .72, 1), .85, "orbit", 12, 6, (6, .9, .12)),
    "error": ((.85, .33, .24), (1, .45, .35), (1, .6, .5), .6, "pulse", 5, 7, (2.5, .9, .18)),
}
# job states (ArcColors: Working #1ACB4B, Coral #D9543D, Blue #2F7CF6; gold and grey are Merope's)
JOB_COLOR = {"Queued": "#2F7CF6", "Working": "#1ACB4B", "NeedsYou": brand.GOLD, "Check": brand.GOLD, "Done": "#1ACB4B",
             "Failed": "#D9543D", "Stopped": "#8A8FA8"}
JOB_LABEL = {"Queued": "Up next", "Working": "On it", "NeedsYou": "Waiting for you", "Done": "Done",   # human words
             "Check": "Needs a look", "Failed": "Didn't finish", "Stopped": "Stopped"}
PHRASES = ["Right here", "This one", "Over here", "Click this", "Here it is", "Found it"]


def bezier_curve(x1, y1, x2, y2):
    c = QEasingCurve(QEasingCurve.BezierSpline)
    c.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1.0, 1.0))
    return lambda t: c.valueForProgress(min(max(t, 0.0), 1.0))


PEN_EASE = bezier_curve(0.35, 0.2, 0.55, 0.95)
EASE_IN = bezier_curve(0.42, 0, 1, 1)
EASE_IN_OUT = bezier_curve(0.42, 0, 0.58, 1)
EASE_OUT = bezier_curve(0, 0, 0.58, 1)
MARQUEE_EASE = bezier_curve(0.2, 0.85, 0.3, 1)


def smoothstep(t):
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def cubic_io(t):
    t = min(max(t, 0.0), 1.0)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def back_out(t, s=1.7):
    t = min(max(t, 0.0), 1.0) - 1
    return 1 + t * t * ((s + 1) * t + s)


def hop_pose(u):
    """(dy, sx, sy) of a hop at progress u in 0..1: squash, leap with stretch, land with squash, settle."""
    if u <= 0 or u >= 1:
        return 0.0, 1.0, 1.0
    if u < 0.16:
        k = smoothstep(u / 0.16)
        return 0.0, 1 + 0.24 * k, 1 - 0.22 * k
    if u < 0.70:
        k = (u - 0.16) / 0.54
        st = abs(math.cos(math.pi * k))
        b = min(1.0, k / 0.18)
        sx = 1.24 + ((1 - 0.14 * st) - 1.24) * b
        sy = 0.78 + ((1 + 0.2 * st) - 0.78) * b
        return -M["hop_h"] * math.sin(math.pi * k), sx, sy
    k = (u - 0.70) / 0.30
    sq = math.sin(math.pi * k) * (1 - 0.45 * k)
    return 0.0, 1 + 0.2 * sq, 1 - 0.18 * sq


def cursor_pos():
    q = QCursor.pos()
    return float(q.x()), float(q.y())


def to_physical(x, y):
    """Qt logical global point -> physical screen pixels (Qt keeps each screen's origin native).
    macOS: Qt works in points everywhere; each screen's pixel origin is its point origin x the largest backing
    scale (merope.plat.mac point_to_pixel), inside it one point is the screen's own scale."""
    sc = QGuiApplication.screenAt(QPoint(int(round(x)), int(round(y)))) or QGuiApplication.primaryScreen()
    g, r = sc.geometry(), sc.devicePixelRatio()
    if IS_MAC:
        k = max((s.devicePixelRatio() for s in QGuiApplication.screens()), default=r) or r
        return g.x() * k + (x - g.x()) * r, g.y() * k + (y - g.y()) * r
    return g.x() + (x - g.x()) * r, g.y() + (y - g.y()) * r


def _xy(q):
    return float(q.x()), float(q.y())


def system_cursor_visible():
    if IS_MAC:
        from .plat import mac
        return mac.cursor_visible()

    class CI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hCursor", wt.HANDLE), ("pt", wt.POINT)]
    ci = CI()
    ci.cbSize = ctypes.sizeof(CI)
    return not user32.GetCursorInfo(ctypes.byref(ci)) or bool(ci.flags & 1)


def left_button_down():
    if IS_MAC:
        from .oshelp import vk_down
        return vk_down(0x01)
    return bool(user32.GetAsyncKeyState(0x01) & 0x8000)


WAIT_NEAR = 16.0   # extra DIP round a walkthrough ring that waits for the user's click ("on or near" the control)
CAPTURE = {"on": True}  # config "capturable" (Settings > General > Show in screen recordings)
STYLE = {"hand": False,   # config "hand_font": text and note marks in Ink Free instead of Segoe UI Variable
         "ink": "clean"}   # config overlay.ink_style: "clean" (one pen colour, a crisp line with a faint shadow, a
#                            hand loop, plain boxes, a yellow marker; poinky's on-screen style, findings/15) or
#                            "starlight" (glowing line with a white core, star handles, colour per target)


def clean() -> bool:
    return STYLE.get("ink") != "starlight"


CLEAN_W = 4.5                     # pen width of the clean style
HL_FILL = QColor(255, 224, 64, 84)    # clean highlighter: soft yellow (0.33) ...
HL_EDGE = QColor(230, 180, 0, 140)    # ... with a thin darker yellow edge (0.55)


def _excluded() -> bool:
    return not (os.environ.get("MEROPE_FX_CAPTURABLE") or CAPTURE["on"])


def set_capturable(on: bool):
    """Show (on) or hide every overlay window from screenshots and recordings."""
    CAPTURE["on"] = bool(on)
    for w in QApplication.topLevelWidgets():
        if w.testAttribute(Qt.WA_WState_Created) and IS_MAC:
            _plat().exclude_from_capture(w, _excluded())
        elif w.testAttribute(Qt.WA_WState_Created):
            user32.SetWindowDisplayAffinity(int(w.winId()), WDA_EXCLUDEFROMCAPTURE if _excluded() else 0)


def _plat():
    from . import plat
    return plat.get()


def _native_setup_mac(w: QWidget, click_through=True):
    """macOS: screen-saver level on every Space (plat.set_topmost), ignoresMouseEvents for click-through,
    sharingType none when excluded from capture, and shown even while the overlay process isn't active
    (Qt hides Tool windows of inactive apps unless WA_MacAlwaysShowToolWindow)."""
    w.setAttribute(Qt.WA_MacAlwaysShowToolWindow, True)
    p = _plat()
    p.set_topmost(w)
    p.click_through(w, click_through)
    if _excluded():
        p.exclude_from_capture(w, True)
    try:
        from .plat import mac
        nw = mac.nswindow_from_handle(int(w.winId()))
        if nw is not None:
            nw.setHidesOnDeactivate_(False)
            nw.setHasShadow_(False)
    except Exception:  # noqa: BLE001
        pass
    return int(w.winId())


def _gate_through(visible: bool, inside: bool, has_mask: bool, in_mask: bool) -> bool:
    """macOS click gate: should the window let clicks through right now? It takes clicks only while the pointer is
    over it AND (it has no mask, or the mask covers the pointer)."""
    return not (visible and inside and (not has_mask or in_mask))


def _mac_click_gate(w: QWidget) -> QTimer:
    """macOS: an NSWindow that takes the mouse takes it over its WHOLE frame, transparent parts and setMask
    included, so a window that should be clickable (the notch, the task rail, buttons) is kept click-through and
    opened to the mouse only while the pointer is over its mask. A 40 ms look at the cursor; it never repaints and
    calls into AppKit only when the answer changes."""
    state = {"through": True}

    def tick():
        try:
            vis = w.isVisible()
            pos = w.mapFromGlobal(QCursor.pos()) if vis else QPoint(-1, -1)
            inside = vis and w.rect().contains(pos)
            mask = w.mask()
            has_mask = not mask.isEmpty()
            through = _gate_through(vis, inside, has_mask, has_mask and inside and mask.contains(pos))
            if through != state["through"]:
                state["through"] = through
                _plat().click_through(w, through)
        except RuntimeError:   # the widget is gone
            timer.stop()

    timer = QTimer(w, interval=40)
    timer.timeout.connect(tick)
    timer.start()
    w._mac_click_gate = timer
    return timer


def native_setup(w: QWidget, click_through=True):
    if IS_MAC:
        if click_through:
            return _native_setup_mac(w, True)
        hwnd = _native_setup_mac(w, True)   # click-through until the pointer is over the window's mask
        _mac_click_gate(w)
        return hwnd
    hwnd = int(w.winId())
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    if click_through:
        style |= WS_EX_LAYERED | WS_EX_TRANSPARENT
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
    if _excluded():  # MEROPE_FX_CAPTURABLE=1 (debug) or config capturable shows the layer in screenshots
        user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    return hwnd


def panel_setup(w: QWidget):
    """A focusable overlay window (the dock's chat panel, fx_tasks.SisterPanel): on top, hidden from capture like
    the rest of the overlay, but it takes the mouse and the keyboard (no WS_EX_NOACTIVATE, no click-through)."""
    if IS_MAC:
        w.setAttribute(Qt.WA_MacAlwaysShowToolWindow, True)
        p = _plat()
        p.set_topmost(w)
        if _excluded():
            p.exclude_from_capture(w, True)
        try:
            from .plat import mac
            mac.activate_self()   # the overlay process must be active for the field to take keys
        except Exception:  # noqa: BLE001
            pass
        return int(w.winId())
    hwnd = int(w.winId())
    if _excluded():
        user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    return hwnd


def set_click_through(w: QWidget, through: bool) -> bool:
    """Make one overlay window click-through (WS_EX_TRANSPARENT) or let it take the mouse. Used per frame by the
    canvas's hover hit test, so the pieces under the pointer (cards, figures) take the mouse and nothing else does.
    Returns True when the style changed.
    macOS: merope.plat click_through (NSWindow ignoresMouseEvents)."""
    if IS_MAC:
        return bool(_plat().click_through(w, through))
    try:
        hwnd = int(w.winId())
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new = (style | WS_EX_TRANSPARENT) if through else (style & ~WS_EX_TRANSPARENT)
        if new != style:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def hide_from_capture(hwnds, hidden: bool) -> bool:
    """Keep the overlay's own windows (native handles) out of a screen capture for a moment (the scroll follower's
    grabs, on its worker thread), when "Show in screen recordings" has them in it. Returns True when it changed
    anything (then call again with False).
    macOS: NSWindow sharingType, set on the main thread (plat.mac.set_sharing)."""
    if _excluded():
        return False   # excluded anyway
    if IS_MAC:
        from .plat import mac
        done = mac.set_sharing([int(h) for h in hwnds], hidden)
        if done and hidden:
            time.sleep(0.03)   # the window server composes the next frame without them
        return done
    done = False
    for h in hwnds:
        try:
            user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(h)), WDA_EXCLUDEFROMCAPTURE if hidden else 0)
            done = True
        except Exception:  # noqa: BLE001
            pass
    if done and hidden:
        try:
            ctypes.windll.dwmapi.DwmFlush()   # the next capture is composed without them
        except Exception:  # noqa: BLE001
            time.sleep(0.02)
    return done


TRACE_LOG = Path(__file__).resolve().parents[1] / "data" / "merope-fx.log"


def trace(line: str):
    """One line to data/merope-fx.log (why marks went away: cleared, closed, scrolled out of view)."""
    try:
        TRACE_LOG.parent.mkdir(parents=True, exist_ok=True)
        if TRACE_LOG.exists() and TRACE_LOG.stat().st_size > 512_000:
            TRACE_LOG.write_text("", encoding="utf-8")
        with open(TRACE_LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


# ---- frame budget: every frame timer is registered here; the idle check logs how many run and how much is painted
FRAME_STATS = {"ticks": 0, "paints": 0}
SOURCE_STATS: dict = {}         # source name -> [ticks, paints] since the last idle check
BUSY_REASONS: dict = {}         # why the buddy kept animating (reason -> ticks) since the last idle check
FRAME_TIMERS: list = []        # (name, QTimer)
QUIT_MARK = "[fx] quitting"     # last stderr line of an overlay that left on purpose (fxclient reads it)
IDLE_POLL_MS = 100             # at rest: a cheap ~10 Hz look at the cursor, no painting
FRAME_MS = 16                  # animating: 60 fps at most
IDLE_REPORT_S = 30
REST_MOVE_PX = 3               # the resting star follows only when the cursor moved more than this


def frame_timer(owner, fn, name: str) -> QTimer:
    """A QTimer driving `fn`, counted in FRAME_STATS and listed for the idle check."""
    t = QTimer(owner)

    def tick():
        FRAME_STATS["ticks"] += 1
        SOURCE_STATS.setdefault(name, [0, 0])[0] += 1
        fn()
    t.timeout.connect(tick)
    FRAME_TIMERS.append((name, t))
    return t


def count_paint(source: str) -> None:
    """One paintEvent of `source`, for the idle check."""
    FRAME_STATS["paints"] += 1
    SOURCE_STATS.setdefault(source, [0, 0])[1] += 1


def run_at(timer: QTimer, ms: int) -> None:
    """Start `timer` at `ms`, or change its interval; a no-op when it already runs at that rate."""
    if not timer.isActive() or timer.interval() != ms:
        timer.start(ms)


def idle_report() -> str:
    live = []
    for name, t in FRAME_TIMERS:
        try:
            if t.isActive():
                live.append(f"{name}@{t.interval()}ms")
        except RuntimeError:   # its widget is gone
            continue
    line = (f"idle check: {len(live)} frame timer(s) running [{', '.join(live) or 'none'}], "
            f"{FRAME_STATS['ticks']} ticks and {FRAME_STATS['paints']} paints in the last {IDLE_REPORT_S}s")
    by = sorted(SOURCE_STATS.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))
    if by:
        line += "; by source: " + ", ".join(f"{n} {t}t/{p}p" for n, (t, p) in by)
    if BUSY_REASONS:
        top = sorted(BUSY_REASONS.items(), key=lambda kv: -kv[1])
        line += "; buddy busy: " + ", ".join(f"{r} {n}" for r, n in top)
    FRAME_STATS["ticks"] = FRAME_STATS["paints"] = 0
    SOURCE_STATS.clear()
    BUSY_REASONS.clear()
    FRAME_TIMERS[:] = [(n, t) for n, t in FRAME_TIMERS if _alive(t)]
    return line


def _alive(t) -> bool:
    try:
        t.isActive()
        return True
    except RuntimeError:
        return False


class EventPipe:
    """Events to the main process, one JSON line each on stdout, without ever making the GUI thread wait on the
    pipe: put() only queues (bounded, FIFO, so order is kept) and one daemon thread writes + flushes. When main
    stops reading and the queue fills, new events are dropped and counted (logged to data/merope-fx.log)."""

    def __init__(self, write=None, maxsize=1000, log=None):
        import queue
        self._q = queue.Queue(maxsize=maxsize)
        self._full = queue.Full
        self._write = write or self._stdout
        self._log = log or trace
        self.dropped = 0
        self._thread = None
        self._lock = threading.Lock()

    @staticmethod
    def _stdout(line: str):
        sys.stdout.write(line)
        sys.stdout.flush()

    def put(self, line: str) -> bool:
        if self._thread is None:
            with self._lock:
                if self._thread is None:
                    self._thread = threading.Thread(target=self._run, name="fx-emit", daemon=True)
                    self._thread.start()
        try:
            self._q.put_nowait(line)
            return True
        except self._full:
            self.dropped += 1
            if self.dropped == 1 or self.dropped % 100 == 0:
                self._log(f"emit: main isn't reading, dropped {self.dropped} event(s)")
            return False

    def _run(self):
        while True:
            line = self._q.get()
            try:
                self._write(line)
            except (OSError, ValueError):
                pass


_PIPE = EventPipe()


def emit(event: dict):
    try:
        _PIPE.put(json.dumps(event) + "\n")
    except (TypeError, ValueError):
        pass


STALL_S = 2.0   # the GUI thread hasn't ticked for this long: the canvas stops taking the mouse (watchdog)


def should_force_through(now: float, last_beat: float, through: bool, stall_s: float = STALL_S) -> bool:
    """Watchdog decision: the canvas holds the mouse (through False) and its GUI thread hasn't completed a frame
    or a hover check for stall_s seconds."""
    return not through and now - last_beat >= stall_s


def force_through_native(handle: int):
    """Make a window click-through straight through the OS, from any thread (the GUI thread may be stuck).
    Windows: WS_EX_TRANSPARENT on the HWND. macOS: NSWindow ignoresMouseEvents on the window behind the NSView."""
    if not handle:
        return
    if IS_MAC:
        from .plat import mac
        nw = mac.nswindow_from_handle(int(handle))
        if nw is not None:
            nw.setIgnoresMouseEvents_(True)
        return
    style = user32.GetWindowLongW(int(handle), GWL_EXSTYLE)
    if not style & WS_EX_TRANSPARENT:
        user32.SetWindowLongW(int(handle), GWL_EXSTYLE, style | WS_EX_TRANSPARENT)


def overlay_window(click_through=True):
    flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
    if click_through:
        flags |= Qt.WindowTransparentForInput
    return flags


def ui_font(px, weight=None, family="Segoe UI Variable Text"):
    f = QFont(family)
    f.setPixelSize(int(px))
    if weight is not None:
        f.setWeight(weight)
    return f


def hand_font(px):
    """Merope's one handwriting (Patrick Hand, bundled; the same as on her cards, merope/fx_board.py)."""
    return fx_board.hand(px * 1.15)


# ---------------------------------------------------------------------------------------------- springs
class Spring:
    """SwiftUI-style spring (response, damping fraction), stepped with the exact closed form."""

    def __init__(self, response, zeta):
        self.w = 2 * math.pi / response
        self.z = zeta

    def step(self, x, v, target, dt):
        w, z, d = self.w, self.z, x - target
        if z < 1:
            wd = w * math.sqrt(1 - z * z)
            e, c, s = math.exp(-z * w * dt), math.cos(wd * dt), math.sin(wd * dt)
            nd = e * (d * c + (v + z * w * d) / wd * s)
            nv = e * (v * c - (z * w * v + w * w * d) / wd * s)
        else:
            e = math.exp(-w * dt)
            nd = (d + (v + w * d) * dt) * e
            nv = (v - (v + w * d) * w * dt) * e
        return target + nd, nv


class SpringValue:
    def __init__(self, value, spring: Spring):
        self.x, self.v, self.target, self.spring = value, 0.0, value, spring

    def tick(self, dt):
        self.x, self.v = self.spring.step(self.x, self.v, self.target, dt)
        if abs(self.x - self.target) < 0.05 and abs(self.v) < 0.5:
            self.x, self.v = self.target, 0.0
        return self.x

    def settled(self):
        return self.x == self.target and self.v == 0.0


# ---------------------------------------------------------------------------------------------- glow
_glow_cache: dict = {}


def blurred(path: QPainterPath, color: QColor, sigma: float, dpr: float, fill=True, pen_w=0.0) -> tuple:
    """Gaussian glow of a path (like a D2D shadow): returns (QImage, offset) in logical units. Cached: only use
    it for shapes that stop changing (finished strokes, fixed panels), never for per-frame animated shapes."""
    key = (path.boundingRect().getRect(), color.rgba(), round(sigma, 1), round(dpr, 2), fill, pen_w,
           path.elementCount())
    hit = _glow_cache.get(key)
    if hit:
        return hit
    pad = sigma * 3 + pen_w + 2
    br = path.boundingRect().adjusted(-pad, -pad, pad, pad)
    W, H = max(2, int(math.ceil(br.width() * dpr))), max(2, int(math.ceil(br.height() * dpr)))
    mask = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    mask.fill(0)
    p = QPainter(mask)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(dpr, dpr)
    p.translate(-br.left(), -br.top())
    if fill:
        p.fillPath(path, QColor(255, 255, 255))
    else:
        p.strokePath(path, QPen(QColor(255, 255, 255), pen_w))
    p.end()
    ptr = mask.constBits()
    a = np.frombuffer(ptr, np.uint8).reshape(H, mask.bytesPerLine() // 4, 4)[:, :W, 3].astype(np.float32) / 255
    a = _gauss(a, max(sigma * dpr, 0.5))
    a = np.clip(a * (color.alpha() / 255), 0, 1)
    out = np.zeros((H, W, 4), np.uint8)
    out[..., 0] = (color.blue() * a).astype(np.uint8)
    out[..., 1] = (color.green() * a).astype(np.uint8)
    out[..., 2] = (color.red() * a).astype(np.uint8)
    out[..., 3] = (a * 255).astype(np.uint8)
    img = QImage(out.data, W, H, W * 4, QImage.Format_ARGB32_Premultiplied).copy()
    img.setDevicePixelRatio(dpr)
    res = (img, QPointF(br.left(), br.top()))
    if len(_glow_cache) > 300:
        _glow_cache.clear()
    _glow_cache[key] = res
    return res


def _box(a, r, axis):
    if r < 1:
        return a
    pad = [(0, 0), (0, 0)]
    pad[axis] = (r + 1, r)
    c = np.cumsum(np.pad(a, pad, mode="constant"), axis=axis)
    n = a.shape[axis]
    hi = np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
    lo = np.take(c, np.arange(0, n), axis=axis)
    return (hi - lo) / (2 * r + 1)


def _gauss(a, sigma):
    """Gaussian blur approximated by three box passes per axis (vectorised)."""
    r = max(0, int(round((math.sqrt(12 * sigma * sigma / 3 + 1) - 1) / 2)))
    for _ in range(3):
        a = _box(a, r, 1)
        a = _box(a, r, 0)
    return a


def shadow_of(rect: QRectF, radius: float, sigma: float, alpha: int, dpr: float, dy=4.0):
    """Cached soft drop shadow for a rounded rect; rect should be in local coords so the cache hits."""
    sh = QPainterPath()
    sh.addRoundedRect(rect.translated(0, dy), radius, radius)
    return blurred(sh, QColor(4, 6, 20, alpha), sigma, dpr)


# ---------------------------------------------------------------------------------------------- ink marks
SHIFT_SPRING = (0.32, 0.88)  # marks riding a scrolled page glide to their new place on this spring


class Mark:
    interactive = False  # True keeps the canvas from auto-clearing (rings, unclicked buttons)

    def __init__(self, start, dur):
        self.start, self.dur, self.erase_at = start, dur, None
        # scroll following: an offset (DIP) that springs to where the page took the mark's target
        self.off = (SpringValue(0.0, Spring(*SHIFT_SPRING)), SpringValue(0.0, Spring(*SHIFT_SPRING)))
        self.group = 0
        self.kind = ""        # the mark's type ("ring", "card", "figure", ...), set by Canvas.add
        self.pinned = False   # explaining pieces stay where they are: never follow a scroll, never "lost"
        self.card = None      # id of the card this piece is (or sits on): it moves and closes with the card

    def shifted(self):
        return self.off[0].x != 0.0 or self.off[1].x != 0.0

    def box(self):
        """The mark's footprint (unshifted canvas DIP), for scroll following."""
        r = getattr(self, "rect", None)
        if isinstance(r, QRectF):
            return QRectF(r)
        pts = getattr(self, "pts", None)
        if pts:
            xs, ys = [q[0] for q in pts], [q[1] for q in pts]
            return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        poly = getattr(self, "poly", None)
        if poly is not None:
            return poly.boundingRect()
        if hasattr(self, "x") and hasattr(self, "y"):
            return QRectF(self.x, self.y - 24, 24 * max(1, len(getattr(self, "text", "")) // 2), 30)
        return None

    def raw(self, now):
        return (now - self.start) / self.dur if self.dur > 0 else 1.0

    def progress(self, now, ease=PEN_EASE):
        f = ease(self.raw(now))
        if self.erase_at is not None:
            f = min(f, 1.0 - PEN_EASE((now - self.erase_at) / 0.4))
        return f

    def gone(self, now):
        return self.erase_at is not None and now - self.erase_at > 0.45

    def tip(self, now):
        return None

    def end(self):
        return self.start + self.dur

    def animating(self, now):
        """True while the mark changes frame to frame; when no mark animates the canvas stops repainting."""
        return self.erase_at is not None or now < self.end() + 0.05

    def bounds(self):
        """Area the mark can touch while it animates (None = unknown: repaint the whole canvas)."""
        return None

    def erase_alpha(self, now):
        return 1.0 if self.erase_at is None else max(0.0, 1 - EASE_OUT((now - self.erase_at) / 0.4))


def core_line(p: QPainter, path: QPainterPath, color: QColor, width: float):
    """Starlight ink: the colour stroke with a white-hot filament down its middle (clean style: just the line)."""
    if clean():
        p.setPen(QPen(color, max(width, CLEAN_W), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)
        return
    p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(path)
    p.setPen(QPen(qc(brand.STAR_CORE, 0.78), max(1.0, width * 0.32), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(path)


def clean_shadow(p: QPainter, path: QPainterPath, width: float):
    """The clean pen's only effect: a faint shadow 1 px under the line, so it reads on white and dark pages."""
    p.setPen(QPen(QColor(0, 0, 0, 52), max(width, CLEAN_W) + 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.save()
    p.translate(0, 1)
    p.drawPath(path)
    p.restore()


def ink(p: QPainter, path: QPainterPath, color: QColor, width: float, dpr: float):
    """Finished ink: a night under-shadow (legible on white pages), a soft same-colour glow, the starlit line.
    Clean style: a faint shadow and the line, nothing else."""
    if clean():
        clean_shadow(p, path, width)
        core_line(p, path, color, width)
        return
    img, off = blurred(path, QColor(9, 12, 36, 120), 2.5, dpr, fill=False, pen_w=width + 2)
    p.drawImage(off + QPointF(0, 1), img)
    halo = QColor(color)
    halo.setAlpha(170)
    img, off = blurred(path, halo, 5.5, dpr, fill=False, pen_w=width + 3)
    p.drawImage(off, img)
    core_line(p, path, color, width)


class Stroke(Mark):
    def __init__(self, pts, start, color, width, scale):
        self.pts = pts
        self.cum = [0.0]
        for a, b in zip(pts, pts[1:]):
            self.cum.append(self.cum[-1] + math.dist(a, b))
        self.length = self.cum[-1] or 1.0
        super().__init__(start, min(max(0.25 + self.length * scale / 1400.0, 0.3), 1.4))
        self.color, self.width = color, width

    def partial(self, f):
        target = self.length * f
        path = QPainterPath(QPointF(*self.pts[0]))
        tip = self.pts[0]
        for i in range(1, len(self.pts)):
            if self.cum[i] <= target:
                path.lineTo(QPointF(*self.pts[i]))
                tip = self.pts[i]
            else:
                a, b = self.pts[i - 1], self.pts[i]
                seg = self.cum[i] - self.cum[i - 1]
                k = (target - self.cum[i - 1]) / seg if seg else 0
                tip = (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
                path.lineTo(QPointF(*tip))
                break
        return path, tip

    def tip(self, now):
        f = self.progress(now)
        return self.partial(f)[1] if 0 < f < 1 and self.erase_at is None else None

    def paint(self, p, now, dpr):
        f = self.progress(now)
        if f > 0:
            # glow cache keys on the path, so a full stroke is cached; a growing one is drawn cheaply
            path = self.partial(f)[0]
            if f >= 1 or clean():
                ink(p, path, self.color, self.width, dpr)
            else:
                p.setPen(QPen(QColor(9, 12, 36, 45), self.width + 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(path)
                halo = QColor(self.color)
                halo.setAlpha(70)
                p.setPen(QPen(halo, self.width + 8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(path)
                core_line(p, path, self.color, self.width)


class Marquee(Mark):
    """Box: outline drawn on (0.55 s, timing (0.2,0.85,0.3,1)) with selection glow, guides and star handles."""

    def __init__(self, rect: QRectF, start, color):
        super().__init__(start, 0.55)
        self.rect, self.color = rect, color
        self.path = QPainterPath()
        self.path.addRoundedRect(rect, 10, 10)
        self.length = 2 * (rect.width() + rect.height())

    def animating(self, now):
        return self.erase_at is not None or now < self.end() + 0.65

    def tip(self, now):
        f = self.progress(now, MARQUEE_EASE)
        if not (0 < f < 1) or self.erase_at is not None:
            return None
        pt = self.path.pointAtPercent(f)
        return pt.x(), pt.y()

    def paint(self, p, now, dpr):
        f = self.progress(now, MARQUEE_EASE)
        if f <= 0:
            return
        if clean():   # a plain pen box drawn on around the thing: no fill, glow, guides or handles
            sub = QPainterPath()
            n = max(2, int(80 * f))
            sub.moveTo(self.path.pointAtPercent(0))
            for i in range(1, n + 1):
                sub.lineTo(self.path.pointAtPercent(f * i / n))
            ink(p, sub, self.color, CLEAN_W, dpr)
            return
        settle = 1.0
        t_after = now - self.end()
        if 0 < t_after < 0.6 and self.erase_at is None:
            settle = 1 + 0.025 * math.exp(-6 * t_after) * math.cos(14 * t_after)
        p.save()
        c = self.rect.center()
        p.translate(c)
        p.scale(settle, settle)
        p.translate(-c)
        fill = QColor(self.color)
        fill.setAlphaF(0.07 * f)
        p.fillPath(self.path, fill)
        glow = QColor(self.color)
        glow.setAlpha(140)
        img, off = blurred(self.path, glow, 6.0, dpr, fill=False, pen_w=2.5)
        p.setOpacity(f)
        p.drawImage(off, img)
        p.setOpacity(1)
        sub = QPainterPath()
        n = max(2, int(80 * f))
        sub.moveTo(self.path.pointAtPercent(0))
        for i in range(1, n + 1):
            sub.lineTo(self.path.pointAtPercent(f * i / n))
        core_line(p, sub, self.color, 2.5)
        if f >= 1:
            g = QColor(self.color)
            g.setAlphaF(0.18)
            outer = QPainterPath()
            outer.addRoundedRect(self.rect.adjusted(-6, -6, 6, 6), 14, 14)
            pen = QPen(g, 1.0)
            pen.setDashPattern([5, 6])
            p.setPen(pen)
            p.drawPath(outer)
            g.setAlphaF(0.45)
            inner = QPainterPath()
            inner.addRoundedRect(self.rect.adjusted(4, 4, -4, -4), 7, 7)
            pen = QPen(g, 1.5)
            pen.setDashPattern([4 / 1.5, 4 / 1.5])
            p.setPen(pen)
            p.drawPath(inner)
            p.setPen(Qt.NoPen)
            for corner in (self.rect.topLeft(), self.rect.topRight(), self.rect.bottomLeft(), self.rect.bottomRight()):
                p.save()
                p.translate(corner)
                draw_star(p, self.color, scale=0.62, glow=0.7)
                p.restore()
        p.restore()


class Wash(Mark):
    """Highlight: rect inflated 10% a side, filled softly in highlight gold with a roughened edge, fading in."""

    def __init__(self, rect: QRectF, start, color, seed, gold=True):
        super().__init__(start, 0.35)
        self.clean_rect = rect.adjusted(-3, -3, 3, 3)   # clean style: a marker box just around the words
        self.explicit = None if gold else QColor(color)
        dx, dy = rect.width() * 0.1, rect.height() * 0.1
        r = rect.adjusted(-dx, -dy, dx, dy)
        rng = random.Random(seed)
        pts = []
        steps = 48
        for i in range(steps):
            t = i / steps
            if t < 0.25:
                x, y = r.left() + r.width() * t * 4, r.top()
            elif t < 0.5:
                x, y = r.right(), r.top() + r.height() * (t - 0.25) * 4
            elif t < 0.75:
                x, y = r.right() - r.width() * (t - 0.5) * 4, r.bottom()
            else:
                x, y = r.left(), r.bottom() - r.height() * (t - 0.75) * 4
            pts.append(QPointF(x + rng.uniform(-3.5, 3.5), y + rng.uniform(-3.5, 3.5)))
        self.poly = QPolygonF(pts)
        self.color = qc(brand.GOLD) if gold else QColor(color)

    def paint(self, p, now, dpr):
        f = self.progress(now, EASE_OUT)
        if f <= 0:
            return
        if clean():   # a soft yellow marker with rounded corners and a thin darker edge, fading in
            fill, edge = QColor(HL_FILL), QColor(HL_EDGE)
            if self.explicit is not None and self.explicit.isValid():
                fill, edge = QColor(self.explicit), QColor(self.explicit)
                fill.setAlpha(HL_FILL.alpha())
                edge.setAlpha(HL_EDGE.alpha())
            fill.setAlphaF(fill.alphaF() * f)
            edge.setAlphaF(edge.alphaF() * f)
            p.setPen(QPen(edge, 2.0))
            p.setBrush(fill)
            p.drawRoundedRect(self.clean_rect, 6, 6)
            p.setBrush(Qt.NoBrush)
            return
        c = QColor(self.color)
        c.setAlphaF(0.3 * f)
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawPolygon(self.poly)
        p.setBrush(Qt.NoBrush)


class TextMark(Mark):
    def __init__(self, x, y, text, start, color):
        super().__init__(start, 0.4 + 0.015 * len(text))
        self.x, self.y, self.text, self.color = x, y, text, color
        if STYLE["hand"]:
            self.font = fx_board.hand(30)
        else:  # readable on any background: Segoe UI Variable Display SemiBold with a night outline
            self.font = ui_font(27, QFont.DemiBold, "Segoe UI Variable Display")

    def box(self):
        fm = QFontMetricsF(self.font)
        return QRectF(self.x, self.y - fm.ascent(), fm.horizontalAdvance(self.text), fm.height())

    def paint(self, p, now, dpr):
        f = self.progress(now)
        n = int(round(len(self.text) * f))
        if n <= 0:
            return
        path = QPainterPath()
        path.addText(self.x, self.y, self.font, self.text[:n])
        p.setPen(QPen(QColor(9, 12, 36, 225), 5.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        p.drawPath(path)
        p.setBrush(Qt.NoBrush)


class ClickRing(Mark):
    """Orbit ring: HeyClicky's dashed click target (spring reveal, pulse) with a small star orbiting the outline,
    a stardust burst when it appears and a gold burst when it is clicked."""
    interactive = True

    def __init__(self, rect: QRectF, is_control: bool, start, color, label, dust: Dust):
        super().__init__(start + K["ring_delay"], 10 ** 9)
        self.rect, self.control, self.color, self.label, self.dust = rect, is_control, color, label, dust
        self.corner = min(K["ring_corner_max"], rect.height() / 2) if is_control else rect.height() / 2
        self.spring = Spring(*K["ring_spring"])
        self.s, self.v = 0.0, 0.0
        self.last = None
        self.done_at = None
        self.burst = False
        self.font = ui_font(12, QFont.DemiBold)
        self.wait, self.step, self.name = False, 0, ""   # a walkthrough step waiting for this click (guided.py)

    def progress(self, now, ease=None):
        return 1.0

    def animating(self, now):
        return True

    def gone(self, now):
        end = self.erase_at if self.erase_at is not None else self.done_at
        return end is not None and now - end > K["sight_fade"] + 0.05

    def bounds(self):
        fm = QFontMetricsF(self.font)
        half = max(self.rect.width() / 2, fm.horizontalAdvance(self.label or "") / 2 + 24)
        pad = K["pulse_gap"] + K["pulse_grow"] + self.rect.width() * (K["pulse_scale"] - 1) + 24
        c = self.rect.center()
        return QRectF(c.x() - half - pad, self.rect.top() - pad - 44, 2 * (half + pad), self.rect.height() + 2 * pad + 44)

    def contains(self, pt):
        return self.rect.adjusted(-K["ring_hit"], -K["ring_hit"], K["ring_hit"], K["ring_hit"]).contains(QPointF(*pt))

    def paint(self, p, now, dpr):
        if now < self.start:
            return
        if not self.burst:
            self.burst = True
            c0 = self.rect.center()
            self.dust.burst(c0.x(), c0.y(), n=22, speed=120,
                            ring=min(self.rect.width(), self.rect.height()) / 2, palette="star")
        dt = 0.0 if self.last is None else min(now - self.last, 0.1)
        self.last = now
        self.s, self.v = self.spring.step(self.s, self.v, 1.0, dt)
        prog = min(max((now - self.start) / 0.6, 0), 1)  # reveal progress gate for label/pulse
        fade = 1.0
        end = self.erase_at if self.erase_at is not None else self.done_at
        if end is not None:
            fade = max(0.0, 1 - EASE_OUT((now - end) / K["sight_fade"]))
        c = self.rect.center()
        p.save()
        p.setOpacity(fade)
        # pulse
        if prog >= K["pulse_at"]:
            t = (now - self.start - 0.6 * K["pulse_at"]) / K["pulse_half"]
            ph = t % 2
            u = smoothstep(ph if ph <= 1 else 2 - ph)
            g = K["pulse_gap"]
            pr = self.rect.adjusted(-g, -g, g, g)
            if self.control:
                gx = K["pulse_grow"] * u
                pr = pr.adjusted(-gx, -gx, gx, gx)
            else:
                sc = 1 + (K["pulse_scale"] - 1) * u
                w, h = pr.width() * sc, pr.height() * sc
                pr = QRectF(c.x() - w / 2, c.y() - h / 2, w, h)
            op = K["pulse_op"][0] + (K["pulse_op"][1] - K["pulse_op"][0]) * u
            col = QColor(self.color)
            col.setAlphaF(op * fade)
            p.setPen(QPen(col, K["pulse_w"]))
            path = QPainterPath()
            corner = self.corner + g if self.control else pr.height() / 2
            path.addRoundedRect(pr, corner, corner)
            p.drawPath(path)
        # ring (scaled by the reveal spring around its centre)
        p.translate(c)
        p.scale(max(self.s, 0.0), max(self.s, 0.0))
        p.translate(-c)
        path = QPainterPath()
        path.addRoundedRect(self.rect, self.corner, self.corner)
        fill = QColor(self.color)
        fill.setAlphaF(K["ring_fill_op"])
        p.fillPath(path, fill)
        glow = QColor(self.color)
        glow.setAlphaF(K["ring_glow_op"])
        img, off = blurred(path, glow, K["ring_glow"] / 2, dpr, fill=False, pen_w=K["ring_stroke"])
        p.drawImage(off, img)
        col = QColor(self.color)
        col.setAlphaF(K["ring_stroke_op"])
        pen = QPen(col, K["ring_stroke"], Qt.SolidLine, Qt.FlatCap, Qt.RoundJoin)
        pen.setDashPattern([K["dash"][0] / K["ring_stroke"], K["dash"][1] / K["ring_stroke"]])
        p.setPen(pen)
        p.drawPath(path)
        # the orbiting star and its three-mote wake
        ph = ((now - self.start) / M["ring_star_period"]) % 1.0
        for i in (3, 2, 1):
            q = path.pointAtPercent((ph - 0.018 * i) % 1.0)
            draw_pinpoint(p, q.x(), q.y(), 1.0 - 0.18 * i, self.color, 0.75 - 0.18 * i)
        q = path.pointAtPercent(ph)
        p.save()
        p.translate(q)
        draw_star(p, self.color, scale=0.62, glow=0.9, glint=0.25 + 0.25 * math.sin(now * 5))
        p.restore()
        p.restore()
        # night pill label above the outline
        if prog >= K["label_at"] and self.label:
            la = min(1.0, (prog - K["label_at"]) / 0.15) * fade
            self._label(p, la, dpr)

    def _label(self, p, alpha, dpr):
        fm = QFontMetricsF(self.font)
        tw = fm.horizontalAdvance(self.label)
        w, h = tw + 34, fm.height() + 10
        cx = self.rect.center().x()
        cy = self.rect.center().y() - self.rect.height() / 2 - 24
        r = QRectF(-w / 2, -h / 2, w, h)
        p.save()
        p.translate(cx, cy)
        p.setOpacity(alpha)
        img, off = shadow_of(r, h / 2, 3.0, 90, dpr, dy=2)
        p.drawImage(off, img)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, qc(brand.INDIGO_2))
        g.setColorAt(1, qc(brand.INDIGO))
        path = QPainterPath()
        path.addRoundedRect(r, h / 2, h / 2)
        p.fillPath(path, QBrush(g))
        p.setPen(QPen(qc(self.color, 0.7), 1))
        p.drawPath(path)
        p.save()
        p.translate(r.left() + 13, 0)
        draw_star(p, self.color, scale=0.48, glow=0.0, nebula=False)
        p.restore()
        p.setFont(self.font)
        p.setPen(qc(brand.STAR_CORE))
        p.drawText(r.adjusted(18, 0, -4, 0), Qt.AlignCenter, self.label)
        p.restore()


class NoteMark(Mark):
    """A sticky note in Merope's hand: paper, slight tilt, drop shadow, star pin; drawn in with a little hop."""

    def __init__(self, x, y, text, start, rng, bounds: QRectF):
        text = text.strip()[:220] or "..."
        super().__init__(start, max(0.45, 0.3 + 0.02 * len(text)))
        self.text = text
        self.tilt = rng.uniform(2.0, 4.5) * rng.choice((-1, 1))
        self.paper = qc(rng.choice(NOTE_PAPER))
        self.font = hand_font(17) if STYLE["hand"] else ui_font(15, QFont.DemiBold)
        fm = QFontMetricsF(self.font)
        w = 200.0 if len(text) > 26 else max(130.0, fm.horizontalAdvance(text) + 40)
        tr = fm.boundingRect(QRectF(0, 0, w - 30, 10000), int(Qt.TextWordWrap.value), text)
        h = min(max(tr.height() + 40, 84.0), 260.0)
        x = min(max(x, bounds.left() + 12), bounds.right() - w - 12)
        y = min(max(y, bounds.top() + 12), bounds.bottom() - h - 12)
        self.rect = QRectF(x, y, w, h)
        self.local = QRectF(-w / 2, -h / 2, w, h)

    def animating(self, now):
        return self.erase_at is not None or now < max(self.end(), self.start + M["hop_dur"]) + 0.05

    def paint(self, p, now, dpr):
        if now < self.start:
            return
        a = self.erase_alpha(now) * min(1.0, (now - self.start) / 0.1)
        if a <= 0:
            return
        dy, sx, sy = hop_pose((now - self.start) / M["hop_dur"])
        r = self.local
        p.save()
        p.setOpacity(a)
        c = self.rect.center()
        p.translate(c.x(), c.y() + dy)
        p.rotate(self.tilt)
        p.translate(0, r.bottom())
        p.scale(sx, sy)
        p.translate(0, -r.bottom())
        img, off = shadow_of(r, 4, 7.0, 105, dpr, dy=5)
        p.drawImage(off, img)
        body = QPainterPath()
        body.moveTo(r.topLeft())
        body.lineTo(r.topRight())
        body.lineTo(r.right(), r.bottom() - 16)
        body.lineTo(r.right() - 16, r.bottom())
        body.lineTo(r.bottomLeft())
        body.closeSubpath()
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, self.paper.lighter(104))
        g.setColorAt(1, self.paper.darker(104))
        p.fillPath(body, QBrush(g))
        fold = QPainterPath()
        fold.moveTo(r.right(), r.bottom() - 16)
        fold.lineTo(r.right() - 16, r.bottom() - 16)
        fold.lineTo(r.right() - 16, r.bottom())
        fold.closeSubpath()
        p.fillPath(fold, self.paper.darker(118))
        p.setPen(QPen(QColor(0, 0, 0, 22), 1))
        p.drawPath(body)
        # text, revealed as it is written
        f = self.progress(now)
        n = int(round(len(self.text) * f))
        if n:
            p.setFont(self.font)
            p.setPen(QColor(28, 30, 52, 235))
            p.drawText(r.adjusted(15, 22, -15, -10), Qt.TextWordWrap, self.text[:n])
        # star pin
        p.translate(0, r.top() + 2)
        draw_star(p, qc(brand.STARLIGHT), scale=0.8, glow=0.9, glint=0.3)
        p.restore()


class PhotoMark(Mark):
    """A real photo (merope/photos.py): the picture in a rounded night card, a caption and its credit underneath;
    it rises and fades in, like a card being laid down. The photo keeps its aspect inside the box it is given."""

    PAD, CORNER, CAP_H = 8.0, 14.0, 40.0

    def __init__(self, rect: QRectF, path, caption, credit, start):
        super().__init__(start, 0.45)
        self.img = QImage(str(path or ""))
        self.caption = str(caption or "")[:80]
        self.credit = str(credit or "")[:140]
        if not self.img.isNull():
            iw = max(40.0, rect.width() - 2 * self.PAD)
            ih = iw * self.img.height() / max(1, self.img.width())
            ih = min(ih, max(60.0, rect.height() - 2 * self.PAD - self.CAP_H))
            iw = min(iw, ih * self.img.width() / max(1, self.img.height()))
            rect = QRectF(rect.x(), rect.y(), iw + 2 * self.PAD, ih + 2 * self.PAD + self.CAP_H)
            self.scaled = self.img.scaled(int(iw * 2), int(ih * 2), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        else:
            self.scaled = None
        self.rect = rect
        self.local = QRectF(0, 0, rect.width(), rect.height())

    def bounds(self):
        return self.rect.adjusted(-24, -24, 24, 34)

    def paint(self, p, now, dpr):
        if now < self.start or self.scaled is None:
            return
        k = min(1.0, (now - self.start) / self.dur)
        a = self.erase_alpha(now) * EASE_OUT(k)
        if a <= 0:
            return
        r = self.local
        p.save()
        p.setOpacity(a)
        p.translate(self.rect.x(), self.rect.y() + 10.0 * (1.0 - EASE_OUT(k)))
        img, off = shadow_of(r, self.CORNER, 9.0, 120, dpr, dy=6)
        p.drawImage(off, img)
        card = QPainterPath()
        card.addRoundedRect(r, self.CORNER, self.CORNER)
        p.fillPath(card, QColor(17, 17, 19, 242))
        p.setPen(QPen(QColor(255, 255, 255, 20), 1))
        p.drawPath(card)
        pic = QRectF(self.PAD, self.PAD, r.width() - 2 * self.PAD, r.height() - 2 * self.PAD - self.CAP_H)
        clip = QPainterPath()
        clip.addRoundedRect(pic, self.CORNER - 4, self.CORNER - 4)
        p.save()
        p.setClipPath(clip)
        p.drawImage(pic, self.scaled)
        p.restore()
        p.setPen(QColor(236, 236, 239))
        p.setFont(ui_font(13, QFont.DemiBold))
        fm = QFontMetricsF(p.font())
        cap = QRectF(self.PAD + 2, pic.bottom() + 5, pic.width() - 4, 18)
        p.drawText(cap, Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(self.caption, Qt.ElideRight, cap.width()))
        p.setPen(QColor(144, 147, 160))
        p.setFont(ui_font(10))
        fm = QFontMetricsF(p.font())
        cr = QRectF(self.PAD + 2, cap.bottom(), pic.width() - 4, 15)
        p.drawText(cr, Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(self.credit, Qt.ElideRight, cr.width()))
        p.restore()


class PaperMark(Mark):
    """Merope's paper (merope/fx_paper.py): written notes, steps and formulas on a dark card that stays. It writes in
    across its line, scrolls when long, drags, pins, copies, saves as a note and closes; it hides while the window
    it was drawn over (owner, merope/fx_owner.py) is minimised or covered and follows that window when it moves."""

    FADE_S = 0.18

    def __init__(self, at: QPointF, spec: dict, start, color, width, max_h, area: QRectF):
        self.paper = fx_paper.Paper(spec, width, max_h, QColor(color).name())
        self.pid = str(spec.get("id") or "")[:40]
        super().__init__(start, self._dur(self.paper.chars))
        self.c0 = 0                      # characters already written before this (an update keeps them)
        self.color = QColor(color)
        w, h = self.paper.w, self.paper.h
        x = min(max(at.x(), area.left() + 12), area.right() - w - 12)
        y = min(max(at.y(), area.top() + 12), area.bottom() - h - 12)
        self.rect = QRectF(x, y, w, h)
        self.user_pinned = False
        self.owner = None                # fx_owner token of the window it belongs to (None: it stays on screen)
        self.owner_rect = None
        self.owner_hidden, self.vis_t = False, -10.0

    @staticmethod
    def _dur(chars):
        return min(max(0.5 + 0.018 * chars, 0.7), 6.0)

    def update(self, spec: dict, now):
        """A later mark with the same id: new or longer text (written on from where it was), maybe a new title."""
        old = self.paper
        new = fx_paper.Paper({**spec, "title": spec.get("title") or old.title}, old.w, old.max_h, old.accent.name())
        new.pinned, new.scroll, new.user_scrolled = old.pinned, old.scroll, old.user_scrolled
        self.c0 = min(int(old.chars * self.written(now)), new.chars)
        self.paper = new
        self.start, self.dur = now, self._dur(max(new.chars - self.c0, 1))
        self.rect.setHeight(new.h)

    def written(self, now):
        """Share of the text shown at now (0..1)."""
        k = min(1.0, max(0.0, self.raw(now)))
        return (self.c0 + (self.paper.chars - self.c0) * k) / self.paper.chars

    def set_owner_hidden(self, hidden: bool, now):
        if hidden != self.owner_hidden:
            self.owner_hidden, self.vis_t = hidden, now
            return True
        return False

    def vis_alpha(self, now):
        k = min(1.0, max(0.0, (now - self.vis_t) / self.FADE_S))
        return 1.0 - k if self.owner_hidden else k if self.vis_t > 0 else 1.0

    def hit_part(self, q: QPointF):
        if self.owner_hidden:
            return None
        return self.paper.hit(q - self.rect.topLeft())

    def animating(self, now):
        return self.erase_at is not None or now < self.end() + 0.05 or self.paper.flashing(now) or \
            now - self.vis_t < self.FADE_S + 0.05

    def bounds(self):
        return self.rect.adjusted(-24, -24, 24, 34)

    def paint(self, p, now, dpr):
        if now < self.start - 1e-6 and not self.c0:
            return
        k = min(1.0, max(0.0, (now - self.start) / 0.3)) if not self.c0 else 1.0
        a = self.erase_alpha(now) * EASE_OUT(k) * self.vis_alpha(now)
        if a <= 0:
            return
        f = self.written(now)
        self.paper.follow_writing(f)
        r = QRectF(0, 0, self.rect.width(), self.rect.height())
        p.save()
        p.setOpacity(a)
        p.translate(self.rect.x(), self.rect.y() + 8.0 * (1.0 - EASE_OUT(k)))
        img, off = shadow_of(r, fx_paper.RADIUS, 10.0, 125, dpr, dy=6)
        p.drawImage(off, img)
        self.paper.paint(p, f, now)
        p.restore()


class ChartMark(Mark):
    """bar or line chart on a night panel, drawn progressively; the best value shines gold."""

    def __init__(self, rect: QRectF, kind, labels, values, title, start, color, rng):
        vals = []
        for v in list(values or [])[:16]:
            try:
                vals.append(float(v))
            except (TypeError, ValueError):
                vals.append(0.0)
        self.values = vals or [0.0]
        self.labels = [str(s)[:14] for s in (labels or [])][:len(self.values)]
        self.labels += [""] * (len(self.values) - len(self.labels))
        self.kind = "line" if str(kind).lower() == "line" else "bar"
        self.title = str(title or "")[:60]
        super().__init__(start, min(0.55 + 0.11 * len(self.values), 1.8))
        w, h = max(rect.width(), 240.0), max(rect.height(), 160.0)
        self.rect = QRectF(rect.left(), rect.top(), w, h)
        self.local = QRectF(0, 0, w, h)
        self.color = color
        self.sky = [(rng.uniform(0.03, 0.97), rng.uniform(0.05, 0.95), rng.uniform(0.35, 0.7), rng.uniform(0, 6.3))
                    for _ in range(14)]
        self.f_title = ui_font(13, QFont.DemiBold)
        self.f_small = ui_font(11)

    @staticmethod
    def _fmt(v):
        a = abs(v)
        if a >= 1e9:
            return f"{v / 1e9:.1f}B"
        if a >= 1e6:
            return f"{v / 1e6:.1f}M"
        if a >= 1e4:
            return f"{v / 1e3:.0f}k"
        if a >= 1000:
            return f"{v / 1e3:.1f}k"
        return f"{v:.0f}" if a >= 10 or v == int(v) else f"{v:.2f}".rstrip("0").rstrip(".")

    def paint(self, p, now, dpr):
        if now < self.start:
            return
        alpha = self.erase_alpha(now) * min(1.0, (now - self.start) / 0.18)
        if alpha <= 0:
            return
        t = now - self.start
        r = self.local
        p.save()
        p.translate(self.rect.topLeft())
        p.setOpacity(alpha)
        img, off = shadow_of(r, 14, 9.0, 120, dpr, dy=6)
        p.drawImage(off, img)
        panel = QPainterPath()
        panel.addRoundedRect(r, 14, 14)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, qc(brand.INDIGO, 0.95))
        g.setColorAt(1, qc(brand.NIGHT, 0.95))
        p.fillPath(panel, QBrush(g))
        p.save()
        p.setClipPath(panel)
        neb = QRadialGradient(QPointF(r.width() * 0.85, r.height() * 0.1), r.width() * 0.6)
        neb.setColorAt(0, qc(brand.NEBULA_VIOLET, 0.18))
        neb.setColorAt(1, qc(brand.NEBULA_VIOLET, 0))
        p.fillRect(r, neb)
        for u, v, rad, ph in self.sky:
            draw_pinpoint(p, u * r.width(), v * r.height(), rad, qc(brand.STARLIGHT), 0.25 + 0.2 * math.sin(ph + t))
        p.restore()
        p.setPen(QPen(qc(brand.STARLIGHT, 0.35), 1))
        p.drawPath(panel)
        # title
        top = 16.0
        if self.title:
            p.save()
            p.translate(20, 24)
            draw_star(p, qc(self.color), scale=0.55, glow=0.6)
            p.restore()
            p.setFont(self.f_title)
            p.setPen(qc(brand.STAR_CORE))
            fm = QFontMetricsF(self.f_title)
            p.drawText(QPointF(32, 24 + fm.ascent() / 2 - 1), fm.elidedText(self.title, Qt.ElideRight, r.width() - 48))
            top = 42.0
        plot = QRectF(44, top + 8, r.width() - 60, r.height() - top - 8 - 30)
        vmax = max(max(self.values), 0.0)
        vmin = min(min(self.values), 0.0)
        span = (vmax - vmin) or 1.0
        y_of = lambda v: plot.bottom() - (v - vmin) / span * plot.height()  # noqa: E731
        p.setFont(self.f_small)
        fs = QFontMetricsF(self.f_small)
        for k in range(3):  # grid + value axis
            v = vmin + span * k / 2
            y = y_of(v)
            p.setPen(QPen(qc(brand.MIST, 0.12 if k else 0.3), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(qc(brand.MIST, 0.7))
            s = self._fmt(v)
            p.drawText(QPointF(plot.left() - 8 - fs.horizontalAdvance(s), y + fs.ascent() / 2 - 1), s)
        n = len(self.values)
        slot = plot.width() / n
        best = max(range(n), key=lambda i: self.values[i])
        for i, lab in enumerate(self.labels):  # category labels
            if lab:
                p.setPen(qc(brand.MIST, 0.85))
                el = fs.elidedText(lab, Qt.ElideRight, slot - 4)
                p.drawText(QPointF(plot.left() + slot * (i + 0.5) - fs.horizontalAdvance(el) / 2,
                                   plot.bottom() + 6 + fs.ascent()), el)
        col = qc(self.color)
        gold = qc(brand.GOLD)
        if self.kind == "bar":
            bw = min(slot * 0.58, 46)
            for i, v in enumerate(self.values):
                u = (t - 0.12 - i * 0.09) / 0.5
                if u <= 0:
                    continue
                k = back_out(u, 1.4)
                y0, y1 = y_of(0), y_of(v)
                ytop = y0 + (y1 - y0) * k
                x = plot.left() + slot * (i + 0.5) - bw / 2
                bar = QRectF(x, min(y0, ytop), bw, max(1.0, abs(ytop - y0)))
                c = gold if i == best else col
                bg = QLinearGradient(bar.topLeft(), bar.bottomLeft())
                bg.setColorAt(0, c)
                bg.setColorAt(1, qc(brand.NEBULA_VIOLET, 0.55))
                path = QPainterPath()
                path.addRoundedRect(bar, min(6, bw / 3), min(6, bw / 3))
                p.fillPath(path, QBrush(bg))
                if u >= 1:
                    draw_pinpoint(p, x + bw / 2, ytop, 1.4, c, 1.0, cross=(i == best))
                    a = min(1.0, (u - 1) * 3)
                    p.setPen(qc(brand.STAR_CORE, a))
                    s = self._fmt(v)
                    p.drawText(QPointF(x + bw / 2 - fs.horizontalAdvance(s) / 2, ytop - 8), s)
        else:
            pts = [QPointF(plot.left() + slot * (i + 0.5), y_of(v)) for i, v in enumerate(self.values)]
            f = PEN_EASE(min(1.0, max(0.0, (t - 0.1) / max(self.dur - 0.1, 0.1))))
            reach = plot.left() + (plot.right() - plot.left()) * f
            line = QPainterPath(pts[0])
            for q in pts[1:]:
                line.lineTo(q)
            area = QPainterPath(line)
            area.lineTo(pts[-1].x(), plot.bottom())
            area.lineTo(pts[0].x(), plot.bottom())
            area.closeSubpath()
            p.save()
            p.setClipRect(QRectF(plot.left() - 10, plot.top() - 20, reach - plot.left() + 10, plot.height() + 30))
            ag = QLinearGradient(QPointF(0, plot.top()), QPointF(0, plot.bottom()))
            ag.setColorAt(0, qc(brand.NEBULA_CYAN, 0.28))
            ag.setColorAt(1, qc(brand.NEBULA_CYAN, 0))
            p.fillPath(area, QBrush(ag))
            p.setPen(QPen(qc(self.color, 0.35), 7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(line)
            core_line(p, line, col, 2.6)
            p.restore()
            for i, q in enumerate(pts):
                if q.x() <= reach + 0.5:
                    c = gold if i == best else col
                    p.save()
                    p.translate(q)
                    draw_star(p, c, scale=0.5 if i != best else 0.75, glow=0.8)
                    p.restore()
                    p.setPen(qc(brand.STAR_CORE, 0.9))
                    s = self._fmt(self.values[i])
                    p.drawText(QPointF(q.x() - fs.horizontalAdvance(s) / 2, q.y() - 10), s)
        p.restore()


ORBIT_DEG_PER_DIP = 0.45   # dragging a figure: degrees of yaw / pitch per DIP of pointer travel
ZOOM_STEP = 1.12           # one wheel notch zooms a figure by this much
FLING_MIN = 60.0           # DIP/s: a release faster than this keeps the figure turning (inertia)
FLING_MAX = 2400.0         # DIP/s cap
FLING_STOP = 10.0          # DIP/s: the coast ends below this
FLING_FRICTION = 3.2       # 1/s: exponential slow-down of the coast
FLING_WINDOW = 0.09        # s of pointer samples before the release that set the fling speed

try:
    GPU_FIG_FPS = max(10.0, min(120.0, float(os.environ.get("MEROPE_3D_FPS", "60"))))
except ValueError:
    GPU_FIG_FPS = 60.0


class FigureMark(Mark):
    """A 3D figure (merope/fx3d.py): parts grow in across the spoken line (by `beat`) with a hop and a puff of
    stardust, the model turns slowly, labels sit outside it on leader capsules (night pills in the studio look,
    small paper flags in the illustrated one). Rendered into a cached image at most 30 times a second (less when a
    frame costs more than the 8 ms budget), and not at all once nothing moves. A later mark with the same `id`
    extends it (more parts, a new view, glides, labels) instead of drawing a second figure."""

    def __init__(self, rect: QRectF, spec: dict, start, color, dust: Dust, line=None):
        self.fig = fx3d.Figure(spec, default_color=QColor(color).name(), line=line)
        super().__init__(start, self.fig.duration)
        self.rect, self.color, self.dust = rect, QColor(color), dust
        self.img, self.img_t, self.img_dpr = None, -1.0, 0.0
        self.landed = set()
        self.font = ui_font(12, QFont.DemiBold)
        self.f_title = ui_font(13, QFont.DemiBold)
        self.f_flag = ui_font(13, QFont.DemiBold)
        self.render_ms = 0.0
        self.dirty = False
        self.fling_v = [0.0, 0.0]   # DIP/s the figure still turns at after a flick (decays: coast)

    def extend(self, spec: dict, now, line=None):
        self.fig.extend(spec, now - self.start, line=line)
        self.dur = self.fig.duration
        self.dirty = True

    # ---- the user's hands on it (Canvas hit test: hovered, the figure takes the mouse) -------------------------
    def title_rect(self):
        if not self.fig.title:
            return QRectF()
        fm = QFontMetricsF(self.f_title)
        w, h = min(fm.horizontalAdvance(self.fig.title) + 44, self.rect.width()), fm.height() + 12
        return QRectF(self.rect.center().x() - w / 2, self.rect.top() + 4, w, h)

    def orbit(self, dx, dy, now=None):
        """Drag by (dx, dy) DIP: turn about the vertical (yaw) and tip (pitch); the slow auto-turn stops."""
        self.fig.orbit(dx * ORBIT_DEG_PER_DIP, dy * ORBIT_DEG_PER_DIP, (now or time.perf_counter()) - self.start)
        self.dirty = True

    def zoom(self, notches, now=None):
        self.fig.zoom_by(ZOOM_STEP ** notches, (now or time.perf_counter()) - self.start)
        self.dirty = True

    def zoom_factor(self, k, now=None):
        """Pinch: zoom by the factor k (1.1 = 10 % closer)."""
        if k > 0:
            self.fig.zoom_by(float(k), (now or time.perf_counter()) - self.start)
            self.dirty = True

    def reset_view(self, now=None):
        self.fling_v = [0.0, 0.0]
        self.fig.reset_view((now or time.perf_counter()) - self.start)
        self.dirty = True

    def fling(self, vx, vy):
        """Let go while moving: keep turning at (vx, vy) DIP/s, slowing down (coast); a slow release just stops."""
        sp = math.hypot(vx, vy)
        if sp < FLING_MIN:
            self.fling_v = [0.0, 0.0]
            return False
        k = min(1.0, FLING_MAX / sp)
        self.fling_v = [vx * k, vy * k]
        return True

    def coasting(self):
        return self.fling_v[0] != 0.0 or self.fling_v[1] != 0.0

    def coast(self, dt, now=None):
        """One frame of inertia: turn by v*dt, then slow down; stops below FLING_STOP."""
        if not self.coasting() or dt <= 0:
            return False
        vx, vy = self.fling_v
        self.orbit(vx * dt, vy * dt, now)
        d = math.exp(-FLING_FRICTION * dt)
        vx, vy = vx * d, vy * d
        self.fling_v = [vx, vy] if math.hypot(vx, vy) >= FLING_STOP else [0.0, 0.0]
        return True

    def pick(self, pt):
        """The labelled part at pt (canvas DIP, unshifted), or None: its label pill, else the nearest labelled part."""
        return fx3d.pick_label(getattr(self, "label_hits", []), getattr(self, "part_hits", []), pt)

    def animating(self, now):
        return self.erase_at is not None or now < self.end() + 0.3 or self.fig.moving(now - self.start) or \
            self.coasting()

    def bounds(self):
        fm = QFontMetricsF(self.font)
        texts = [t for _, t in self.fig.labels()] + [lab["text"] for lab in self.fig.free_labels]
        lw = max([fm.horizontalAdvance(t) for t in texts] + [0]) + 48
        return self.rect.adjusted(-lw, -40, lw, 30)

    def _render(self, t, dpr):
        w, h = self.rect.width(), self.rect.height()
        W, H = max(2, int(math.ceil(w * dpr))), max(2, int(math.ceil(h * dpr)))
        if self.img is None or self.img.width() != W or self.img.height() != H:
            self.img = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
            self.img.setDevicePixelRatio(dpr)
        self.img.fill(0)
        t0 = time.perf_counter()
        q = QPainter(self.img)
        self.fig.render(q, w, h, t)
        q.end()
        self.render_ms = 0.7 * self.render_ms + 0.3 * (time.perf_counter() - t0) * 1000
        self.img_t, self.img_dpr = t, dpr
        self.dirty = False

    def paint(self, p, now, dpr):
        t = now - self.start
        if t < 0:
            return
        a = self.erase_alpha(now) * min(1.0, t / 0.2)
        if a <= 0:
            return
        moving = self.fig.moving(t)
        # frame interval: 1/30 s, stretched when a frame costs more than the budget (keeps the CPU share bounded)
        fps = GPU_FIG_FPS if self.fig.gpu else fx3d.FPS   # a GPU frame costs ~1 ms (MEROPE_3D_FPS to change)
        interval = max(1 / fps, (1 / fps) * self.render_ms / fx3d.BUDGET_MS)
        if self.img is None or dpr != self.img_dpr or self.dirty or (moving and t - self.img_t >= interval) or \
                (not moving and self.img_t < self.fig.duration):
            self._render(t, dpr)
        fr = self.fig.last or {}
        p.save()
        p.setOpacity(a)
        if self.erase_at is not None:  # erase: a small shrink while fading
            k = 1 - 0.06 * EASE_OUT((now - self.erase_at) / 0.4)
            c = self.rect.center()
            p.translate(c)
            p.scale(k, k)
            p.translate(-c)
        # an invisible (alpha 1/255) plate over the bounds: when the canvas takes the mouse over the figure, gaps
        # between its parts take it too (a layered window passes clicks through fully transparent pixels)
        p.fillRect(self.rect, QColor(0, 0, 0, 1))
        p.drawImage(self.rect.topLeft(), self.img)
        anchors = fr.get("anchors") or []
        ext = fr.get("ext") or []
        self.part_hits = [(text, (self.rect.left() + anchors[part.i][0], self.rect.top() + anchors[part.i][1]),
                           float(ext[part.i]) if part.i < len(ext) else 0.0)
                          for part, text in self.fig.labels() if part.i < len(anchors) and anchors[part.i]]
        # named parts and a real model's named nodes (or Merope's "parts" for it): clickable without a label
        self.part_hits += [(text, (self.rect.left() + x, self.rect.top() + y), r)
                           for text, (x, y), r in fr.get("picks") or []]
        # stardust as each part lands
        for part in self.fig.parts:
            if part.i not in self.landed and self.fig.grow(part.i, t) >= 0.72 and part.i < len(anchors) \
                    and anchors[part.i] and part.copy_of is None and part.kind != "group":
                self.landed.add(part.i)
                ax, ay = anchors[part.i]
                if self.erase_at is None:
                    self.dust.puff(self.rect.left() + ax, self.rect.top() + ay, n=6)
        self._title(p, t)
        self._labels(p, t, anchors, fr)
        self._readout(p, t)
        p.restore()

    def _title(self, p, t):
        if not self.fig.title:
            return
        a = min(1.0, max(0.0, (t - 0.15) / 0.3))
        fm = QFontMetricsF(self.f_title)
        text = fm.elidedText(self.fig.title, Qt.ElideRight, max(80.0, self.rect.width() - 40))
        if self.fig.style == "illustrated":   # sketch look: a handwritten title on a slip of paper
            hf = fx_board.hand(24)
            hfm = QFontMetricsF(hf)
            text = hfm.elidedText(self.fig.title, Qt.ElideRight, max(80.0, self.rect.width() - 40))
            w, h = hfm.horizontalAdvance(text) + 30, hfm.height() + 8
            r = QRectF(self.rect.center().x() - w / 2, self.rect.top() + 4, w, h)
            p.save()
            p.setOpacity(p.opacity() * a)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 40))
            p.drawRoundedRect(r.translated(0, 2), 6, 6)
            p.setBrush(QColor("#FBF7EC"))
            p.setPen(QPen(QColor(28, 30, 56, 120), 1.2))
            p.drawRoundedRect(r, 6, 6)
            p.setFont(hf)
            p.setPen(QColor("#1C1E2C"))
            p.drawText(r, Qt.AlignCenter, text)
            p.restore()
            return
        w, h = fm.horizontalAdvance(text) + 44, fm.height() + 12
        r = QRectF(self.rect.center().x() - w / 2, self.rect.top() + 4, w, h)
        _night_pill(p, r, self.color, a)
        p.save()
        p.translate(r.left() + 15, r.center().y())
        draw_star(p, self.color, scale=0.5, glow=0.5, alpha=a)
        p.restore()
        p.setFont(self.f_title)
        p.setPen(qc(brand.STAR_CORE, a))
        p.drawText(r.adjusted(26, 0, -10, 0), Qt.AlignCenter, text)

    def _readout(self, p, t):
        ro = self.fig.readout
        if not ro:
            return
        a = min(1.0, max(0.0, (t - 0.5) / 0.4))
        fm = QFontMetricsF(self.font)
        keys = list(ro)
        kw = max(fm.horizontalAdvance(k) for k in keys)
        w = kw + max(fm.horizontalAdvance(str(ro[k])) for k in keys) + 32
        h = len(keys) * (fm.height() + 2) + 12
        r = QRectF(self.rect.left() + 8, self.rect.bottom() - h - 6, w, h)
        path = QPainterPath()
        path.addRoundedRect(r, 9, 9)
        p.fillPath(path, qc(brand.INDIGO, 0.92 * a))
        p.setPen(QPen(qc(self.color, 0.55 * a), 1))
        p.drawPath(path)
        p.setFont(self.font)
        for i, k in enumerate(keys):
            y = r.top() + 6 + i * (fm.height() + 2)
            p.setPen(qc(brand.MIST, a))
            p.drawText(QRectF(r.left() + 12, y, kw, fm.height()), Qt.AlignLeft | Qt.AlignVCenter, k)
            p.setPen(qc(brand.STAR_CORE, a))
            p.drawText(QRectF(r.left() + 20 + kw, y, w, fm.height()), Qt.AlignLeft | Qt.AlignVCenter, str(ro[k]))

    def _labels(self, p, t, anchors, fr):
        if "cx" not in fr:
            return
        items = []   # (text, (x, y) on screen, alpha, part's own screen radius, side)
        ox, oy = self.rect.left(), self.rect.top()
        ext = fr.get("ext") or []
        for part, text in self.fig.labels():
            if part.i < len(anchors) and anchors[part.i]:
                u = self.fig.grow(part.i, t)
                side = part.params.get("side")
                items.append((text, (ox + anchors[part.i][0], oy + anchors[part.i][1]),
                              min(1.0, max(0.0, (u - 0.75) / 0.25)), ext[part.i] if part.i < len(ext) else 0.0,
                              side if side in ("left", "right") else None))
        for lab, pt in zip(self.fig.free_labels, fr.get("free") or []):
            if pt is not None:
                items.append((lab["text"], (ox + pt[0], oy + pt[1]), min(1.0, max(0.0, (t - lab["appear"]) / 0.3)),
                              4.0, lab["side"]))
        if not items:
            return
        flag = self.fig.labels_style == "flag"
        fm = QFontMetricsF(self.f_flag if flag else self.font)
        sizes = [(fm.horizontalAdvance(x[0]) + (24 if flag else 22), fm.height() + (10 if flag else 8)) for x in items]
        center = (ox + fr["cx"], oy + fr["cy"])
        avoid = []
        if self.fig.title:
            ft = QFontMetricsF(self.f_title)
            tw = ft.horizontalAdvance(self.fig.title) + 44
            avoid.append(QRectF(self.rect.center().x() - tw / 2, self.rect.top() + 4, tw, ft.height() + 12))
        rects = fx3d.label_layout(center, fr["fit"] * 1.04, [x[1] for x in items], sizes, exts=[x[3] for x in items],
                                  sides=[x[4] for x in items], avoid=avoid, bounds=self.bounds())
        p.setFont(self.f_flag if flag else self.font)
        self.label_hits = [(x[0], QRectF(r)) for x, r in zip(items, rects) if x[2] > 0]
        for (text, (ax, ay), a, _, _), r in zip(items, rects):
            if a <= 0:
                continue
            ex = r.left() if r.center().x() > ax else r.right()
            ey = min(max(ay, r.top() + 4), r.bottom() - 4)
            if flag:
                _leader_capsule(p, ax, ay, ex, ey, a)
                _paper_flag(p, r, text, a, right=r.center().x() > ax)
                continue
            # leader: a pinpoint on the part, a thin starlit line (with a night under-line) to the pill
            p.setPen(QPen(QColor(9, 12, 36, int(150 * a)), 3.2, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(ax, ay), QPointF(ex, ey))
            p.setPen(QPen(qc(self.color, 0.95 * a), 1.3, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(ax, ay), QPointF(ex, ey))
            draw_pinpoint(p, ax, ay, 1.6, self.color, a)
            _night_pill(p, r, self.color, a)
            p.setPen(qc(brand.STAR_CORE, a))
            p.drawText(r, Qt.AlignCenter, text)


PAPER = "#F5ECD8"   # parchment (BRAND.md paper)


def _leader_capsule(p, ax, ay, ex, ey, a):
    """An ink leader as a capsule (round-ended, with a paper halo) and a dot on the part."""
    p.setPen(QPen(qc(PAPER, 0.75 * a), 5.0, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(ax, ay), QPointF(ex, ey))
    p.setPen(QPen(qc(brand.INK, 0.9 * a), 2.0, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(ax, ay), QPointF(ex, ey))
    p.setPen(QPen(qc(PAPER, 0.9 * a), 1.6))
    p.setBrush(qc(brand.INK, a))
    p.drawEllipse(QPointF(ax, ay), 3.4, 3.4)


def _paper_flag(p, r: QRectF, text, a, right=True):
    """A small paper flag: a parchment sheet with a soft shadow and a notched tail away from its leader."""
    path = QPainterPath()
    n = 7.0
    if right:   # the leader comes in on the left: the notched tail is on the right
        path.moveTo(r.left() + 3, r.top())
        path.lineTo(r.right() + n, r.top())
        path.lineTo(r.right(), r.center().y())
        path.lineTo(r.right() + n, r.bottom())
        path.lineTo(r.left() + 3, r.bottom())
        path.quadTo(r.left(), r.bottom(), r.left(), r.bottom() - 3)
        path.lineTo(r.left(), r.top() + 3)
        path.quadTo(r.left(), r.top(), r.left() + 3, r.top())
    else:
        path.moveTo(r.right() - 3, r.top())
        path.lineTo(r.left() - n, r.top())
        path.lineTo(r.left(), r.center().y())
        path.lineTo(r.left() - n, r.bottom())
        path.lineTo(r.right() - 3, r.bottom())
        path.quadTo(r.right(), r.bottom(), r.right(), r.bottom() - 3)
        path.lineTo(r.right(), r.top() + 3)
        path.quadTo(r.right(), r.top(), r.right() - 3, r.top())
    path.closeSubpath()
    p.save()
    p.translate(1.5, 2.5)
    p.fillPath(path, QColor(9, 12, 36, int(60 * a)))
    p.restore()
    p.fillPath(path, qc(PAPER, 0.97 * a))
    p.setPen(QPen(qc(brand.INK, 0.35 * a), 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.setPen(qc(brand.INK, a))
    p.drawText(r, Qt.AlignCenter, text)


def _night_pill(p, r: QRectF, edge: QColor, alpha):
    """A small night pill (labels, titles): indigo gradient, starlit hairline edge."""
    path = QPainterPath()
    path.addRoundedRect(r, r.height() / 2, r.height() / 2)
    g = QLinearGradient(r.topLeft(), r.bottomLeft())
    g.setColorAt(0, qc(brand.INDIGO_2, 0.96 * alpha))
    g.setColorAt(1, qc(brand.INDIGO, 0.96 * alpha))
    p.fillPath(path, QBrush(g))
    p.setPen(QPen(qc(edge, 0.6 * alpha), 1))
    p.drawPath(path)


# ---------------------------------------------------------------------------------------------- target colours
TARGET_PALETTE = [None, brand.NEBULA_CYAN, "#FF8FB3", "#7BE0B5", "#B9A6FF"]  # None = the user's overlay colour


class TargetColors:
    """One colour per pointed-at target in a turn (overlay.multi_color): the user's colour first, then cyan,
    rose, mint, light violet. Gold is kept for the one mark flagged "important". Marks that land on (or point
    into) an earlier target of the turn share its colour; an explicit mark "color" always wins."""
    NEAR = 56.0

    def __init__(self):
        self.targets: list = []   # [(QRectF zone, hex)]
        self.n = 0
        self.gold_used = False

    def reset(self):
        self.targets, self.n, self.gold_used = [], 0, False

    def pick(self, zone: QRectF, point, primary: str, explicit=None, important=False, enabled=True,
             near=None) -> str:
        near = self.NEAR if near is None else near
        if explicit:
            c = QColor(str(explicit))
            if c.isValid():
                self.targets.append((QRectF(zone), c.name()))
                return c.name()
        if not enabled:
            return primary
        px, py = point
        for z, col in reversed(self.targets):
            if z.adjusted(-near, -near, near, near).contains(QPointF(px, py)):
                return col
        if important and not self.gold_used:
            self.gold_used = True
            col = brand.GOLD
        else:
            col = TARGET_PALETTE[self.n % len(TARGET_PALETTE)] or primary
            self.n += 1
        self.targets.append((QRectF(zone), col))
        return col


def agent_star(p, color: QColor, scale):
    """A small solid sparkle in an agent's colour (with a soft halo and a white-hot centre), at the origin."""
    p.save()
    p.setPen(Qt.NoPen)
    halo = QRadialGradient(QPointF(0, 0), 11 * scale)
    halo.setColorAt(0, qc(color, 0.45))
    halo.setColorAt(1, qc(color, 0))
    p.setBrush(halo)
    p.drawEllipse(QPointF(0, 0), 11 * scale, 11 * scale)
    p.scale(scale, scale)
    p.setBrush(color)
    p.drawPath(brand.STAR)
    p.setBrush(QColor(255, 255, 255, 230))
    p.drawEllipse(QPointF(0, 0), 1.4, 1.4)
    p.restore()


def job_agent(agent):
    """The `agent` field of a job op ({key, name, color, role}) cleaned up, or None."""
    if not isinstance(agent, dict):
        return None
    c = QColor(str(agent.get("color") or ""))
    return {"key": str(agent.get("key") or ""), "name": str(agent.get("name") or "")[:24],
            "color": c.name() if c.isValid() else brand.STARLIGHT, "role": str(agent.get("role") or "")[:40]}


def clear_pill_wanted(marks, dock_open=False) -> bool:
    """The notch's Clear pill shows while anything drawn is still on screen (and the dock is closed)."""
    return not dock_open and any(m.erase_at is None for m in marks)


# ---- drawing retention (merope/retention.py decides; these only carry it out) ---------------------------------------
def retain_tag(new, m: dict):
    """Pieces of one mark remember its beat id and whether the user must keep it ("keep": true)."""
    for mk in new:
        mk.beat = str(m.get("beat") or "") or None
        mk.keep = m.get("keep") is True


def fade_beat(canvas, beat):
    """Op fade_beat: the usual erase fade for every piece of one beat (badges and keep:true pieces stay)."""
    if not beat:
        return 0
    ms = [m for m in canvas.marks if getattr(m, "beat", None) == str(beat) and not getattr(m, "keep", False)
          and getattr(m, "kind", "") != "num" and not getattr(m, "user_pinned", False)]
    return canvas._erase(ms, time.perf_counter(), f"beat {beat} faded (more than 3 beats live or the screen crowded)")


def clear_keep_badges(canvas):
    """Op clear_keep: a walkthrough's next step - every piece goes except the numbered badges and keep:true ones."""
    ms = [m for m in canvas.marks if getattr(m, "kind", "") != "num" and not getattr(m, "keep", False)
          and not getattr(m, "user_pinned", False)]
    return canvas._erase(ms, time.perf_counter(), "walkthrough: next step (badges kept)")


class ButtonWindow(QWidget):
    """A real clickable pill (the canvas is click-through). Night glass, starlit edge, gold when chosen."""
    PAD = 14

    def __init__(self, fx, gx, gy, text, action, value, start):
        super().__init__(None, overlay_window(False))
        self.fx, self.text, self.action, self.value = fx, text, action, value
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.font = ui_font(13, QFont.DemiBold)
        fm = QFontMetricsF(self.font)
        w, h = math.ceil(fm.horizontalAdvance(text) + 50), 36
        self.pill = QRectF(self.PAD, self.PAD, w, h)
        self.resize(int(w + 2 * self.PAD), int(h + 2 * self.PAD))
        self.move(int(round(gx - self.width() / 2)), int(round(gy - self.height() / 2)))
        self.start, self.press_t, self.erase_at, self.hover, self.chosen = start, None, None, False, False
        self.hover_v = 0.0
        self.done = False
        self.timer = frame_timer(self, self._frame, "button")
        delay = max(0, int((start - time.perf_counter()) * 1000))
        QTimer.singleShot(delay, self._appear)

    def _appear(self):
        if self.done or self.erase_at is not None:
            return
        self.start = time.perf_counter()
        self.show()
        native_setup(self, click_through=False)
        self.timer.start(16)

    def _animating(self, now):
        return (now - self.start < M["hop_dur"] + 0.1 or (self.press_t and now - self.press_t < 0.5)
                or self.erase_at is not None or abs(self.hover_v - (1.0 if self.hover else 0.0)) > 0.01
                or self.chosen)

    def _frame(self):
        now = time.perf_counter()
        self.hover_v += ((1.0 if self.hover else 0.0) - self.hover_v) * 0.25
        if self.erase_at is not None and now - self.erase_at > 0.3:
            self.done = True
            self.timer.stop()
            self.hide()
            self.deleteLater()
            return
        self.update()
        if not self._animating(now):
            self.timer.stop()

    def _kick(self):
        if not self.timer.isActive() and not self.done:
            self.timer.start(16)

    def erase(self):
        if self.erase_at is None:
            self.erase_at = time.perf_counter()
            if not self.isVisible():
                self.done = True
                self.deleteLater()
            else:
                self._kick()

    def enterEvent(self, _e):
        self.hover = True
        self._kick()

    def leaveEvent(self, _e):
        self.hover = False
        self._kick()

    def mousePressEvent(self, e):
        if self.erase_at is not None or not self.pill.adjusted(-4, -4, 4, 4).contains(e.position()):
            return
        self.press_t, self.chosen = time.perf_counter(), True
        c = self.mapToGlobal(self.pill.center().toPoint())
        self.fx.canvas.burst_global(c.x(), c.y(), n=34, palette="gold", ring=self.pill.height() / 2)
        emit({"event": "button", "action": self.action, "value": self.value})
        self._kick()

    def paintEvent(self, _):
        count_paint("ButtonWindow")
        now = time.perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        a = 1.0 if self.erase_at is None else max(0.0, 1 - (now - self.erase_at) / 0.3)
        u = (now - self.start) / M["hop_dur"]
        dy, sx, sy = hop_pose(u)
        grow = 0.55 + 0.45 * back_out(u * 1.4, 2.2) if u < 1 / 1.4 else 1.0
        press = 1 - 0.09 * math.sin(math.pi * min(1.0, (now - self.press_t) / 0.24)) if self.press_t else 1.0
        r = self.pill
        c = r.center()
        p.setOpacity(a * min(1.0, u * 4))
        p.translate(c.x(), c.y() + dy * 0.6)
        p.scale(sx * grow * press, sy * grow * press)
        p.translate(-c)
        edge = qc(brand.GOLD) if self.chosen else qc(self.fx.color)
        glow = QRadialGradient(c, r.width() / 2 + 12)
        glow.setColorAt(0, qc(edge, 0.30 + 0.15 * self.hover_v))
        glow.setColorAt(1, qc(edge, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawRoundedRect(r.adjusted(-self.PAD + 2, -self.PAD + 4, self.PAD - 2, self.PAD - 4), 24, 24)
        path = QPainterPath()
        path.addRoundedRect(r, r.height() / 2, r.height() / 2)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, qc(brand.INDIGO_2).lighter(int(100 + 25 * self.hover_v)))
        g.setColorAt(1, qc(brand.INDIGO))
        p.fillPath(path, QBrush(g))
        p.setPen(QPen(qc(edge, 0.65 + 0.35 * self.hover_v), 1.2))
        p.drawPath(path)
        p.save()
        p.translate(r.left() + 19, c.y())
        draw_star(p, edge, scale=0.62, glow=0.6 + 0.4 * self.hover_v,
                  glint=0.5 * self.hover_v + (0.6 if self.chosen else 0))
        p.restore()
        p.setFont(self.font)
        p.setPen(qc(brand.STAR_CORE))
        p.drawText(r.adjusted(32, 0, -12, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text)
        p.end()


class ButtonMark(Mark):
    interactive = True

    def __init__(self, win: ButtonWindow, start):
        super().__init__(start, M["hop_dur"])
        self.win = win
        self.born = start

    def box(self):
        return getattr(self, "local_box", None)  # set by the canvas (the window lives in global coordinates)

    def animating(self, now):
        return False  # the button window animates itself

    def paint(self, p, now, dpr):
        pass

    def gone(self, now):
        if self.erase_at is None and now - self.born > 90:  # unanswered buttons time out
            self.erase_at = now
            self.win.erase()
        return self.erase_at is not None and self.win.done


# ---------------------------------------------------------------------------------------------- highlighter
def catmull_rom(pts, step):
    """Centripetal Catmull-Rom through pts [(x, y, t), ...], resampled every `step` DIP."""
    if len(pts) < 3:
        return list(pts)
    P = [pts[0]] + list(pts) + [pts[-1]]
    out = []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        d = math.dist(p1[:2], p2[:2])
        n = max(1, int(d / step))
        t0 = 0.0
        t1 = t0 + max(math.dist(p0[:2], p1[:2]) ** 0.5, 1e-3)
        t2 = t1 + max(d ** 0.5, 1e-3)
        t3 = t2 + max(math.dist(p2[:2], p3[:2]) ** 0.5, 1e-3)
        for k in range(n):
            t = t1 + (t2 - t1) * k / n
            xy = []
            for j in (0, 1):
                a1 = ((t1 - t) * p0[j] + (t - t0) * p1[j]) / (t1 - t0)
                a2 = ((t2 - t) * p1[j] + (t - t1) * p2[j]) / (t2 - t1)
                a3 = ((t3 - t) * p2[j] + (t - t2) * p3[j]) / (t3 - t2)
                b1 = ((t2 - t) * a1 + (t - t0) * a2) / (t2 - t0)
                b2 = ((t3 - t) * a2 + (t - t1) * a3) / (t3 - t1)
                xy.append(((t2 - t) * b1 + (t - t1) * b2) / (t2 - t1))
            out.append((xy[0], xy[1], p1[2] + (p2[2] - p1[2]) * k / n))
    out.append(pts[-1])
    return out


class Highlighter:
    """While push-to-talk is held, moving the cursor leaves a fading gold highlighter trail (HeyClicky's
    HighlightLayer numbers). On release of push-to-talk the strokes go to the app in physical pixels."""

    def __init__(self, canvas):
        self.c = canvas
        self.ptt = False
        self.strokes: list = []   # finished strokes of this hold: [(gx, gy, t, px, py), ...]
        self.cur = None
        self.hold = None
        self.drawn: list = []     # strokes still fading on screen
        self.pending_sent = False
        self.timer = frame_timer(canvas, self._sample, "highlighter")
        self.timer.setTimerType(Qt.PreciseTimer)
        self.color = QColor(brand.HIGHLIGHTER)
        self.n = 0

    def set_ptt(self, down):
        if down and not self.c.fx.highlight:
            return  # Settings > Cursor > Screen highlight is off
        if down and not self.ptt:
            self.c.wake()
            self.ptt, self.strokes, self.cur, self.hold, self.pending_sent = True, [], None, None, False
            self.c.follow_cursor_screen()
            self.c.fx.stack_highlight(True)
            self.timer.start(int(round(K["hl_interval"] * 1000)))
        elif not down and self.ptt:
            self.ptt = False
            self.c.fx.stack_highlight(False)
            self.timer.stop()
            self._finish()
            self._emit()

    def _pt(self, x, y, now):
        px, py = to_physical(x, y)
        return (x, y, now, px, py)

    def _sample(self):
        now = time.perf_counter()
        x, y = cursor_pos()
        # HeyClicky-style: while the talk key is held, simply moving the cursor draws (no mouse button needed;
        # the stroke starts after 8 DIP of movement from where the hold began). The app underneath gets no drag.
        if self.ptt:
            if self.cur is None:
                if self.hold is None:
                    self.hold = (x, y)
                elif math.dist(self.hold, (x, y)) >= K["hl_activate"]:
                    self.cur = [self._pt(self.hold[0], self.hold[1], now), self._pt(x, y, now)]
                    self.drawn.append(self.cur)
                    if not self.pending_sent:
                        self.pending_sent = True
                        emit({"event": "highlight_pending"})
            elif math.dist(self.cur[-1][:2], (x, y)) >= K["hl_spacing"]:
                self.cur.append(self._pt(x, y, now))
                self.n += 1
                if self.n % 3 == 0:
                    lx, ly = self.c.from_global(x, y)
                    self.c.dust.sprinkle(lx, ly, palette="gold")
        else:
            self._finish()
            self.hold = None

    def _finish(self):
        if self.cur is not None and len(self.cur) >= 2:
            self.strokes.append(self.cur)
        self.cur = None

    def _emit(self):
        if not self.strokes:
            return
        out = [[[int(round(q[3])), int(round(q[4]))] for q in s] for s in self.strokes]
        xs = [q[0] for s in out for q in s]
        ys = [q[1] for s in out for q in s]
        emit({"event": "highlight", "strokes": out, "bbox": [min(xs), min(ys), max(xs), max(ys)]})
        self.strokes = []

    def alive(self, now):
        self.drawn = [s for s in self.drawn if s is self.cur or now - s[-1][2] < K["hl_fade"]]
        return bool(self.drawn)

    def bounds(self):
        r = QRectF()
        for s in self.drawn:
            xs = [q[0] for q in s]
            ys = [q[1] for q in s]
            gx, gy = self.c.from_global(min(xs), min(ys))
            r = r.united(QRectF(gx, gy, max(xs) - min(xs), max(ys) - min(ys)))
        return r.adjusted(-8, -8, 8, 8)

    def paint(self, p, now):
        if not self.drawn:
            return
        ox, oy = self.c.from_global(0, 0)
        for s in self.drawn:
            vis = [i for i, q in enumerate(s) if now - q[2] < K["hl_fade"]]
            if not vis:
                continue
            pts = [(q[0] + ox, q[1] + oy, q[2]) for q in s[max(0, vis[0] - 1):]]
            sm = catmull_rom(pts, K["hl_step"])
            # group runs of equal fade level into one path each (no doubled alpha inside a run)
            runs, cur, lvl = [], [], None
            for x, y, t in sm:
                lv = int(max(0.0, 1 - (now - t) / K["hl_fade"]) * 12)
                if lv != lvl and cur:
                    runs.append((lvl, cur + [(x, y)]))
                    cur = []
                lvl = lv
                cur.append((x, y))
            if cur:
                runs.append((lvl, cur))
            for lv, run in runs:
                if lv <= 0 or len(run) < 2:
                    continue
                path = QPainterPath(QPointF(*run[0]))
                for q in run[1:]:
                    path.lineTo(QPointF(*q))
                c = QColor(self.color)
                c.setAlphaF(K["hl_alpha"] * lv / 12)
                p.setPen(QPen(c, K["hl_width"], Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(path)


# ---------------------------------------------------------------------------------------------- canvas
def _wobble(rng):
    a1, a2, p1, p2 = rng.uniform(0.6, 1.4), rng.uniform(2.0, 3.4), rng.uniform(0, 6.3), rng.uniform(0, 6.3)
    return lambda u: math.sin(a1 * u * 6.283 + p1) * 0.6 + math.sin(a2 * u * 6.283 + p2) * 0.4


def ring_pts(cx, cy, r, rng):
    """A clean round ring drawn on by the pen: one smooth circle that closes on itself (the user asked for round,
    not irregular, borders; the old hand-ring wobbled and overshot its start).
    Clean style: poinky's pen loop: a slightly wide, slightly tilted oval with a slow, gentle swell (no jitter)
    that closes a little past its start, like one confident pen stroke."""
    if clean():
        n, start, sweep, tilt = 120, rng.uniform(0, 6.2832), 6.2832 * 1.05, rng.uniform(-0.12, 0.12)
        p1, p2 = rng.uniform(0, 6.2832), rng.uniform(0, 6.2832)
        rx, ry = r * 1.15, r
        pts = []
        for i in range(n + 1):
            u = i / n
            a = start + sweep * u
            w = 1 + 0.025 * math.sin(a + p1) + 0.012 * math.sin(2 * a + p2) - 0.04 * u * u
            x, y = math.cos(a) * rx * w, math.sin(a) * ry * w
            pts.append((cx + x * math.cos(tilt) - y * math.sin(tilt), cy + x * math.sin(tilt) + y * math.cos(tilt)))
        return pts
    start = math.radians(rng.uniform(-130, -70))
    return [(cx + r * math.cos(start - 6.2832 * u), cy + r * math.sin(start - 6.2832 * u))
            for u in (i / 140 for i in range(141))]


OVAL_PAD = 9.0   # px of air above and below the thing (the oval is then fitted round its corners)


def oval_pts(rect, rng):
    """One round, hand-scribbled oval around rect (QRectF or (x, y, w, h)) that hugs its real size: a word gets a small
    oval, a long line a long flat one. Poinky's pen loop (slow swell, slight tilt, closes a little past its start), with
    its own width and height instead of a circle sized by the longer side."""
    x, y, w, h = (rect.x(), rect.y(), rect.width(), rect.height()) if hasattr(rect, "x") else rect
    cx, cy = x + w / 2, y + h / 2
    # height first (air above and below), then the smallest width that still goes round the corners; never thinner
    # than it is tall for a wide thing (a square gets a circle), so a line gets a snug long oval, not a huge circle
    ry = h / 2 + max(OVAL_PAD + 1, 0.35 * h)
    rx = (w / 2) / math.sqrt(max(0.05, 1 - (h / 2 / ry) ** 2)) + 6
    if w >= h:
        rx = max(rx, ry)
    else:
        ry, rx = max(ry, rx), max((w / 2) + OVAL_PAD + 1, 0.0)
        rx = max(rx, (w / 2) / math.sqrt(max(0.05, 1 - (h / 2 / ry) ** 2)) + 6)
    rx, ry = max(rx, 14.0), max(ry, 12.0)
    flat = min(rx, ry) / max(rx, ry)
    n, start, sweep = 140, rng.uniform(0, 6.2832), 6.2832 * 1.07
    tilt = rng.uniform(-0.1, 0.1) * flat          # a long oval barely tilts (it would cut through its line)
    p1, p2 = rng.uniform(0, 6.2832), rng.uniform(0, 6.2832)
    pts = []
    for i in range(n + 1):
        u = i / n
        a = start + sweep * u
        k = 1 + 0.022 * math.sin(a + p1) + 0.01 * math.sin(2 * a + p2) + 0.05 * u * u   # ends a little outside
        px, py = math.cos(a) * rx * k, math.sin(a) * ry * k
        pts.append((cx + px * math.cos(tilt) - py * math.sin(tilt), cy + px * math.sin(tilt) + py * math.cos(tilt)))
    return pts


def line_pts(a, b, rng, bulge=0.06, n=40):
    (x1, y1), (x2, y2) = a, b
    dx, dy = x2 - x1, y2 - y1
    L = math.hypot(dx, dy) or 1
    nx, ny = -dy / L, dx / L
    bow, wob = L * bulge * rng.choice((-1, 1)), _wobble(rng)
    if clean():   # one smooth pen bend, no tremor (poinky)
        wob = lambda u: 0.0  # noqa: E731
    return [(x1 + dx * u + nx * (bow * 4 * u * (1 - u) + 1.2 * wob(u)),
             y1 + dy * u + ny * (bow * 4 * u * (1 - u) + 1.2 * wob(u))) for u in (i / n for i in range(n + 1))]


def screen_for(left, top, w, h):
    best, score = None, None
    for sc in QGuiApplication.screens():
        g, r = sc.geometry(), sc.devicePixelRatio()
        s = abs(g.width() * r - w) + abs(g.height() * r - h) + abs(g.x() * r - left) / 4 + abs(g.y() * r - top) / 4
        if score is None or s < score:
            best, score = sc, s
    return best or QGuiApplication.primaryScreen()


# Explaining pieces: they stay where they were drawn (never follow a page scroll, never "scrolled out of view"),
# and so does everything drawn on a card ("in": its id). HeyClicky: "Cards and what is on them stay."
PINNED_TYPES = {"card", "photo", "spotlight", "legend", "graph", "plot", "timeline", "flow", "steps", "figure", "chart", "note",
                "button", "sketch", "svg", "paper"}
PAPER_KINDS = {"paper_close", "paper_pin", "paper_copy", "paper_save"}
OWNER_POLL_S = 0.25   # how often papers look at the window they belong to (fx_owner.state)
CLOSE_HIT = 9.0    # DIP around a card's red title dot that closes it
PICK_GAP = 1.2     # seconds between two figure_pick events (a double click resets the view instead)


class Canvas(QWidget):
    """Full-screen layer: marks, stardust and the highlighter. Click-through except where the pointer is on a card,
    chart, note or 3D figure (hover hit test each frame): those take the mouse so the user can drag them, close a
    card (its red dot), turn / zoom / reset a figure and click its labelled parts. Repaints only while something
    animates; stardust and the highlighter alone repaint just the rectangle they cover."""

    def __init__(self, fx):
        # click-through is set natively (native_setup: WS_EX_LAYERED | WS_EX_TRANSPARENT) and lifted per frame by
        # the hover hit test (set_click_through) while the pointer is on a card or a figure; Qt's own
        # WindowTransparentForInput flag would keep Qt from delivering those mouse events, so it is not used here
        super().__init__(None, overlay_window(False))
        self.fx = fx
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setGeometry(QGuiApplication.primaryScreen().geometry())
        self._hot = None          # (kind, mark) under the pointer while the canvas takes the mouse
        self._press = None        # the drag / click in progress on one of those
        self._through = True
        self.turn_shift = {}      # gid -> [box at drawing time, dx, dy]: how far its page scrolled this turn
        self._last_card = None
        self._last_pick = 0.0
        self._clock = time.perf_counter   # tests drive the fling's pointer samples with their own clock
        self._owner_t = 0.0
        self._hover_paper = None
        self.marks: list = []
        self.dust = Dust()
        self.hl = Highlighter(self)
        self.next_free = 0.0
        self.last_draw = 0.0
        self._dirty = False
        self._prev_part = QRectF()
        self._was_down = False
        self.frames = 0  # paint counter (tests use it to check that the canvas goes quiet)
        self.colors = TargetColors()
        self._gid = 0
        self.last_t = time.perf_counter()
        self.follow = Follower()
        self.follow.ignore = lambda: self._hot is not None or self._press is not None
        self._own_hwnds = []      # native handles of the overlay windows (read on the scroll worker)
        self.follow.before_grab = lambda: hide_from_capture(list(self._own_hwnds), True)
        self.follow.after_grab = lambda: hide_from_capture(list(self._own_hwnds), False)
        self._beat = time.perf_counter()   # last frame tick / paint / hover check on the GUI thread (watchdog)
        self._forced = False
        self.show()
        native_setup(self)
        self._native = int(self.winId())   # for the watchdog thread (no Qt calls off the GUI thread)
        self.timer = frame_timer(self, self._frame, "canvas")
        self.timer.start(FRAME_MS)
        self.dust.on_add = self.wake     # stardust from the buddy / highlighter wakes a sleeping canvas
        threading.Thread(target=self._watchdog, name="fx-watchdog", daemon=True).start()

    def _watchdog(self):
        """Every 0.5 s, off the GUI thread: if the GUI thread has stalled for STALL_S while the canvas holds the
        mouse, make it click-through natively so a stuck overlay never captures the user's clicks. The hover
        check gives the mouse back on its own once the GUI thread runs again."""
        while True:
            time.sleep(0.5)
            now = time.perf_counter()
            if not should_force_through(now, self._beat, self._through):
                if now - self._beat < STALL_S:
                    self._forced = False
                continue
            if self._forced:
                continue
            self._forced = True
            self._through = True
            # in its own thread: the OS call may wait on the stuck window's thread; the watchdog must not
            threading.Thread(target=self._force_native, daemon=True).start()

    def _force_native(self):
        try:
            force_through_native(self._native)
            trace(f"watchdog: GUI stalled {STALL_S:.0f}s+ while the canvas held the mouse: forced click-through")
        except Exception as e:  # noqa: BLE001
            trace(f"watchdog: forcing click-through failed: {e!r}")

    def wake(self):
        """Something to show or animate: show the layer again and tick at 60 fps (it sleeps when idle)."""
        if not self.isVisible():
            self.show()
            if IS_MAC:
                native_setup(self)       # level, Spaces and click-through again after orderOut
            self._through = True
            self.last_t = time.perf_counter()
        run_at(self.timer, FRAME_MS)

    def _rest(self, busy: bool):
        """End of a frame: 60 fps while anything moves; ~10 Hz while static marks are on screen (the hover hit
        test lets cards and figures take the mouse, the scroll follower keeps them on their page); nothing on
        screen: stop ticking and hide the layer, so an idle Merope costs no frames and no compositing."""
        if busy:
            run_at(self.timer, FRAME_MS)
        elif self.marks:
            run_at(self.timer, IDLE_POLL_MS)
        else:
            self.timer.stop()
            if not self._through:
                self._through = True
                set_click_through(self, True)
            self._hot = None
            if self.isVisible():
                self.hide()

    def release_mouse(self):
        """Click-through now, before work that can hold the GUI thread (3D figure / GL setup). The next hover
        check takes the mouse again if the pointer is still on a card or figure."""
        if not self._through:
            self._through = True
            set_click_through(self, True)

    def set_monitor(self, l, t, w, h):
        g = screen_for(l, t, w, h).geometry()
        if g != self.geometry():
            self.setGeometry(g)
        self.turn_shift = {}   # a new screenshot: marks drawn from now on are where it shows them

    def _own_windows(self):
        f = self.fx
        out = []
        for w in (self, getattr(f, "buddy", None), getattr(f, "caption", None)):
            try:
                if w is not None and w.testAttribute(Qt.WA_WState_Created):
                    out.append(int(w.winId()))
            except Exception:  # noqa: BLE001
                pass
        return out

    def follow_cursor_screen(self):
        if self.marks:
            return
        scr = QGuiApplication.screenAt(QCursor.pos())
        if scr and scr.geometry() != self.geometry():
            self.setGeometry(scr.geometry())

    def to_global(self, pt):
        g = self.geometry()
        return pt[0] + g.x(), pt[1] + g.y()

    def from_global(self, x, y):
        g = self.geometry()
        return x - g.x(), y - g.y()

    def burst_global(self, gx, gy, **kw):
        x, y = self.from_global(gx, gy)
        self.dust.burst(x, y, **kw)

    def _xy(self, x, y):
        return float(x) / 1000 * self.width(), float(y) / 1000 * self.height()

    def _rect(self, m):
        x, y = self._xy(m["x"], m["y"])
        x2, y2 = self._xy(float(m["x"]) + float(m["w"]), float(m["y"]) + float(m["h"]))
        return QRectF(x, y, x2 - x, y2 - y)

    def _pick(self, m, zone: QRectF, point, near=None):
        """Colour of a mark: its own "color", else its target's colour in this turn (TargetColors)."""
        return QColor(self.colors.pick(zone, point, self.fx.color.name(), m.get("color"), bool(m.get("important")),
                                       self.fx.multi_color and not clean(), near))

    def live(self):
        return [m for m in self.marks if m.erase_at is None]

    def add(self, m: dict):
        if not self.live():
            self.colors.reset()  # a new picture: colours start over with the user's own
            fx_board.reset(self)  # ... and its cards, graphs and name pills
        n0 = len(self.marks)
        self._gid += 1
        try:
            self._add(m)
        finally:
            t = str(m.get("type") or "")
            inside = str(m.get("in") or "")
            if inside == "_last":
                inside = self._last_card or ""
            if t == "card":
                self._last_card = str(m.get("id") or "card")
            new = self.marks[n0:]
            for mk in new:
                mk.group = self._gid
                mk.kind = t
                mk.pinned = t in PINNED_TYPES or bool(inside)
                mk.card = str(m.get("id") or "card") if t == "card" else (inside or None)
            retain_tag(new, m)
            self._ride_turn_scroll([mk for mk in new if not mk.pinned])

    LAG_MAX = 0.35   # a word-timed mark ("sync") never waits longer than this behind earlier pieces

    def _catch_up(self, now: float):
        """A mark timed to its spoken word arrived while earlier pieces are still queued: squeeze the ones not yet
        started so they finish within LAG_MAX, instead of every later beat drifting behind the voice."""
        late = self.next_free - now
        if late <= self.LAG_MAX:
            return
        waiting = [mk for mk in self.marks if getattr(mk, "start", 0) > now]
        if not waiting:
            self.next_free = now
            return
        k = max(0.15, self.LAG_MAX / late)
        fx_board.retime(waiting, now, k)
        self.next_free = max([now] + [mk.start + mk.dur for mk in waiting]) + 0.02
        print(f"[fx] catch-up: {len(waiting)} queued piece(s) squeezed x{k:.2f} ({late:.1f}s behind the voice)",
              file=sys.stderr, flush=True)

    def _add(self, m: dict):
        now = time.perf_counter()
        if m.get("sync"):
            self._catch_up(now)
        start = max(now, self.next_free)
        seed = hash(json.dumps(m, sort_keys=True)) & 0xFFFF
        rng = random.Random(seed)
        scale = self.devicePixelRatio()
        t = m.get("type")
        mk = None
        if t in fx_board.TYPES:   # explaining pieces (merope/fx_board.py): cards, pills, graphs, timelines, flows ...
            try:
                mks = fx_board.build(self, m, start, rng)
            except (KeyError, TypeError, ValueError, IndexError) as e:
                print(f"[fx] bad mark {m}: {e}", file=sys.stderr, flush=True)
                return
            for k in mks:
                self.marks.append(k)
                if k.sound and any(op.kind == "stroke" for op in k.ops):
                    self.fx.sound.pen(min(k.dur, 1.4))
            if mks:
                self.next_free = max(k.end() for k in mks) + 0.06
                tip = mks[0].rect
                if tip is not None and t not in ("spotlight", "card"):
                    self.fx.buddy.fly_to(self.to_global((tip.center().x(), tip.top())), label=None,
                                         color=self.fx.color.name())
            self.last_draw = now
            return
        try:
            if t == "ring" and "w" in m and "h" in m or t == "box" and clean():   # round, sized to the thing
                rect = self._rect(m)
                color = self._pick(m, rect, (rect.center().x(), rect.center().y()))
                mk = Stroke(oval_pts(rect, rng), start, color, 4.0, scale)
            elif t == "ring":
                cx, cy = self._xy(m["x"], m["y"])
                r = max(float(m.get("r", 40)) / 1000 * self.width(), 14)
                color = self._pick(m, QRectF(cx - r, cy - r, 2 * r, 2 * r), (cx, cy))
                mk = Stroke(ring_pts(cx, cy, r, rng), start, color, 4.0, scale)
            elif t in ("box", "frame"):
                rect = self._rect(m)
                color = self._pick(m, rect, (rect.center().x(), rect.center().y()))
                mk = Marquee(rect.adjusted(-6, -6, 6, 6), start, color)
            elif t in ("arrow", "line", "underline"):
                if t == "underline":
                    a, b = self._xy(m["x1"], m["y"]), self._xy(m["x2"], m["y"])
                    color = self._pick(m, QRectF(QPointF(*a), QPointF(*b)).normalized().adjusted(-4, -12, 4, 4),
                                       ((a[0] + b[0]) / 2, a[1]))
                else:
                    a, b = self._xy(m["x1"], m["y1"]), self._xy(m["x2"], m["y2"])
                    # an arrow takes the colour of what it points at (its head end)
                    color = self._pick(m, QRectF(b[0] - 18, b[1] - 18, 36, 36), b)
                pts = line_pts(a, b, rng, bulge=0.07 if t == "arrow" else 0.01)
                mk = Stroke(pts, start, color, 4.0, scale)
                if t == "arrow":
                    (ex, ey), (px, py) = pts[-1], pts[-6]
                    ang = math.atan2(ey - py, ex - px)
                    for sgn in (-1, 1):
                        head = Stroke([(ex, ey), (ex - 18 * math.cos(ang + sgn * 0.5), ey - 18 * math.sin(ang + sgn * 0.5))],
                                      mk.end() + (0.0 if sgn < 0 else 0.08), color, 4.0, scale)
                        head.dur = 0.16
                        self.marks.append(head)
            elif t == "highlight":
                rect = self._rect(m)
                explicit = QColor(str(m.get("color") or ""))
                if explicit.isValid():  # the model's own colour; otherwise the highlight stays Merope's gold wash
                    self.colors.targets.append((QRectF(rect), explicit.name()))
                # "lines": the words' own line boxes (snap.py hugs text with UI Automation): one wash per line,
                # each line a beat after the last, like a highlighter pen going down the lines
                lines = [self._rect({"x": q[0], "y": q[1], "w": q[2], "h": q[3]}) for q in (m.get("lines") or [])[:8]
                         if isinstance(q, (list, tuple)) and len(q) == 4]
                for i, lr in enumerate(lines[:-1]):
                    w0 = Wash(lr, start, explicit, seed + i, gold=not explicit.isValid())
                    self.marks.append(w0)
                    start = w0.end() - 0.1
                if lines:
                    rect = lines[-1]
                mk = Wash(rect, start, explicit, seed + len(lines), gold=not explicit.isValid())
            elif t == "text":
                x, y = self._xy(m["x"], m["y"])
                text = str(m.get("text", ""))[:40]
                color = self._pick(m, QRectF(x, y - 24, 14 * len(text), 30), (x, y), near=110.0)
                mk = TextMark(x, y, text, start, color)
            elif t == "note":
                x, y = self._xy(m["x"], m["y"])
                mk = NoteMark(x, y, str(m.get("text", "")), start, rng, QRectF(self.rect()))
            elif t == "photo":   # a real photo, already downloaded by the main app (merope/photos.py)
                x, y = self._xy(m.get("x", 660), m.get("y", 90))
                w = float(m.get("w", 300)) / 1000 * self.width()
                h = float(m.get("h", 400)) / 1000 * self.height()
                w, h = min(max(w, 140.0), self.width() - 24), min(max(h, 120.0), self.height() - 24)
                x, y = min(max(x, 12), self.width() - w - 12), min(max(y, 12), self.height() - h - 12)
                mk = PhotoMark(QRectF(x, y, w, h), m.get("path"), m.get("caption") or m.get("title"),
                               m.get("credit"), start)
                if mk.scaled is None:
                    print(f"[fx] photo not readable: {m.get('path')}", file=sys.stderr, flush=True)
                    return
            elif t == "paper":   # written notes / steps / formulas on a card that stays (fx_paper.py)
                pid = str(m.get("id") or "")
                old = next((k for k in reversed(self.marks) if isinstance(k, PaperMark) and k.erase_at is None
                            and pid and k.pid == pid), None) if pid else None
                if old is not None:   # the same paper again (a later beat, or a replay over a pinned one)
                    old.update(m, now)
                    self._dirty = True
                    self.last_draw = now
                    return
                w = float(m["w"]) / 1000 * self.width() if isinstance(m.get("w"), (int, float)) else None
                h = float(m["h"]) / 1000 * self.height() if isinstance(m.get("h"), (int, float)) else \
                    min(fx_paper.H_MAX, self.height() * 0.7)
                if isinstance(m.get("x"), (int, float)) and isinstance(m.get("y"), (int, float)):
                    x, y = self._xy(m["x"], m["y"])
                else:
                    x, y = self.width() * 0.64, self.height() * 0.14
                color = QColor(m.get("color") or self.fx.color)
                mk = PaperMark(QPointF(x, y), m, start, color if color.isValid() else QColor(self.fx.color),
                               w, h, QRectF(self.rect()))
                if m.get("window", True) is not False:
                    try:
                        mk.owner = fx_owner.capture(fx_owner.own_pids())
                    except Exception:  # noqa: BLE001
                        mk.owner = None
                self.fx.buddy.fly_to(self.to_global((mk.rect.left() + 24, mk.rect.top() + 20)), label=None,
                                     color=color.name())
            elif t == "chart":
                x, y = self._xy(m["x"], m["y"])
                w = float(m.get("w", 260)) / 1000 * self.width()
                h = float(m.get("h", 200)) / 1000 * self.height()
                w, h = min(w, self.width() - 24), min(h, self.height() - 24)
                x, y = min(max(x, 12), self.width() - max(w, 240) - 12), min(max(y, 12), self.height() - max(h, 160) - 12)
                mk = ChartMark(QRectF(x, y, w, h), m.get("kind", "bar"), m.get("labels"), m.get("values"),
                               m.get("title", ""), start, QColor(m.get("color") or self.fx.color), rng)
            elif t == "figure":
                side = min(self.width(), self.height()) * 0.46
                if "w" in m or "h" in m:
                    w = float(m.get("w", m.get("h", 300))) / 1000 * self.width()
                    h = float(m.get("h", m.get("w", 300))) / 1000 * self.height()
                else:
                    w = h = side
                w, h = min(max(w, 180.0), self.width() - 24), min(max(h, 180.0), self.height() - 24)
                if "x" in m and "y" in m:
                    x, y = self._xy(m["x"], m["y"])
                else:
                    x, y = self.width() * 0.68 - w / 2, self.height() * 0.5 - h / 2
                x, y = min(max(x, 12), self.width() - w - 12), min(max(y, 12), self.height() - h - 12)
                color = QColor(m.get("color") or self.fx.color)
                if not color.isValid():
                    color = QColor(self.fx.color)
                line = max(0.0, float(getattr(self.fx, "line_end", 0.0) or 0.0) - start)
                fid = str(m.get("id") or "")
                self.release_mouse()   # building a figure (and its GL renderer) can hold the GUI thread
                if fid:  # a later beat of a figure already on screen: more parts, a new view, labels, glides
                    old = next((k for k in reversed(self.marks) if isinstance(k, FigureMark) and k.erase_at is None
                                and k.fig.id == fid), None)
                    if old is not None:
                        old.extend(m, now, line)
                        self.last_draw = now
                        return
                mk = FigureMark(QRectF(x, y, w, h), m, start, color, self.dust, line=line)
                self.fx.buddy.fly_to(self.to_global((x + w / 2, y + h * 0.15)), label=None, color=color.name())
            elif t == "button":
                x, y = self._xy(m["x"], m["y"])
                gx, gy = self.to_global((x, y))
                text = str(m.get("text") or m.get("label") or "OK")[:40]
                win = ButtonWindow(self.fx, gx, gy, text, m.get("action", ""), m.get("value", text), start)
                mk = ButtonMark(win, start)
                mk.base_pos = win.pos()
                lx, ly = self.from_global(win.x(), win.y())
                mk.local_box = QRectF(lx, ly, win.width(), win.height())
                self.marks.append(mk)
                self.next_free = start + 0.12  # a row of buttons pops in one after another
                self.last_draw = now
                return
            elif t in ("point", "target"):
                fr = m.get("frame")
                if fr:
                    ctrl = self._rect({"x": fr[0], "y": fr[1], "w": fr[2], "h": fr[3]})
                    pad = K["ring_pad"]
                    rect, is_ctrl = ctrl.adjusted(-pad, -pad, pad, pad), True
                    cx, cy = ctrl.center().x(), ctrl.center().y()
                else:
                    cx, cy = self._xy(m["x"], m["y"])
                    rr = float(m.get("r", 14)) / 1000 * self.width()
                    rr = min(max(rr, K["ring_r_min"] / 2), K["ring_r_max"] / 2)
                    d = max(K["ring_min"], 2 * rr)
                    rect, is_ctrl = QRectF(cx - d / 2, cy - d / 2, d, d), False
                label = str(m.get("label") or m.get("text") or random.choice(PHRASES))[:32]
                color = self._pick(m, rect, (cx, cy))
                self.fx.buddy.fly_to(self.to_global((cx, cy)), label=None, color=color.name())
                mk = ClickRing(rect, is_ctrl, start, color, label, self.dust)
                mk.wait = bool(m.get("wait"))
                mk.step = int(m.get("step") or m.get("n") or 0)
                mk.name = str(m.get("label") or m.get("find") or "")[:60]
                mk.global_rect = (self.to_global((rect.left(), rect.top())), self.to_global((rect.right(), rect.bottom())))
        except (KeyError, TypeError, ValueError) as e:
            print(f"[fx] bad mark {m}: {e}", file=sys.stderr, flush=True)
            return
        if mk is None:
            return
        if isinstance(mk, Stroke):
            self.fx.sound.pen(mk.dur)
        self.marks.append(mk)
        if t in ("ring", "box") and m.get("label"):   # named in a pill beside it, never on another pill
            lab = fx_board.label_for(fx_board.Ctx(self, m, rng), mk.box() or QRectF(), m["label"], mk.end())
            if lab is not None:
                self.marks.append(lab)
        if not isinstance(mk, ClickRing):
            self.next_free = mk.end() + 0.06
        self.last_draw = now

    def _erase(self, marks, now, why):
        """The one place marks are taken away (the usual erase fade). why goes to data/merope-fx.log."""
        n = 0
        for m in marks:
            if m.erase_at is None:
                m.erase_at = now
                n += 1
                if isinstance(m, ButtonMark):
                    m.win.erase()
        if n:
            kinds = sorted({getattr(m, "kind", "") or type(m).__name__ for m in marks})
            trace(f"erase {n} mark(s) {','.join(kinds)}: {why}")
        return n

    def clear(self, by_user=False, why=None):
        """Take every mark away: the user's Clear pill / Esc, a new turn (main.cancel), or Merope replacing them.
        A paper the user pinned stays: only its own close x takes it."""
        now = time.perf_counter()
        self._erase([m for m in self.marks if not getattr(m, "user_pinned", False)], now,
                    why or ("the user cleared the drawing" if by_user else "clear (new turn / Esc)"))
        self.next_free = 0.0
        self.colors.reset()
        self.turn_shift = {}
        if by_user:
            emit({"event": "cleared"})

    # ---- scroll following ------------------------------------------------------------------------------------
    def _groups(self):
        """{gid: (anchor x, anchor y, box width)} in physical screen px (current target offsets applied)."""
        boxes = {}
        for m in self.marks:
            if m.erase_at is not None or m.pinned:   # cards, figures, charts, notes and what is on them stay put
                continue
            b = m.box()
            if b is None:
                continue
            b = b.translated(m.off[0].target, m.off[1].target)
            boxes[m.group] = boxes[m.group].united(b) if m.group in boxes else b
        dpr = self.devicePixelRatio()
        out = {}
        for gid, b in boxes.items():
            c = b.center()
            out[gid] = (*to_physical(*self.to_global((c.x(), c.y()))), max(b.width(), 8.0) * dpr)
        return out

    def _monitor_phys(self):
        g = self.geometry()
        l, t = to_physical(g.x(), g.y())
        dpr = self.devicePixelRatio()
        return (int(round(l)), int(round(t)), int(round(g.width() * dpr)), int(round(g.height() * dpr)))

    def apply_shift(self, gid, dx, dy, lost, now=None):
        """Move every mark of a group by (dx, dy) DIP on the shift spring; lost = it scrolled out of view."""
        now = now or time.perf_counter()
        ms = [m for m in self.marks if m.group == gid and m.erase_at is None and not m.pinned]
        if not ms:
            return
        box = None
        for m in ms:
            m.off[0].target += dx
            m.off[1].target += dy
            b = m.box()
            if b is not None:
                box = b if box is None else box.united(b)
        if lost:   # HeyClicky's "skipped: it scrolled out of view" - the usual erase/sight fade
            self._erase(ms, now, f"scrolled out of view (group {gid}, real scroll)")
        elif box is not None:   # remembered so marks drawn later this turn land where their page is now
            ts = self.turn_shift.setdefault(gid, [box, 0.0, 0.0])
            ts[1] += dx
            ts[2] += dy

    def _ride_turn_scroll(self, marks):
        """ScrolledSinceScreenshot: a mark drawn after its page scrolled (this turn's screenshot is older) starts
        where the page is now: the shift of the followed group whose columns it shares the most."""
        if not marks or not self.turn_shift:
            return
        box = None
        for m in marks:
            b = m.box()
            if b is not None:
                box = b if box is None else box.united(b)
        if box is None:
            return
        best, best_ov = None, 0.0
        for gb, dx, dy in self.turn_shift.values():
            ov = min(box.right(), gb.right()) - max(box.left(), gb.left())
            if ov > best_ov and (dx or dy):
                best, best_ov = (dx, dy), ov
        if best is None or best_ov < 0.3 * max(1.0, min(box.width(), 200.0)):
            return
        for m in marks:
            for i, d in ((0, best[0]), (1, best[1])):
                m.off[i].x += d
                m.off[i].target += d

    def _follow(self, now):
        live = [m for m in self.marks if m.erase_at is None and not m.pinned]
        self.follow.enabled = self.fx.scroll_follow
        self.follow.set_active(bool(live) and self.fx.scroll_follow)
        if not self.follow.active:
            return
        res = self.follow.tick(now, self._groups(), self._monitor_phys())
        dpr = self.devicePixelRatio()
        for r in res:
            for gid, (dx, dy, lost) in r.items():
                self.apply_shift(gid, dx / dpr, dy / dpr, lost, now)

    def _frame(self):
        now = time.perf_counter()
        # No auto-clear: marks stay until the user dismisses them (Clear pill, Esc, a card's close dot), Merope
        # replaces them, or a new turn starts (main.cancel -> op "clear"). config clear_after_s is kept for old
        # configs and ignored here (it used to wipe the drawing while the user was still reading it).
        dt = min(now - self.last_t, 0.1)
        self.last_t = now
        self._beat = now
        if now - getattr(self, "_hwnds_t", 0.0) > 1.0:
            self._hwnds_t, self._own_hwnds = now, self._own_windows()
        self._hover(now)
        self._follow(now)
        if now - self._owner_t >= OWNER_POLL_S:
            self._owner_t = now
            self._owners(now)
        for m in self.marks:   # a flicked figure keeps turning for a moment
            if isinstance(m, FigureMark) and m.coasting() and self._press is None:
                m.coast(dt)
        shifting = False
        for m in self.marks:
            if not (m.off[0].settled() and m.off[1].settled()):
                m.off[0].tick(dt)
                m.off[1].tick(dt)
                shifting = True
                if isinstance(m, ButtonMark) and m.base_pos is not None and not m.win.done:
                    m.win.move(m.base_pos.x() + int(round(m.off[0].x)), m.base_pos.y() + int(round(m.off[1].x)))
        # a click inside a click ring completes it (hit area = outline + 8 DIP)
        down = left_button_down()
        if down and not self._was_down and not self.hl.ptt:
            cx, cy = cursor_pos()
            for m in self.marks:
                if isinstance(m, ClickRing) and m.done_at is None and m.erase_at is None and now >= m.start:
                    (l, t), (r, b) = m.global_rect
                    l, r, t, b = l + m.off[0].x, r + m.off[0].x, t + m.off[1].x, b + m.off[1].x
                    hit = K["ring_hit"] + (WAIT_NEAR if m.wait else 0)   # a waiting step takes a click near it
                    if l - hit <= cx <= r + hit and t - hit <= cy <= b + hit:
                        m.done_at = now
                        c = m.rect.center() + QPointF(m.off[0].x, m.off[1].x)
                        self.dust.burst(c.x(), c.y(), n=36, speed=170, palette="gold",
                                        ring=min(m.rect.width(), m.rect.height()) / 2)
                        emit({"event": "target_clicked", "label": m.name, "step": m.step, "wait": m.wait,
                              "x": int(cx), "y": int(cy)})
        self._was_down = down
        self.marks = [m for m in self.marks if not m.gone(now)]
        for m in self.marks:
            tip = m.tip(now)
            if tip:
                tip = (tip[0] + m.off[0].x, tip[1] + m.off[1].x)
                self.fx.buddy.ride(self.to_global(tip), color=QColor(m.color).name())
                if self.dust.rng.random() < 0.6:
                    self.dust.sprinkle(tip[0], tip[1])
                break
        live = [m for m in self.marks if m.animating(now)]
        anim_part = QRectF()
        for m in live:
            b = m.bounds()
            if b is None:
                anim_part = None
                break
            anim_part = anim_part.united(b.translated(m.off[0].x, m.off[1].x))
        anim = (bool(live) and anim_part is None) or shifting
        dusty = self.dust.step()
        lit = self.hl.alive(now)
        if anim:
            self.update()
            self._dirty, self._prev_part = True, QRectF()
        elif live or dusty or lit or not self._prev_part.isEmpty():
            part = QRectF() if not live else QRectF(anim_part)
            if dusty:
                part = part.united(self.dust.bounds)
            if lit:
                part = part.united(self.hl.bounds())
            dirty = part.united(self._prev_part)
            self._prev_part = part
            if self._dirty:
                self.update()
                self._dirty = False
            elif not dirty.isEmpty():
                self.update(dirty.adjusted(-4, -4, 4, 4).toAlignedRect())
        elif self._dirty:
            self.update()
            self._dirty = False
        self._rest(anim or bool(live) or dusty or lit or self.hl.ptt or self._press is not None or shifting
                   or self._dirty or not self._prev_part.isEmpty() or self.follow.active and shifting)

    # ---- drawings belong to their window (findings/16 §0 item 5) -----------------------------------------------
    def _owners(self, now):
        """Papers look at the window they were drawn over: hidden while it is minimised or covered, moved when it
        moves, gone when it closes (a pinned paper stays and lets go of it)."""
        for m in list(self.marks):
            tok = getattr(m, "owner", None)
            if tok is None or m.erase_at is not None:
                continue
            c = m.rect.center() + QPointF(m.off[0].x, m.off[1].x)
            g = self.to_global((c.x(), c.y()))
            pt = g if IS_MAC else to_physical(*g)
            r0 = m.owner_rect
            if r0 and not (r0[0] <= pt[0] < r0[0] + r0[2] and r0[1] <= pt[1] < r0[1] + r0[3]):
                pt = None   # the user dragged it off its window: only minimising hides it then
            try:
                st = fx_owner.state(tok, pt)
            except Exception:  # noqa: BLE001
                continue
            if not st.get("alive", True):
                if getattr(m, "user_pinned", False):
                    m.owner = None
                    if m.set_owner_hidden(False, now):
                        self._dirty = True
                else:
                    self._erase([m], now, "the window it belonged to closed")
                continue
            vis, r = bool(st.get("visible", True)), st.get("rect")
            if vis and r:
                if r0 and (r[0] != r0[0] or r[1] != r0[1]):
                    s = 1.0 if IS_MAC else max(self.devicePixelRatio(), 1e-6)
                    self.move_marks([m], (r[0] - r0[0]) / s, (r[1] - r0[1]) / s)
                m.owner_rect = tuple(r)
            if m.set_owner_hidden(not vis, now):
                self._dirty = True
                self.wake()

    # ---- papers ----------------------------------------------------------------------------------------------
    def paper_action(self, m, kind, now=None):
        """A click on a paper's button: close, pin, copy, save as note."""
        now = now or time.perf_counter()
        pp = m.paper
        if kind == "paper_close":
            self._erase([m], now, f"the user closed paper {m.pid!r}")
            emit({"event": "paper_closed", "id": m.pid})
        elif kind == "paper_pin":
            m.user_pinned = pp.pinned = not pp.pinned
            m.keep = getattr(m, "keep", False) or m.user_pinned
            emit({"event": "paper_pinned", "id": m.pid, "pinned": m.user_pinned})
        elif kind == "paper_copy":
            try:
                QGuiApplication.clipboard().setText(pp.text())
            except Exception:  # noqa: BLE001
                pass
            pp.flash[kind] = now
        elif kind == "paper_save":
            pp.flash[kind] = now
            emit({"event": "paper_save", "id": m.pid, "title": pp.title, "text": pp.text(),
                  "markdown": pp.markdown()})
        self._dirty = True
        self.update()
        self.wake()

    # ---- the user's hands on the drawing (HeyClicky: click-through except its cards' and figures' hit regions) --
    def hit(self, pt, now=None):
        """What the canvas point pt (DIP) is on: (kind, mark) with kind "close" (a card's red dot), "move" (a card,
        chart, note, photo, paper or a figure's title: drag it), "figure" (turn / zoom / pick), a paper's button
        ("paper_close", "paper_pin", "paper_copy", "paper_save"), or None (click-through)."""
        now = now or time.perf_counter()
        x, y = float(pt[0]), float(pt[1])
        for m in reversed(self.marks):
            if m.erase_at is not None or now < m.start or getattr(m, "owner_hidden", False):
                continue
            ox, oy = m.off[0].x, m.off[1].x
            q = QPointF(x - ox, y - oy)
            if isinstance(m, PaperMark):
                k = m.hit_part(q)
                if k:
                    return k, m
            elif isinstance(m, PhotoMark) and m.scaled is not None and m.rect.contains(q):
                return "move", m
            elif isinstance(m, FigureMark):
                if m.title_rect().contains(q):
                    return "move", m
                if m.rect.contains(q):
                    return "figure", m
            elif m.kind == "card" and m.rect is not None and m.rect.adjusted(-2, -2, 2, 2).contains(q):
                r = m.rect
                if math.hypot(q.x() - (r.left() + 16), q.y() - (r.top() + fx_board.TITLE_H / 2)) <= CLOSE_HIT:
                    return "close", m
                return "move", m
            elif isinstance(m, (ChartMark, NoteMark)) and m.rect.contains(q):
                return "move", m
        return None

    def card_group(self, m):
        """A card and what rides with it: pieces drawn on it ("in": its id) and any other mark whose middle sits on
        it (HeyClicky's cardsNow rule). Figures move only by their own title."""
        if m.kind != "card":
            return [m]
        r = m.rect.translated(m.off[0].x, m.off[1].x)
        out = [m]
        for k in self.marks:
            if k is m or k.erase_at is not None or isinstance(k, (FigureMark, ButtonMark)) or k.kind == "card":
                continue
            if k.card is not None and k.card == m.card:
                out.append(k)
                continue
            b = k.box()
            if b is not None and r.contains(b.center() + QPointF(k.off[0].x, k.off[1].x)):
                out.append(k)
        return out

    def move_marks(self, marks, dx, dy):
        """The user dragged these by (dx, dy) DIP: they go there at once and stay (no spring)."""
        for m in marks:
            for i, d in ((0, dx), (1, dy)):
                m.off[i].x += d
                m.off[i].target += d
                m.off[i].v = 0.0
            m.user_moved = True
        self._dirty = True
        self.update()

    def close_card(self, m, now=None):
        ms = self.card_group(m)
        self._erase(ms, now or time.perf_counter(), f"the user closed card {m.card!r}")
        emit({"event": "card_closed", "id": m.card})

    def _hover(self, now):
        """Hover hit test, every frame: over a card / figure the canvas takes the mouse, anywhere else it is
        click-through so the user still selects text and clicks the apps below."""
        if self._press is not None:
            return
        hot = None
        if not self.hl.ptt and self.isVisible():
            gx, gy = cursor_pos()
            hot = self.hit(self.from_global(gx, gy), now)
        if (hot is None) != (self._hot is None) or (hot and self._hot and hot[0] != self._hot[0]):
            self.setCursor({"close": Qt.PointingHandCursor, "move": Qt.OpenHandCursor,
                            "figure": Qt.SizeAllCursor}.get(hot[0], Qt.PointingHandCursor if hot[0] in PAPER_KINDS
                                                            else Qt.ArrowCursor) if hot else Qt.ArrowCursor)
        self._hot = hot
        hp = hot[1] if hot and isinstance(hot[1], PaperMark) else None
        hk = hot[0] if hp is not None and hot[0] in PAPER_KINDS else None
        if self._hover_paper is not None and (self._hover_paper is not hp or self._hover_paper.paper.hover != hk):
            self._hover_paper.paper.hover = None
            self._dirty = True
        if hp is not None and hp.paper.hover != hk:
            hp.paper.hover = hk
            self._dirty = True
        self._hover_paper = hp
        through = hot is None
        self._beat = time.perf_counter()
        if through != self._through:
            self._through = through
            set_click_through(self, through)

    def _local(self, e):
        p = e.position()
        return float(p.x()), float(p.y())

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        pt = self._local(e)
        h = self.hit(pt)
        if h is None:
            return
        kind, m = h
        marks = self.card_group(m) if kind == "move" else [m]
        self._press = dict(kind=kind, mark=m, marks=marks, p0=pt, last=pt, moved=False,
                           samples=[(self._clock(), pt[0], pt[1])])
        if kind == "figure":
            m.fling_v = [0.0, 0.0]   # a touch stops a coasting figure
        if kind == "move":
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        pr = self._press
        if pr is None:
            return
        pt = self._local(e)
        dx, dy = pt[0] - pr["last"][0], pt[1] - pr["last"][1]
        pr["last"] = pt
        if not pr["moved"] and math.hypot(pt[0] - pr["p0"][0], pt[1] - pr["p0"][1]) < 4:
            return
        if not pr["moved"]:   # the first move also carries what was held back under the 4 DIP threshold
            pr["moved"] = True
            dx, dy = pt[0] - pr["p0"][0], pt[1] - pr["p0"][1]
        if pr["kind"] == "move":
            self.move_marks(pr["marks"], dx, dy)
        elif pr["kind"] == "figure":
            pr["mark"].orbit(dx, dy)
            pr["samples"] = (pr["samples"] + [(self._clock(), pt[0], pt[1])])[-12:]
            self._dirty = True
            self.update()

    def fling_speed(self, samples, t_release):
        """(vx, vy) DIP/s from the pointer samples of the last FLING_WINDOW s; still when the pointer had stopped."""
        if len(samples) < 2 or t_release - samples[-1][0] > 0.06:
            return 0.0, 0.0
        recent = [s for s in samples if s[0] >= t_release - FLING_WINDOW] or samples[-2:]
        if len(recent) < 2:
            recent = samples[-2:]
        (t0, x0, y0), (t1, x1, y1) = recent[0], recent[-1]
        dt = max(t1 - t0, 1e-3)
        return (x1 - x0) / dt, (y1 - y0) / dt

    def mouseReleaseEvent(self, e):
        pr, self._press = self._press, None
        if pr is None or e.button() != Qt.LeftButton:
            return
        m = pr["mark"]
        if pr["moved"] and pr["kind"] == "figure":
            if m.fling(*self.fling_speed(pr["samples"], self._clock())):
                self.wake()
        if not pr["moved"]:
            if pr["kind"] in PAPER_KINDS:
                self.paper_action(m, pr["kind"])
            elif pr["kind"] == "close":
                self.close_card(m)
            elif pr["kind"] == "figure":
                pt = pr["p0"]
                part = m.pick((pt[0] - m.off[0].x, pt[1] - m.off[1].x))
                now = time.perf_counter()
                if part and now - self._last_pick > PICK_GAP:
                    self._last_pick = now
                    c = self.to_global(pt)
                    self.dust.burst(pt[0], pt[1], n=14, speed=80, palette="star", ring=6)
                    emit({"event": "figure_pick", "part": part, "figure": m.fig.title or m.fig.id,
                          "id": m.fig.id, "x": c[0], "y": c[1]})
        self._hot = None   # re-evaluated next frame
        self.setCursor(Qt.ArrowCursor)

    def mouseDoubleClickEvent(self, e):
        h = self.hit(self._local(e))
        if h and h[0] == "figure":
            h[1].reset_view()
            self._dirty = True
            self.update()

    def wheelEvent(self, e):
        h = self.hit(self._local(e))
        if h and h[0] == "figure":
            n = e.angleDelta().y() / 120.0   # a precision touchpad's pinch arrives as Ctrl+wheel: the same zoom
            if n:
                h[1].zoom(n)
                self._dirty = True
                self.update()
            e.accept()
            return
        if h and isinstance(h[1], PaperMark):
            px = e.pixelDelta().y()
            dy = -float(px) if px else -e.angleDelta().y() / 120.0 * 48.0
            if h[1].paper.scroll_by(dy):
                self._dirty = True
                self.update()
            e.accept()
            return
        e.ignore()

    def event(self, e):
        """A trackpad pinch (macOS native zoom gesture) over a figure zooms it."""
        if e.type() == QEvent.NativeGesture and e.gestureType() == Qt.ZoomNativeGesture:
            pos = e.position()
            h = self.hit((float(pos.x()), float(pos.y())))
            if h and h[0] == "figure":
                h[1].zoom_factor(1.0 + float(e.value()))
                self._dirty = True
                self.update()
                e.accept()
                return True
        return super().event(e)

    def paintEvent(self, ev):
        count_paint("Canvas")
        now = time.perf_counter()
        self.frames += 1
        dpr = self.devicePixelRatio()
        clip = QRectF(ev.rect())
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setClipRect(clip)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(clip, Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        for m in self.marks:
            if m.shifted():
                p.save()
                p.translate(m.off[0].x, m.off[1].x)
                m.paint(p, now, dpr)
                p.restore()
            else:
                m.paint(p, now, dpr)
        self.hl.paint(p, now)
        self.dust.paint(p, dpr, clip)
        p.end()
        self._beat = time.perf_counter()   # a completed frame (watchdog)


# ---------------------------------------------------------------------------------------------- companion star
class Buddy(QWidget):
    """The companion cursor: Merope herself. Same follow/flight/hold/return/ride/detach logic and constants as
    HeyClicky's cursor; drawn as a twinkling star that hops when it starts or finishes something."""

    def __init__(self, fx):
        super().__init__(None, overlay_window(True))
        self.fx = fx
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.resize(*K["surface"])
        cx, cy = cursor_pos()
        self.pos_ = [cx + K["follow_off"][0], cy + K["follow_off"][1]]
        self.vel = [0.0, 0.0]
        self.follow = Spring(*K["follow_spring"])
        self.bubble_spring = Spring(*K["bubble_spring"])
        self.rot, self.rot_from, self.rot_t0 = K["rest_rot"], None, 0.0
        self.scale, self.scale_v, self.glow = 1.0, 0.0, K["glow"]
        self.mode = "follow"  # follow | fly | hold | ride | detached
        self.flight = None
        self.after_landing = None  # "return" timer etc.
        self.anchor_cursor = None
        self.opacity, self.op_from, self.op_to, self.op_t0, self.op_dur, self.first_show = 0.0, 0.0, 1.0, time.perf_counter(), K["fade_first"], True
        self.cursor_visible, self.last_probe = True, 0.0
        self.state, self.level, self.level_disp = "idle", 0.0, 0.0
        self.state_t0 = time.perf_counter()
        self.say_text, self.say_t0, self.say_fade_at = "", 0.0, None
        self.label, self.label_t0, self.label_fade_at = "", 0.0, None
        self.note_text, self.note_t0, self.note_until = "", 0.0, 0.0  # job updates beside the cursor
        self.note_live = False   # the note is dictation's live transcript (shown even with cursor_updates off)
        self.ride_target, self.ride_last, self.ride_v = None, 0.0, [0.0, 0.0]
        self.shake = []
        self.shake_cool_until = 0.0
        self.detach_until = 0.0
        self.last = time.perf_counter()
        self.hop_t0, self.hop_puffed = -10.0, True
        self.glint_t0, self.next_glint = -10.0, time.perf_counter() + 2.0
        self.trail_acc = 0.0
        self.trail_color = None  # the colour of the target it flies to (multi-colour pointing)
        self.last_paint, self._painted_hidden, self._last_move = 0.0, False, None
        self.font = ui_font(B["font"], QFont.DemiBold)
        self.form, self.cur_vx = fx_cursor.CursorForm(), 0.0   # star <-> cursor while she acts (fx_cursor.py)
        self._rest_at = None      # cursor position when she went to rest (idle polling)
        self._rest_painted = False
        self.show()
        native_setup(self)
        self.timer = frame_timer(self, self._frame, "buddy")
        self.timer.start(FRAME_MS)

    def wake(self):
        """Animate again at 60 fps (a command, a flight, a hop, the cursor moved)."""
        if self._rest_at is not None:
            self._rest_at = None
            self.last = time.perf_counter() - FRAME_MS / 1000
        run_at(self.timer, FRAME_MS)

    # ---- commands ----------------------------------------------------------------------------------------
    def hop(self):
        self.wake()
        now = time.perf_counter()
        if now - self.hop_t0 > M["hop_dur"] * 0.6:
            self.hop_t0, self.hop_puffed = now, False

    def fly_to(self, target, label=None, color=None):
        self.trail_color = color
        land = (target[0] + K["land_off"][0], target[1] + K["land_off"][1])
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = scr.geometry()
        e = K["edge"]
        land = (min(max(land[0], g.left() + e), g.right() - e), min(max(land[1], g.top() + e), g.bottom() - e))
        self._start_flight(land)
        self.mode = "fly"
        self.after_landing = "hold"
        self.anchor_cursor = cursor_pos()
        self.label, self.label_t0, self.label_fade_at = (label or ""), None, None
        self.hop()

    def _start_flight(self, end):
        self.wake()
        now = time.perf_counter()
        sx, sy = self.pos_
        ex, ey = end
        d = math.hypot(ex - sx, ey - sy)
        dur = min(max(d / K["flight_speed"], K["flight_min"]), K["flight_max"])
        dur = max(1, math.floor(dur * 60)) / 60
        arc = max(min(d * K["arc_f"], K["arc_max"]), 0)
        ctrl = ((sx + ex) / 2, (sy + ey) / 2 - arc)
        self.flight = ((sx, sy), ctrl, (ex, ey), now, dur)

    def ride(self, pt, color=None):
        if self.mode in ("fly", "detached"):
            return
        self.trail_color = color
        target = (pt[0] + K["pen_off"][0], pt[1] + K["pen_off"][1])
        now = time.perf_counter()
        if self.mode != "ride" and math.dist(self.pos_, target) >= K["pen_flight_min"]:
            self._start_flight(target)
            self.mode, self.after_landing = "fly", "ride"
            self.ride_target, self.ride_last = target, now
            self.anchor_cursor = cursor_pos()
            return
        if self.mode == "ride" and now - self.ride_last >= K["pen_gap"] and \
                math.dist(self.ride_target or target, target) >= K["pen_flight_min"]:
            self._start_flight(target)
            self.mode, self.after_landing = "fly", "ride"
        else:
            self.mode = "ride"
        self.ride_target, self.ride_last = target, now
        self.anchor_cursor = self.anchor_cursor or cursor_pos()

    def act(self, cmd):
        """op "act": {"on": true/false} brackets a drive or macro run; {"kind": "click"} presses the arrow with a
        ripple at its tip; {"kind": "type", "dur": s} shows the typing caret."""
        self.wake()
        now = time.perf_counter()
        if "on" in cmd:
            self.form.session(bool(cmd["on"]), now)
        kind = cmd.get("kind")
        if kind == "click":
            self.form.click(now)
        elif kind == "type":
            self.form.typing(now, cmd.get("dur") or 0.6)

    def _acting(self, now):
        """The pen is drawing, or she flies to / points at a target (drive and macro runs live in self.form)."""
        if self.mode == "ride" or self.mode == "hold" or (self.mode == "fly" and self.after_landing in ("hold", "ride")):
            return True
        try:
            for m in self.fx.canvas.marks:
                if m.erase_at is None and type(m).__name__ != "ButtonMark" and m.start <= now < m.end()                         and m.end() - m.start < 10.0:
                    return True
        except (AttributeError, TypeError):
            pass
        return False

    def set_state(self, state):
        self.wake()
        if state != self.state:
            if state == "speaking":
                self.hop()  # a turn starts speaking
            self.state, self.state_t0 = state, time.perf_counter()

    def say(self, text):
        """Kept for compatibility: spoken lines go to the captions now, never to the cursor bubble."""
        self.say_text, self.say_t0, self.say_fade_at = text, time.perf_counter(), None

    def note(self, text, seconds=3.5):
        """A short update beside the cursor (a job finished or needs you): typed out, held, faded."""
        if text:
            self.wake()
            self.note_live = False
            self.note_text, self.note_t0 = text[:80], time.perf_counter()
            self.note_until = self.note_t0 + len(self.note_text) * (K["type_min"] + K["type_rand"] / 2) + seconds

    def live_note(self, text, seconds=4.0):
        """Dictation's live transcript chip beside the cursor: shown at once (no typing out), replaced as the
        words come in, faded seconds after the last update; "" fades it now."""
        now = time.perf_counter()
        if not text:
            if self.note_live:
                self.note_until = min(self.note_until, now)
            return
        self.wake()
        text = text if len(text) <= 80 else "…" + text[-79:]
        self.note_live, self.note_text = True, text
        self.note_t0 = now - len(text) * (K["type_min"] + K["type_rand"] / 2)
        self.note_until = now + seconds

    # ---- frame -------------------------------------------------------------------------------------------
    def _fade(self, to, dur):
        self.op_from, self.op_to, self.op_t0, self.op_dur = self.opacity, to, time.perf_counter(), dur

    def _frame(self):
        now = time.perf_counter()
        cx, cy = cursor_pos()
        if self._rest_at is not None:
            # at rest (~10 Hz): only look at the cursor and the system cursor's visibility; no maths, no paint
            vis_due = now - self.last_probe > K["cursor_probe"]
            if abs(cx - self._rest_at[0]) <= REST_MOVE_PX and abs(cy - self._rest_at[1]) <= REST_MOVE_PX and \
                    not (vis_due and self._cursor_vis_changed(now)):
                self.last = now
                return
            self.wake()
            now = time.perf_counter()
        dt = min(now - self.last, K["dt_max"])
        self.last = now
        # system cursor visibility probe
        if now - self.last_probe > K["cursor_probe"]:
            self.last_probe = now
            vis = system_cursor_visible() and (not self.fx.hide_cursor or self.mode != "follow"
                                               or now < self.note_until + K["bubble_fade"])
            if vis != self.cursor_visible:
                self.cursor_visible = vis
                self._fade(1.0 if vis else 0.0, K["fade_in"] if vis else K["fade_out"])
        ease = EASE_IN if (self.first_show or self.op_to < self.op_from) else EASE_IN_OUT
        u = (now - self.op_t0) / self.op_dur if self.op_dur else 1
        self.opacity = self.op_from + (self.op_to - self.op_from) * ease(u)
        if u >= 1:
            self.first_show = False
        self._detect_shake(now, cx, cy)
        moved_away = self.anchor_cursor and math.dist(self.anchor_cursor, (cx, cy))
        target_scale, glow = 1.0, K["glow"]
        before = tuple(self.pos_)

        if self.mode == "fly" and self.flight:
            (sx, sy), (qx, qy), (ex, ey), t0, dur = self.flight
            t = min((now - t0) / dur, 1.0)
            s = smoothstep(t)
            nx = (1 - s) ** 2 * sx + 2 * (1 - s) * s * qx + s * s * ex
            ny = (1 - s) ** 2 * sy + 2 * (1 - s) * s * qy + s * s * ey
            tx = 2 * (1 - s) * (qx - sx) + 2 * s * (ex - qx)
            ty = 2 * (1 - s) * (qy - sy) + 2 * s * (ey - qy)
            self.pos_, self.vel = [nx, ny], [0.0, 0.0]
            self.rot = K["rest_rot"] if now - t0 < 1 / 60 else math.degrees(math.atan2(ty, tx)) + 90
            self.scale = 1 + K["scale_peak"] * math.sin(math.pi * t)
            glow = K["glow"] + (self.scale - 1) * 20
            if self.after_landing == "return" and moved_away and moved_away > K["return_cancel"]:
                self.mode, self.flight = "follow", None  # the user took over: resume following at once
            elif t >= 1:
                self.scale = 1.0
                self.rot_from, self.rot_t0 = self.rot, now
                if self.after_landing in ("hold", "return"):
                    self.hop()  # landed
                self.mode = {"hold": "hold", "ride": "ride", "return": "follow"}.get(self.after_landing, "follow")
                if self.mode == "hold":
                    self.hold_t0 = now
                    self.label_t0 = now
                self.flight = None
        elif self.mode == "hold":
            # label types out, holds 3 s, fades 0.5 s; the return flight starts 0.5 s into the fade
            typed_at = self.label_t0 + len(self.label) * (K["type_min"] + K["type_rand"] / 2) if self.label else self.hold_t0
            fade_at = typed_at + K["hold"]
            if self.label_fade_at is None and now >= fade_at:
                self.label_fade_at = now
            if now >= fade_at + K["return_after"] or (moved_away and moved_away > K["return_cancel"]):
                self._start_flight((cx + K["follow_off"][0], cy + K["follow_off"][1]))
                self.mode, self.after_landing = "fly", "return"
                self.anchor_cursor = (cx, cy)
                self.hop()
        elif self.mode == "ride":
            if self.ride_target:
                d = math.dist(self.pos_, self.ride_target)
                sp = Spring(0.10 + 0.14 * min(1.0, d / 500), 1.0)
                self.pos_[0], self.ride_v[0] = sp.step(self.pos_[0], self.ride_v[0], self.ride_target[0], dt)
                self.pos_[1], self.ride_v[1] = sp.step(self.pos_[1], self.ride_v[1], self.ride_target[1], dt)
            parked_long = now - self.ride_last > K["pen_tail"]
            if parked_long or (moved_away and moved_away > K["park_release"]):
                self._start_flight((cx + K["follow_off"][0], cy + K["follow_off"][1]))
                self.mode, self.after_landing = "fly", "return"
                self.anchor_cursor = (cx, cy)
        elif self.mode == "detached":
            target_scale = K["det_scale"]
            glow = K["glow"] + K["det_glow_amp"] * (0.5 + 0.5 * math.sin(2 * math.pi * now / K["det_glow_per"]))
            if now >= self.detach_until:
                self.mode = "follow"
        else:
            tx, ty = round(cx + K["follow_off"][0]), round(cy + K["follow_off"][1])
            for i, tgt in ((0, tx), (1, ty)):
                self.pos_[i], self.vel[i] = self.follow.step(self.pos_[i], self.vel[i], tgt, dt)
            if abs(self.pos_[0] - tx) < K["settle_d"] and abs(self.pos_[1] - ty) < K["settle_d"] and \
                    math.hypot(*self.vel) < K["settle_v"]:
                self.pos_, self.vel = [tx, ty], [0.0, 0.0]

        if self.mode != "fly":
            self.scale, self.scale_v = self.bubble_spring.step(self.scale, self.scale_v, target_scale, dt)
            if self.rot_from is not None:
                u = (now - self.rot_t0) / K["rot_return"]
                frm = ((self.rot_from + 90) % 360) - 90
                self.rot = frm + (K["rest_rot"] - frm) * EASE_IN_OUT(u)
                if u >= 1:
                    self.rot, self.rot_from = K["rest_rot"], None
        self.glow = glow
        if dt > 0:
            self.cur_vx += ((self.pos_[0] - before[0]) / dt - self.cur_vx) * min(1.0, dt * 20)
        reduced = getattr(self.fx, "reduce_motion", False)
        f_before = self.form.f
        self.form.step(now, dt, self._acting(now), self.state, getattr(self.fx, "cursor_when_acting", True), reduced)
        self.form.steer(self.cur_vx, dt, reduced)
        visible = self.opacity > 0.01
        # stardust: a trail behind the flying star, a puff when a hop lands
        if visible and self.mode == "fly":
            ddx, ddy = self.pos_[0] - before[0], self.pos_[1] - before[1]
            self.trail_acc += math.hypot(ddx, ddy)
            n = 0
            while self.trail_acc > 5.0 and n < 4:
                self.trail_acc -= 5.0
                n += 1
                lx, ly = self.fx.canvas.from_global(*self.pos_)
                tc = self.trail_color if self.after_landing in ("hold", "ride") else None
                self.fx.canvas.dust.trail(lx, ly, ddx, ddy, palette=[brand.STAR_CORE, tc, tc] if tc else "star")
        hu = (now - self.hop_t0) / M["hop_dur"]
        if not self.hop_puffed and hu >= 0.7:
            self.hop_puffed = True
            if visible:
                lx, ly = self.fx.canvas.from_global(self.pos_[0], self.pos_[1] + 7)
                self.fx.canvas.dust.puff(lx, ly)
        if now >= self.next_glint:  # an occasional diffraction-spike glint
            self.glint_t0 = now
            self.next_glint = now + random.uniform(*M["glint_every"])
        ax, ay = K["anchor"]
        bob = -K["det_bob"] * (0.5 + 0.5 * math.sin(2 * math.pi * now / K["det_bob_per"])) if self.mode == "detached" else 0
        pos = (int(round(self.pos_[0] - ax)), int(round(self.pos_[1] - ay + bob)))
        if pos != self._last_move:
            self._last_move = pos
            self.move(*pos)
        # repaint: every tick while something moves, ~30 fps for the resting twinkle, never while hidden
        busy = (self.mode != "follow" or hu < 1 or self.state != "idle" or abs(self.opacity - self.op_to) > 0.001
                or self.form.f > 0 or f_before != self.form.f
                or now < self.note_until + K["bubble_fade"])
        settled = self.mode != "follow" or (self.vel == [0.0, 0.0] and
                                             self.pos_ == [round(cx + K["follow_off"][0]), round(cy + K["follow_off"][1])])
        busy = busy or not settled or self.rot_from is not None or abs(self.scale - 1.0) > 0.002 or self.scale_v
        if busy:
            for why, on in (("mode:" + str(self.mode), self.mode != "follow"), ("hop", hu < 1),
                            ("state:" + str(self.state), self.state != "idle"),
                            ("fade", abs(self.opacity - self.op_to) > 0.001),
                            ("form", self.form.f > 0 or f_before != self.form.f),
                            ("note", now < self.note_until + K["bubble_fade"]),
                            ("spring", not settled), ("turn", self.rot_from is not None),
                            ("scale", abs(self.scale - 1.0) > 0.002 or bool(self.scale_v))):
                if on:
                    BUSY_REASONS[why] = BUSY_REASONS.get(why, 0) + 1
        if not visible:
            if not self._painted_hidden:
                self._painted_hidden = True
                self.update()
        elif self.mode == "fly" or busy or self._painted_hidden or not self._rest_painted:
            # one last paint after things settle (the resting pose); then nothing until something changes
            self._painted_hidden = False
            self._rest_painted = not busy
            self.update()
        if not busy and (self._rest_painted or not visible) and self.mode == "follow":
            self._rest_at = (cx, cy)
            run_at(self.timer, IDLE_POLL_MS)

    def _cursor_vis_changed(self, now) -> bool:
        vis = system_cursor_visible() and (not self.fx.hide_cursor or self.mode != "follow"
                                           or now < self.note_until + K["bubble_fade"])
        if vis == self.cursor_visible:
            self.last_probe = now        # unchanged: the next look is a probe interval away
            return False
        return True                      # changed: the full frame's probe applies it

    def _detect_shake(self, now, cx, cy):
        if not self.fx.shake_detach or self.mode != "follow" or self.state in ("listening", "thinking", "speaking"):
            self.shake.clear()
            return
        if not self.shake or now - self.shake[-1][0] >= 0.016:
            self.shake.append((now, cx, cy))
        self.shake = [s for s in self.shake if now - s[0] <= K["shake_window"]]
        if len(self.shake) < K["shake_samples"] or now < self.shake_cool_until:
            return
        rev, path, sx, sy = 0, 0.0, 0, 0
        for (_, x0, y0), (_, x1, y1) in zip(self.shake, self.shake[1:]):
            dx, dy = x1 - x0, y1 - y0
            path += math.hypot(dx, dy)
            if abs(dx) > K["shake_noise"]:
                s = 1 if dx > 0 else -1
                rev += sx and s != sx
                sx = s
            if abs(dy) > K["shake_noise"]:
                s = 1 if dy > 0 else -1
                rev += sy and s != sy
                sy = s
        if rev >= K["shake_rev"] and path >= K["shake_path"]:
            self.mode, self.detach_until = "detached", now + K["reattach"]
            self.shake_cool_until = now + K["shake_cool"]
            self.shake.clear()
            self.hop()

    # ---- paint -------------------------------------------------------------------------------------------
    def paintEvent(self, _):
        count_paint("Buddy")
        now = time.perf_counter()
        self.last_paint = now
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        op = max(0.0, min(1.0, self.opacity))
        if op <= 0.003:
            p.end()
            return
        p.setOpacity(op)
        ax, ay = K["anchor"]
        color = QColor(self.fx.color)
        st, since = self.state, now - self.state_t0
        dy, sx, sy = hop_pose((now - self.hop_t0) / M["hop_dur"])
        tw = 1 + M["tw_amp"] * math.sin(2 * math.pi * now / M["tw_period"]) + 0.025 * math.sin(2 * math.pi * now / 0.77 + 1.3)
        tw_a = 0.9 + 0.1 * math.sin(2 * math.pi * now / 1.9 + 0.4)
        gu = (now - self.glint_t0) / M["glint_dur"]
        glint = math.sin(math.pi * gu) ** 2 if 0 <= gu <= 1 else 0.0
        e = self.form.eased()
        if e < 1:   # the star with its Milky Way; while morphing, its points fold in as it fades
            p.save()
            if e > 0:
                so, ss, sr = fx_cursor.morph_star(e)
                p.setOpacity(op * so)
                p.translate(ax, ay)
                p.rotate(sr)
                p.scale(ss, ss)
                p.translate(-ax, -ay)
            self._paint_star(p, color, now, st, since, dy, sx, sy, tw, tw_a, glint, ax, ay)
            p.restore()
        if e > 0:   # the arrow, its tip (the hotspot) on the pen point / target
            co, cs, cr = fx_cursor.morph_cursor(e)
            hx, hy = fx_cursor.CUR["hotspot"]
            blink = 0.5 + 0.5 * math.cos(2 * math.pi * now / 0.95)
            p.save()
            p.translate(ax + hx, ay + hy)
            p.rotate(cr)
            reduced = getattr(self.fx, "reduce_motion", False)
            fx_cursor.draw_cursor(p, color, scale=cs * self.form.press(now, reduced), tilt=self.form.tilt, alpha=co,
                                  glow=self.glow / K["glow"], dpr=self.devicePixelRatio(),
                                  ripple=self.form.ripple(now, reduced),
                                  typing=1.0 if self.form.typing_on(now) else None, blink=blink)
            p.restore()
        self._bubbles(p, color, now)
        p.end()

    def _paint_star(self, p, color, now, st, since, dy, sx, sy, tw, tw_a, glint, ax, ay):
        p.save()
        p.translate(ax, ay + dy)
        if st == "listening" and self.mode == "follow":
            lvl = min(max(self.level - 0.008, 0) * 2.85, 1) ** 0.76
            self.level_disp += (lvl - self.level_disp) * 0.07   # slow follow: no sudden jumps
            L = self.level_disp
            breath = 0.5 + 0.5 * math.sin(2 * math.pi * now / 2.4)
            self._grounded(p, sy, 1.0 + 0.1 * L)
            # one soft circle round the star; no spikes, bounded well inside the window so nothing is clipped
            draw_star(p, color, scale=(0.95 + 0.03 * breath + 0.12 * L), glow=1.0 + 0.35 * L, glint=0.0,
                      sx=sx, sy=sy)
        elif st in ("thinking", "transcribing") and self.mode == "follow":
            self._pleiades(p, color, now, since)
        else:
            sc = self.scale * tw
            if st == "speaking":
                sc *= 1 + 0.04 * (0.5 + 0.5 * math.sin(2 * math.pi * since / 1.8))
                glint = 0.0
            lean = (((self.rot - K["rest_rot"]) + 180) % 360 - 180) * 0.3
            self._grounded(p, sy, sc)
            p.rotate(lean)
            draw_star(p, color, scale=sc, glow=self.glow / K["glow"], glint=glint, alpha=tw_a, sx=sx, sy=sy)
        p.restore()

    @staticmethod
    def _grounded(p, sy, scale):
        """Squash from the star's bottom tip so a hop looks like it pushes off the ground."""
        p.translate(0, 8 * scale * (1 - sy))

    def _pleiades(self, p, color, now, since):
        """Thinking: Merope at the centre, her six sisters orbiting on a tilted ellipse (the Pleiades)."""
        grow = min(1.0, since / 0.5)
        ang0 = 2 * math.pi * now / M["orbit_period"]
        tilt = math.radians(M["orbit_tilt"])
        rx = M["orbit_rx"] * (0.75 + 0.25 * grow)
        ry = M["orbit_ry"] * (0.75 + 0.25 * grow)
        stars = []
        for i, mag in enumerate(brand.PLEIADES[1:] + [0.45]):
            a = ang0 + i * 2 * math.pi / 7 + 0.25 * math.sin(i * 2.1)
            x, y = rx * math.cos(a), ry * math.sin(a)
            depth = math.sin(a)
            xr, yr = x * math.cos(tilt) - y * math.sin(tilt), x * math.sin(tilt) + y * math.cos(tilt)
            stars.append((depth, xr, yr, mag))
        stars.sort()
        for depth, x, y, mag in stars:
            if depth < 0:
                draw_pinpoint(p, x, y, (0.6 + 0.9 * mag) * (0.85 + 0.2 * depth) * grow, color,
                              (0.5 + 0.5 * mag) * (0.75 + 0.25 * depth), cross=mag > 0.8)
        draw_star(p, color, scale=0.62 + 0.04 * math.sin(now * 3), glow=0.8, alpha=0.95)
        for depth, x, y, mag in stars:
            if depth >= 0:
                draw_pinpoint(p, x, y, (0.6 + 0.9 * mag) * (0.85 + 0.2 * depth) * grow, color,
                              (0.5 + 0.5 * mag) * (0.75 + 0.25 * depth), cross=mag > 0.8)

    def _bubbles(self, p, color, now):
        # pointing label (typed out while holding at a target) or the line being spoken
        text, alpha = "", 0.0
        if self.mode == "hold" and self.label and self.label_t0:
            n = min(len(self.label), int((now - self.label_t0) / (K["type_min"] + K["type_rand"] / 2)) + 1)
            text = self.label[:n]
            alpha = 1.0 if self.label_fade_at is None else max(0.0, 1 - EASE_OUT((now - self.label_fade_at) / K["bubble_fade"]))
        elif self.note_text and now < self.note_until + K["bubble_fade"] and (self.fx.cursor_updates or self.note_live):
            n = min(len(self.note_text), int((now - self.note_t0) / (K["type_min"] + K["type_rand"] / 2)) + 1)
            text = self.note_text[:n]
            alpha = 1.0 if now < self.note_until else max(0.0, 1 - EASE_OUT((now - self.note_until) / K["bubble_fade"]))
        if not text or alpha <= 0:
            return
        fm = QFontMetricsF(self.font)
        lines, cur = [], ""
        for w in text.split():
            trial = (cur + " " + w).strip()
            if fm.horizontalAdvance(trial) > B["max_w"] and cur:
                lines.append(cur)
                cur = w
            else:
                cur = trial
        lines.append(cur)
        lines = lines[-3:]
        tw = max(fm.horizontalAdvance(s) for s in lines)
        px, py = B["pad"]
        w, h = tw + 2 * px, len(lines) * B["line"] + 2 * py
        ax, ay = K["anchor"]
        x, y = ax + 14, ay + K["bub_gap"]
        r = QRectF(x, y, w, h)
        p.save()
        p.setOpacity(alpha * max(0.0, min(1.0, self.opacity)))
        brand.draw_bubble(p, r, radius=B["corner"])   # flat: solid fill + hairline, no gradient or glow
        p.setFont(self.font)
        p.setPen(qc(brand.BUBBLE_TEXT))
        for i, s in enumerate(lines):
            p.drawText(QPointF(x + px, y + py + (i + 1) * B["line"] - 5), s)
        p.restore()


# ---------------------------------------------------------------------------------------------- notch + dock
class Notch(QWidget):
    """Night-sky island at the top of the screen: 60x8 bar at rest, a 32-high strip of sky when active (faint
    twinkling pinpoints, nebula corner glow), and the dock of constellation cards below."""

    def __init__(self, fx):
        super().__init__(None, overlay_window(False))
        self.fx = fx
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.state, self.label = "idle", ""
        self.w = SpringValue(K["n_collapsed"][0], Spring(*K["n_open"]))
        self.h = SpringValue(K["n_collapsed"][1], Spring(*K["n_open"]))
        self.glow_op = 0.0
        self.hover, self.hover_t0, self.exit_t0 = False, None, None
        self.cards: list = []
        self.focus = 0
        self.dock_t = SpringValue(0.0, Spring(*K["d_spring"]))
        self.font = ui_font(13, QFont.DemiBold)
        self.small = ui_font(12)
        rng = random.Random(1435)  # NGC 1435
        self.sky = [(rng.random(), rng.uniform(0.12, 0.88), rng.uniform(0.35, 0.75), rng.uniform(0, 6.3),
                     rng.uniform(0.6, 1.8)) for _ in range(26)]
        self.serial = 0
        # Clear pill under the island (HeyClicky 1.1.6): shown only while something is drawn
        self.pill_v, self.pill_t0, self.pill_hover, self.pill_press_t, self.pill_hv = 0.0, -10.0, False, None, 0.0
        self.pill_font = ui_font(12, QFont.DemiBold)
        # name calling (merope/wake.py, op "wake"): a mic dot while it listens for names, and a soft glow in the
        # companion's colour while a conversation window is open
        self.wake_on, self.wake_open, self.wake_name, self.wake_color, self.wake_v = False, False, "", "", 0.0
        self._place()
        self.show()
        native_setup(self, click_through=False)
        self._mask_key = None
        self._quiet = False
        self.last = time.perf_counter()
        self.timer = frame_timer(self, self._frame, "notch")
        self.timer.start(FRAME_MS)
        self._next_place = 0.0

    def wake(self):
        run_at(self.timer, FRAME_MS)
        self._quiet = False

    def _place(self):
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = scr.geometry()
        r = QRect(g.left(), g.top(), g.width(), 520)
        if r != self.geometry():
            self.setGeometry(r)

    def set_state(self, state, label=""):
        self.state, self.label = state, label or ""

    def _new_card(self, **kw):
        self.serial += 1
        kw.update(paper=PAPER[self.serial % len(PAPER)], seed=self.serial * 7919, t0=time.perf_counter())
        return kw

    def _trim(self):
        answers = [c for c in self.cards if c["kind"] == "answer"]
        for c in answers[7:]:
            self.cards.remove(c)

    def add_card(self, q, a):
        self.cards.insert(0, self._new_card(kind="answer", q=q, a=a))
        self._trim()
        self.focus = 0

    def set_job(self, jid, title, state, detail, agent=None):
        state = state if state in JOB_COLOR else "Working"
        agent = job_agent(agent)
        for c in self.cards:
            if c["kind"] == "job" and c["id"] == jid:
                changed = c["state"] != state
                c.update(title=title or c["title"], state=state, detail=detail if detail is not None else c["detail"],
                         agent=agent or c.get("agent"))
                if changed:
                    c["t0"] = time.perf_counter()
                return changed
        self.cards.insert(0, self._new_card(kind="job", id=jid, title=title or "Job", state=state, detail=detail or "",
                                            agent=agent))
        self.focus = 0
        return True

    def remove_job(self, jid):
        self.cards = [c for c in self.cards if not (c["kind"] == "job" and c["id"] == jid)]
        self.focus = min(self.focus, max(0, len(self.cards) - 1))

    def _working(self):
        return any(c["kind"] == "job" and c["state"] == "Working" for c in self.cards)

    def _labels(self):
        if self.state == "idle":
            if self.wake_open:
                return self.wake_name or "Merope", "Listening"
            if self.hover:
                key = getattr(self, "ptt_label", "") or ("Right Option" if sys.platform == "darwin" else "Right Ctrl")
                return getattr(self, "who", "") or "Merope", f"Hold {key} to talk"
            return "", ""
        names = {"listening": "Listening", "transcribing": "Got it", "thinking": "Thinking",
                 "speaking": getattr(self, "speaker", "") or "Merope", "error": "Error"}  # speaker: op say who
        return names.get(self.state, self.state.title()), self.label

    def _island_rect(self):
        w, h = self.w.x, self.h.x
        return QRectF(self.width() / 2 - w / 2, K["n_gap"], w, h)

    def _pill_rect(self):
        fm = QFontMetricsF(self.pill_font)
        w, h = fm.horizontalAdvance("Clear") + 44, 26.0
        ir = self._island_rect()
        return QRectF(self.width() / 2 - w / 2, ir.bottom() + 8, w, h)

    def _pill_frame(self, now, dt, local):
        dock_open = self.dock_t.x > 0.05 or (self.hover and bool(self.cards))
        want = clear_pill_wanted(self.fx.canvas.marks, dock_open)
        if want and self.pill_v < 0.02 and now - self.pill_t0 > M["hop_dur"]:
            self.pill_t0 = now  # pops in with a hop
        target = 1.0 if want else 0.0
        self.pill_v += (target - self.pill_v) * min(1.0, dt / (0.09 if want else 0.14))
        if abs(self.pill_v - target) < 0.01:
            self.pill_v = target
        over = self.pill_v > 0.5 and self._pill_rect().adjusted(-4, -4, 4, 4).contains(local)
        if over != self.pill_hover:
            self.pill_hover = over
            self.setCursor(Qt.PointingHandCursor if over else Qt.ArrowCursor)
        self.pill_hv += ((1.0 if over else 0.0) - self.pill_hv) * 0.3
        if abs(self.pill_hv - (1.0 if over else 0.0)) < 0.01:
            self.pill_hv = 1.0 if over else 0.0
        return (self.pill_v not in (0.0, 1.0) or now - self.pill_t0 < M["hop_dur"] + 0.05 or self.pill_hv not in (0.0, 1.0)
                or (self.pill_press_t is not None and now - self.pill_press_t < 0.4))

    def _paint_pill(self, p, now):
        if self.pill_v <= 0.01:
            return
        r = self._pill_rect()
        c = r.center()
        u = (now - self.pill_t0) / M["hop_dur"]
        dy, sx, sy = hop_pose(u)
        grow = 0.6 + 0.4 * back_out(min(1.0, u * 1.4), 2.0)
        press = 1 - 0.1 * math.sin(math.pi * min(1.0, (now - self.pill_press_t) / 0.24)) if self.pill_press_t else 1.0
        p.save()
        p.setOpacity(self.pill_v)
        p.translate(c.x(), c.y() + dy * 0.5)
        p.scale(sx * grow * press, sy * grow * press)
        p.translate(-c)
        edge = qc(self.fx.color)
        img, off = shadow_of(r, r.height() / 2, 4.0, 110, self.devicePixelRatio(), dy=3)
        p.drawImage(off, img)
        path = QPainterPath()
        path.addRoundedRect(r, r.height() / 2, r.height() / 2)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0, qc(brand.INDIGO_2).lighter(int(100 + 25 * self.pill_hv)))
        g.setColorAt(1, qc(brand.NIGHT))
        p.fillPath(path, QBrush(g))
        p.setPen(QPen(qc(edge, 0.45 + 0.4 * self.pill_hv), 1))
        p.drawPath(path)
        # a small eraser sweep: a sparkle with a fading tail
        ix, iy = r.left() + 15, c.y()
        p.setPen(QPen(qc(edge, 0.55), 1.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(ix - 7, iy + 4), QPointF(ix - 1, iy + 1))
        p.save()
        p.translate(ix + 1, iy)
        draw_star(p, edge, scale=0.48, glow=0.3 + 0.5 * self.pill_hv, nebula=False)
        p.restore()
        p.setFont(self.pill_font)
        p.setPen(qc(brand.STAR_CORE))
        p.drawText(r.adjusted(24, 0, -8, 0), Qt.AlignCenter, "Clear")
        p.restore()

    def _frame(self):
        now = time.perf_counter()
        dt = min(now - self.last, 0.1)
        self.last = now
        # hover: cursor over the island (kept open within a 24 DIP margin, closes 0.35 s after leaving)
        cx, cy = cursor_pos()
        local = self.mapFromGlobal(QPointF(cx, cy))
        ir = self._island_rect()
        margin = K["n_hover_margin"] if self.hover else 6
        dock_r = self._dock_bounds() if self.hover and self.cards else QRectF()
        inside = ir.adjusted(-margin, -margin, margin, margin).contains(local) or dock_r.contains(local)
        if inside:
            self.exit_t0 = None
            if not self.hover:
                self.hover_t0 = self.hover_t0 or now
                if now - self.hover_t0 > 0.12:
                    self.hover = True
        else:
            self.hover_t0 = None
            if self.hover:
                self.exit_t0 = self.exit_t0 or now
                if now - self.exit_t0 > K["n_exit_delay"]:
                    self.hover, self.exit_t0 = False, None
        # target size
        title, detail = self._labels()
        active = self.state != "idle" or self.hover or self.wake_open
        self.wake_v += ((1.0 if self.wake_open else 0.0) - self.wake_v) * min(1, dt / 0.3)
        if abs(self.wake_v - (1.0 if self.wake_open else 0.0)) < 0.003:
            self.wake_v = 1.0 if self.wake_open else 0.0
        if active:
            fm, fs = QFontMetricsF(self.font), QFontMetricsF(self.small)
            text_w = fm.horizontalAdvance(title) + (fs.horizontalAdvance(detail) + 10 if detail else 0)
            tw = min(max(math.ceil(64 + text_w + 60 + 30) - 60, K["n_strip_min"]), K["n_max_w"])
            th = K["n_strip_h"]
            spring = Spring(*K["n_open"])
        else:
            tw, th = K["n_collapsed"]
            spring = Spring(*K["n_close"])
        self.w.spring = self.h.spring = spring
        self.w.target, self.h.target = tw, th
        self.w.tick(dt)
        self.h.tick(dt)
        g_target = 1.0 if active else 0.0
        self.glow_op += (g_target - self.glow_op) * min(1, dt / 0.25)
        if abs(self.glow_op - g_target) < 0.002:
            self.glow_op = g_target
        self.dock_t.target = 1.0 if (self.hover and self.cards) else 0.0
        self.dock_t.tick(dt)
        pill_moving = self._pill_frame(now, dt, local)
        self._update_mask()
        # repaint only while something moves or shimmers
        moving = (active or not (self.w.settled() and self.h.settled() and self.dock_t.settled())
                  or self.glow_op > 0 or self.hover_t0 is not None or self._working() or pill_moving
                  or self.wake_v not in (0.0, 1.0))
        if moving:
            self.update()
            self._quiet = False
        elif not self._quiet:
            self.update()
            self._quiet = True
        # at rest: ~10 Hz is enough to notice the pointer arriving (hover opens after 0.12 s anyway)
        run_at(self.timer, FRAME_MS if (moving or not self._quiet) else IDLE_POLL_MS)
        if now >= self._next_place:  # follow the cursor's monitor, twice a second
            self._next_place = now + 0.5
            scr = QGuiApplication.screenAt(QCursor.pos())
            if scr and scr.geometry().left() != self.geometry().left():
                self._place()

    # ---- dock geometry -------------------------------------------------------------------------------------
    def _card_poses(self):
        if not self.cards:
            return []
        sw = self.width()
        width_fit = min(max(sw / 1512, 0.7), 1.3)
        fit = 0.85 + 0.15 * min(1.0, width_fit)
        t = self.dock_t.x
        top = K["n_gap"] + K["n_strip_h"] + K["d_top_gap"]
        poses = []
        for i, card in enumerate(self.cards):
            k = i - self.focus
            d = min(abs(k), 3)
            if d >= len(K["d_scales"]) or K["d_opac"][d] <= 0:
                continue
            side = -1 if k > 0 else 1  # older cards fan out to the left
            sc = K["d_scales"][d] * fit
            w, h = K["d_card"][0] * sc, K["d_card"][1] * sc
            cx = sw / 2 + side * K["d_spreads"][d] * width_fit * (1 if d else 0)
            cy = top + h / 2 - K["d_lifts"][d] * fit
            ang = side * -K["d_tilt"] * d
            # entrance: cards drop from the island and grow with the dock spring
            ent = max(0.0, min(1.0, t))
            grow = 0.4 + 0.6 * ent
            poses.append((card, QPointF(sw / 2 + (cx - sw / 2) * ent, K["n_gap"] + (cy - K["n_gap"]) * ent),
                          w * grow, h * grow, ang * ent, K["d_opac"][d] * ent, i, w, h, grow))
        poses.sort(key=lambda p: -abs(p[6] - self.focus))
        return poses

    def _dock_bounds(self):
        r = QRectF()
        for _, c, w, h, *_ in self._card_poses():
            r = r.united(QRectF(c.x() - w / 2 - 12, c.y() - h / 2 - 12, w + 24, h + 24))
        return r

    def _update_mask(self):
        ir = self._island_rect().adjusted(-2, -2, 2, 2)
        reg = QRegion(ir.toAlignedRect())
        if self.pill_v > 0.01:
            reg = reg.united(QRegion(self._pill_rect().adjusted(-8, -6, 8, 10).toAlignedRect()))
        if self.dock_t.x > 0.02:
            for _, c, w, h, *_ in self._card_poses():
                reg = reg.united(QRegion(QRectF(c.x() - w / 2 - 6, c.y() - h / 2 - 6, w + 12, h + 12).toAlignedRect()))
        key = tuple(reg.boundingRect().getRect()) + (reg.rectCount(),)
        if key != self._mask_key:
            self._mask_key = key
            self.setMask(reg)

    # ---- input ---------------------------------------------------------------------------------------------
    def mousePressEvent(self, e):
        pos = e.position()
        if self.pill_v > 0.5 and self._pill_rect().adjusted(-4, -4, 4, 4).contains(pos):
            self.pill_press_t = time.perf_counter()
            c = self.mapToGlobal(self._pill_rect().center().toPoint())
            self.fx.canvas.clear(by_user=True)  # the usual erase animation; emits {"event": "cleared"}
            self.fx.canvas.burst_global(c.x(), c.y() + 6, n=16, speed=90, palette="star", ring=8)
            return
        for card, c, w, h, ang, op, i, *_ in reversed(self._card_poses()):
            if QRectF(c.x() - w / 2, c.y() - h / 2, w, h).contains(pos):
                if i == self.focus:
                    if card["kind"] == "job":
                        emit({"event": "job_click", "id": card["id"]})
                    else:
                        idx = [c2 for c2 in self.cards if c2["kind"] == "answer"].index(card)
                        emit({"event": "card_click", "index": idx})
                else:
                    self.focus = i
                return
        isl = self._island_rect()
        x0, y0 = to_physical(*_xy(self.mapToGlobal(isl.topLeft().toPoint())))
        x1, y1 = to_physical(*_xy(self.mapToGlobal(isl.bottomRight().toPoint())))
        emit({"event": "notch_click", "rect": {"x": int(round(x0)), "y": int(round(y0)),
                                               "w": int(round(x1 - x0)), "h": int(round(y1 - y0))}})

    def wheelEvent(self, e):
        if self.cards:
            self.focus = min(max(self.focus + (1 if e.angleDelta().y() < 0 else -1), 0), len(self.cards) - 1)

    # ---- paint ---------------------------------------------------------------------------------------------
    def paintEvent(self, _):
        count_paint("Notch")
        now = time.perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        self._paint_dock(p, now)
        r = self._island_rect()
        h = r.height()
        radius = h / 2 if h <= 33 else min(22, h / 2)
        island = QPainterPath()
        island.addRoundedRect(r, radius, radius)
        sky = QLinearGradient(r.topLeft(), r.bottomLeft())
        sky.setColorAt(0, QColor(3, 4, 14))
        sky.setColorAt(1, qc(brand.NIGHT))
        p.fillPath(island, QBrush(sky))
        # hairline on the thin bar only: white 24 %, 0.5 px, opacity clamp((16-h)/8)
        hl = max(0.0, min(1.0, (16 - h) / 8))
        if hl > 0:
            c = QColor(255, 255, 255)
            c.setAlphaF(K["n_hairline"] * hl)
            p.setPen(QPen(c, 0.5))
            p.drawPath(island)
            if self._working() and self.state == "idle":
                self._working_sweep(p, island, r, now, hl)
        self._wake_marks(p, island, r, now)
        if h > 14:
            self._stars(p, island, r, now, min(1.0, (h - 14) / 14))
        if h > 20:
            self._contents(p, r, now)
        self._paint_pill(p, now)
        p.end()

    def _wake_marks(self, p, island, r, now):
        """Name calling: a soft breathing glow in the companion's colour while its window is open, and a 3 DIP
        mic dot at the island's right end whenever name listening is on."""
        col = QColor(self.wake_color or self.fx.color)
        if not col.isValid():
            col = QColor(self.fx.color)
        if self.wake_v > 0.01:
            breathe = 0.75 + 0.25 * math.sin(2 * math.pi * now / 2.4)
            g = QRadialGradient(QPointF(r.center().x(), r.bottom()), max(r.width() * 0.55, 40))
            g.setColorAt(0, qc(col, 0.34 * breathe * self.wake_v))
            g.setColorAt(0.6, qc(col, 0.12 * breathe * self.wake_v))
            g.setColorAt(1, qc(col, 0.0))
            p.save()
            p.setClipPath(island)
            p.fillRect(r, QBrush(g))
            p.setPen(QPen(qc(col, 0.55 * self.wake_v), 0.8))
            p.drawPath(island)
            p.restore()
        if self.wake_on:
            rad = 1.5 if r.height() < 14 else 2.2
            cx = r.right() - (5 if r.height() < 14 else 9)
            cy = r.center().y() if r.height() < 14 else r.top() + 8
            p.save()
            p.setPen(Qt.NoPen)
            p.setBrush(qc(col, 0.55 + 0.4 * self.wake_v))
            p.drawEllipse(QPointF(cx, cy), rad, rad)
            p.restore()

    def _stars(self, p, island, r, now, a):
        p.save()
        p.setClipPath(island)
        col = qc(brand.STARLIGHT)
        for u, v, rad, ph, sp in self.sky:
            tw = 0.5 + 0.5 * math.sin(ph + now * sp * 2.2)
            draw_pinpoint(p, r.left() + 8 + u * (r.width() - 16), r.top() + v * r.height(), rad * (0.8 + 0.3 * tw),
                          col, a * (0.18 + 0.5 * tw * tw))
        p.restore()

    def _working_sweep(self, p, island, r, now, vis):
        """NotchWorkingSweep: green fill .26, hairline .75, a 30 DIP light band crossing in 1.1 s every 1.6 s."""
        green, mint = QColor("#1ACB4B"), QColor("#B8FFCB")
        p.save()
        p.setOpacity(vis)
        p.setClipPath(island)
        p.fillPath(island, qc(green, 0.26))
        ph = (now - K["sw_delay"]) % K["sw_loop"]
        if ph < K["sw_cross"]:
            u = EASE_IN_OUT(ph / K["sw_cross"])
            bw = K["sw_band"]
            x = r.left() - bw + (r.width() + bw) * u
            g = QLinearGradient(QPointF(x, 0), QPointF(x + bw, 0))
            for stop, c, al in ((0, green, 0), (.28, green, .5), (.5, mint, .95), (.72, green, .5), (1, green, 0)):
                g.setColorAt(stop, qc(c, al))
            p.fillRect(QRectF(x, r.top(), bw, r.height()), QBrush(g))
        p.setPen(QPen(qc(green, 0.75), 0.5))
        p.drawPath(island)
        p.restore()

    def _corner_glow(self, p, island, r, now):
        """Three soft colour blobs anchored at the island's bottom-right corner, faded by a radial mask
        (NotchCornerGlow: mask centred at (w, h), radius 1.6*h, recovered stops)."""
        key = self.state if self.state in GLOW_STATE else ("peek" if self.hover else None)
        if not key:
            return
        P, S, T, op, style, cycle, amp, (pc, pcen, pamp) = GLOW_STATE[key]
        pulse = pcen + pamp * math.sin(2 * math.pi * now / pc)
        dpr = self.devicePixelRatio()
        w, h = r.width(), r.height()
        img = QImage(max(1, int(w * dpr)), max(1, int(h * dpr)), QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(0)
        ip = QPainter(img)
        ip.setRenderHint(QPainter.Antialiasing)
        reach = 1.6 * max(h, 20)
        for (xf, yf, rf, a), col in zip(((0.05, 1, 1.05, 1), (0.22, 0.95, 0.85, 1), (0.42, 0.92, 0.65, 0.9)), (P, S, T)):
            ph = 2 * math.pi * now / cycle + xf * 9
            if style == "orbit":
                ox, oy = amp * math.cos(ph), amp * 0.5 * math.sin(ph)
            elif style == "wave":
                ox, oy = amp * math.sin(ph), 0.0
            else:
                ox, oy = 0.0, 0.0
            rad = max(h, 40) * rf * 1.6 * (1 + (0.08 * math.sin(ph) if style == "pulse" else 0))
            cx, cy = w - xf * reach * 2 + ox, yf * h + oy
            g = QRadialGradient(QPointF(cx, cy), rad)
            for stop, fac in zip((0, .22, .41, .53, .625, .75, .875, 1), (.82, .76, .58, .42, .30, .16, .06, 0)):
                c = QColor.fromRgbF(*col)
                c.setAlphaF(max(0.0, min(1.0, fac * a)))
                g.setColorAt(stop, c)
            ip.fillRect(QRectF(0, 0, w, h), QBrush(g))
        mask = QRadialGradient(QPointF(w, h), reach * 1.6)
        for stop, al in zip((0, .42, .55, .68, .8, .9, .97, 1), (1, 1, .88, .65, .38, .18, .05, 0)):
            mask.setColorAt(stop, QColor(0, 0, 0, int(255 * al)))
        ip.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        ip.fillRect(QRectF(0, 0, w, h), QBrush(mask))
        ip.end()
        p.save()
        p.setClipPath(island)
        p.setOpacity(max(0.0, min(1.0, op * pulse * self.glow_op)))
        p.drawImage(r.topLeft(), img)
        p.restore()

    def _contents(self, p, r, now):
        title, detail = self._labels()
        a = max(0.0, min(1.0, (r.height() - 20) / 10))
        p.save()
        p.setOpacity(a)
        x = r.left() + 14
        col = QColor(self.fx.color)
        if self.wake_open and self.state == "idle" and QColor(self.wake_color).isValid():
            col = QColor(self.wake_color)   # the companion listening for a follow-up
        # state glyph: Merope's star, twinkling
        p.save()
        p.translate(x + 7, r.center().y())
        tw = 1 + 0.06 * math.sin(2 * math.pi * now / M["tw_period"])
        draw_star(p, col, scale=0.8 * tw, glow=0.8)
        p.restore()
        x += 22
        p.setFont(self.font)
        p.setPen(QColor(C["text"]))
        fm = QFontMetricsF(self.font)
        avail = r.right() - 14 - 30 - 10 - x
        title_el = fm.elidedText(title, Qt.ElideRight, avail)
        p.drawText(QPointF(x, r.center().y() + fm.ascent() / 2 - 1.5), title_el)
        x += fm.horizontalAdvance(title_el) + 8
        if detail and x < r.right() - 60:
            p.setFont(self.small)
            fs = QFontMetricsF(self.small)
            p.setPen(qc(brand.MIST))
            p.drawText(QPointF(x, r.center().y() + fs.ascent() / 2 - 1.5),
                       fs.elidedText(detail, Qt.ElideRight, r.right() - 14 - 30 - 10 - x))
        # indicator, 30 DIP at the right
        ix = r.right() - 14 - 30
        if self.state in ("listening", "speaking", "transcribing"):
            for i, w in enumerate(K["wave_w"]):
                hh = 3 + 8 * w * (0.5 + 0.5 * math.sin(now * (7 if self.state == "speaking" else 5) + i * 0.9))
                path = QPainterPath()
                path.addRoundedRect(QRectF(ix + 4 + i * 4.5, r.center().y() - hh / 2, 2, hh), 1, 1)
                p.fillPath(path, col)
        elif self.state == "thinking":
            for i in range(3):
                ph = (now * 1.6 - i * 0.22) % 1.0
                draw_pinpoint(p, ix + 7 + i * 8, r.center().y(), 1.3, col, 0.35 + 0.65 * (1 - ph), cross=ph < 0.25)
        p.restore()

    # ---- dock cards ------------------------------------------------------------------------------------------
    def _constellation(self, p, r, seed, a=1.0):
        """A small seeded constellation in the card's lower right: thin lines, gold and indigo stars."""
        rng = random.Random(seed)
        n = rng.randint(5, 7)
        box = QRectF(r.right() - r.width() * 0.36, r.bottom() - r.height() * 0.5, r.width() * 0.3, r.height() * 0.42)
        pts = [QPointF(box.left() + rng.random() * box.width(), box.top() + rng.random() * box.height())
               for _ in range(n)]
        pts.sort(key=lambda q: q.x())
        p.setPen(QPen(QColor(35, 42, 102, int(60 * a)), max(0.6, r.width() / 494)))
        for q0, q1 in zip(pts, pts[1:]):
            p.drawLine(q0, q1)
        if n > 5:
            p.drawLine(pts[1], pts[-2])
        for i, q in enumerate(pts):
            rad = max(0.8, r.width() / 494 * (2.6 if i == 2 else 1.7))
            p.setPen(Qt.NoPen)
            p.setBrush(qc(brand.GOLD, 0.9 * a) if i == 2 else QColor(35, 42, 102, int(150 * a)))
            p.drawEllipse(q, rad, rad)
        p.setBrush(Qt.NoBrush)

    def _paint_dock(self, p, now):
        if self.dock_t.x <= 0.02:
            return
        dpr = self.devicePixelRatio()
        for card, c, _w, _h, ang, op, i, w, h, grow in self._card_poses():
            if op <= 0.01:
                continue
            p.save()
            p.setOpacity(op)
            p.translate(c)
            p.rotate(ang)
            p.scale(grow, grow)
            r = QRectF(-w / 2, -h / 2, w, h)
            img, off = shadow_of(r, 12, 8, 110, dpr, dy=4)
            p.drawImage(off, img)
            body = QPainterPath()
            body.addRoundedRect(r, 12, 12)
            paper = QLinearGradient(r.topLeft(), r.bottomRight())
            paper.setColorAt(0, QColor(card["paper"]).lighter(103))
            paper.setColorAt(1, QColor(card["paper"]).darker(103))
            p.fillPath(body, QBrush(paper))
            sc = w / K["d_card"][0]
            title_h = K["d_title_h"] * sc / K["d_scales"][0]
            p.setClipPath(body)
            # the title band is a strip of night sky
            g = QLinearGradient(r.topLeft(), r.topRight())
            g.setColorAt(0, qc(brand.INDIGO))
            g.setColorAt(0.5, qc(brand.INDIGO_2))
            g.setColorAt(1, qc(brand.INDIGO))
            band = QRectF(r.left(), r.top(), w, title_h)
            p.fillRect(band, QBrush(g))
            rng = random.Random(card["seed"])
            for _ in range(9):
                draw_pinpoint(p, band.left() + rng.random() * w, band.top() + rng.uniform(0.15, 0.85) * title_h,
                              max(0.35, 0.55 * sc / 0.7), qc(brand.STARLIGHT), rng.uniform(0.25, 0.6))
            if card["kind"] == "job" and card["state"] == "Working":
                self._card_sweep(p, band, now)
            self._constellation(p, r, card["seed"])
            agent = card.get("agent") if card["kind"] == "job" else None
            if agent:  # the agent's colour is the card's accent: a hairline under the band and a left edge
                ac = QColor(agent["color"])
                p.fillRect(QRectF(r.left(), band.bottom() - max(1.5, 3 * sc), w, max(1.5, 3 * sc)), qc(ac, 0.95))
                p.fillRect(QRectF(r.left(), band.bottom(), max(2.0, 5 * sc), h - title_h), qc(ac, 0.85))
            p.setClipping(False)
            if card["kind"] == "job":
                self._job_badge(p, card, band, sc, now)
            if agent and not (i == self.focus and w > 200):  # side cards: just the agent's star in the band
                p.save()
                p.translate(band.left() + 10 * sc / 0.7, band.center().y())
                agent_star(p, QColor(agent["color"]), max(0.45, 0.9 * sc / 0.7))
                p.restore()
            if i == self.focus and w > 200:
                k = sc / K["d_scales"][0]
                f1 = ui_font(max(10, int(13 * k)), QFont.DemiBold)
                p.setFont(f1)
                p.setPen(qc(brand.STAR_CORE))
                fm = QFontMetricsF(f1)
                q = card["title"] if card["kind"] == "job" else card["q"]
                right_pad = 120 * k if card["kind"] == "job" else 14
                tx = r.left() + 14
                if agent:  # a small star in the agent's colour next to its name
                    p.save()
                    p.translate(tx + 6 * k, r.top() + title_h / 2)
                    agent_star(p, QColor(agent["color"]), 0.95 * k)
                    p.restore()
                    tx += 18 * k
                    if agent["name"] and not q.startswith(agent["name"]):
                        q = f"{agent['name']} \u00b7 {q}"
                p.drawText(QPointF(tx, r.top() + title_h / 2 + fm.ascent() / 2 - 2),
                           fm.elidedText(q, Qt.ElideRight, w - 28 - right_pad - (tx - r.left() - 14)))
                f2 = ui_font(max(10, int(13 * k)))
                p.setFont(f2)
                p.setPen(qc(brand.INK))
                body_text = card["detail"] if card["kind"] == "job" else card["a"]
                p.drawText(QRectF(r.left() + 14, r.top() + title_h + 10, w - 28, h - title_h - 20),
                           Qt.TextWordWrap, body_text)
            p.setPen(QPen(QColor(9, 12, 36, 34), 1))
            p.drawPath(body)
            p.restore()

    def _card_sweep(self, p, band, now):
        ph = now % K["sw_loop"]
        if ph >= K["sw_cross"]:
            return
        u = EASE_IN_OUT(ph / K["sw_cross"])
        bw = max(30.0, band.width() * 0.22)
        x = band.left() - bw + (band.width() + bw) * u
        g = QLinearGradient(QPointF(x, 0), QPointF(x + bw, 0))
        green, mint = QColor("#1ACB4B"), QColor("#B8FFCB")
        for stop, c, al in ((0, green, 0), (.5, mint, .45), (1, green, 0)):
            g.setColorAt(stop, qc(c, al))
        p.fillRect(QRectF(x, band.top(), bw, band.height()), QBrush(g))

    def _job_badge(self, p, card, band, sc, now):
        k = sc / K["d_scales"][0]
        st = card["state"]
        col = QColor(JOB_COLOR[st])
        f = ui_font(max(8, int(11 * k)), QFont.DemiBold)
        fm = QFontMetricsF(f)
        text = JOB_LABEL[st]
        h = max(10.0, 20 * k)
        w = fm.horizontalAdvance(text) + 26 * k if k > 0.5 else h
        r = QRectF(band.right() - w - 10 * k, band.center().y() - h / 2, w, h)
        pop = 1 + 0.18 * math.sin(math.pi * min(1.0, (now - card["t0"]) / 0.35))
        p.save()
        p.translate(r.center())
        p.scale(pop, pop)
        p.translate(-r.center())
        path = QPainterPath()
        path.addRoundedRect(r, h / 2, h / 2)
        p.fillPath(path, qc(col, 0.22))
        p.setPen(QPen(qc(col, 0.9), 1))
        p.drawPath(path)
        dot = QPointF(r.left() + h / 2, r.center().y())
        pulse = 0.5 + 0.5 * math.sin(now * 6) if st in ("Working", "NeedsYou") else 1.0
        draw_pinpoint(p, dot.x(), dot.y(), max(1.0, 2.2 * k), col, 0.6 + 0.4 * pulse, cross=st == "Done")
        if k > 0.5:
            p.setFont(f)
            p.setPen(qc(brand.STAR_CORE))
            p.drawText(r.adjusted(h * 0.9, 0, -6 * k, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.restore()


# ---------------------------------------------------------------------------------------------- captions
class Caption(QWidget):
    """Captions at the bottom centre of the active monitor while Merope talks, word by word in step with the
    audio: every word of the line is laid out at once, unspoken words dim (0.34), each fades up over 0.32 s at
    its share of the line's audio length (HeyClicky LiveCaption). Click-through, hidden from capture."""

    def __init__(self, fx):
        super().__init__(None, overlay_window(True))
        self.fx = fx
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.font = ui_font(CAP["font"], CAP["weight"])
        self.fm = QFontMetricsF(self.font)
        self.text, self.words, self.pages = "", [], []
        self.t0 = self.reveal = 0.0
        self.hold_until = 0.0
        self.shown_t0, self.hide_t0 = None, None
        self.prev = None          # (page, faded-at) of the line being replaced
        self.page_i, self.page_t0 = 0, 0.0
        self.w = SpringValue(0.0, Spring(*CAP["spring"]))
        self.h = SpringValue(0.0, Spring(*CAP["spring"]))
        self._place()
        # not shown until a line is spoken: an empty translucent window can render as a black rectangle
        native_setup(self)
        self.timer = frame_timer(self, self._frame, "caption")

    # ---- placement
    def _place(self):
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g, a = scr.geometry(), scr.availableGeometry()
        self.screen_w = g.width()
        bottom = min(g.bottom() - CAP["bottom"], a.bottom() - 12)
        h = 220
        self.setGeometry(QRect(g.left(), int(bottom - h), g.width(), h))
        self.base_y = float(h)  # the plate's bottom edge in widget coordinates

    # ---- layout: words -> lines (max width) -> pages of 2 lines
    def _layout(self, text):
        maxw = max(40.0, min(CAP["max_w"], self.screen_w * CAP["max_frac"]) - 2 * CAP["pad"][0])
        space = self.fm.horizontalAdvance(" ")
        lines, cur, cur_w, chars = [], [], 0.0, 0
        words = []
        for tok in text.split():
            ww = self.fm.horizontalAdvance(tok)
            if cur and cur_w + space + ww > maxw:
                lines.append(cur)
                cur, cur_w = [], 0.0
            words.append({"t": tok, "w": ww, "c": chars})
            chars += len(tok) + 1
            cur.append(len(words) - 1)
            cur_w += (space if len(cur) > 1 else 0) + ww
        if cur:
            lines.append(cur)
        total = max(1, chars)
        for wd in words:
            wd["f"] = wd["c"] / total  # when (fraction of the line's audio) this word is heard
        pages = [lines[i:i + CAP["max_lines"]] for i in range(0, len(lines), CAP["max_lines"])]
        return words, pages, space

    def _page_size(self, page):
        lh = self.fm.height() + CAP["line_gap"]
        widths = [sum(self.words[i]["w"] for i in ln) + self.space * (len(ln) - 1) for ln in page]
        return max(widths) + 2 * CAP["pad"][0], len(page) * lh - CAP["line_gap"] + 2 * CAP["pad"][1]

    # ---- commands
    def show_line(self, text, dur=None):
        text = " ".join(str(text or "").split())
        if not text:
            return
        now = time.perf_counter()
        if not self.isVisible() or self.shown_t0 is None or self.hide_t0 is not None:
            self._place()
        showing = self.shown_t0 is not None and self.hide_t0 is None
        if showing and self.pages:
            self.prev = (self.pages[self.page_i], self.words, now)
        else:
            self.prev = None
        self.text = text
        self.words, self.pages, self.space = self._layout(text)
        self.page_i = 0
        self.starts_after = CAP["words_in_delay"] if showing else 0.0
        self.t0 = now + self.starts_after
        self.page_t0 = self.t0
        est = len(self.words) / (CAP["wps"] * float(getattr(self.fx, "speed", 1.0) or 1.0))
        self.set_timing(text, float(dur) if dur else est)
        w, h = self._page_size(self.pages[0])
        if showing:
            self.w.target, self.h.target = w, h
        else:
            self.w.x, self.h.x, self.w.v, self.h.v = w, h, 0.0, 0.0
            self.w.target, self.h.target = w, h
            self.shown_t0 = now
        self.hide_t0 = None
        if not self.isVisible():
            self.show()
        self.timer.start(16)

    def set_timing(self, text, dur):
        if " ".join(str(text or "").split()) != self.text or not self.text:
            return
        self.reveal = max(0.3, float(dur))
        self.hold_until = self.t0 + max(CAP["hold_min"], self.reveal + CAP["hold_extra"])

    def hide_now(self):
        if self.shown_t0 is not None and self.hide_t0 is None:
            self.hide_t0 = time.perf_counter()
            self.timer.start(16)

    # ---- frame
    def _frame(self):
        now = time.perf_counter()
        dt = 1 / 60
        self.w.tick(dt)
        self.h.tick(dt)
        if self.shown_t0 is None:
            self.timer.stop()
            return
        if self.hide_t0 is None and now >= self.hold_until:
            self.hide_t0 = now
        if self.hide_t0 is not None and now - self.hide_t0 > CAP["hide"] + 0.05:
            self.shown_t0 = self.hide_t0 = self.prev = None
            self.text, self.words, self.pages = "", [], []
            self.timer.stop()
            self.hide()
            return
        # page through long lines in step with the audio
        if len(self.pages) > 1 and self.reveal:
            prog = (now - self.t0) / self.reveal
            want = self.page_i
            for i, pg in enumerate(self.pages):
                if self.words[pg[0][0]]["f"] <= prog + 0.02:
                    want = i
            if want != self.page_i:
                self.prev = (self.pages[self.page_i], self.words, now)
                self.page_i, self.page_t0 = want, now + CAP["words_in_delay"]
                self.w.target, self.h.target = self._page_size(self.pages[want])
        self.update()

    # ---- paint
    def paintEvent(self, _):
        count_paint("Caption")
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if self.shown_t0 is None or not self.pages:
            p.end()
            return
        now = time.perf_counter()
        su = min(1.0, (now - self.shown_t0) / CAP["show"])
        op = EASE_OUT(su)
        rise = CAP["rise"] * (1 - EASE_OUT(su))
        if self.hide_t0 is not None:
            op *= max(0.0, 1 - EASE_IN(min(1.0, (now - self.hide_t0) / CAP["hide"])))
        if op <= 0.002:
            p.end()
            return
        w, h = max(self.w.x, 10.0), max(self.h.x, 10.0)
        r = QRectF(self.width() / 2 - w / 2, self.base_y - h - 12 + rise, w, h)
        rad = min(CAP["corner"], h / 2)
        p.setOpacity(op)
        brand.draw_bubble(p, r, radius=rad)   # the flat plate: solid fill + hairline, no shadow
        p.setFont(self.font)
        core = QColor(brand.BUBBLE_TEXT)
        # the line being replaced fades out (0.14 s)
        if self.prev is not None:
            page, words, t_out = self.prev
            a = 1 - EASE_IN(min(1.0, (now - t_out) / CAP["words_out"]))
            if a > 0:
                self._draw_page(p, page, words, r, lambda wd: a, core, op)
            else:
                self.prev = None
        page = self.pages[self.page_i]
        fade_in = EASE_OUT(min(1.0, max(0.0, now - self.page_t0) / CAP["words_in"])) if self.prev is not None or             self.page_i else 1.0

        def alpha(wd):
            t = self.t0 + wd["f"] * self.reveal
            spoken = EASE_OUT(min(1.0, max(0.0, (now - t) / CAP["word_fade"])))
            return (CAP["unspoken"] + (1 - CAP["unspoken"]) * spoken) * fade_in
        self._draw_page(p, page, self.words, r, alpha, core, op)
        p.end()

    def _draw_page(self, p, page, words, r, alpha, color, op):
        lh = self.fm.height() + CAP["line_gap"]
        y = r.top() + CAP["pad"][1] + self.fm.ascent()
        for ln in page:
            lw = sum(words[i]["w"] for i in ln) + self.space * (len(ln) - 1)
            x = r.center().x() - lw / 2
            for i in ln:
                wd = words[i]
                a = alpha(wd)
                if a > 0.003:
                    c = QColor(color)
                    c.setAlphaF(max(0.0, min(1.0, a)))
                    p.setPen(c)
                    p.drawText(QPointF(x, y), wd["t"])
                x += wd["w"] + self.space
            y += lh


# ---------------------------------------------------------------------------------------------- tray
def star_icon() -> QIcon:
    icon = QIcon()
    for n in (16, 20, 24, 32, 40, 48, 64, 256):
        icon.addPixmap(QPixmap.fromImage(brand.render_icon(n)))
    return icon


MENU_STYLE = f"""
QMenu {{ background: {brand.INDIGO}; color: {brand.STAR_CORE}; border: 1px solid {brand.INDIGO_2};
         border-radius: 8px; padding: 6px; font-family: 'Segoe UI Variable Text'; font-size: 13px; }}
QMenu::item {{ padding: 6px 22px 6px 14px; border-radius: 5px; }}
QMenu::item:selected {{ background: {brand.INDIGO_2}; color: white; }}
QMenu::separator {{ height: 1px; background: {brand.INDIGO_2}; margin: 5px 8px; }}
"""


RECENT_MAX = 5    # tray: recent chats and jobs (Grok Bot shows 5)


def recent_text(item: dict) -> str:
    """A tray row: "● Title" when it has news for you, "Title · working…" while a helper works on it."""
    title = " ".join(str(item.get("title") or "Conversation").split())
    if len(title) > 42:
        title = title[:41].rstrip() + "…"
    if item.get("working"):
        title += "  ·  working…"
    return ("●  " if item.get("unread") else "     ") + title


class Tray(QObject):
    """The tray menu, Grok Bot short: Ask Merope… (the floating ask bar), up to 5 recent chats and jobs (op
    "tray_recent"), Open, Settings…, Quit. Everything else lives in the app (Pause listening and the tour in
    Settings › General, Listen for names in Settings › Calling, Help in the window); their actions stay as objects
    so the "paused" / "wake" ops still keep their state."""
    def __init__(self):
        super().__init__()
        self.paused = False
        self.unread = 0
        self.icon = QSystemTrayIcon(star_icon())
        self.icon.setToolTip("Merope")
        self.menu = QMenu()
        self.menu.setStyleSheet(MENU_STYLE)
        self.a_ask = QAction("Ask Merope…", self.menu)
        self.a_ask.triggered.connect(lambda: emit({"event": "tray_ask"}))
        self.recent_head = QAction("Recent", self.menu)
        self.recent_head.setEnabled(False)
        self.recent_head.setVisible(False)
        self.recent: list[QAction] = []
        self.a_open = QAction("Open Merope", self.menu)
        self.a_settings = QAction("Settings…", self.menu)
        self.a_help = QAction("Help", self.menu)
        self.a_tour = QAction("Replay the tour", self.menu)
        self.a_pause = QAction("Pause listening", self.menu)
        self.a_wake = QAction("Listen for names", self.menu)   # merope/wake.py (op "wake" keeps it in step)
        self.a_wake.setCheckable(True)
        self.a_wake.setVisible(False)
        self.a_wake.triggered.connect(lambda on: emit({"event": "tray_wake", "on": bool(on)}))
        self.a_quit = QAction("Quit", self.menu)
        self.a_open.triggered.connect(lambda: emit({"event": "tray_open"}))
        self.a_settings.triggered.connect(lambda: emit({"event": "tray_open", "page": "settings"}))
        self.a_help.triggered.connect(lambda: emit({"event": "tray_open", "page": "help"}))
        self.a_tour.triggered.connect(lambda: emit({"event": "tray_tour"}))
        self.a_pause.triggered.connect(self._pause)
        self.a_quit.triggered.connect(lambda: emit({"event": "tray_quit"}))
        self.menu.addAction(self.a_ask)
        self.recent_sep = self.menu.addSeparator()
        self.recent_sep.setVisible(False)
        self.menu.addAction(self.recent_head)
        self.recent_end = self.menu.addSeparator()
        self.menu.addAction(self.a_open)
        self.menu.addAction(self.a_settings)
        self.menu.addSeparator()
        self.menu.addAction(self.a_quit)
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.icon.show()

    def _activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            emit({"event": "tray_open"})

    def _pause(self):
        self.set_paused(not self.paused)
        emit({"event": "tray_pause", "paused": self.paused})

    def set_paused(self, paused):
        self.paused = bool(paused)
        self.a_pause.setText("Resume listening" if self.paused else "Pause listening")
        self._tooltip()

    def _tooltip(self):
        tip = "Merope (paused)" if self.paused else "Merope"
        self.icon.setToolTip(f"{tip} ({self.unread})" if self.unread else tip)

    def set_recent(self, items, ask_key: str = ""):
        """op "tray_recent": items [{kind: "chat"|"job", id, title, unread, working}] newest first; ask_key labels
        Ask Merope… with its shortcut. Clicking a row emits tray_item {page, args}: the window opens on it."""
        self.a_ask.setText("Ask Merope…" + (f"	{ask_key}" if ask_key else ""))
        for a in self.recent:
            self.menu.removeAction(a)
            a.deleteLater()
        self.recent = []
        items = [i for i in (items or []) if isinstance(i, dict) and i.get("id")][:RECENT_MAX]
        for it in items:
            a = QAction(recent_text(it), self.menu)
            if it.get("kind") == "job":
                ev = {"event": "tray_item", "page": "jobs", "args": {"select": str(it["id"])}}
            else:
                ev = {"event": "tray_item", "page": "chat", "args": {"session": str(it["id"])}}
            a.triggered.connect(lambda _=False, ev=ev: emit(ev))
            self.menu.insertAction(self.recent_end, a)
            self.recent.append(a)
        self.recent_head.setVisible(bool(items))
        self.recent_sep.setVisible(bool(items))
        self.unread = sum(1 for i in items if i.get("unread"))
        self._tooltip()


# ---------------------------------------------------------------------------------------------- process
class StarHome(QWidget):
    """A star on the left edge of the screen that talks to you: while Merope speaks, the star glows and a speech
    bubble beside it shows what she says (the last few words fit; it fades 3 s after the line). Click-through,
    hidden from capture. Switch off with config overlay.star_home = false (fx op "config" star_home)."""
    W, H, PAD, MAXW = 360, 230, 12, 250

    def __init__(self, fx):
        super().__init__(None, overlay_window(True))
        self.fx = fx
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.font = ui_font(14, QFont.DemiBold)
        self.text, self.color = "", QColor(brand.DEFAULT_COLOR)
        self.t0 = self.end = self.hide_at = 0.0
        self.alpha = 0.0
        self.on = True
        native_setup(self)
        self.timer = frame_timer(self, self._frame, "star_home")
        self.alpha = 0.6
        self._place()
        self.show()                  # always visible: a dim resting star, brighter with a bubble while she talks
        self.timer.start(33)

    def _place(self):
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = scr.geometry()
        self.setGeometry(QRect(g.left() + 6, g.top() + int(g.height() * 0.62), self.W, self.H))

    def show_line(self, text, dur=None, color=None):
        text = " ".join(str(text or "").split())
        if not text or not self.on:
            return
        now = time.perf_counter()
        if color:
            self.color = QColor(color)
        self._place()
        self.text = text
        n = max(1, len(text.split()))
        d = float(dur) if dur else n / 2.6
        self.t0, self.end = now, now + d
        self.hide_at = now + d + 3.0
        if not self.isVisible():
            self.show()
        run_at(self.timer, FRAME_MS)

    def hide_now(self):
        self.hide_at = min(self.hide_at, time.perf_counter()) if self.hide_at else 0.0
        if self.isVisible():
            run_at(self.timer, 33)      # fade back to the resting star, then stop

    def set_on(self, on):
        self.on = bool(on)
        if self.on:
            self.show()
            run_at(self.timer, 33)
        else:
            self.hide_now()
            self.timer.stop()
            self.hide()

    def _frame(self):
        now = time.perf_counter()
        talking = now < self.hide_at
        want = 1.0 if talking else 0.6
        self.alpha += (want - self.alpha) * 0.18
        if not talking and abs(self.alpha - want) < 0.004:
            self.alpha = want
            self.update()          # the resting star, painted once
            self.timer.stop()      # show_line / set_on start it again
            return
        run_at(self.timer, FRAME_MS if talking else 33)
        self.update()

    def _shown_text(self, now):
        words = self.text.split()
        frac = 1.0 if self.end <= self.t0 else min(1.0, max(0.0, (now - self.t0) / (self.end - self.t0)))
        return " ".join(words[:max(1, int(round(len(words) * frac)))])

    def paintEvent(self, _e):
        count_paint("StarHome")
        if self.alpha <= 0.01:
            return
        now = time.perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(self.alpha)
        speaking = now < self.end
        talking = now < self.hide_at
        cy = self.H / 2
        pulse = 1.0 + (0.12 * math.sin(now * 7) if speaking else 0.0)
        p.save()
        p.translate(34, cy)
        draw_star(p, self.color, scale=2.2 * pulse, glow=1.3 if speaking else 0.8)
        p.restore()
        if not talking:
            p.end()
            return
        # bubble: wrap the text shown so far, keep the last 6 lines
        fm = QFontMetricsF(self.font)
        r = fm.boundingRect(QRectF(0, 0, self.MAXW, 1000), int(Qt.TextWordWrap), self._shown_text(now))
        lh = fm.height()
        lines = max(1, round(r.height() / lh))
        shown = self._shown_text(now)
        if lines > 6:
            r = QRectF(0, 0, r.width(), lh * 6)
        bw, bh = r.width() + 2 * self.PAD + 2, r.height() + 2 * self.PAD
        bx, by = 66.0, cy - bh / 2
        box = QRectF(bx, by, bw, bh)
        path = QPainterPath()
        path.addRoundedRect(box, brand.BUBBLE_RADIUS, brand.BUBBLE_RADIUS)
        tail = QPainterPath()
        tail.moveTo(bx + 1, cy - 7)
        tail.lineTo(bx - 9, cy)
        tail.lineTo(bx + 1, cy + 7)
        tail.closeSubpath()
        path = path.united(tail)
        p.setPen(QPen(brand.bubble_border(), 1))     # the flat bubble (brand.draw_bubble) with its tail
        p.setBrush(brand.bubble_fill())
        p.drawPath(path)
        p.setPen(QColor(brand.BUBBLE_TEXT))
        p.setFont(self.font)
        flags = int(Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignBottom)
        p.drawText(QRectF(bx + self.PAD, by + self.PAD, r.width() + 2, r.height()), flags, shown)
        p.end()


class Fx(QObject):
    command = Signal(object)

    def __init__(self, tray=True):
        super().__init__()
        self.color = QColor(brand.DEFAULT_COLOR)
        self.clear_after = 12.0
        self.captions, self.cursor_updates, self.hide_cursor = True, True, False
        self.shake_detach, self.highlight = True, True
        self.cursor_when_acting = True   # overlay.cursor_when_acting: an arrow while she acts, the star otherwise
        self.reduce_motion = fx_cursor.system_reduced_motion()
        self.scroll_follow, self.multi_color = True, True
        self.sound = Sounds()
        self.canvas = Canvas(self)
        self.buddy = Buddy(self)
        self.notch = Notch(self)
        self.caption = Caption(self)
        self.star_home = StarHome(self)
        self._job_state = {}
        self.tasks = TaskRail(overlay_window(False), lambda w: native_setup(w, click_through=False),
                              panel_setup=panel_setup)   # the helpers dock + its chat panel (fx_tasks.py)
        FRAME_TIMERS.append(("tasks", self.tasks.timer))
        self.halo = Halo(overlay_window(True), native_setup, lambda: self.color, IS_MAC, emit=emit)   # control halo (fx_halo.py)
        FRAME_TIMERS.append(("halo", self.halo.timer))
        self.tasks.on_glow = self.sound.glow   # soft chime exactly when a ring's completion glow fires
        self.tray = None
        self.hl_front = False
        if tray:
            try:
                self.tray = Tray()
            except Exception as e:  # noqa: BLE001
                print(f"[fx] tray: {e}", file=sys.stderr, flush=True)
        self.command.connect(self.handle)
        self._idle_timer = QTimer(self)                  # the frame budget, logged to data/merope-fx.log
        self._idle_timer.timeout.connect(self._idle_check)
        self._idle_timer.start(IDLE_REPORT_S * 1000)
        threading.Thread(target=self._read_stdin, daemon=True).start()
        threading.Thread(target=self._watch_owner, daemon=True).start()

    def stack_highlight(self, front: bool):
        """While push-to-talk is held the highlight canvas goes above the pill and the job cards (so you can
        highlight on and over them); on release the cards are put back on top of it, in creation order.
        NOACTIVATE | NOMOVE | NOSIZE and no SHOWWINDOW: hidden windows stay hidden (no ghosts)."""
        if front == self.hl_front:
            return
        self.hl_front = front
        flags = 0x0002 | 0x0001 | 0x0010 | 0x0200
        order = [self.canvas] if front else [self.canvas, self.buddy, self.notch, self.caption, self.star_home, self.tasks]
        if IS_MAC:   # orderFrontRegardless in the same order (no activation, hidden windows stay hidden)
            from .plat import mac
            mac.order_front_all([int(w.winId()) for w in order if w.testAttribute(Qt.WA_WState_Created)])
            return
        for w in order:
            try:
                if w.testAttribute(Qt.WA_WState_Created):
                    user32.SetWindowPos(ctypes.c_void_p(int(w.winId())), ctypes.c_void_p(-1), 0, 0, 0, 0, flags)
            except Exception:  # noqa: BLE001
                pass

    def _watch_owner(self):
        """Leave when the Merope main process is gone (killed, crashed): an overlay with no owner is a ghost."""
        try:
            import psutil
            me = psutil.Process()
            owner = next((a for a in me.parents() if "merope.main" in " ".join(a.cmdline())), None)
        except Exception:  # noqa: BLE001
            return
        while owner is not None:
            time.sleep(2.0)
            try:
                alive = owner.is_running() and owner.status() != psutil.STATUS_ZOMBIE
            except Exception:  # noqa: BLE001
                alive = False
            if not alive:
                self.command.emit({"op": "quit"})
                time.sleep(3.0)
                os._exit(0)

    def _read_stdin(self):
        for line in sys.stdin:
            try:
                self.command.emit(json.loads(line))
            except json.JSONDecodeError:
                continue
        self.command.emit({"op": "quit"})

    def handle(self, cmd: dict):
        op = cmd.get("op")
        try:
            self._handle(op, cmd)
            self._wake_for(op)
        except Exception as e:  # noqa: BLE001 - one bad command must never take the overlay down
            print(f"[fx] {op}: {e!r}", file=sys.stderr, flush=True)

    CANVAS_OPS = {"draw", "clear", "monitor", "ptt", "fade_beat", "clear_keep"}
    QUIET_OPS = {"level", "config", "paused", "companion", "job_remove", "earcon", "caption", "quit", "halo"}

    def _wake_for(self, op):
        """Overlay windows sleep while idle; a command that shows or changes something wakes the ones it touches."""
        if op in self.QUIET_OPS:
            return
        if op in self.CANVAS_OPS:
            self.canvas.wake()
        self.buddy.wake()
        if op in ("state", "say", "card", "wake", "hop", "job"):
            self.notch.wake()

    def _idle_check(self):
        trace(idle_report())

    def _line_timing(self, text, dur, exact=False):
        """When the spoken line ends (3D figures grow their parts in across it): its audio length when known,
        else ~15 characters a second."""
        now = time.perf_counter()
        try:
            d = float(dur) if dur else 0.0
        except (TypeError, ValueError):
            d = 0.0
        if d <= 0 and exact:
            return
        if d <= 0:
            d = len(str(text or "")) / 15.0
        if exact and getattr(self, "line_t0", None) is not None and now - self.line_t0 < 1.5:
            self.line_end = self.line_t0 + d   # the audio length of the line just announced
            return
        self.line_t0, self.line_end = now, now + d

    def _handle(self, op, cmd):
        if op == "draw":
            self.canvas.add(cmd.get("mark") or {})
        elif op == "clear":
            self.canvas.clear()
            self.halo.off()       # Esc / cancel clear the overlay, the halo with it
            self.buddy.say_text = ""
            self.caption.hide_now()
            self.star_home.hide_now()
        elif op == "fade_beat":
            fade_beat(self.canvas, cmd.get("beat"))
        elif op == "clear_keep":
            clear_keep_badges(self.canvas)
        elif op == "monitor":
            self.canvas.set_monitor(cmd["left"], cmd["top"], cmd["w"], cmd["h"])
        elif op == "state":
            st = cmd.get("state", "idle")
            if st in ("listening", "thinking") and not self.canvas.live():
                self.canvas.colors.reset()
            self.buddy.set_state(st)
            self.notch.set_state(st, cmd.get("label", ""))
            if st != "speaking":
                self.buddy.say_text = ""
        elif op == "level":
            self.buddy.level = float(cmd.get("v", 0))
        elif op == "say":
            text = cmd.get("text", "")
            self._line_timing(text, cmd.get("dur"))
            self.buddy.say(text)
            self.notch.speaker = str(cmd.get("who") or "")   # companions (builder V): "Atlas" speaking
            self.notch.set_state("speaking", text)
            self.caption.accent = cmd.get("color") or None   # the speaker's colour on the caption edge
            if self.captions:
                self.caption.show_line(text, cmd.get("dur"))
            self.star_home.show_line(text, cmd.get("dur"), cmd.get("color"))
        elif op == "caption":
            self._line_timing(cmd.get("text", ""), cmd.get("dur"), exact=True)
            if self.captions:
                self.caption.set_timing(cmd.get("text", ""), float(cmd.get("dur") or 0))
        elif op == "card":
            self.notch.add_card(cmd.get("q", ""), cmd.get("a", ""))
        elif op == "job":
            st = cmd.get("state", "Working")
            # job cards live in the side panel (self.tasks, op "task"); the island keeps no job cards
            key = str(cmd.get("id", ""))
            changed = self._job_state.get(key) != st
            self._job_state[key] = st
            if changed and st in ("Done", "NeedsYou", "Failed"):
                self.buddy.hop()  # a job finished (or wants you)
                if self.cursor_updates:
                    title = str(cmd.get("title") or "Job")[:40]
                    self.buddy.note({"Done": f"{title}: done", "NeedsYou": f"{title} needs you",
                                     "Failed": f"{title} didn't finish"}[st])
        elif op == "task":
            self.tasks.set_task(cmd)
        elif op == "task_remove":
            self.tasks.remove(cmd.get("id", ""))
        elif op == "job_remove":
            self._job_state.pop(str(cmd.get("id", "")), None)
        elif op == "earcon":
            self.sound.earcon(str(cmd.get("name", "")))
        elif op == "ptt":
            self.canvas.hl.set_ptt(bool(cmd.get("down")))
        elif op == "hop":
            self.buddy.hop()
        elif op == "act":         # drive / macros: {"on": bool} around a run, {"kind": "click"|"type"} per step
            self.buddy.act(cmd)
        elif op == "halo":        # drive / macros: {"on", "rect", "label", "step"} (fx_halo.py)
            self.halo.apply(cmd)
        elif op == "dictation_live":  # dictation's live transcript chip beside the cursor ("" hides it)
            self.buddy.live_note(str(cmd.get("text") or "")[-200:])
        elif op == "cursor_say":  # a short step label beside the cursor (the sender throttles it)
            if self.cursor_updates:
                self.buddy.note(str(cmd.get("text") or "")[:40], seconds=1.6)
        elif op == "tray_recent" and self.tray:
            self.tray.set_recent(cmd.get("items") or [], str(cmd.get("ask_key") or ""))
        elif op == "paused" and self.tray:
            self.tray.set_paused(bool(cmd.get("paused")))
        elif op == "config":
            if cmd.get("ptt_label") and getattr(self, "notch", None) is not None:
                self.notch.ptt_label = str(cmd["ptt_label"])
            if cmd.get("color"):
                c = QColor(cmd["color"])
                if c.isValid():
                    self.color = c
            if "clear_after_s" in cmd:
                self.clear_after = float(cmd["clear_after_s"])
            if "pen_sounds" in cmd:
                self.sound.pen_enabled = bool(cmd["pen_sounds"]) and self.sound.mixer.ok
            if "earcons" in cmd:
                self.sound.earcons_enabled = bool(cmd["earcons"]) and self.sound.mixer.ok
            if "volume" in cmd:
                self.sound.volume = max(0.0, min(2.0, float(cmd["volume"])))
            for k in ("captions", "cursor_updates", "hide_cursor", "shake_detach", "highlight", "scroll_follow",
                      "multi_color", "cursor_when_acting"):
                if k in cmd:
                    setattr(self, k, bool(cmd[k]))
            if "captions" in cmd and not self.captions:
                self.caption.hide_now()
            if "star_home" in cmd:   # self.star_home is the StarHome widget: never replace it with the flag
                self.star_home_on = bool(cmd["star_home"])
                if hasattr(self.star_home, "set_on"):
                    self.star_home.set_on(self.star_home_on)
            if "reduce_motion" in cmd:
                self.reduce_motion = bool(cmd["reduce_motion"]) or fx_cursor.system_reduced_motion()
            if "hand_font" in cmd:
                STYLE["hand"] = bool(cmd["hand_font"])
            if "ink_style" in cmd:
                STYLE["ink"] = "starlight" if str(cmd["ink_style"]).lower() == "starlight" else "clean"
            if "capturable" in cmd and bool(cmd["capturable"]) != CAPTURE["on"]:
                set_capturable(bool(cmd["capturable"]))
            if "device" in cmd:
                self.sound.set_device(str(cmd.get("device") or ""))
        elif op == "companion":   # who is active (merope/companions.py): the notch's idle title
            self.notch.who = str(cmd.get("name") or "")
        elif op == "wake":        # name calling (merope/wake.py): mic dot, listening glow, tray check
            n = self.notch
            n.wake_on, n.wake_open = bool(cmd.get("on")), bool(cmd.get("open"))
            n.wake_name, n.wake_color = str(cmd.get("name") or ""), str(cmd.get("color") or "")
            n._quiet = False
            n.update()
            if self.tray:
                self.tray.a_wake.setVisible(True)
                self.tray.a_wake.setChecked(bool(cmd.get("enabled", cmd.get("on"))))
        elif op == "quit":
            print(QUIT_MARK, file=sys.stderr, flush=True)   # fxclient: a clean quit, not a crash to restart
            if self.tray:
                self.tray.icon.hide()
            QApplication.quit()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    if IS_MAC:   # an overlay process: no Dock icon, no menu bar, never takes focus from the user's app
        from .oshelp import install_font_substitutes
        from .plat import mac
        mac.set_accessory_app()
        install_font_substitutes()
    if "--assets" in sys.argv:
        for f in brand.save_assets(ASSETS):
            print(f)
        return
    if not (ASSETS / "merope.ico").exists():
        try:
            brand.save_assets(ASSETS)
        except Exception:  # noqa: BLE001
            pass
    app.setWindowIcon(star_icon())
    fx = Fx()  # noqa: F841
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
