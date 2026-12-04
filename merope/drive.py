"""Merope drive: computer use for the steps nothing else can do. The tool "drive" works towards a goal on screen.

UFO2 / HeyClicky style. Each step:
  1. wait until the screen settles (plat.wait_screen_settle), screenshot (1280 wide for pixel providers);
  2. read the foreground window's accessibility tree (plat.ax_tree) into a numbered CONTROLS list
     ([12] Button "Send" (x,y)) and draw the same numbers on the screenshot (set-of-mark);
  3. app.complete() returns one JSON action: element actions (click_element / fill_element ... by id) first,
     direct ways (launch / open_url / open_path), zoom for small text, pixel x,y only as the fallback;
  4. the action is shown with a mark, guarded (merope/guard.py check_drive_step), performed, and checked: hard facts
     first (field read-back, clipboard, focus, AX assertions from "expect"), else the model compares before/after.
     A check that can't tell is looked at once more; still unsure -> the drive stops with CouldNotSee. Nothing
     passes unverified. "done" needs evidence and one final check.
It ends with one of HeyClicky's typed endings: Finished, UserTookOver, SafetyStop, CouldNotSee, OutOfAgentMessages,
Failed. While it drives, the user's mouse and keyboard are held back (merope/inputblock.py); Esc stops it.
App names never appear here: app knowledge lives in the recipes (merope/macros/), which the router prefers.
"""
import base64
import io
import json
import re
import sys
import threading
import time
import traceback

from . import capture
from . import driveverify as V
from . import never_list as NL
from . import stuck as S
from . import walls as W
from . import takeover as T
from .tools import Tool

ELEMENT_ACTIONS = {"click_element", "right_click_element", "double_click_element", "fill_element", "scroll_element"}
DIRECT_ACTIONS = {"launch", "open_url", "open_path"}
ACTIONS = {"click", "double_click", "right_click", "move", "type", "fill", "drag", "key", "scroll", "wait", "copy_file",
           "done", "cannot", "zoom"} | ELEMENT_ACTIONS | DIRECT_ACTIONS
POINTER_ACTIONS = {"click", "double_click", "right_click", "move", "fill", "drag"}
DEFAULT_STEPS, MAX_STEPS = 10, 20
MAX_FAILS = 3
MAX_RETRIES = 3     # per step, when the check after an action says it did not work
MAX_ZOOMS = 4       # zooms don't use up steps, but there is a cap
NO_CHECK = {"move", "wait", "scroll", "scroll_element", "done", "cannot", "zoom"}
LOG_KEEP = 6
TAKE_BACK_PX = 60  # the user moved the mouse this far from where Merope left it -> stop
CONTROL_CAP = 120
ENDINGS = ("Finished", "UserTookOver", "SafetyStop", "CouldNotSee", "OutOfAgentMessages", "Failed", "Stuck")
MAX_HANDOVERS = 3   # "Your turn" cards per drive (never-listed app, sign-in/captcha/2FA wall) before she stops
MAX_STUCK_ASKS = 2  # "I'm stuck" questions per drive; the next time she stops with ending Stuck
WALL_POLL_S = 2.0   # while a wall is handed over: look this often whether it is gone (twice in a row = go on)
DIFFERENT_WAY = "Try a different way"
STOP = "Stop"
DONE = "Done"
INTERACTIVE = {"Button", "Edit", "ComboBox", "CheckBox", "RadioButton", "MenuItem", "TabItem", "ListItem", "TreeItem",
               "Hyperlink", "DataItem", "Slider", "SplitButton", "Spinner", "Document", "MenuBar", "Menu",
               "AXButton", "AXTextField", "AXTextArea", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXLink",
               "AXPopUpButton", "AXComboBox", "AXRow", "AXCell", "AXSlider", "AXTab", "AXSearchField"}
VALUE_ROLES = {"Edit", "ComboBox", "Slider", "Spinner", "AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}
BASE = {"click_element": "click", "right_click_element": "right_click", "double_click_element": "double_click",
        "fill_element": "fill", "scroll_element": "scroll"}

SYSTEM = """You operate the user's computer, one action per reply, to reach the GOAL.
Each step brings a screenshot with numbered marks and CONTROLS, the numbered list of the window's controls: [12] Button "Send" (x,y).
Reply with ONE JSON object on ONE line and nothing else. Actions:
- {"action":"click_element","id":12} (also right_click_element, double_click_element): act on a listed control. Prefer these: they hit the real control.
- {"action":"fill_element","id":5,"text":"hello","submit":false}: replace a field's text (read back to check); submit presses Enter.
- {"action":"scroll_element","id":7,"dy":3}: scroll inside a control, dy > 0 = down.
- {"action":"launch","app":"Notepad"}, {"action":"open_url","url":"https://..."}, {"action":"open_path","path":"C:\\\\..."}: open things directly; never hunt through the Start menu or the desktop.
- {"action":"zoom","x":0,"y":0,"w":320,"h":200}: a sharp close-up of that area when text is too small to read (doesn't use up a step).
- Pixel fallbacks, only when no listed control fits: click, double_click, right_click, move (hover), drag (+x2,y2), fill (x,y,text,submit), scroll (dy, optional x,y). x,y = the exact centre of the target. {coords}
- {"action":"type","text":"..."} into the focused field; {"action":"key","keys":"ctrl+s"}; {"action":"wait","seconds":2}; {"action":"copy_file","path":"..."} puts a file on the clipboard as a copied file.
- {"action":"done","evidence":"what on screen shows the goal is reached"}: checked once more before it counts.
- {"action":"cannot","reason":"why"}: when it is impossible or needs the user.
Add "summary" (what and why) and "expect" (what you will see if it worked; put control names in quotes, e.g. "a \\"Send\\" button appears") to every action. Each action is checked with a new look and retried another way if it didn't work; the log tells you.
Never press Esc. Don't type passwords or payment details, and don't buy, send or delete anything unless the GOAL says so."""

FINAL_SYSTEM = """You check whether a computer-use assistant really reached its GOAL. You get a screenshot of the screen NOW, the goal, the evidence the assistant gives, facts read from the system (window title, focused control) and the steps already verified one by one (each was proven when it happened; earlier states can't be seen now).
Say ok only if the end state on the screenshot, the facts and the verified steps together show the goal is reached. If it plainly isn't, say false. If you can't tell, say "unsure".
Reply with exactly one JSON object: {"ok":true|false|"unsure","why":"one short sentence"}"""


# ============================================================================================ parsing
def _num(a, k):
    return float(a[k])


def parse_action(reply: str) -> dict:
    """Pull the first JSON object out of a model reply and validate it. Raises ValueError with a reason."""
    if not isinstance(reply, str) or "{" not in reply:
        raise ValueError("no JSON object in the reply")
    start = reply.index("{")
    obj, depth, in_str, esc = None, 0, False, False
    for i in range(start, len(reply)):
        c = reply[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                obj = reply[start:i + 1]
                break
    if obj is None:
        raise ValueError("unfinished JSON object")
    try:
        a = json.loads(obj)
    except json.JSONDecodeError as e:
        raise ValueError(f"bad JSON: {e}") from None
    if not isinstance(a, dict):
        raise ValueError("JSON is not an object")
    act = str(a.get("action", "")).strip().lower().replace("-", "_").replace(" ", "_")
    act = {"doubleclick": "double_click", "rightclick": "right_click", "press": "key", "hotkey": "key",
           "finish": "done", "finished": "done", "stop": "cannot", "give_up": "cannot", "impossible": "cannot",
           "fail": "cannot", "hover": "move", "click_id": "click_element", "click_control": "click_element",
           "fill_id": "fill_element", "open_app": "launch", "start": "launch", "navigate": "open_url",
           "open": "open_path"}.get(act, act)
    if act not in ACTIONS:
        raise ValueError(f"unknown action {a.get('action')!r}")
    out = {"action": act, "summary": str(a.get("summary") or "")[:200], "expect": str(a.get("expect") or "")[:200]}
    if isinstance(a.get("path"), str) and a["path"].strip():
        out["path"] = a["path"].strip().strip('"')
    ak = a.get("alt_keys")
    ak = [ak] if isinstance(ak, str) else ak if isinstance(ak, list) else []
    out["alt_keys"] = [str(k).strip().lower() for k in ak if str(k).strip()][:3]
    if act == "copy_file" and not out.get("path"):
        raise ValueError("copy_file needs path")
    if act in ELEMENT_ACTIONS:
        raw = a.get("id", a.get("element", a.get("ref", a.get("control"))))
        m = re.search(r"\d+", str(raw)) if raw is not None else None
        if not m:
            raise ValueError(f"{act} needs the control's number as id (from CONTROLS)")
        out["id"] = int(m.group())
    if act in POINTER_ACTIONS or (act == "scroll" and "x" in a and "y" in a):
        try:
            out["x"], out["y"] = _num(a, "x"), _num(a, "y")
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"{act} needs numeric x and y") from None
    if act == "drag":
        try:
            out["x2"], out["y2"] = _num(a, "x2"), _num(a, "y2")
        except (KeyError, TypeError, ValueError):
            raise ValueError("drag needs numeric x2 and y2 (where to drop)") from None
    if act == "type":
        t = a.get("text")
        if not isinstance(t, str) or not t:
            raise ValueError("type needs text")
        out["text"] = t[:4000]
    elif act in ("fill", "fill_element"):
        t = a.get("text")
        if not isinstance(t, str):
            raise ValueError(f"{act} needs text (\"\" clears the field)")
        out["text"] = t[:4000]
        out["submit"] = bool(a.get("submit"))
    elif act == "key":
        k = a.get("keys") or a.get("key") or a.get("text")
        if not isinstance(k, str) or not k.strip():
            raise ValueError("key needs keys, e.g. \"ctrl+s\"")
        out["keys"] = k.strip().lower()
    elif act in ("scroll", "scroll_element"):
        try:
            out["dy"] = max(-30, min(30, int(round(float(a.get("dy", 3))))))
        except (TypeError, ValueError):
            raise ValueError("scroll needs a numeric dy") from None
    elif act == "wait":
        try:
            out["seconds"] = max(0.0, min(10.0, float(a.get("seconds", 1))))
        except (TypeError, ValueError):
            out["seconds"] = 1.0
    elif act == "launch":
        name = a.get("app") or a.get("name") or a.get("text")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("launch needs app (its name, e.g. \"Notepad\")")
        out["app"] = name.strip()[:200]
    elif act == "open_url":
        url = a.get("url") or a.get("text")
        from .system_tools import valid_url
        err = valid_url(url)
        if err:
            raise ValueError(f"open_url: {err}")
        out["url"] = url.strip()
    elif act == "open_path":
        if not out.get("path"):
            raise ValueError("open_path needs path")
    elif act == "zoom":
        try:
            out.update(x=_num(a, "x"), y=_num(a, "y"), w=_num(a, "w"), h=_num(a, "h"))
        except (KeyError, TypeError, ValueError):
            raise ValueError("zoom needs numeric x, y, w, h (the area to look at closely)") from None
        if out["w"] <= 0 or out["h"] <= 0:
            raise ValueError("zoom needs w and h above 0")
    elif act == "done":
        ev = a.get("evidence")
        if not isinstance(ev, str) or not ev.strip():
            raise ValueError("done needs evidence: what on screen shows the goal is reached")
        out["evidence"] = ev.strip()[:300]
    elif act == "cannot":
        out["reason"] = str(a.get("reason") or a.get("summary") or "no reason given")[:300]
    return out


def to_grid(x, y, coords, img_w, img_h):
    """Model coordinates -> the 0-1000 grid of the screenshot's monitor."""
    if coords == "pixels":
        if not img_w or not img_h:
            raise ValueError("screenshot size unknown")
        return x * 1000 / img_w, y * 1000 / img_h
    return x, y


def grid_to_screen(gx, gy, mon):
    """0-1000 grid of monitor (left, top, w, h) -> physical screen pixels, clamped to the monitor."""
    left, top, w, h = mon
    if not (-5 <= gx <= 1005 and -5 <= gy <= 1005):
        raise ValueError(f"point ({gx:.0f}, {gy:.0f}) is off the screen")
    gx, gy = min(max(gx, 0), 1000), min(max(gy, 0), 1000)
    return (min(left + w - 1, round(left + gx / 1000 * w)), min(top + h - 1, round(top + gy / 1000 * h)))


def screen_to_model(x, y, shot, coords):
    """Physical screen px -> the model's coordinates (screenshot pixels, or the 0-1000 grid)."""
    if coords == "pixels":
        return (round((x - shot.left) * shot.img_w / max(shot.width, 1)),
                round((y - shot.top) * shot.img_h / max(shot.height, 1)))
    return (round((x - shot.left) * 1000 / max(shot.width, 1)), round((y - shot.top) * 1000 / max(shot.height, 1)))


# ============================================================================================ controls
def build_controls(els, shot, own_pid=None, cap=CONTROL_CAP) -> list:
    """The numbered CONTROLS list for one step: [(n, Element)], at most cap, named / enabled / interactive controls
    first, numbered in reading order. Only controls whose centre is on the screenshot's monitor."""
    mx0, my0, mw, mh = shot.left, shot.top, shot.width, shot.height
    seen, scored = set(), []
    for e in els:
        x, y, w, h = e.rect
        if w < 4 or h < 4 or e.depth == 0 or (own_pid and e.pid == own_pid):
            continue
        cx, cy = x + w // 2, y + h // 2
        if not (mx0 <= cx < mx0 + mw and my0 <= cy < my0 + mh):
            continue
        key = (e.role, e.name, tuple(e.rect))
        if key in seen:
            continue
        seen.add(key)
        acts = {"invoke", "toggle", "select", "expand", "value", "range"} & set(e.patterns)
        inter = e.role in INTERACTIVE or bool(acts)
        named = bool(e.name.strip())
        if not inter and not named:
            continue
        if w * h > 0.5 * mw * mh and e.role not in ("Edit", "Document", "AXTextArea"):
            continue          # panes and whole-window wrappers say nothing useful
        score = 4 * inter + 2 * named + bool(e.enabled) + 2 * bool(e.focused)
        scored.append((score, y, x, e))
    scored.sort(key=lambda t: (-t[0], t[1], t[2]))
    keep = sorted(scored[:cap], key=lambda t: (t[1] // 8, t[2]))
    return [(i + 1, t[3]) for i, t in enumerate(keep)]


def format_controls(ctrls, shot, coords) -> str:
    rows = []
    for n, e in ctrls:
        mx, my = screen_to_model(*e.center, shot, coords)
        name = " ".join(e.name.split())
        s = f"[{n}] {e.role} \"{name[:60]}{'…' if len(name) > 60 else ''}\""
        if e.role in VALUE_ROLES and e.value.strip():
            v = " ".join(e.value.split())
            s += f" ={json.dumps(v[:30], ensure_ascii=False)}"
        s += f" ({mx},{my})"
        if not e.enabled:
            s += " disabled"
        if e.focused:
            s += " focused"
        rows.append(s)
    return "\n".join(rows)


def mark_image(b64: str, ctrls, shot, quality=80) -> str:
    """Set-of-mark: draw each listed control's box and number onto the screenshot (a copy)."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGBA")
    sx, sy = img.width / max(shot.width, 1), img.height / max(shot.height, 1)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    try:
        font = ImageFont.load_default(size=10)
    except TypeError:
        font = ImageFont.load_default()
    palette = [(255, 0, 170), (0, 150, 255), (255, 130, 0), (0, 190, 90)]
    for n, e in ctrls:
        x, y, w, h = e.rect
        x0, y0 = (x - shot.left) * sx, (y - shot.top) * sy
        x1, y1 = x0 + w * sx, y0 + h * sy
        col = palette[n % len(palette)]
        d.rectangle([x0, y0, x1, y1], outline=col + (150,), width=1)
        label = str(n)
        tw = 6 * len(label) + 3
        ly = y0 - 11 if y0 >= 11 else y0          # the number sits just above the box, so the name stays readable
        d.rectangle([x0, ly, x0 + tw, ly + 11], fill=col + (185,))
        d.text((x0 + 2, ly), label, fill=(255, 255, 255, 255), font=font)
    img = Image.alpha_composite(img, layer).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode()


# ============================================================================================ expect -> AX facts
_QUOTED_RX = re.compile(r"\"([^\"]{2,60})\"|“([^”]{2,60})”|(?<!\w)'((?:[^']|(?<=\w)'(?=\w)){2,60}?)'(?!\w)")


class _Quoted:
    """Quoted names in a step's text: "Send", “Send”, 'Don't save' (an apostrophe inside a word is not a quote)."""

    @staticmethod
    def findall(text):
        return [next(g for g in m if g) for m in _QUOTED_RX.findall(text or "")]

    @staticmethod
    def search(text):
        return _QUOTED_RX.search(text or "")


_QUOTED = _Quoted()
_GONE = re.compile(r"\b(disappear\w*|clos(e|es|ed)|gone|no longer|removed|vanish\w*|hidden)\b", re.I)
_TITLE = re.compile(r"\b(window title|title bar|title)\b", re.I)
_VALUE = re.compile(r"\b(field|box|value|holds|shows|contains|says|reads)\b", re.I)


def ax_assert(expect: str, els, fg_title: str = "", focused=None):
    """Turn an "expect" like 'a "Send" button appears' into a fact. -> (True|False|None, why). None: nothing to
    check, or the tree is too thin to say no."""
    names = _QUOTED.findall(expect or "")
    if not names:
        return None, ""
    rich = len(els) >= 15
    low = [(" ".join(e.name.split())).lower() for e in els]
    for q in names:
        ql = q.lower().strip()
        if _TITLE.search(expect) and ql in (fg_title or "").lower():
            return True, f"window title is '{fg_title[:60]}'"
        if focused is not None and _VALUE.search(expect) and ql in (focused.value or "").lower():
            return True, f"the focused {focused.role} holds '{focused.value[:40]}'"
        hit = any(ql == n or ql in n for n in low)
        if _GONE.search(expect):
            if not hit and rich:
                return True, f"no control named '{q}' any more"
            if hit:
                return False, f"a control named '{q}' is still there"
        elif hit:
            return True, f"a control named '{q}' is there"
        elif rich and not _TITLE.search(expect) and not _VALUE.search(expect):
            return False, f"no control named '{q}' in the window"
    return None, ""


def _hotkey_names(app) -> set:
    names = {"esc", "escape"}
    for n in getattr(app, "_hotkeys", {}):
        try:
            k = app.hotkey(n)
            if k:
                names.add(str(k).lower().replace(" ", ""))
        except Exception:  # noqa: BLE001
            pass
    return names


class StopDrive(Exception):
    """A step the permission guard refused, or one the user said no to: the drive ends with this message."""

    def __init__(self, msg, ending="SafetyStop"):
        super().__init__(msg)
        self.ending = ending


class NeverListed(StopDrive):
    """A step would drive a never-listed app (merope/never_list.py): the user is asked to do it (Your turn card)."""

    def __init__(self, block, step=""):
        super().__init__(block.line(), "SafetyStop")
        self.block, self.step = block, step


class Driver:
    def __init__(self, app, goal, max_steps, cancelled, user_text=""):
        self.app, self.goal, self.max_steps = app, goal, max_steps
        self.cancelled = cancelled
        self.user_text = user_text or ""
        self.approved: set[str] = set()   # step categories the user OK'd during this drive (never purchases)
        self.element_at = None            # tests: fake UI Automation lookups
        self.rail_id = f"drive-{int(time.time() * 1000)}"
        self.blocker = None               # merope/inputblock.InputBlocker while driving
        self.esc = False
        self.rail_steps: list[dict] = []
        self.focused = None
        self.log: list[str] = []
        self.left_at = None
        self.last_xy = None               # screen pixels of the last pointer action (retries click here again)
        self.vlog = V.StepLog(self.rail_id)
        self.next_shot = None             # the after-screenshot of a checked step is the next step's screenshot
        self.focus_info = V.focus_info    # tests: fake UI Automation focus
        self.clip_has = V.clipboard_has
        self._p = None                    # merope.plat backend (tests: a fake)
        self.settle = None                # tests: lambda: True
        self.controls: dict = {}          # step's CONTROLS: number -> Element
        self.coords = "pixels"
        self.fg = None
        self.fact = None                  # (ok, why) a hard fact the action itself produced (fill read-back)
        self.zoom_img = None
        self.zooms = 0
        self.evidence: list[str] = []
        self.shot_gray = None
        self.width, self.quality = 1280, 80
        self._raw_b64 = None              # the step's screenshot without marks (scroll compensation)
        dcfg = (getattr(app, "cfg", None) or {}).get("drive", {})
        self.preview_s = float(dcfg.get("preview_s", 0.7))
        self.learn = bool(dcfg.get("learn_from_takeover", True))   # take over and teach (merope/takeover.py)
        self.watch = None                 # takeover.TakeoverWatch while the user may lead
        self.lead = None                  # takeover.Lead: watch + hook + demo saving (shared with the recipes)
        self.talk = None                  # takeover.CursorTalk: step labels beside the cursor
        self.taught: list[str] = []       # "you showed me: ..." lines
        self.demo_dir = None              # tests: where demo files go (default data/demos)
        self.stuck = S.StuckDetector()   # merope/stuck.py (OpenHands' stuck detector, adapted)
        self.cur_fp = None                # fingerprint of this step's screenshot
        self.asker = None                 # tests: a fake askuser.Asks (ask / answer)
        self.handovers = 0                # "Your turn" cards so far
        self.stuck_asks = 0
        self.handed_fg = ""               # the never-listed app just handed to the user
        self.never_ident = None           # tests: window -> never_list ident
        self.point_ident = None           # tests: (x, y) -> never_list ident of the window there
        self.wall_ocr = None              # tests: b64 -> words; default Windows/Apple OCR when the tree is thin
        self.wall_ocr_on = bool(dcfg.get("wall_ocr", True))
        self.wall_poll_s = WALL_POLL_S
        self.snap = bool(dcfg.get("snap", True)) and (getattr(app, "cfg", None) or {}).get("vision", {}).get(
            "snap_to_controls", True)

    @property
    def p(self):
        if self._p is None:
            from . import plat
            self._p = plat.get()
        return self._p

    @p.setter
    def p(self, v):
        self._p = v

    def _sleep(self, s):
        end = time.time() + s
        while time.time() < end:
            if self.cancelled():
                return False
            time.sleep(min(0.05, max(0.0, end - time.time())))
        return not self.cancelled()

    def _settle(self):
        try:
            if self.settle is not None:
                return self.settle()
            return self.p.wait_screen_settle(timeout=1.0)
        except Exception:  # noqa: BLE001 - a screenshot without settling beats none
            return False

    # ------------------------------------------------------------------ one look: screenshot + controls
    def _look(self, coords):
        """-> (shot for the model, controls text). Settles first; marks the controls on the image."""
        self._settle()
        shot = self.next_shot or capture.grab("full", self.width, self.quality)
        self.next_shot = None
        self.shot_gray = None
        self._raw_b64 = None
        self.controls, text = {}, ""
        try:
            self.fg = self.p.foreground()
            if self.fg and not self.p.is_own_window(self.fg):
                import os
                ctrls = build_controls(self.p.ax_tree(self.fg, max_nodes=300), shot, own_pid=os.getpid())
                self.controls = dict(ctrls)
                text = format_controls(ctrls, shot, coords)
                if ctrls and shot.images:
                    self._raw_b64 = shot.images[0][0]
                    marked = mark_image(shot.images[0][0], ctrls, shot, self.quality)
                    shot = capture.Shot(images=[(marked, shot.images[0][1] + " Numbered marks = CONTROLS.")]
                                        + list(shot.images[1:]), left=shot.left, top=shot.top, width=shot.width,
                                        height=shot.height, img_w=shot.img_w, img_h=shot.img_h)
        except Exception:  # noqa: BLE001 - no tree: pixels still work
            traceback.print_exc()
        return shot, text

    def _ask(self, shot, coords, step, controls=""):
        if coords == "pixels":
            c = f"Coordinates are pixels of the screenshot ({shot.img_w}x{shot.img_h})."
        else:
            c = "Coordinates use a 0-1000 grid over the whole screenshot (x left->right, y top->bottom)."
        recent = "\n".join(self.log[-LOG_KEEP:]) or "(none yet)"
        fg = self.fg
        win = f"Foreground window: \"{getattr(fg, 'title', '')}\" ({getattr(fg, 'app', '')})\n" if fg else ""
        ctl = f"CONTROLS:\n{controls}\n" if controls else "CONTROLS: (none readable; use pixels)\n"
        text = (f"GOAL: {self.goal}\nStep {step} of {self.max_steps}.\n{win}{ctl}Recent actions:\n{recent}\n"
                "Next action JSON (one line):")
        images = list(shot.images)
        if self.zoom_img:
            images.append(self.zoom_img)
            self.zoom_img = None
        return self.app.complete(SYSTEM.replace("{coords}", c), text, images=images, max_chars=2000,
                                 cancelled=self.cancelled)

    # ------------------------------------------------------------------ permission per step
    def check_step(self, a, point, target=None):
        """Auto mode for one step (merope/guard.py check_drive_step): refuse stops the drive, ask shows a card.
        Raises StopDrive with the outcome when the step must not run. target: the control's info when known."""
        from . import guard as G
        if point is not None:
            blk = NL.check(self._ident_at(*point))
            if blk is not None:
                raise NeverListed(blk, a.get("summary") or _step_label(a))
        reg = getattr(self.app, "tools", None)
        g = reg.guard if reg is not None and hasattr(reg, "guard") else G.Guard(self.app)
        mode = g.mode()
        if target is None:
            try:
                if point is not None:
                    target = (self.element_at or G.element_at)(*point)
                else:
                    target = (self.focused or G.focused_element)()
            except Exception:  # noqa: BLE001
                target = {}
        v = G.check_drive_step(a, target, self.goal, self.user_text, self.approved)
        if v.decision == "refuse":
            raise StopDrive(f"Stopped: {v.reason}")
        if v.decision != "ask" or mode in ("full", "ask") or g.override(v.category) == "auto" and \
                v.category not in ("purchase", "security"):
            return
        name = (target or {}).get("name") or a.get("summary") or a["action"]
        from .macros import declined, note_declined
        if declined(self.app, v.category):
            raise StopDrive(f"Stopped before \"{str(name)[:60]}\": you said no to this earlier ({v.reason})")
        if self.blocker:
            self.blocker.pause(True)
        try:
            verdict = self._consent(a, name, v)
        finally:
            if self.blocker:
                self.blocker.pause(False)
        if verdict != "allow":
            note_declined(self.app, v.category)
            raise StopDrive(f"Stopped before \"{str(name)[:60]}\": you didn't allow it ({v.reason})")
        if v.category != "purchase":
            self.approved.add(v.category)

    def _consent(self, a, name, v):
        return self.app.consent(f"Merope is about to {a['action'].replace('_', ' ')} \"{str(name)[:60]}\"",
                                f"Why I'm asking: {v.reason}\n\nTask: {self.goal}\n\nStep: "
                                f"{a.get('summary') or a['action']}", allow_label="Go ahead", can_always=False)

    # ------------------------------------------------------------------ doing it
    def _fx_act(self, **kw):
        """The buddy turns into an arrow while the drive runs, presses on clicks, shows a caret while typing."""
        fx = getattr(self.app, "fx", None)
        try:
            if fx is not None and hasattr(fx, "act"):
                fx.act(**kw)
        except Exception:  # noqa: BLE001
            pass

    def _show(self, gx, gy, mon, frame=None):
        mark = {"type": "point", "x": gx, "y": gy}
        if frame:
            mark["frame"] = frame
        try:
            self.app.fx.set_monitor(*mon)
            self.app.fx.draw(mark)
        except Exception:  # noqa: BLE001
            pass

    def _scroll_comp(self, shot, gx, gy):
        """ScrolledSinceScreenshot: if the content under the target moved since the screenshot (the user or the app
        scrolled), move the target with it. -> (gx, gy, note)."""
        try:
            import mss
            import numpy as np
            from PIL import Image
            from .fx_scroll import estimate_shift
            if self.shot_gray is None:
                b64 = getattr(self, "_raw_b64", None) or shot.images[0][0]
                im = Image.open(io.BytesIO(base64.b64decode(b64))).convert("L")
                self.shot_gray = np.asarray(im, dtype=np.float32)
            before = self.shot_gray
            if sys.platform == "darwin":
                now = capture.grab_region(shot.left, shot.top, shot.width, shot.height).convert("L").resize(
                    (before.shape[1], before.shape[0]), Image.BILINEAR)
            else:
                with mss.MSS() as sct:
                    raw = sct.grab({"left": shot.left, "top": shot.top, "width": shot.width, "height": shot.height})
                now = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").convert("L").resize(
                    (before.shape[1], before.shape[0]), Image.BILINEAR)
            after = np.asarray(now, dtype=np.float32)
            ax, ay = gx * before.shape[1] / 1000, gy * before.shape[0] / 1000
            r = estimate_shift(before, after, ax, ay, max_dx=24)
            if r["found"] and (abs(r["dy"]) >= 3 or abs(r["dx"]) >= 3) and r["score"] >= 0.8:
                ngx = gx + r["dx"] * 1000 / before.shape[1]
                ngy = gy + r["dy"] * 1000 / before.shape[0]
                if -5 <= ngx <= 1005 and -5 <= ngy <= 1005:
                    return ngx, ngy, f" (content moved {r['dx']},{r['dy']} px since the screenshot; followed it)"
        except Exception:  # noqa: BLE001
            pass
        return gx, gy, ""

    def _element(self, a):
        el = self.controls.get(a["id"])
        if el is None:
            raise ValueError(f"there is no control [{a['id']}] in this step's CONTROLS")
        return el

    def _perform_element(self, a, shot, coords):
        p, act = self.p, a["action"]
        el = self._element(a)
        mon = (shot.left, shot.top, shot.width, shot.height)
        base = dict(a, action=BASE[act])
        target = {"name": el.name, "control_type": el.role, "is_password": "password" in el.name.lower()}
        if act != "scroll_element":
            self.check_step(base if act != "fill_element" else dict(a, action="type"), None, target)
        cx, cy = el.center
        gx, gy = (cx - shot.left) * 1000 / shot.width, (cy - shot.top) * 1000 / shot.height
        x, y, w, h = el.rect
        frame = [(x - shot.left) * 1000 / shot.width, (y - shot.top) * 1000 / shot.height,
                 w * 1000 / shot.width, h * 1000 / shot.height]
        self._show(gx, gy, mon, frame)
        if not self._sleep(self.preview_s):
            return "stopped"
        self.last_xy = (cx, cy)
        label = f"[{a['id']}] {el.role} \"{' '.join(el.name.split())[:50]}\""
        self._fx_act(kind="type" if act == "fill_element" else "click")
        if act == "click_element":
            how = p.ax_invoke(el)
            if not how:
                raise RuntimeError(f"couldn't activate {label}")
            res = f"click_element {label} via {how}"
        elif act in ("right_click_element", "double_click_element"):
            if not p.click(cx, cy, "right" if act == "right_click_element" else "left",
                           2 if act == "double_click_element" else 1):
                raise RuntimeError("the click was blocked")
            res = f"{act} {label}"
        elif act == "fill_element":
            ok = p.ax_set_value(el, a["text"])
            if not ok:
                self.fact = (False, f"{label} doesn't hold the text after setting it (read-back)")
            else:
                self.fact = (True, f"{label} holds the text (read back)")
            if a.get("submit"):
                time.sleep(0.08)
                p.press_combo("enter")
                self.fact = (True, self.fact[1] + ", then Enter") if ok else self.fact
            res = f"fill_element {label} with {len(a['text'])} chars" + (" + Enter" if a.get("submit") else "")
        else:
            if not p.scroll(cx, cy, a["dy"]):
                raise RuntimeError("the scroll was blocked")
            res = f"scroll_element {label} by {a['dy']}"
        try:
            self.left_at = p.cursor_pos()
        except Exception:  # noqa: BLE001
            pass
        return res

    def _perform_direct(self, a):
        p, act = self.p, a["action"]
        blk = NL.check_launch(a.get("app") or a.get("url") or a.get("path") or "")
        if blk is not None:
            raise NeverListed(blk, a.get("summary") or _step_label(a))
        if act == "launch":
            w = p.launch_app(a["app"], wait_s=10)
            if not w:
                raise RuntimeError(f"couldn't find or start '{a['app']}'")
            if p.window_elevated(w):
                raise StopDrive(f"'{w.title}' runs as admin; I can't control it.", "SafetyStop")
            p.focus_window(w)
            self.fact = (True, f"window '{w.title}' ({w.app}) is open")
            return f"launch {a['app']} -> '{w.title}'"
        if act == "open_url":
            if not p.open_url(a["url"]):
                raise RuntimeError("the browser didn't open")
            return f"open_url {a['url']}"
        from pathlib import Path
        from . import guard as G
        path = Path(a["path"]).expanduser()
        if not path.exists():
            raise ValueError(f"no such file or folder: {path}")
        v = G.check_open(path)
        if v.decision == "refuse":
            raise StopDrive(f"Stopped: {v.reason}")
        if v.decision == "ask":
            reg = getattr(self.app, "tools", None)
            g = reg.guard if reg is not None and hasattr(reg, "guard") else G.Guard(self.app)
            if g.mode() != "full":
                if self.app.consent(f"Merope wants to open {path.name}", f"Why I'm asking: {v.reason}\n\n{path}",
                                    allow_label="Open it", can_always=False) != "allow":
                    raise StopDrive(f"Stopped before opening {path.name}: you didn't allow it")
        if not p.open_path(str(path)):
            raise RuntimeError(f"couldn't open {path}")
        return f"open_path {path}"

    def _perform(self, a, shot, coords):
        act = a["action"]
        self.fact = None
        if act in ELEMENT_ACTIONS:
            return self._perform_element(a, shot, coords)
        if act in DIRECT_ACTIONS:
            return self._perform_direct(a)
        from . import winput
        mon = (shot.left, shot.top, shot.width, shot.height)
        if "x" in a:
            gx, gy = to_grid(a["x"], a["y"], coords, shot.img_w, shot.img_h)
            mark = {"type": "point", "x": gx, "y": gy}
            if self.snap and act != "move":
                try:
                    from .snap import snap_mark
                    mark = snap_mark(mark, mon, target=_target_words(a))
                    gx, gy = float(mark["x"]), float(mark["y"])
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            gx, gy, moved = self._scroll_comp(shot, gx, gy)
            x, y = grid_to_screen(gx, gy, mon)
            if act != "move":
                self.check_step(a, (x, y))
            self._show(gx, gy, mon, mark.get("frame"))
            if not self._sleep(self.preview_s):
                return "stopped"
            winput.move_to(x, y, glide_s=0.2)
            self.last_xy = (x, y)
            # log in the model's own coordinate space (screenshot pixels or 0-1000 grid), never physical screen pixels
            if coords == "pixels" and shot.img_w and shot.img_h:
                mx, my = round(gx * shot.img_w / 1000), round(gy * shot.img_h / 1000)
            else:
                mx, my = round(gx), round(gy)
            where = f" at ({mx}, {my})" + (" [snapped]" if mark.get("snapped") else "") + moved
        else:
            where = ""
            if act in ("type", "key"):
                self.check_step(a, None)
        if self.cancelled():
            return "stopped"
        if act == "fill":
            self._fx_act(kind="click")
            if winput.send(winput.click_inputs("left")) != 2:
                raise RuntimeError("SendInput was blocked")
            time.sleep(0.12)
            if not winput.wait_modifiers_released():
                raise RuntimeError("a modifier key is held down")
            winput.press_combo("ctrl+a")
            time.sleep(0.05)
            text = a["text"]
            self._fx_act(kind="type", dur=min(len(text), 200) * 0.03 + 0.4)
            if not text:
                winput.press_combo("delete")
            elif len(text) > 200:
                r = winput.paste_text(text)
                if not r["ok"]:
                    raise RuntimeError(r["error"])
            elif winput.type_text(text) == 0:
                raise RuntimeError("SendInput was blocked")
            if a.get("submit"):
                time.sleep(0.08)
                winput.press_combo("enter")
            where += f" with {len(text)} chars" + (" + Enter" if a.get("submit") else "")
        elif act == "drag":
            gx2, gy2 = to_grid(a["x2"], a["y2"], coords, shot.img_w, shot.img_h)
            x2, y2 = grid_to_screen(gx2, gy2, mon)
            self._show(gx2, gy2, mon)
            down, up = winput.BUTTONS["left"]
            if winput.send([winput.mouse_input(down)]) != 1:
                raise RuntimeError("SendInput was blocked")
            try:
                time.sleep(0.08)
                for k in range(1, 21):  # glide in small absolute moves so apps see a real drag, not a jump
                    t = k / 20
                    t = t * t * (3 - 2 * t)
                    winput.send([winput.absolute_move_input(round(x + (x2 - x) * t), round(y + (y2 - y) * t))])
                    time.sleep(0.018)
                time.sleep(0.06)
            finally:
                winput.send([winput.mouse_input(up)])
            where += f" to ({x2}, {y2})"
        elif act in ("click", "double_click", "right_click"):
            ins = winput.click_inputs("right" if act == "right_click" else "left")
            self._fx_act(kind="click")
            n = winput.send(ins)
            if act == "double_click":
                time.sleep(0.06)
                n += winput.send(winput.click_inputs("left"))
                ins = ins * 2
            if n != len(ins):
                raise RuntimeError("SendInput was blocked")
        elif act == "type":
            text = a["text"]
            self._fx_act(kind="type", dur=min(len(text), 200) * 0.03 + 0.4)
            if len(text) > 200:
                r = winput.paste_text(text)
                if not r["ok"]:
                    raise RuntimeError(r["error"])
            else:
                if not winput.wait_modifiers_released():
                    raise RuntimeError("a modifier key is held down")
                if winput.type_text(text) == 0:
                    raise RuntimeError("SendInput was blocked")
            where = f" {len(text)} chars"
        elif act == "key":
            combo = a["keys"]
            if combo.replace(" ", "") in _hotkey_names(self.app):
                raise ValueError(f"{combo!r} is reserved for Merope (Esc stops the drive)")
            if not winput.wait_modifiers_released():
                raise RuntimeError("a modifier key is held down")
            winput.parse_combo(combo)  # validates
            if winput.press_combo(combo) == 0:
                raise RuntimeError("SendInput was blocked")
            where = f" {combo}"
        elif act == "scroll":
            if winput.send(winput.wheel_inputs(a["dy"])) != 1:
                raise RuntimeError("SendInput was blocked")
            where += f" by {a['dy']}"
        elif act == "wait":
            if not self._sleep(a["seconds"]):
                return "stopped"
        elif act == "copy_file":
            if not V.set_clipboard_files(a["path"]):
                raise RuntimeError(f"could not put {a['path']} on the clipboard (does it exist?)")
            where = " " + a["path"]
        self.left_at = winput.cursor_pos()
        return f"{act}{where}"

    def _zoom(self, a, shot, coords):
        """A full-resolution crop of the real screen, sent with the next request."""
        import mss
        from PIL import Image
        gx, gy = to_grid(a["x"], a["y"], coords, shot.img_w, shot.img_h)
        gw, gh = to_grid(a["w"], a["h"], coords, shot.img_w, shot.img_h)
        x0, y0 = grid_to_screen(max(0, gx), max(0, gy), (shot.left, shot.top, shot.width, shot.height))
        x1, y1 = grid_to_screen(min(1000, gx + gw), min(1000, gy + gh), (shot.left, shot.top, shot.width, shot.height))
        w, h = max(8, x1 - x0), max(8, y1 - y0)
        if sys.platform == "darwin":
            img = capture.grab_region(x0, y0, w, h)
        else:
            with mss.MSS() as sct:
                raw = sct.grab({"left": x0, "top": y0, "width": w, "height": h})
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        k = min(3.0, 1280 / img.width, 900 / img.height)
        if k > 1.05 or k < 1:
            img = img.resize((max(1, round(img.width * k)), max(1, round(img.height * k))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88)
        mx0, my0 = screen_to_model(x0, y0, shot, coords)
        mx1, my1 = screen_to_model(x0 + w, y0 + h, shot, coords)
        self.zoom_img = (base64.b64encode(buf.getvalue()).decode(),
                         f"ZOOM: sharp close-up of the screenshot area x {mx0}-{mx1}, y {my0}-{my1} (read it; keep "
                         "giving coordinates in the screenshot's own space).")
        return f"zoom on x {mx0}-{mx1}, y {my0}-{my1}"

    # ------------------------------------------------------------------ check every action, retry when it failed
    def _after(self):
        time.sleep(0.25)  # let the UI react
        self._settle()
        return capture.grab("full", self.width, self.quality)

    def _pasting(self, a):
        return a["action"] == "key" and a["keys"].replace(" ", "") in ("ctrl+v", "shift+insert", "cmd+v")

    def _ax_facts(self, a):
        """AX assertions from "expect" (an element named X appears / is gone, the title, the focused value)."""
        if not a.get("expect") or not _QUOTED.search(a["expect"]):
            return None, ""
        try:
            fg = self.p.foreground()
            els = self.p.ax_tree(fg, max_nodes=400) if fg and not self.p.is_own_window(fg) else []
            foc = self.p.ax_focused()
            return ax_assert(a["expect"], els, getattr(fg, "title", ""), foc)
        except Exception:  # noqa: BLE001
            return None, ""

    def _hard_check(self, a):
        """Checks the system can answer by itself. Returns (ok|None, why, needs_model_look)."""
        if self.fact is not None and self.fact[0] is False:
            return False, self.fact[1], False
        if self.fact is not None and a["action"] in ("fill_element", "launch"):
            return True, self.fact[1], False
        b = dict(a, action=BASE.get(a["action"], a["action"]))
        pt = self.last_xy if "x" in a or a["action"] in ELEMENT_ACTIONS else None
        path = a.get("path")
        if path and a["action"] not in DIRECT_ACTIONS and not self._pasting(a):
            if not self.clip_has(path):
                return False, "the clipboard does not hold the copied file (Get-Clipboard FileDropList)", False
            return True, "the clipboard holds the file", False
        if V.expects_field(b):
            fi = self.focus_info()
            inside = V.focus_in_field(fi, pt)
            if inside is False:
                return False, "no text field has the keyboard focus: " + V.describe_focus(fi, pt), False
            if inside and b["action"] == "fill" and not a.get("submit") and a["text"] and len(a["text"]) <= 200 \
                    and isinstance(fi.get("value"), str) and fi["value"]:
                if a["text"].lower() not in fi["value"].lower():
                    return False, "the field holds '" + fi["value"][:40] + "' instead of the typed text", False
                return True, "the field shows the typed text", False
            if inside and b["action"] == "click":
                return True, "the field has focus", False
        ok, why = self._ax_facts(a)
        if ok is not None:
            return ok, "AX: " + why, False
        return None, "", True

    def _verify(self, a, before, after):
        """(True | False | None, why). Hard facts first, then the model compares the before and after screenshots.
        None = unknown (the checker broke or couldn't tell): never counted as a pass."""
        try:
            ok, why, look = self._hard_check(a)
        except Exception as e:  # noqa: BLE001
            ok, why, look = None, f"fact check failed: {e}", True
        if ok is not None and not look:
            return ok, why
        facts = []
        b = dict(a, action=BASE.get(a["action"], a["action"]))
        if b["action"] in ("click", "fill", "type", "key") and (V.expects_field(b) or b["action"] in ("type", "fill")):
            facts.append(V.describe_focus(self.focus_info(), self.last_xy))
        if a.get("path") and a["action"] not in DIRECT_ACTIONS:
            facts.append(f"Clipboard file list {'holds' if self.clip_has(a['path']) else 'does NOT hold'} {a['path']}.")
        act = {k: v for k, v in a.items() if k in ("action", "id", "x", "y", "text", "keys", "submit", "path", "app",
                                                   "url")}
        if a["action"] in ELEMENT_ACTIONS and a.get("id") in self.controls:
            e = self.controls[a["id"]]
            act["control"] = f"{e.role} \"{e.name[:60]}\""
        text = (f"GOAL: {self.goal}\nAction just done: {json.dumps(act, ensure_ascii=False)[:400]}\n"
                f"Why: {a.get('summary') or '-'}\nExpected: {a.get('expect') or 'the action had a visible effect'}\n"
                f"Facts: {' '.join(facts) or '-'}\nVerdict JSON:")
        imgs = [(before.images[0][0], "BEFORE the action."), (after.images[0][0], "AFTER the action.")]
        try:
            return V.parse_verdict(self.app.complete(V.VERIFY_SYSTEM, text, images=imgs, max_chars=600,
                                                     cancelled=self.cancelled))
        except Exception as e:  # noqa: BLE001 - a broken checker never passes a step
            return None, f"the check couldn't run ({e})"

    def _final_check(self, evidence):
        """done: one more look. -> (True | False | None, why)."""
        for attempt in range(2):
            after = self._after()
            facts = []
            try:
                fg = self.p.foreground()
                facts.append(f"Foreground window: '{getattr(fg, 'title', '')}' ({getattr(fg, 'app', '')}).")
                foc = self.p.ax_focused()
                if foc is not None:
                    facts.append(f"Focused: {foc.role} '{foc.name[:50]}' value '{(foc.value or '')[:60]}'.")
            except Exception:  # noqa: BLE001
                pass
            steps = "\n".join(f"- {e}" for e in self.evidence[-10:]) or "- (none)"
            text = (f"GOAL: {self.goal}\nThe assistant says it is done. Evidence: {evidence}\n"
                    f"Facts: {' '.join(facts) or '-'}\nSteps verified so far:\n{steps}\nVerdict JSON:")
            try:
                ok, why = V.parse_verdict(self.app.complete(FINAL_SYSTEM, text,
                                                            images=[(after.images[0][0], "The screen NOW.")],
                                                            max_chars=600, cancelled=self.cancelled))
            except Exception as e:  # noqa: BLE001
                ok, why = None, f"the final check couldn't run ({e})"
            self.vlog.shot(after, f"final-{attempt}")
            self.vlog.line(final=True, attempt=attempt, evidence=evidence, ok=ok, why=why)
            if ok is not None:
                self.next_shot = after
                return ok, why
        return None, why

    def _alts(self, a):
        if a.get("alt_keys"):
            return a["alt_keys"]
        try:
            from .macros import hint_keys
            return hint_keys(f"{self.goal} {a.get('summary', '')} {a.get('expect', '')}")
        except Exception:  # noqa: BLE001
            return []

    def _retry_action(self, a, n):
        """Retry n (1-3) of an action whose check failed: click the exact centre again, then a keyboard way,
        then a direct way (Set-Clipboard for files, pasting for text). Element actions retry at the control's
        centre like their pixel twins."""
        from . import winput
        act, xy, alts = BASE.get(a["action"], a["action"]), self.last_xy, self._alts(a)

        def click_again(button="left"):
            if not xy:
                raise RuntimeError("no point to click again")
            winput.move_to(xy[0], xy[1], glide_s=0.15)
            if winput.send(winput.click_inputs(button)) != 2:
                raise RuntimeError("SendInput was blocked")
            time.sleep(0.2)

        def keys(k):
            if not winput.wait_modifiers_released():
                raise RuntimeError("a modifier key is held down")
            winput.parse_combo(k)
            if winput.press_combo(k) == 0:
                raise RuntimeError("SendInput was blocked")
            time.sleep(0.25)

        def enter_text(paste):
            time.sleep(0.1)
            winput.press_combo("ctrl+a")
            time.sleep(0.05)
            t = a.get("text", "")
            if not t:
                winput.press_combo("delete")
            elif paste or len(t) > 200:
                r = winput.paste_text(t)
                if not r["ok"]:
                    raise RuntimeError(r["error"])
            elif winput.type_text(t) == 0:
                raise RuntimeError("SendInput was blocked")
            if a.get("submit"):
                time.sleep(0.08)
                winput.press_combo("enter")

        if act == "copy_file":
            if not V.set_clipboard_files(a["path"]):
                raise RuntimeError("Set-Clipboard failed")
        elif act in ("click", "double_click", "right_click", "fill"):
            if n == 1 or (n == 2 and not alts):
                click_again("right" if act == "right_click" else "left")
                if act == "double_click":
                    click_again()
            elif n == 2:
                keys(alts[0])
            elif len(alts) > 1:
                keys(alts[1])
            else:
                click_again()
            if act == "fill":
                enter_text(paste=n == 3)
            self.fact = None
        elif act == "key":
            path = a.get("path")
            if path and not self._pasting(a):          # copying: click, repeat the shortcut, then the direct way
                if n == 3:
                    if not V.set_clipboard_files(path):
                        raise RuntimeError("Set-Clipboard failed")
                else:
                    if n == 2:
                        click_again()
                    keys(a["keys"])
            elif path:                                  # pasting a file: make sure the clipboard has it, then paste
                if n >= 2 or not self.clip_has(path):
                    V.set_clipboard_files(path)
                if n == 3:
                    click_again()
                keys(a["keys"])
            else:
                if n >= 2 and xy:
                    click_again()
                keys(a["keys"])
        elif act == "type":
            if n == 2 and alts:
                keys(alts[0])
            elif xy:
                click_again()
            enter_text(paste=n >= 2)
        elif act in ("launch", "open_url", "open_path"):
            self._perform_direct(a)
        elif act == "drag":
            pass  # a drag is not repeated blindly; the next check reports it
        else:
            raise RuntimeError(f"nothing to retry for {act}")

    def _check(self, a, before, step):
        """Screenshot again and prove the action worked; up to MAX_RETRIES retries. -> (True | False | None, why).
        None: the check couldn't tell even after a fresh look."""
        tag = f"step{step:02d}"
        self.vlog.shot(before, f"{tag}-before")
        n, why = 0, ""
        while True:
            after = self._after()
            self.vlog.shot(after, f"{tag}-after" if n == 0 else f"{tag}-retry{n}-after")
            ok, why = self._verify(a, before, after)
            if ok is None:   # unknown: look once more with a fresh screenshot before deciding anything
                after = self._after()
                self.vlog.shot(after, f"{tag}-recheck")
                ok2, why2 = self._verify(a, before, after)
                if ok2 is None:
                    self.vlog.line(step=step, retry=n, action=a["action"], summary=a.get("summary"),
                                   expect=a.get("expect"), ok=None, why=why2, evidence="")
                    return None, why2 or why
                ok, why = ok2, why2
            self.vlog.line(step=step, retry=n, action=a["action"], summary=a.get("summary"), expect=a.get("expect"),
                           ok=ok, why=why, evidence=why if ok else "")
            if ok:
                self.next_shot = after
                return True, why
            if n >= MAX_RETRIES or self.cancelled():
                return False, why
            n += 1
            self.log.append(f"{step}. check failed: {why} -> retry {n}/{MAX_RETRIES}")
            from . import errors
            errors.log("MER-E0502", f"step {step}: {str(why)[:160]}", prefix="[drive]")
            self.rail(line=f"That didn't work ({why[:80]}). Trying again ({n}/{MAX_RETRIES}).")
            try:
                self._retry_action(a, n)
            except Exception as e:  # noqa: BLE001
                why = f"retry {n} could not run: {e}"
                self.vlog.line(step=step, retry=n, action=a["action"], error=str(e))

    # ------------------------------------------------------------------ rail, stopping
    def rail(self, state="Working", line=""):
        """This drive on the side task rail (merope/fx_tasks.py): each action a row that ticks when done."""
        try:
            self.app.fx.send(op="task", id=self.rail_id, title=self.goal[:70], who="Merope", state=state,
                             line=line[:180], steps=self.rail_steps[-6:], plan=[], kind="drive")
        except Exception:  # noqa: BLE001
            pass

    def _rail_step(self, label, state="run"):
        if state == "run":
            self.rail_steps.append({"id": str(len(self.rail_steps)), "label": label[:90], "state": "run"})
            if self.talk is not None:
                self.talk.say(label)
        elif self.rail_steps:
            self.rail_steps[-1]["state"] = state
            if label:
                self.rail_steps[-1]["label"] = label[:90]
        self.rail(line="Click or type to take over and show me; Esc stops me." if self.watch is not None else
                  "Your mouse and keys are paused while I drive. Esc stops me." if self.blocker else
                  "Driving: Esc or moving the mouse stops me")

    def _escape(self):
        """Esc while driving (from the input blocker's hook): stop the drive and the turn."""
        self.esc = True
        try:
            self.app.cancel()
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def stopped(self) -> bool:
        return self.esc or self.cancelled()

    def _user_took_mouse(self):
        from . import winput
        if self.blocker is not None:
            return False          # the user's mouse is held back; Esc is the way to stop
        if self.left_at is None:
            return False
        x, y = winput.cursor_pos()
        return abs(x - self.left_at[0]) + abs(y - self.left_at[1]) > TAKE_BACK_PX

    def _elevated_fg(self) -> str:
        try:
            fg = self.p.foreground()
            if fg and not self.p.is_own_window(fg) and self.p.window_elevated(fg):
                return getattr(fg, "title", "") or getattr(fg, "app", "") or "that window"
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _make_blocker(self):
        from .inputblock import InputBlocker
        return InputBlocker(on_escape=self._escape, max_s=self.max_steps * 30.0).start()

    def _make_watch(self):
        return T.TakeoverWatch(locate=lambda x, y: T.element_at(x, y, self.p),
                               focused=lambda: T.focused_element(self.p)).start_worker()

    # ------------------------------------------------------------------ halo, take over and teach
    def _halo(self, step=0, label=""):
        """The halo round the window she works in (the foreground window when it isn't ours), else the screen."""
        rect = None
        try:
            fg = self.p.foreground()
            if fg and not self.p.is_own_window(fg):
                rect = getattr(fg, "rect", None)
        except Exception:  # noqa: BLE001
            pass
        T.halo(getattr(self.app, "fx", None), True, rect, label, step)

    def _leading(self) -> bool:
        return self.watch is not None and self.watch.leading

    def _follow_user(self, step) -> bool:
        """The user took over: wait while they lead (the hook lets their input through), then record what they
        showed and go on from the screen as it is. False when they stopped the drive meanwhile."""
        if not self._leading():
            return True
        self._halo(step, T.LEAD_LABEL)
        self.rail(line="You're leading, I'm watching. I go on when you stop for a few seconds; Esc stops me.")
        self.lead.follow(self.cancelled)
        self._lesson_done()
        return not self.cancelled()

    def _lesson_done(self):
        if self.watch is None:
            return
        if self.lead is None or self.lead.watch is not self.watch:
            self.lead = T.Lead(self.watch, None, self.goal, self.demo_dir)
            self.lead.blocker = self.blocker
        n = len(self.lead.lessons)
        line = self.lead.finish()       # saves data/demos/<goal>-<ts>.json (takeover.Lead, shared with the recipes)
        self.next_shot, self.shot_gray = None, None     # the screen changed under her: look again
        self.stuck.mark_resumed()
        if len(self.lead.lessons) > n and line.startswith("you showed me: "):
            self.taught.append(line)
            self.log.append(f"(the user took over and {line[4:]}; go on from the screen as it is now)")
            self.vlog.line(taught=line)

    # ------------------------------------------------------------------ never-list, walls, stuck: hand it to the user
    def _ident(self, w) -> dict:
        if self.never_ident is not None:
            return self.never_ident(w) or {}
        return NL.identity(w, self.p)

    def _ident_at(self, x, y) -> dict:
        if self.point_ident is not None:
            return self.point_ident(x, y) or {}
        return NL.at_point(x, y, self.p)

    def _never_fg(self):
        """The foreground window's Block when it is never-listed. Merope's own card in front is not one: _look
        skips her windows and there is nothing to drive there."""
        try:
            fg = self.p.foreground()
            if not fg or self.p.is_own_window(fg):
                return None
        except Exception:  # noqa: BLE001
            return None
        blk = NL.check(self._ident(fg))
        return None if blk is not None and blk.category == "self" else blk

    def _asks(self):
        if self.asker is not None:
            return self.asker
        from . import askuser
        return askuser.get(self.app)

    def _hand_over(self, card: str, step: int, label: str, gone=None):
        """The "Your turn" card: the user's input goes through, the halo says Your turn, and she waits for Done
        (or, with gone(), until the thing that needed them has left the screen). None = go on; else the ending."""
        self.handovers += 1
        if self.handovers > MAX_HANDOVERS:
            return self._end(f"Stopped: this task keeps needing you ({MAX_HANDOVERS} times already). {card}",
                             "SafetyStop")
        fx = getattr(self.app, "fx", None)
        T.halo(fx, True, None, label[:80], step)
        self.rail(line=card.split(". ", 1)[0])
        self.vlog.line(handover=card)
        if self.blocker:
            self.blocker.pause(True)
        asks = self._asks()
        stop = threading.Event()
        if gone is not None:
            def poll():
                seen = 0
                while not stop.wait(self.wall_poll_s):
                    try:
                        seen = seen + 1 if gone() else 0
                    except Exception:  # noqa: BLE001
                        seen = 0
                    if seen >= 2:
                        print("[drive] the wall is gone: going on", flush=True)
                        asks.answer(DONE)
                        return
            threading.Thread(target=poll, daemon=True, name="merope-wall-watch").start()
        try:
            ans = asks.ask(card, [DONE, STOP], self.cancelled)
        finally:
            stop.set()
            if self.blocker:
                self.blocker.pause(False)
            if self.lead is not None:
                self.lead.forget()       # what they typed there (a password, a code) is never a lesson
            self._halo(step)
        if ans is None or self.cancelled() or " ".join(str(ans).lower().split()) in ("stop", "cancel", "no"):
            return self._end(f"Stopped at your turn: {card.split(': ', 1)[-1].split('. ')[0]}.", "UserTookOver")
        self.log.append(f"{step}. (the user did this step themselves: {label}; go on from the screen as it is now, "
                        "don't redo it)")
        self.next_shot, self.shot_gray = None, None
        self.stuck.mark_resumed()
        return None

    def _screen_words(self, shot=None) -> tuple:
        """(window title + OCR words when the tree is thin, the controls' (role, name) pairs)."""
        fields = [(str(getattr(e, "role", "")), str(getattr(e, "name", ""))) for e in self.controls.values()]
        words = str(getattr(self.fg, "title", "") or "")
        if len([n for _, n in fields if n.strip()]) < 3 and shot is not None and shot.images:
            words += " " + self._ocr(self._raw_b64 or shot.images[0][0])
        return words, fields

    def _ocr(self, b64) -> str:
        if self.wall_ocr is not None:
            return self.wall_ocr(b64) or ""
        if not self.wall_ocr_on:
            return ""
        try:
            from . import ocr
            if not ocr.available():
                return ""
            from PIL import Image
            img = Image.open(io.BytesIO(base64.b64decode(b64)))
            return " ".join(r.get("text", "") for r in ocr.read(img))
        except Exception:  # noqa: BLE001
            return ""

    def _wall(self, shot):
        try:
            words, fields = self._screen_words(shot)
            return W.detect(words, fields)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return None

    def _wall_gone(self) -> bool:
        """A fresh look (accessibility tree + title) shows no wall. Merope's own card in front proves nothing."""
        fg = self.p.foreground()
        if not fg or self.p.is_own_window(fg):
            return False
        els = self.p.ax_tree(fg, max_nodes=300)
        fields = [(str(getattr(e, "role", "")), str(getattr(e, "name", ""))) for e in els]
        return W.detect(str(getattr(fg, "title", "") or ""), fields) is None

    def _wall_handover(self, wall, step):
        app_name = str(getattr(self.fg, "app", "") or "")
        app_name = app_name[:-4] if app_name.lower().endswith(".exe") else app_name
        self.log.append(f"{step}. found a {wall.kind} wall ({wall.why}); handed to the user")
        label = {"login": "Your turn: sign in", "captcha": "Your turn: the human check",
                 "2fa": "Your turn: the code"}[wall.kind]
        return self._hand_over(wall.card(app_name), step, label, gone=self._wall_gone)

    def _stuck_handover(self, why, step):
        """Stuck (merope/stuck.py): say what's going on, offer "I'll show you" (take over) or a different route."""
        self.stuck_asks += 1
        if self.stuck_asks > MAX_STUCK_ASKS:
            return self._end(f"Stopped: I'm stuck: {why}. Screenshots: {self.vlog.dir}", "Stuck")
        self.vlog.line(stuck=why)
        T.halo(getattr(self.app, "fx", None), True, None, "I'm stuck", step)
        if self.blocker:
            self.blocker.pause(True)
        try:
            ans = self._asks().ask(f"I'm stuck: {why}. Want to show me, or shall I try a different way?",
                                   [T.SHOW_ME, DIFFERENT_WAY, STOP], self.cancelled)
        finally:
            if self.blocker:
                self.blocker.pause(False)
            self._halo(step)
        a = " ".join(str(ans or "").lower().replace("’", "'").split())
        if ans is None or self.cancelled() or a in ("stop", "cancel", "no"):
            return self._end(f"Stopped: I was stuck ({why}) and you said stop.", "Stuck")
        self.stuck.mark_resumed()
        self.next_shot, self.shot_gray = None, None
        if a in (T.SHOW_ME.lower(), "show me", "let me show you"):
            self._show_me(step)
            return None
        last = self.stuck.steps[-1]["label"] if self.stuck.steps else "the last action"
        said = "" if a == DIFFERENT_WAY.lower() else f" They said: {ans}"
        self.log.append(f"{step}. STUCK ({why}). The user asked for a DIFFERENT route: don't repeat \"{last[:60]}\"; "
                        "use another control, a keyboard shortcut, a menu, search, or a direct way (launch, open_url, "
                        f"open_path).{said}")
        return None

    def _show_me(self, step):
        """The user leads: the drive's own take-over watch records it (or a watch-only one when input isn't held)."""
        self._halo(step, T.LEAD_LABEL)
        self.rail(line="Show me: I'm watching. I go on when you stop for a few seconds; Esc stops me.")
        if self.lead is not None and self.blocker is not None:
            if self.lead.wait_for_user(self.cancelled) and self.lead.lessons:
                line = self.lead.lessons[-1]
                self.taught.append(line)
                self.log.append(f"{step}. (the user took over and {line[4:] if line.startswith('you ') else line}; "
                                "go on from the screen as it is now)")
            return
        from . import askuser
        self.log.append(f"{step}. {askuser.watch_user(self.app, self.cancelled, self.goal)}")

    def run(self) -> str:
        block = ((getattr(self.app, "cfg", None) or {}).get("drive") or {}).get("block_input", True)
        if block:
            try:
                self.blocker = self._make_blocker()
                self.cancelled = (lambda c=self.cancelled: self.esc or c())
            except Exception:  # noqa: BLE001 - no block: the old take-back rule still protects the user
                traceback.print_exc()
                self.blocker = None
        if self.blocker is not None and self.learn:
            try:
                self.watch = self._make_watch()
                self.lead = T.Lead(self.watch, self.blocker, self.goal, self.demo_dir)   # sets on_user
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                self.watch = None
        fx = getattr(self.app, "fx", None)
        self.talk = T.CursorTalk(fx)
        self._fx_act(on=True)
        try:
            self._halo(0)
            return self._run()
        finally:
            T.halo(fx, False)
            self._fx_act(on=False)
            if self.watch is not None:
                self.watch.stop()
            if self.blocker:
                self.blocker.on_user = None
                self.blocker.stop()
                self.blocker = None
            if self.lead is not None and self.lead.demos:   # the user did part of it: offer to learn (learn_offer)
                T.task_ended(self.goal, self.lead.demos, getattr(self, "ending", ""), "drive")

    def _run(self) -> str:
        app = self.app
        coords = app.provider.s.get("coords", "pixels") if getattr(app, "provider", None) else "pixels"
        self.coords = coords
        v, c = app.cfg.get("vision", {}), app.cfg.get("capture", {})
        width = int(v.get("width_pixels", 1280) if coords == "pixels" else v.get("width_grid", c.get("max_width", 1280)))
        fails, last = 0, ""
        self.width, self.quality = width, int(c.get("jpeg_quality", 80))
        step = 0
        while step < self.max_steps:
            step += 1
            if not self._follow_user(step):
                return self._end(f"Stopped by the user after {step - 1} steps.", "UserTookOver")
            if self.cancelled():
                return self._end(f"Stopped by the user after {step - 1} steps.", "UserTookOver")
            self._halo(step)
            if self._user_took_mouse():
                return self._end(f"Stopped after {step - 1} steps because you moved the mouse.", "UserTookOver")
            who = self._elevated_fg()
            if who:
                return self._end(f"Stopped: \"{who[:60]}\" runs as admin; I can't control it.", "SafetyStop")
            blk = self._never_fg()
            if blk is not None:
                if blk.app == self.handed_fg:
                    return self._end(f"Stopped: you did the {blk.app} part yourself, and I never look into or drive "
                                     f"{blk.kind}, so I can't check it from here. {blk.line()}.", "SafetyStop")
                out = self._hand_over(NL.your_turn(blk, f"the part of \"{self.goal[:120]}\" that happens in "
                                                        f"{blk.app}"), step, f"Your turn in {blk.app}")
                if out is not None:
                    return out
                self.handed_fg = blk.app
                step -= 1
                continue
            self.handed_fg = ""
            app.set_state("thinking", "driving")
            try:
                shot, controls = self._look(coords)
                self.cur_fp = S.fingerprint(self._raw_b64 or (shot.images[0][0] if shot.images else None))
                self.stuck.observed(self.cur_fp)
                wall = self._wall(shot)
                if wall is not None:
                    out = self._wall_handover(wall, step)
                    if out is not None:
                        return out
                    step -= 1
                    continue
                why = self.stuck.why()
                if why:
                    out = self._stuck_handover(why, step)
                    if out is not None:
                        return out
                    shot, controls = self._look(coords)     # they may have shown her the way: look again
                    self.cur_fp = S.fingerprint(self._raw_b64 or (shot.images[0][0] if shot.images else None))
                reply = self._ask(shot, coords, step, controls)
            except Exception as e:  # noqa: BLE001
                fails += 1
                self.log.append(f"{step}. model/screenshot error: {e}")
                if fails >= MAX_FAILS:
                    return self._end(f"Gave up after {MAX_FAILS} errors in a row: {e}", "Failed")
                continue
            if self.cancelled():
                return self._end(f"Stopped by the user after {step - 1} steps.", "UserTookOver")
            if self._leading():         # the user took over while she was thinking: this reply is stale
                step -= 1
                continue
            try:
                a = parse_action(reply)
            except ValueError as e:
                fails += 1
                self.log.append(f"{step}. invalid reply ({e}); reply with one JSON action only")
                if fails >= MAX_FAILS:
                    return self._end(f"Gave up: the model gave {MAX_FAILS} invalid replies in a row.", "Failed")
                continue
            print(f"[drive] {step}: {a}", flush=True)
            if a["action"] == "zoom":
                step -= 1           # a closer look is not a step
                self.zooms += 1
                if self.zooms > MAX_ZOOMS:
                    self.log.append(f"{step + 1}. zoom refused: {MAX_ZOOMS} zooms already; act on what you see")
                    step += 1
                    continue
                try:
                    self.log.append(f"{step + 1}. {self._zoom(a, shot, coords)} (the close-up comes with the next "
                                    "screenshot)")
                except Exception as e:  # noqa: BLE001
                    self.log.append(f"{step + 1}. zoom failed: {e}")
                self.next_shot = None
                continue
            if a["action"] == "cannot":
                return self._end(f"Couldn't do it: {a['reason']}", "Failed")
            if a["action"] == "done":
                ok, why = self._final_check(a["evidence"])
                if ok:
                    self.evidence.append(f"{a['evidence']} (final check: {why})")
                    return self._end(f"Done in {step - 1} steps: {a['summary'] or a['evidence']}", "Finished")
                if ok is None:
                    return self._end(f"Stopped: I said it was done ({a['evidence']}) but the final check couldn't "
                                     f"confirm it: {why}", "CouldNotSee")
                fails += 1
                self.log.append(f"{step}. done was REJECTED by the final check: {why}. Keep going or say cannot.")
                if fails >= MAX_FAILS:
                    return self._end(f"Gave up: the goal isn't reached ({why})", "Failed")
                continue
            self._rail_step(_step_label(a))
            try:
                res = self._perform(a, shot, coords)
            except NeverListed as e:
                self._rail_step("", "fail")
                if e.block.category == "self":      # her own window under the point: nothing for the user to do
                    fails += 1
                    self.log.append(f"{step}. {a['action']} not done: that point is on Merope's own window; never "
                                    "act on it, act on the app's own controls")
                    if fails >= MAX_FAILS:
                        return self._end("Gave up: my own window kept being in the way.", "Failed")
                    continue
                self.log.append(f"{step}. {a['action']} not done: {e.block.line()}; the user was asked to do it")
                out = self._hand_over(NL.your_turn(e.block, e.step), step, f"Your turn: {e.block.app}")
                if out is not None:
                    return out
                continue
            except StopDrive as e:
                self._rail_step("", "fail")
                self.log.append(f"{step}. {a['action']} not done: {e}")
                return self._end(str(e), e.ending)
            except Exception as e:  # noqa: BLE001
                self._rail_step("", "fail")
                fails += 1
                self.log.append(f"{step}. {a['action']} failed: {e}")
                from . import errors
                errors.log("MER-E0501", f"step {step} {a['action']}: {str(e)[:160]}", prefix="[drive]")
                if fails >= MAX_FAILS:
                    return self._end(f"Gave up after {MAX_FAILS} failed actions in a row: {e}", "Failed")
                continue
            if res == "stopped":
                self._rail_step("", "fail")
                return self._end(f"Stopped by the user after {step - 1} steps.", "UserTookOver")
            if self._leading():         # the user took over mid-step: no check, they lead from here
                self._rail_step("", "done")
                self.log.append(f"{step}. {res} (then the user took over)")
                continue
            if a["action"] not in NO_CHECK:
                try:
                    ok, why = self._check(a, shot, step)
                except Exception as e:  # noqa: BLE001
                    ok, why = None, f"the check itself broke: {e}"
                if self.cancelled():
                    self._rail_step("", "fail")
                    return self._end(f"Stopped by the user after {step} steps.", "UserTookOver")
                if ok is None:
                    self._rail_step("", "fail")
                    self.log.append(f"{step}. {res} - UNKNOWN: {why}")
                    return self._end(f"Stopped at step {step} ({_step_label(a)[:80]}): I couldn't confirm it worked "
                                     f"({why}). Screenshots: {self.vlog.dir}", "CouldNotSee")
                if not ok:
                    self._rail_step("", "fail")
                    self.log.append(f"{step}. {res} - FAILED check: {why}")
                    return self._end(f"Stopped: step {step} ({_step_label(a)[:80]}) did not work after "
                                     f"{MAX_RETRIES} retries. Why: {why}. Screenshots: {self.vlog.dir}", "Failed")
                self.evidence.append(f"{step}. {_step_label(a)[:70]}: {why[:100]}")
                res = f"{res} (checked: {why[:80]})"
            self._rail_step("", "done")
            self.stuck.acted(a, self.cur_fp, _step_label(a))
            fails = 0
            last = a["summary"]
            self.log.append(f"{step}. {res}" + (f" - {a['summary']}" if a["summary"] else ""))
        return self._end(f"Reached the {self.max_steps}-step limit without finishing. Last: "
                         f"{last or (self.log[-1] if self.log else '-')}", "OutOfAgentMessages")

    def _end(self, msg, ending="Failed"):
        from . import winput
        if self.watch is not None and (self.watch.leading or self.watch.events):
            self._lesson_done()         # she stopped while the user led: keep what they showed
        try:
            winput.release_modifiers()
        except Exception:  # noqa: BLE001
            pass
        try:
            stuck = self.p.release_stranded_keys()
            if stuck:
                print(f"[drive] released stranded keys {stuck}", flush=True)
        except Exception:  # noqa: BLE001
            pass
        self.ending = ending
        first = msg.split("\n", 1)[0]
        self.rail({"Finished": "Done", "UserTookOver": "Stopped", "SafetyStop": "Stopped", "Stuck": "Stopped"}.get(
            ending, "Failed"), first)
        self.vlog.line(ending=ending, message=first, evidence=self.evidence[-6:])
        tail = "\n".join(self.log[-LOG_KEEP:])
        ev = ("\nEvidence:\n" + "\n".join(f"- {e}" for e in self.evidence[-6:])) if self.evidence else ""
        if self.taught:
            ev += ("\nEvidence:" if not self.evidence else "") + "".join(f"\n- {t}" for t in self.taught[-3:])
        return f"ending: {ending}\n{msg}{ev}" + (f"\nActions:\n{tail}" if tail else "")


def _target_words(a: dict) -> str:
    """What the step says it is aiming at ("click the Send button" -> "Send button"), for snap's name check."""
    t = f"{a.get('summary', '')} {a.get('expect', '')}"
    q = _QUOTED.findall(t)
    if q:
        return " ".join(q)
    m = re.search(r"(?i)\b(?:click|press|tap|open|select|choose|hit)\w*\s+(?:on\s+)?(?:the\s+)?(.{2,40}?)"
                  r"(?:\s+(?:button|link|tab|icon|field|box|menu|item|option))?(?:[.,;:]|\s+(?:to|so|in|on|at|and|"
                  r"for|then)\b|$)", a.get("summary", ""))
    return m.group(1) if m else ""


def _step_label(a: dict) -> str:
    """A short row for the task rail and the cursor: the model's own summary, else the action in human words
    (merope/step_words.py: "Clicking around", "Typing", "Waiting for it to load")."""
    if a.get("summary"):
        return a["summary"]
    from .step_words import action_step
    return action_step(a.get("action", ""), a)


_pending_target = {}


def describe(args):
    from . import winput
    _pending_target.clear()
    _pending_target.update(winput.foreground(), at=time.time())
    goal = str(args.get("goal", "")).strip()
    n = args.get("max_steps", DEFAULT_STEPS)
    return (f"Merope will move your mouse and type to:\n\n{goal}\n\nUp to {n} steps. "
            "Press Esc to stop at any time (moving the mouse away also stops it).")


def drive(args, ctx):
    from . import winput
    app = ctx["app"]
    goal = args.get("goal")
    if not isinstance(goal, str) or not goal.strip():
        return "error: goal is required"
    try:
        steps = int(args.get("max_steps", DEFAULT_STEPS))
    except (TypeError, ValueError):
        return "error: max_steps must be a whole number"
    if not 1 <= steps <= MAX_STEPS:
        return f"error: max_steps must be 1-{MAX_STEPS}"
    if not app.provider:
        return "error: no model configured"
    cancelled = ctx.get("cancelled") or (lambda: False)
    # the consent card took focus; give it back to the window the user was in
    if time.time() - _pending_target.get("at", 0) < 300 and _pending_target.get("hwnd") \
            and not winput.is_own_window(_pending_target):
        winput.focus_window(_pending_target["hwnd"])
    _pending_target.clear()
    try:
        d = Driver(app, goal.strip()[:500], steps, cancelled, ctx.get("text") or "")
        _knowhow_head_start(app, d)
        out = d.run()
        _ladder_note(app, d, out, ctx)
        return out
    finally:
        winput.release_modifiers()
        app.set_state("thinking")


_ELEMENT = re.compile(r'\w+_element \[\d+\] (\w+) "([^"]*)"')


def _ladder_note(app, d, out, ctx):
    """Count the drive on the skill ladder (merope/tiers/ladder.py, Tier 4) with the UIA/AX names of the controls it
    clicked (they become the accessibility route after 2 OK runs). Never raises."""
    try:
        from .tiers import ladder
        els = [f"{role}:{name}" for role, name in _ELEMENT.findall("\n".join(d.log)) if name.strip()]
        ending = getattr(d, "ending", "") or ""
        app_name = str(getattr(getattr(d, "fg", None), "app", "") or "")
        ladder.note_task(app, ladder.slug(d.goal), 4, ending == "Finished", ending,
                         {"elements": els, "why": str(out).split("\n", 2)[1][:200] if "\n" in str(out) else "",
                          "evidence": list(d.evidence[-6:]), "steps": list(d.log[-12:])},
                         app_name=app_name, cancelled=(ctx or {}).get("cancelled"), user_text=d.user_text or d.goal)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def _knowhow_head_start(app, d):
    """What she learned before about this kind of task (merope/knowhow.py) rides in the drive's first actions log."""
    try:
        from . import knowhow
        line = knowhow.head_start(app, d.goal + " " + (d.user_text or ""))
        if line:
            d.log.append("0. " + line)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def guard_drive(args, ctx, g):
    """Auto mode for the whole drive, judged from its goal (each step is checked again in Driver.check_step)."""
    from . import guard as G
    goal = str(args.get("goal") or "").strip()
    v = G.check_drive_goal(goal, (ctx or {}).get("text") or "")
    if v.decision == "allow":
        describe(args)  # remember the window to give focus back to, like the card does
    return v


ROUTER = ("To act on the PC, take the first way that fits (APIs before the screen): 1) a connected MCP/API via use_api "
          "(see 'Tools you can call directly'; mail, Google, WhatsApp link); 2) do_app (app recipes: WhatsApp send_file/send_text/open_chat, files "
          "find/reveal/open/copy_to_clipboard, app launch/focus/close, mail; they use the OS's own named controls); "
          "3) the OS's own ways: file tools for files, URL schemes and app launch for opening things, and on Windows "
          "PowerShell cmdlets/COM, on the Mac AppleScript/JXA app commands, via shell_exec; 4) browser for websites; "
          "5) drive only for a step that needs the screen. Plain shell scripting is the last resort, not the first. "
          "Never script clicks or keys from the shell (SendKeys, AppActivate, osascript keystroke, System Events, "
          "cliclick, nircmd, AutoHotkey). Never call a task off because a name, choice or step is unclear or a "
          "result says NEEDS YOU: ask with ask_user (give the candidates as options, e.g. 'Do you mean الوارث?') "
          "and go on with the answer. Say something is done only when a tool result proves it (OK / Finished with "
          "evidence); otherwise say what happened and what is left.")


def router_line() -> str:
    return ROUTER


def setup(app):
    app.add_prompt_extra(router_line)
    try:
        from . import macros
        macros.setup(app)          # the do_app tool (merope/macros/)
    except Exception:  # noqa: BLE001 - the drive works without recipes
        traceback.print_exc()
    app.tools.register(Tool(
        "drive", "operate the PC on screen step by step (named controls first, pixels last) for steps no do_app, "
        "shell or browser call can do; ends with Finished + evidence, CouldNotSee, SafetyStop, Failed...",
        '{"goal": str, "max_steps"?: int<=20}', "ask", drive, describe, guard=guard_drive))
