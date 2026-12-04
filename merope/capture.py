"""Screenshots, sized to spend as few tokens as possible while keeping pointing accurate.

Vision modes:
  full  one screenshot of the monitor (max_width wide)                      ~1,200-1,500 image tokens
  lean  small overview of the monitor + sharp close-up around the pointer   ~40-50% fewer tokens
  text  no image (used automatically for clearly general questions in lean/auto)
"""
import base64
import ctypes
import io
import re
import sys
from dataclasses import dataclass, field

import mss
from PIL import Image


def make_dpi_aware():
    """Physical pixels everywhere, so screenshots, windows and the effects layer agree on coordinates.
    macOS: nothing to do (merope.plat converts points to pixels)."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:  # noqa: BLE001
        ctypes.windll.shcore.SetProcessDpiAwareness(2)


@dataclass
class Shot:
    # (base64 JPEG, caption the model reads before the image)
    images: list = field(default_factory=list)
    # monitor rectangle in physical screen pixels
    left: int = 0
    top: int = 0
    width: int = 0
    height: int = 0
    img_w: int = 0
    img_h: int = 0
    # why there is no picture: "screen_recording" (macOS gave no Screen Recording, or the picture would be wallpaper
    # only); main.py then tells the model to say so (BLOCKED_NOTE) instead of describing a wallpaper
    blocked: str = ""


# added to the turn when Shot.blocked is set: she says she can't see, never guesses
BLOCKED_NOTE = ("[Screen] You could NOT see the user's screen this turn: macOS has not given Merope Screen Recording, "
                "so any picture would show only the wallpaper. If the request is about the screen, say that in one "
                "short sentence and tell them the Screen & System Audio Recording settings page is open: switch Merope "
                "on there, then press Quit & Reopen. Never describe or guess what is on the screen.")


def _cursor_pos() -> tuple[int, int]:
    if sys.platform == "darwin":
        from . import plat
        return plat.get().cursor_pos()
    import ctypes.wintypes
    pt = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _jpeg(img: Image.Image, quality: int) -> str:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode()


def _fit(img: Image.Image, width: int) -> Image.Image:
    if img.width <= width:
        return img
    return img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)


def build_images(img: Image.Image, cursor: tuple[int, int] | None, mode: str = "lean",
                 max_width: int = 1280, overview_width: int = 768, closeup_src: int = 720,
                 closeup_px: int = 448, quality: int = 80) -> list:
    """Turn a full-resolution monitor image into the image parts sent to the model."""
    if mode == "text":
        return []
    if mode == "full" or cursor is None:
        im = _fit(img, max_width)
        return [(_jpeg(im, quality), f"Screenshot of the user's whole monitor, {im.width}x{im.height} px.")]
    over = _fit(img, overview_width)
    cx, cy = cursor
    side = min(closeup_src, img.width, img.height)
    x0 = max(0, min(img.width - side, cx - side // 2))
    y0 = max(0, min(img.height - side, cy - side // 2))
    crop = img.crop((x0, y0, x0 + side, y0 + side)).resize((closeup_px, closeup_px), Image.LANCZOS)
    n = lambda v, total: round(v * 1000 / total)  # noqa: E731
    label = (f"Close-up of the area around the user's mouse pointer, at higher detail. It spans "
             f"x {n(x0, img.width)}-{n(x0 + side, img.width)} and y {n(y0, img.height)}-{n(y0 + side, img.height)} "
             f"on the 0-1000 scale of the whole screen; give MARK coordinates on that whole-screen scale.")
    return [(_jpeg(over, quality), "Overview of the user's whole monitor (low detail)."),
            (_jpeg(crop, quality), label)]


def grab(mode: str = "lean", max_width: int = 1280, quality: int = 80, hooks=(), **kw) -> Shot:
    if sys.platform == "darwin":
        return _grab_mac(mode, max_width, quality, hooks, **kw)
    cx, cy = _cursor_pos()
    with mss.MSS() as sct:
        mon = next(
            (m for m in sct.monitors[1:]
             if m["left"] <= cx < m["left"] + m["width"] and m["top"] <= cy < m["top"] + m["height"]),
            sct.monitors[1],
        )
        raw = sct.grab(mon)
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    cursor = (cx - mon["left"], cy - mon["top"])
    for hook in hooks:  # e.g. the highlighter draws your strokes onto the screenshot
        try:
            img = hook(img, mon) or img
        except Exception as e:  # noqa: BLE001
            print(f"[capture] hook failed: {e}", flush=True)
    fitted = _fit(img, max_width) if mode == "full" else _fit(img, kw.get("overview_width", 768))
    return Shot(images=build_images(img, cursor, mode, max_width=max_width, quality=quality, **kw),
                left=mon["left"], top=mon["top"], width=mon["width"], height=mon["height"],
                img_w=fitted.width, img_h=fitted.height)


def grab_region(left: int, top: int, width: int, height: int) -> Image.Image:
    """RGB image of a screen rectangle in physical px (macOS: converted to points for mss, Retina pixels back)."""
    if sys.platform == "darwin":
        from . import plat
        p = plat.get()
        x0, y0 = p.to_points(left, top)
        x1, y1 = p.to_points(left + width, top + height)
        box = {"left": int(round(x0)), "top": int(round(y0)), "width": max(1, int(round(x1 - x0))),
               "height": max(1, int(round(y1 - y0)))}
    else:
        box = {"left": int(left), "top": int(top), "width": int(width), "height": int(height)}
    with mss.MSS() as sct:
        raw = sct.grab(box)
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    if sys.platform == "darwin" and img.size != (int(width), int(height)):
        img = img.resize((max(1, int(width)), max(1, int(height))))
    return img


def _grab_mac(mode, max_width, quality, hooks, **kw) -> Shot:
    """macOS: the monitor under the pointer through merope.plat (mss takes points there and returns Retina pixels;
    plat.mac.grab_image does the point/pixel conversion), then the same hooks and image building as Windows."""
    from . import jit_perms, mac_screen_perm, plat
    p = plat.get()
    if mode != "text" and not p.permissions().get("screen_recording", True):
        # without Screen Recording macOS hands back only the wallpaper and the menu bar ("you're on the desktop"):
        # send no picture; the system is asked once, then its settings page opens with a Quit & Reopen card
        print("[capture] no Screen Recording permission: no screenshot", flush=True)
        mac_screen_perm.blocked(jit_perms._app)
        return Shot(blocked="screen_recording")
    cx, cy = p.cursor_pos()
    m = p.monitor_at(cx, cy)
    img = p.grab_image(m)
    if img is None:
        return Shot()
    if mode != "text" and getattr(p, "screen_looks_blind", lambda: False)():
        # the grant is listed but this process can't use it yet (granted after start) or it went to another identity
        print("[capture] the screenshot would be wallpaper only: no screenshot", flush=True)
        mac_screen_perm.blocked(jit_perms._app)
        return Shot(blocked="screen_recording")
    mon = m.as_mss()
    cursor = (cx - mon["left"], cy - mon["top"]) if m.contains(cx, cy) else None
    for hook in hooks:
        try:
            img = hook(img, mon) or img
        except Exception as e:  # noqa: BLE001
            print(f"[capture] hook failed: {e}", flush=True)
    fitted = _fit(img, max_width) if mode == "full" else _fit(img, kw.get("overview_width", 768))
    return Shot(images=build_images(img, cursor, mode, max_width=max_width, quality=quality, **kw),
                left=mon["left"], top=mon["top"], width=mon["width"], height=mon["height"],
                img_w=fitted.width, img_h=fitted.height)


# Questions that clearly don't need the screen ("what's the capital of…", "translate…") skip the image.
_SCREEN_WORDS = re.compile(
    r"\b(this|that|these|those|here|there|screen|page|window|tab|button|click|see|look|showing|shown|open|"
    r"error|code|line|file|app|where|which|highlight|point|circle|draw|read|select|cursor|menu|icon|link|"
    r"settings?|email|message|document|doc|sheet|cell|chart|image|picture|video|it)\b", re.I)


def needs_screen(question: str) -> bool:
    return bool(_SCREEN_WORDS.search(question)) or len(question.split()) <= 3
