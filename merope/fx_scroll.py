"""Scroll following for the overlay's marks (HeyClicky 1.1.7: "rings, highlights, arrows and lines stay attached
to their targets while scrolling; sidebar scrolling leaves them in place").

HeyClicky measures scrolling areas and calls `scrollScreen(id, x, y, region, lost, sx, sy)` so marks ride their
page. Merope does it for any app, from pixels:

1. While marks are on screen (and only then) a low-level mouse hook (WH_MOUSE_LL on its own thread) notes wheel
   events, and the canvas polls PgUp/PgDn/arrows/space/Home/End and scrollbar drags with GetAsyncKeyState.
2. A baseline of the screen columns under the marks is kept (mss; overlay windows are excluded from capture, so
   the marks never pollute it), refreshed every couple of seconds while nothing scrolls.
3. When a burst settles (~80 ms after the last event) the same columns are grabbed again and, per group of marks,
   a textured band next to the marks' anchor is found in the new image by normalized cross-correlation
   (coarse on a 4x downscaled grayscale image, then refined at full resolution). The anchor moves by that
   shift; a group over a region that did not move (a sidebar) gets (0, 0) and stays.
4. A band that cannot be found any more although the column changed, or an anchor that left the monitor, means
   the target scrolled out of view: the canvas fades that group out. Smooth scrolling that is still running when
   the burst settles is caught by a couple of follow-up checks, and a long scroll is measured while it runs too
   (every MID_GAP), so marks glide along with the page instead of jumping when it stops.

What never counts as "scrolled out of view" (marks used to vanish when the user moved or clicked; fx.py
Canvas._follow): only a burst with a REAL scroll in it can lose a group: a wheel notch, PgUp/PgDn, or a drag that
started on a scrollbar. A plain left-drag (selecting text, dragging a window, grabbing one of Merope's cards),
arrows, space, Home/End only move marks when their band is found again with a high score (DRAG_MIN_SCORE); a band
that changed but was not found then leaves the marks where they are. The columns under the mouse pointer (and the
star that follows it, which shows in captures when "Show in screen recordings" is on) are cut out of the
comparison, so hover effects and the pointer never make a band look changed. The canvas also hides its own
windows from the capture while a band is grabbed (before_grab/after_grab), and pinned pieces (cards, figures,
charts, notes, what is on a card) are never followed at all.

Everything here runs off the GUI thread except `Follower.tick`, which only reads and queues.
"""
import ctypes
import ctypes.wintypes as wt
import queue
import threading
import time

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

SETTLE = 0.08        # a burst is over this long after its last event
REFRESH = 2.0        # baseline refresh while nothing scrolls (only while marks are visible)
FOLLOWUPS = 3        # extra checks after a shift (smooth scrolling still running)
FOLLOWUP_GAP = 0.16
MIN_SCORE = 0.9      # NCC below this = not found (a real scroll matches at ~0.98+; look-alike text ~0.87)
COARSE = 4           # coarse search downscale
MARGIN = 80          # physical px of column on each side of a group's box
TPL_H = 96           # template band height (physical px)
DRAG_MIN_SCORE = 0.95  # a burst with no real scroll in it (a drag, arrows, space) must match this well to move marks
MID_AFTER = 0.2      # a burst still going after this long is measured while it runs ...
MID_GAP = 0.12       # ... every this often (marks glide with a long scroll)
CURSOR_MASK = (56, 104)  # physical px cut out left / right of the pointer (the pointer + Merope's star beside it)

# ---------------------------------------------------------------------------------------------- estimation
def to_gray(bgra: np.ndarray) -> np.ndarray:
    """(h, w, 4) BGRA uint8 -> (h, w) float32 luma."""
    b = bgra[..., 0].astype(np.float32)
    g = bgra[..., 1].astype(np.float32)
    r = bgra[..., 2].astype(np.float32)
    return 0.114 * b + 0.587 * g + 0.299 * r


def downscale(a: np.ndarray, k: int) -> np.ndarray:
    if k <= 1:
        return a
    h, w = a.shape[0] // k * k, a.shape[1] // k * k
    return a[:h, :w].reshape(h // k, k, w // k, k).mean((1, 3))


def ncc_map(region: np.ndarray, tpl: np.ndarray) -> np.ndarray:
    """Normalized cross-correlation of tpl at every valid position in region (vectorised, no FFT needed at
    these sizes). Flat windows score 0."""
    th, tw = tpl.shape
    tz = tpl - tpl.mean()
    tn = float(np.sqrt((tz * tz).sum()))
    if tn < 1e-6 or region.shape[0] < th or region.shape[1] < tw:
        return np.zeros((max(region.shape[0] - th + 1, 0), max(region.shape[1] - tw + 1, 0)), np.float32)
    win = sliding_window_view(region, (th, tw))
    corr = np.einsum("ijkl,kl->ij", win, tz, optimize=True)
    # window energy from integral images
    n = th * tw
    S = np.pad(region, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    S2 = np.pad(region * region, ((1, 0), (1, 0))).cumsum(0).cumsum(1)

    def box(I):
        return I[th:, tw:] - I[:-th, tw:] - I[th:, :-tw] + I[:-th, :-tw]
    s, s2 = box(S), box(S2)
    var = np.maximum(s2 - s * s / n, 0)
    den = np.sqrt(var) * tn
    return np.where(den > 1e-3 * n, corr / np.maximum(den, 1e-9), 0.0).astype(np.float32)


def pick_band(img: np.ndarray, ax: int, ay: int, tw: int, th: int, reach: int = 144):
    """Top-left (x0, y0) of the most textured band of size tw x th near the anchor, or None if all are flat."""
    H, W = img.shape
    x0 = int(min(max(ax - tw // 2, 0), max(W - tw, 0)))
    best, best_s = None, 0.0
    for dy in (0, -th // 2, th // 2, -th, th, -3 * th // 2, 3 * th // 2):
        if abs(dy) > reach:
            continue
        y0 = int(ay - th // 2 + dy)
        if y0 < 0 or y0 + th > H:
            continue
        s = float(img[y0:y0 + th, x0:x0 + tw].std())
        if s > best_s * 1.15 or best is None:
            best, best_s = (x0, y0), max(s, best_s)
    if best is None or best_s < 4.0:
        return None
    return best


def cut_columns(before: np.ndarray, after: np.ndarray, ax: float, mask_cols):
    """Drop the column ranges [(c0, c1), ...] from both images (a vertical-only search compares columns one to one,
    so the rest still lines up). Returns (before, after, ax in the cut images); unchanged when too little is left."""
    W = before.shape[1]
    keep = np.ones(W, bool)
    for c0, c1 in mask_cols or ():
        keep[max(0, int(c0)):max(0, min(W, int(c1)))] = False
    if keep.all() or keep.sum() < 96:
        return before, after, ax
    ax2 = float(keep[:max(0, min(W, int(ax)))].sum())
    return before[:, keep], after[:, keep], ax2


def estimate_shift(before: np.ndarray, after: np.ndarray, ax: float, ay: float, box_w: float = 120,
                   max_dx: int = 0, dir_y: int = 0, dir_x: int = 0, mask_cols=None, min_score: float = MIN_SCORE):
    """How far did the content under (ax, ay) move between two grayscale images of the same screen region?

    Returns dict(dx, dy, score, found, changed, flat). dir_y/dir_x (+1 content moved down/right, -1 up/left,
    0 unknown) prefer shifts in the scroll's direction. dy is searched over the whole height; dx over +-max_dx.
    mask_cols [(c0, c1)]: columns to leave out (under the pointer); used for vertical-only searches."""
    if mask_cols and not max_dx:
        before, after, ax = cut_columns(before, after, ax, mask_cols)
    H, W = before.shape
    tw = int(min(max(box_w, 96), 320, W))
    th = int(min(TPL_H, H))
    band = pick_band(before, int(ax), int(ay), tw, th)
    if band is None:
        return dict(dx=0, dy=0, score=0.0, found=False, changed=False, flat=True)
    x0, y0 = band
    T = before[y0:y0 + th, x0:x0 + tw]
    same = after[y0:y0 + th, x0:x0 + tw]
    changed = float(np.abs(same - T).mean()) > 3.0
    # coarse: whole height, +-max_dx
    k = COARSE
    bc, ac = downscale(before, k), downscale(after, k)
    tc = bc[y0 // k:(y0 + th) // k, x0 // k:(x0 + tw) // k]
    mx = max_dx // k
    xa0, xa1 = max(0, x0 // k - mx), min(ac.shape[1], x0 // k + tc.shape[1] + mx)
    region = ac[:, xa0:xa1]
    m = ncc_map(region, tc)
    if m.size == 0:
        return dict(dx=0, dy=0, score=0.0, found=False, changed=changed, flat=False)
    ys = (np.arange(m.shape[0]) - y0 // k)[:, None] * k
    xs = (np.arange(m.shape[1]) + xa0 - x0 // k)[None, :] * k
    pen = 0.00004 * np.abs(ys) + 0.00004 * np.abs(xs)
    if dir_y:
        pen = pen + np.where(np.sign(ys) == -np.sign(dir_y), 0.12, 0.0)
    if dir_x:
        pen = pen + np.where(np.sign(xs) == -np.sign(dir_x), 0.12, 0.0)
    i, j = np.unravel_index(int(np.argmax(m - pen)), m.shape)
    cdy, cdx = int(ys[i, 0]), int(xs[0, j])
    # refine at full resolution around the coarse hit
    r = k + 1
    ya0, ya1 = max(0, y0 + cdy - r), min(H, y0 + cdy + th + r)
    xb0, xb1 = max(0, x0 + cdx - (r if max_dx else 0)), min(W, x0 + cdx + tw + (r if max_dx else 0))
    m2 = ncc_map(after[ya0:ya1, xb0:xb1], T)
    if m2.size:
        i2, j2 = np.unravel_index(int(np.argmax(m2)), m2.shape)
        dy, dx, score = ya0 + i2 - y0, xb0 + j2 - x0, float(m2[i2, j2])
    else:
        dy, dx, score = cdy, cdx, float(m[i, j])
    # "it did not move" while the pixels there changed is a contradiction: a look-alike, not a match
    found = score >= min_score and not (changed and dx == 0 and dy == 0)
    return dict(dx=int(dx) if found else 0, dy=int(dy) if found else 0, score=score, found=found,
                changed=changed, flat=False)


# ---------------------------------------------------------------------------------------------- input watch
from .oshelp import IS_MAC, WINFUNCTYPE, nowin_dll, vk_down  # noqa: E402

user32 = nowin_dll("user32")     # stubs off Windows; macOS watches through plat.mac (MacWheelTap below)
kernel32 = nowin_dll("kernel32")
WH_MOUSE_LL, WM_MOUSEWHEEL, WM_MOUSEHWHEEL, WM_QUIT = 14, 0x020A, 0x020E, 0x0012
LRESULT = ctypes.c_ssize_t
HOOKPROC = WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD)
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = (wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = (wt.HHOOK,)
user32.PostThreadMessageW.argtypes = (wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.GetMessageW.argtypes = (ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
kernel32.GetModuleHandleW.restype = wt.HMODULE


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class WheelHook:
    """WH_MOUSE_LL on its own thread, installed only while marks are visible. The callback only records the
    time and direction of wheel events and passes everything on."""

    def __init__(self, on_wheel):
        self.on_wheel = on_wheel
        self.tid = None
        self.thread = None
        self._proc = HOOKPROC(self._cb)

    def _cb(self, code, wparam, lparam):
        if code >= 0 and wparam in (WM_MOUSEWHEEL, WM_MOUSEHWHEEL):
            try:
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
                self.on_wheel(wparam == WM_MOUSEHWHEEL, delta)  # wheel messages only: moves never count
            except Exception:  # noqa: BLE001 - never break the user's mouse
                pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _run(self):
        self.tid = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        if hook:
            user32.UnhookWindowsHookEx(hook)

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if not self.active:
            self.tid = None
            self.thread = threading.Thread(target=self._run, daemon=True, name="merope-wheel-hook")
            self.thread.start()

    def stop(self):
        if self.active:
            for _ in range(50):
                if self.tid:
                    break
                time.sleep(0.002)
            if self.tid:
                user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)
            self.thread.join(0.5)
        self.thread = None


class MacWheelTap:
    """macOS stand-in for WheelHook: a listen-only CGEventTap on scroll-wheel events (plat.mac.ListenTap), only
    while marks are visible. Needs Input Monitoring; without it wheel scrolls go unnoticed (keys, drags and the
    periodic baseline still catch most scrolls)."""

    def __init__(self, on_wheel):
        self.on_wheel = on_wheel
        self.tap = None

    def _cb(self, etype, event):  # pragma: no cover - macOS only
        from .plat import mac
        Q = mac.Quartz
        dy = Q.CGEventGetIntegerValueField(event, Q.kCGScrollWheelEventDeltaAxis1)
        dx = Q.CGEventGetIntegerValueField(event, Q.kCGScrollWheelEventDeltaAxis2)
        if dy:
            self.on_wheel(False, 120 if dy > 0 else -120)   # Windows' sign: > 0 is a wheel turned up
        if dx:
            self.on_wheel(True, -120 if dx > 0 else 120)    # WM_MOUSEHWHEEL: > 0 is to the right

    @property
    def active(self):
        return self.tap is not None and self.tap.active

    def start(self):
        if self.active:
            return
        from .plat import mac
        if mac.Quartz is None:
            return
        self.tap = mac.ListenTap([mac.Quartz.kCGEventScrollWheel], self._cb, name="merope-wheel-tap")
        self.tap.start()

    def stop(self):
        if self.tap is not None:
            self.tap.stop()
        self.tap = None


# keys that scroll: (vk, dir_y, dir_x) with dir = the way the content moves
SCROLL_KEYS = [(0x21, 1, 0), (0x22, -1, 0), (0x26, 1, 0), (0x28, -1, 0), (0x20, -1, 0), (0x24, 1, 0),
               (0x23, -1, 0), (0x25, 0, 1), (0x27, 0, -1)]
REAL_KEYS = {0x21, 0x22}   # PgUp / PgDn always scroll; arrows, space, Home/End also move carets and type
HTHSCROLL, HTVSCROLL, WM_NCHITTEST = 6, 7, 0x0084
SCROLLBAR_EDGE = 22        # physical px: a drag that starts this close to a window's right/bottom edge is a scrollbar
user32.WindowFromPoint.argtypes = (wt.POINT,)
user32.WindowFromPoint.restype = wt.HWND
user32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
user32.GetAncestor.restype = wt.HWND
user32.SendMessageTimeoutW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                                       ctypes.POINTER(ctypes.c_size_t))
user32.SendMessageTimeoutW.restype = LRESULT


def _on_scrollbar_mac(x: int, y: int) -> bool:
    """macOS: the AX element under the point is (inside) a scroll bar, or the point is within SCROLLBAR_EDGE of
    the right / bottom edge of the front window (overlay scroll bars show only while scrolling)."""
    try:
        from . import plat
        p = plat.get()
        el = p.ax_element_at(int(x), int(y))
        for _ in range(3):
            if el is None:
                break
            if el.role in ("ScrollBar", "Thumb"):
                return True
            el = p.ax_parent(el)
        wl, wt_, ww, wh = p.foreground().rect
        right, bottom = wl + ww, wt_ + wh
        return (right - SCROLLBAR_EDGE <= x <= right and wt_ <= y <= bottom) or \
            (bottom - SCROLLBAR_EDGE <= y <= bottom and wl <= x <= right)
    except Exception:  # noqa: BLE001
        return False


def on_scrollbar(x: int, y: int) -> bool:
    """Is the screen point (physical px) on a scrollbar? Classic scrollbars answer WM_NCHITTEST; apps that draw
    their own (browsers, Electron) keep them at the right / bottom edge of the window's client area."""
    if IS_MAC:
        return _on_scrollbar_mac(x, y)
    try:
        hwnd = user32.WindowFromPoint(wt.POINT(int(x), int(y)))
        if not hwnd:
            return False
        res = ctypes.c_size_t(0)
        lp = ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)
        if user32.SendMessageTimeoutW(hwnd, WM_NCHITTEST, 0, lp, 0x0002, 30, ctypes.byref(res)) and \
                res.value in (HTHSCROLL, HTVSCROLL):
            return True
        root = user32.GetAncestor(hwnd, 2) or hwnd
        rc = wt.RECT()
        if not user32.GetClientRect(root, ctypes.byref(rc)):
            return False
        o = wt.POINT(0, 0)
        user32.ClientToScreen(root, ctypes.byref(o))
        right, bottom = o.x + rc.right, o.y + rc.bottom
        return (right - SCROLLBAR_EDGE <= x <= right and o.y <= y <= bottom) or \
            (bottom - SCROLLBAR_EDGE <= y <= bottom and o.x <= x <= right)
    except Exception:  # noqa: BLE001
        return False


def _cursor_xy():
    if IS_MAC:
        from . import plat
        return tuple(int(v) for v in plat.get().cursor_pos())
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def _grab_mss(left, top, w, h):
    """Physical-pixel screen region -> grayscale float32 (overlay windows are excluded from capture)."""
    th = threading.current_thread()
    sct = getattr(th, "_merope_mss", None)
    if sct is None:
        import mss
        sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        th._merope_mss = sct
    if IS_MAC:   # mss takes points on macOS and returns Retina pixels: convert, then match the asked size
        from .plat import mac
        scr = mac.screens()
        x0, y0 = mac.pixel_to_point(left, top, scr)
        x1, y1 = mac.pixel_to_point(left + w, top + h, scr)
        shot = sct.grab({"left": int(round(x0)), "top": int(round(y0)), "width": max(1, int(round(x1 - x0))),
                         "height": max(1, int(round(y1 - y0)))})
        a = np.frombuffer(shot.raw if hasattr(shot, "raw") else bytes(shot.bgra), np.uint8)
        g = to_gray(a.reshape(shot.height, shot.width, 4))
        if g.shape != (int(h), int(w)):
            from PIL import Image
            g = np.asarray(Image.fromarray(g).resize((int(w), int(h)), Image.BILINEAR), dtype=g.dtype)
        return g
    shot = sct.grab({"left": int(left), "top": int(top), "width": int(w), "height": int(h)})
    a = np.frombuffer(shot.raw if hasattr(shot, "raw") else bytes(shot.bgra), np.uint8)
    return to_gray(a.reshape(shot.height, shot.width, 4))


class Follower:
    """Watches for scrolling while marks are visible and measures how far each group of marks' content moved.

    tick(now, groups, monitor) is called by the canvas every frame with groups {gid: (ax, ay, box_w)} (anchor
    and box width in physical px, offsets already applied) and the monitor (left, top, w, h) in physical px.
    It returns a list of results {gid: (dx, dy, lost)} in physical px once a measurement finishes."""

    def __init__(self, grab=None):
        self.grab = grab or _grab_mss
        self.before_grab = None          # callables run on the worker around each capture (the canvas hides its
        self.after_grab = None           # own windows from it there)
        self.ignore = None               # callable: True while the pointer is on one of Merope's own pieces
        self.cursor = _cursor_xy         # pointer in physical px at capture time (its columns are left out)
        self.last_real = False
        self.lock = threading.Lock()
        self.events = []                 # (t, horizontal, dir)
        self.hook = (MacWheelTap if IS_MAC else WheelHook)(self._on_wheel)
        self.jobs: queue.Queue = queue.Queue()
        self.results: queue.Queue = queue.Queue()
        self.busy = False
        self.base = None                 # (img, left, top, t)
        self.base_wanted = True
        self.last_base_t = 0.0
        self.followups = 0
        self.next_followup = None
        self.burst = None                # dict(last, dir_y, dir_x, horizontal) of the burst being collected
        self._keys = {}
        self._drag = None
        self.enabled = True
        self.active = False
        self.measured = 0                # counters (tests, debug)
        self.worker = threading.Thread(target=self._work, daemon=True, name="merope-scroll")
        self.worker.start()

    # ---- input ---------------------------------------------------------------------------------------------
    def _ignored(self):
        try:
            return bool(self.ignore and self.ignore())
        except Exception:  # noqa: BLE001
            return False

    def _on_wheel(self, horizontal, delta):
        if self._ignored():
            return  # the wheel zooms a figure / goes to one of Merope's own pieces, not the page
        with self.lock:
            self.events.append((time.perf_counter(), horizontal, 1 if delta > 0 else -1, True))

    def note_scroll(self, dir_y=0, dir_x=0, t=None, real=True):
        """A scroll happened (tests, or other sources). dir = the way the content moves. real=False: something that
        may or may not have scrolled (a drag, an arrow key): it can move marks, never lose them."""
        with self.lock:
            self.events.append((t or time.perf_counter(), bool(dir_x), dir_x or dir_y, bool(real)))

    def _poll_keys_mac(self, now):
        """_poll_keys on macOS: the same keys and drags through Quartz key/button state (oshelp.vk_down)."""
        for vk, dy, dx in SCROLL_KEYS:
            down = vk_down(vk)
            if down:
                self.events.append((now, bool(dx), dx or dy, vk in REAL_KEYS))
            self._keys[vk] = down
        left = vk_down(0x01)
        x, y = _cursor_xy()
        if left and self._drag is None:
            self._drag = (now, x, y, None if self._ignored() else on_scrollbar(x, y))
        elif not left and self._drag is not None:
            t0, x0, y0, bar = self._drag
            self._drag = None
            if bar is not None and now - t0 > 0.15 and abs(y - y0) + abs(x - x0) > 10:
                self.events.append((now, False, 0, bool(bar)))

    def _poll_keys(self, now):
        if IS_MAC:
            return self._poll_keys_mac(now)
        for vk, dy, dx in SCROLL_KEYS:
            down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
            if down:  # held keys keep the burst open (auto-repeat scrolling)
                self.events.append((now, bool(dx), dx or dy, vk in REAL_KEYS))
            self._keys[vk] = down
        left = bool(user32.GetAsyncKeyState(0x01) & 0x8000)
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        if left and self._drag is None:
            # a press on Merope's own piece (dragging a card, turning a figure) is never a page scroll (None)
            self._drag = (now, pt.x, pt.y, None if self._ignored() else on_scrollbar(pt.x, pt.y))
        elif not left and self._drag is not None:
            t0, x0, y0, bar = self._drag
            self._drag = None
            if bar is not None and now - t0 > 0.15 and abs(pt.y - y0) + abs(pt.x - x0) > 10:
                # a scrollbar drag is a real scroll; any other drag (text selection, a window) only maybe one
                self.events.append((now, False, 0, bool(bar)))

    # ---- control -------------------------------------------------------------------------------------------
    def set_active(self, on: bool):
        on = bool(on) and self.enabled
        if on == self.active:
            return
        self.active = on
        if on:
            self.hook.start()
            self.base_wanted = True
        else:
            self.hook.stop()
            self.base = None
            self.burst = None
            with self.lock:
                self.events.clear()

    def close(self):
        self.set_active(False)
        self.jobs.put(None)

    def tick(self, now, groups: dict, monitor):
        """Called every canvas frame while marks are visible. Cheap: no capture on this thread."""
        out = []
        while True:
            try:
                kind, payload = self.results.get_nowait()
            except queue.Empty:
                break
            self.busy = False
            if kind == "base":
                self.base = payload
                self.last_base_t = now
            elif kind == "match":
                res, newbase, moved = payload
                self.base = newbase
                self.last_base_t = now
                self.measured += 1
                out.append(res)
                if moved and self.followups < FOLLOWUPS:
                    self.followups += 1
                    self.next_followup = now + FOLLOWUP_GAP
                else:
                    self.next_followup = None
        if not self.active or not groups:
            return out
        self._poll_keys(now)
        with self.lock:
            evs, self.events = self.events, []
        for ev in evs:
            t, horiz, d = ev[:3]
            real = ev[3] if len(ev) > 3 else True
            b = self.burst or dict(last=t, dir_y=0, dir_x=0, horizontal=False, first=t, real=False, mid_t=t)
            b["last"] = max(b["last"], t)
            b["real"] = b["real"] or bool(real)
            if horiz:
                b["horizontal"] = True
                b["dir_x"] = b["dir_x"] or d
            elif d:
                b["dir_y"] = b["dir_y"] or d
            self.burst = b
        region = self._region(groups, monitor)
        if self.busy:
            return out
        if self.burst and now - self.burst["last"] >= SETTLE:
            if self.base is not None and self._covers(self.base, region):
                b, self.burst = self.burst, None
                self.followups = 0
                self.last_real = bool(b.get("real"))
                self._submit("match", region, groups, b)
            else:
                self.burst = None
                self.base_wanted = True
        elif self.burst and now - self.burst["first"] >= MID_AFTER and now - self.burst.get("mid_t", 0) >= MID_GAP \
                and self.base is not None and self._covers(self.base, region):
            # a long scroll still running: measure now too (never "lost" mid-way), so marks glide along with it
            self.burst["mid_t"] = now
            self._submit("match", region, groups, dict(self.burst, mid=True))
        elif self.burst is None and self.next_followup is not None and now >= self.next_followup:
            self.next_followup = None
            self._submit("match", region, groups, dict(dir_y=0, dir_x=0, horizontal=False, real=self.last_real))
        elif self.burst is None and (self.base_wanted or self.base is None or now - self.last_base_t > REFRESH
                                     or not self._covers(self.base, region)):
            self.base_wanted = False
            self._submit("base", region, groups, None)
        return out

    @staticmethod
    def _region(groups, monitor):
        ml, mt, mw, mh = monitor
        xs = [g[0] - g[2] / 2 - MARGIN for g in groups.values()] + [g[0] + g[2] / 2 + MARGIN for g in groups.values()]
        l = int(max(ml, min(xs)))
        r = int(min(ml + mw, max(xs)))
        if r - l < 64:
            r = min(ml + mw, l + 64)
        return (l, int(mt), max(1, r - l), int(mh))

    @staticmethod
    def _covers(base, region):
        _, bl, bt, bw, bh = base[:5]
        l, t, w, h = region
        return bl <= l and bl + bw >= l + w and bt == t and bh == h

    def _submit(self, kind, region, groups, burst):
        self.busy = True
        self.jobs.put((kind, region, dict(groups), burst, self.base))

    # ---- worker --------------------------------------------------------------------------------------------
    def _work(self):
        while True:
            job = self.jobs.get()
            if job is None:
                return
            kind, region, groups, burst, base = job
            try:
                l, t, w, h = region
                hid = False
                try:
                    if self.before_grab:
                        hid = bool(self.before_grab())
                    img = self.grab(l, t, w, h)
                finally:
                    if hid and self.after_grab:
                        self.after_grab()
                try:
                    cur = self.cursor() if self.cursor else None
                except Exception:  # noqa: BLE001
                    cur = None
                newbase = (img, l, t, w, h, cur)
                if kind == "base":
                    self.results.put(("base", newbase))
                    continue
                res, moved = self.measure(base, newbase, groups, burst)
                self.results.put(("match", (res, newbase, moved)))
            except Exception as e:  # noqa: BLE001
                import sys
                print(f"[fx] scroll follow: {e!r}", file=sys.stderr, flush=True)
                self.results.put(("base", None))

    @staticmethod
    def measure(base, cur, groups, burst):
        """Per group: (dx, dy, lost) in physical px between two captures. Pure (tests call it directly).

        base / cur: (img, left, top, w, h[, (cursor x, y)]). Only a burst with a real scroll in it (burst["real"],
        the default for callers that don't say) can lose a group, and never one measured mid-scroll."""
        bimg, bl, bt, bw, bh = base[:5]
        img, l, t, w, h = cur[:5]
        # both images as the same region: crop the base to the current region (it covers it)
        bx0 = l - bl
        before = bimg[:, bx0:bx0 + w]
        real = bool(burst.get("real", True))
        may_lose = real and not burst.get("mid")
        # the pointer's columns (where it was for each capture) are left out of the comparison
        mask = []
        for c in (base[5] if len(base) > 5 else None, cur[5] if len(cur) > 5 else None):
            if c is not None:
                mask.append((c[0] - l - CURSOR_MASK[0], c[0] - l + CURSOR_MASK[1]))
        res, moved = {}, False
        for gid, (ax, ay, box_w) in groups.items():
            r = estimate_shift(before, img, ax - l, ay - t, box_w,
                               max_dx=int(w * 0.6) if burst.get("horizontal") else 0,
                               dir_y=burst.get("dir_y", 0), dir_x=burst.get("dir_x", 0), mask_cols=mask,
                               min_score=MIN_SCORE if real else DRAG_MIN_SCORE)
            if r["flat"]:
                continue
            if r["found"]:
                nx, ny = ax + r["dx"], ay + r["dy"]
                lost = may_lose and not (l - 4 <= nx <= l + w + 4 and t <= ny <= t + h)
                if r["dx"] or r["dy"] or lost:
                    res[gid] = (r["dx"], r["dy"], lost)
                    moved = moved or bool(r["dx"] or r["dy"])
            elif r["changed"] and may_lose:
                res[gid] = (0, 0, True)  # its content left the screen
        return res, moved
