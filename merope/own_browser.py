"""Merope's own browser: Chrome or Edge in a window of its own, with its own persistent profile, a page-level cursor
and a marker the user can always see.

How Grok Bot, bytebot and Claude in Chrome run a browser for their agent (rea-grokbot findings/2 and /8; ideas only,
no code copied): a separate profile the agent owns, a debug port only this PC can reach, a visible "the agent is
working here" marker, and the agent's pointer drawn in the page instead of moving the real mouse.

What this module does (OwnBrowser, a browser_cdp.Browser):
  * starts Chrome, else Edge (config browser.prefer / browser.path change that) with
        --user-data-dir=<data/browser-profile> --remote-debugging-port=<random free port> --new-window
    The profile is Merope's alone and persists (sign-ins stay). It refuses to run on any of the user's own browser
    profile folders, and it never attaches to the user's running browser (no DevToolsActivePort in the user's
    folders, no port 9222, no cdp_url). A second start reuses her window when it is still open.
  * marks every tab she has: the page title starts with "Merope · " (so the window title does too) and a small
    banner "Merope is using this window" sits at the top. Both are put back if the page removes them: the marker
    runs in an isolated script world the page can't reach, lives in a closed shadow root with inline !important
    styles, and a MutationObserver plus a 1 s watchdog restore it. The banner and pointer ignore the mouse
    (pointer-events: none), so they never cover what she or the user clicks.
  * draws her own cursor in the page: before each click or typing she glides the pointer to the element along a
    short eased curve (CLAUDE.md §0.6) and only then sends CDP Input events. CDP input never moves the real mouse,
    so the user's mouse and keyboard stay free while she works.
  * sign-ins are the user's: sign_in(url) opens the page in her window and asks "Sign in here, then say done".
    Passwords, codes and card fields stay refused (browser_cdp.fill).

The router's `browser` route (tiers/router.py, Tier 3 after apppage, before vision) runs page steps through
run_steps(): the never-list (never_list.check_site) refuses browser-internal pages and password vaults, and every
purchase, post, send, delete or account step needs the user's yes and a one-use permit (permits.py) spent right
before the commit. The Chrome tab-group extension (browser_ext.py, apps/chrome-ext) runs the same steps in the
user's own browser through the same gate.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import browser_cdp as B

TITLE_PREFIX = "Merope · "
BANNER_TEXT = "Merope is using this window"
WORLD = "merope"
ACCENT = "#22D3EE"
GLIDE_STEPS = 8
GLIDE_STEP_S = 0.022
START_WAIT_S = 20.0
PORT_FILE = "merope-debug-port"   # in her profile folder: the port her window listens on
OPS = ("open", "navigate", "snapshot", "read_text", "find", "click", "type", "press", "wait_for", "scroll",
       "sign_in")
SIGN_IN_DONE, SIGN_IN_NOT_NOW = "Done", "Not now"


class OwnBrowserError(Exception):
    """kind: no_browser | unsafe_profile | refused | never | declined | cdp"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


# ================================================================================================ the marker
# Runs in the isolated world WORLD on every new document (Page.addScriptToEvaluateOnNewDocument) and on demand.
# Idempotent: one host per document. The host is <merope-agent> on <html>; the page can't see into its closed
# shadow root. data-mx / data-my / data-click on the host move the pointer (any world may set them).
MARKER_JS = r"""(function(P, BANNER, ACC){
var W = window;
if (W.__meropeMark) { W.__meropeMark.ensure(); return 'kept'; }
if (document.querySelector('merope-agent[data-merope]')) { return 'other'; }
var host = document.createElement('merope-agent');
host.setAttribute('data-merope', '1');
host.setAttribute('aria-hidden', 'true');
var root = host.attachShadow({mode: 'closed'});
root.innerHTML = '<style>' +
 '.bar{position:fixed;top:6px;left:50%;transform:translateX(-50%);padding:3px 12px 3px 10px;border-radius:9999px;' +
 'background:#111113;color:#E4E4E7;font:500 12px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;' +
 'border:1px solid rgba(255,255,255,0.08);box-shadow:0 0 14px ' + ACC + '66;white-space:nowrap;opacity:.94}' +
 '.dot{display:inline-block;width:7px;height:7px;border-radius:9999px;background:' + ACC + ';margin-right:7px}' +
 '.cur{position:fixed;left:0;top:0;width:22px;height:22px;transform:translate(-60px,-60px);' +
 'transition:transform 60ms linear;filter:drop-shadow(0 0 5px ' + ACC + ')}' +
 '.ring{position:fixed;left:0;top:0;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:9999px;' +
 'border:2px solid ' + ACC + ';opacity:0;transform:translate(-60px,-60px)}' +
 '.ring.go{animation:mp .4s ease-out}' +
 '@keyframes mp{from{opacity:.9;scale:.4}to{opacity:0;scale:1.3}}' +
 '@media (prefers-reduced-motion: reduce){.cur{transition:none}.ring.go{animation:none}}' +
 '</style><div class="bar"><span class="dot"></span><span class="t"></span></div>' +
 '<div class="ring"></div>' +
 '<svg class="cur" viewBox="0 0 22 22"><path d="M2 2 L2 17 L6.4 13.1 L9.4 20 L12 18.9 L9.1 12.2 L15 12.2 Z" ' +
 'fill="' + ACC + '" stroke="#09090B" stroke-width="1.3" stroke-linejoin="round"/></svg>';
root.querySelector('.t').textContent = BANNER;
var cur = root.querySelector('.cur'), ring = root.querySelector('.ring');
var STY = {display: 'block', position: 'fixed', top: '0', left: '0', width: '0', height: '0', overflow: 'visible',
 'z-index': '2147483647', 'pointer-events': 'none', visibility: 'visible', opacity: '1', contain: 'none',
 transform: 'none', filter: 'none', 'clip-path': 'none'};
function style() { for (var k in STY) { if (host.style.getPropertyValue(k) !== STY[k] ||
  host.style.getPropertyPriority(k) !== 'important') host.style.setProperty(k, STY[k], 'important'); } }
function title() { var t = document.title || ''; if (t !== P.trim() && t.indexOf(P) !== 0) document.title = P + t; }
function move() {
 var x = parseFloat(host.getAttribute('data-mx')), y = parseFloat(host.getAttribute('data-my'));
 if (isFinite(x) && isFinite(y)) { cur.style.transform = 'translate(' + x + 'px,' + y + 'px)';
  ring.style.transform = 'translate(' + x + 'px,' + y + 'px)'; }
}
var lastClick = '';
function click() { var c = host.getAttribute('data-click') || ''; if (c && c !== lastClick) { lastClick = c;
 ring.classList.remove('go'); void ring.offsetWidth; ring.classList.add('go'); } }
function ensure() {
 var d = document.documentElement; if (!d) return;
 if (host.parentNode !== d) d.appendChild(host);
 style(); title();
}
new MutationObserver(function (ms) {
 for (var i = 0; i < ms.length; i++) { if (ms[i].target === host && ms[i].type === 'attributes') {
  if (ms[i].attributeName === 'style') style(); else { move(); click(); } } }
}).observe(host, {attributes: true});
function watch() {
 var d = document.documentElement; if (!d) return false;
 new MutationObserver(ensure).observe(d, {childList: true});
 if (document.head) new MutationObserver(title).observe(document.head, {childList: true, subtree: true,
  characterData: true});
 return true;
}
W.__meropeMark = {ensure: ensure};
ensure();
if (!watch()) document.addEventListener('readystatechange', function f() { if (watch()) { ensure();
 document.removeEventListener('readystatechange', f); } });
document.addEventListener('DOMContentLoaded', function () { ensure(); watch(); });
setInterval(ensure, 1000);
return 'made';
})(__ARGS__)"""

# Moves the pointer through the host's attributes; false when there is no marker on this document yet.
MOVE_JS = ("(function(x,y,c){var h=document.querySelector('merope-agent[data-merope]');if(!h)return false;"
           "h.setAttribute('data-mx',String(x));h.setAttribute('data-my',String(y));"
           "if(c)h.setAttribute('data-click',String(Date.now()));return true})(%s,%s,%s)")


def marker_js(prefix: str = TITLE_PREFIX, banner: str = BANNER_TEXT, accent: str = ACCENT) -> str:
    """The marker script with its three values as JSON string literals (never code)."""
    return MARKER_JS.replace("__ARGS__", ", ".join(json.dumps(v) for v in (prefix, banner, accent)))


# ================================================================================================ the pointer path
def glide_path(x0: float, y0: float, x1: float, y1: float, steps: int = GLIDE_STEPS) -> list[tuple[float, float]]:
    """Points from (x0, y0) to (x1, y1) on a gentle quadratic curve with ease-in-out timing (§0.6); the last point
    is exactly the target. Short hops are straight."""
    steps = max(1, int(steps))
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    bend = min(60.0, dist * 0.18) if dist > 24 else 0.0
    # control point: the midpoint pushed sideways (always to the same side, so the arc looks like a hand's)
    nx, ny = (-dy / dist, dx / dist) if dist else (0.0, 0.0)
    cx, cy = x0 + dx / 2 + nx * bend, y0 + dy / 2 + ny * bend
    out = []
    for i in range(1, steps + 1):
        t = i / steps
        t = t * t * (3 - 2 * t)                      # smoothstep: slow start, slow finish
        a, b, c = (1 - t) ** 2, 2 * (1 - t) * t, t * t
        out.append((round(a * x0 + b * cx + c * x1, 1), round(a * y0 + b * cy + c * y1, 1)))
    out[-1] = (float(x1), float(y1))
    return out


# ================================================================================================ launching
OWN_BROWSERS = ("chrome", "edge")


def pick_browser(cfg: dict | None = None, paths=None) -> tuple[str, Path] | None:
    """(name, exe): config browser.path, else Chrome, else Edge (browser.prefer "edge" flips the order)."""
    cfg = cfg or {}
    exe = str(cfg.get("path") or "").strip()
    if exe:
        p = Path(exe)
        if p.is_file():
            low = p.name.lower()
            return ("edge" if "edge" in low else "chrome"), p
    found = [(b, p) for b, p in (paths if paths is not None else B.browser_paths())
             if b in OWN_BROWSERS and Path(p).is_file()]
    prefer = str(cfg.get("prefer") or "").lower()
    found.sort(key=lambda bp: (bp[0] != prefer, OWN_BROWSERS.index(bp[0])))
    return found[0] if found else None


def profile_is_safe(profile: Path, user_dirs=None) -> bool:
    """False when profile is (or is inside, or holds) one of the user's own browser profile folders."""
    try:
        prof = Path(os.path.realpath(profile))
    except (OSError, ValueError):
        return False
    for _b, folder in (user_dirs if user_dirs is not None else B.user_data_dirs()):
        try:
            f = Path(os.path.realpath(folder))
        except (OSError, ValueError):
            continue
        if prof == f or f in prof.parents or prof in f.parents:
            return False
    return True


def launch_argv(exe: str, profile: Path, port: int, headless: bool = False) -> list[str]:
    argv = [str(exe), f"--user-data-dir={profile}", f"--remote-debugging-port={int(port)}",
            "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check",
            "--disable-features=ChromeWhatsNewUI", "--new-window"]
    if headless:
        argv += ["--headless=new", "--window-size=1280,900"]
    argv.append("about:blank")
    return argv


def popen(argv: list[str]):
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(argv, **kw)  # noqa: S603 - fixed argv: the found browser and Merope's own profile


def free_port() -> int:
    from .apppage import free_port as fp
    return fp()


def _local_ws(url: str) -> bool:
    return bool(re.match(r"^ws://(127\.0\.0\.1|localhost):\d+/devtools/browser/", str(url or "")))


# ================================================================================================ the browser
class OwnBrowser(B.Browser):
    """browser_cdp.Browser that only ever talks to Merope's own browser window. Tests pass transport (then nothing
    is launched) or launcher + transport_factory."""

    def __init__(self, cfg: dict | None = None, transport=None, profile_dir: Path | None = None,
                 headless: bool = False, *, launcher=None, transport_factory=None, paths=None, user_dirs=None,
                 http_ws=None, glide_step_s: float | None = None):
        cfg = dict(cfg or {})
        cfg.pop("cdp_url", None)                     # never someone else's endpoint
        super().__init__(cfg, transport=transport, profile_dir=profile_dir, headless=headless,
                         attach_existing=False, launched=transport is not None)
        self._launcher = launcher or popen
        self._transport_factory = transport_factory or (lambda url: B.WSTransport(url, timeout=30.0))
        self._paths, self._user_dirs = paths, user_dirs
        self._http_ws = http_ws or B.http_ws_url
        self.cursor = bool(self.cfg.get("cursor", True))
        self.glide_step_s = GLIDE_STEP_S if glide_step_s is None else float(glide_step_s)
        self.port = 0
        self.browser_name = ""
        self._ctx: dict[str, tuple[int, int]] = {}  # tid -> (navigation count, isolated world context id)
        if transport is not None:
            self.where = "Merope's own window (test transport)"

    # ------------------------------------------------------------------ connection
    def _find_endpoint(self):  # never the user's browser: only Merope's own, started here
        return None, ""

    def connect(self):
        with self.lock:
            if self.t is not None:
                return
            url, where = self.start()
            self.t = self._transport_factory(url)
            self.where, self.launched = where, True
            try:
                self.call("Target.setDiscoverTargets", {"discover": True})
            except B.CDPError:
                pass

    def start(self) -> tuple[str, str]:
        """(browser websocket URL, where): her window that is still open, else a new one."""
        if not profile_is_safe(self.profile_dir, self._user_dirs):
            raise B.CDPError("refused", f"{self.profile_dir} is one of your own browser profiles; Merope only uses "
                                        "a profile of her own")
        for port in self._known_ports():
            url = self._endpoint(port)
            if url:
                self.port = port
                return url, "Merope's own window"
        found = pick_browser(self.cfg, self._paths)
        if not found:
            raise B.CDPError("no_browser", "no Chrome or Edge found; install one, or set browser.path in Settings")
        self.browser_name, exe = found[0], str(found[1])
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        for name in ("DevToolsActivePort", PORT_FILE):
            try:
                (self.profile_dir / name).unlink()
            except OSError:
                pass
        self.port = free_port()
        self.proc = self._launcher(launch_argv(exe, self.profile_dir, self.port, self.headless))
        deadline = time.time() + float(self.cfg.get("start_wait_s") or START_WAIT_S)
        while time.time() < deadline:
            url = self._endpoint(self.port)
            if url:
                try:
                    (self.profile_dir / PORT_FILE).write_text(str(self.port), encoding="utf-8")
                except OSError:
                    pass
                return url, f"{self.browser_name} in Merope's own window"
            time.sleep(0.2)
        raise B.CDPError("no_browser", f"{self.browser_name} started but its private connection never opened. If "
                                       "her window is open from before, close it and try again.")

    def _known_ports(self) -> list[int]:
        """Ports her window may still be listening on: DevToolsActivePort, then the port Merope wrote at start."""
        out = []
        got = B.read_active_port(self.profile_dir)
        if got:
            out.append(int(got[0]))
        try:
            out.append(int((self.profile_dir / PORT_FILE).read_text(encoding="utf-8").strip()))
        except (OSError, ValueError):
            pass
        return [p for i, p in enumerate(out) if 0 < p < 65536 and p not in out[:i]]

    def _endpoint(self, port: int) -> str | None:
        """The browser websocket on 127.0.0.1:port (DevToolsActivePort, else /json/version), or None."""
        if not port or not B.port_open(port):
            return None
        got = B.read_active_port(self.profile_dir)
        if got and got[0] == port and got[1]:
            url = f"ws://127.0.0.1:{port}{got[1]}"
        else:
            url = self._http_ws(f"http://127.0.0.1:{int(port)}")
        return url if url and _local_ws(url) else None

    # ------------------------------------------------------------------ marker on every tab
    def _attach(self, target_id: str, owner: str, url: str = "") -> B.Tab:
        tab = super()._attach(target_id, owner, url)
        try:
            self.call("Page.addScriptToEvaluateOnNewDocument", {"source": marker_js(), "worldName": WORLD,
                                                                "runImmediately": True}, tab)
        except B.CDPError:
            pass
        self.ensure_marker(tab)
        return tab

    def _world(self, tab: B.Tab, fresh: bool = False) -> int:
        """An isolated-world execution context on the tab's current document (cached until it navigates)."""
        got = self._ctx.get(tab.tid)
        if got and got[0] == tab.navigated and not fresh:
            return got[1]
        tree = self.call("Page.getFrameTree", {}, tab).get("frameTree") or {}
        fid = (tree.get("frame") or {}).get("id")
        if not fid:
            raise B.CDPError("cdp_error", "the page has no main frame")
        ctx = int(self.call("Page.createIsolatedWorld", {"frameId": fid, "worldName": WORLD,
                                                         "grantUniveralAccess": False}, tab)
                  .get("executionContextId") or 0)
        self._ctx[tab.tid] = (tab.navigated, ctx)
        return ctx

    def _in_world(self, tab: B.Tab, expr: str):
        for fresh in (False, True):
            try:
                res = self.call("Runtime.evaluate", {"expression": expr, "contextId": self._world(tab, fresh),
                                                     "returnByValue": True}, tab)
            except B.CDPError as e:
                if e.kind == "cdp_error" and not fresh:
                    continue
                raise
            if res.get("exceptionDetails"):
                if not fresh:
                    continue
                raise B.CDPError("script_threw", B._clip(res["exceptionDetails"].get("text"), 200))
            return (res.get("result") or {}).get("value")
        return None

    def ensure_marker(self, tab: B.Tab) -> bool:
        """Put the banner, title prefix and pointer on the tab's page (again). True when it is there."""
        try:
            got = self._in_world(tab, marker_js())
            return got in ("made", "kept", "other")
        except B.CDPError:
            return False

    def _point(self, tab: B.Tab, x: float, y: float, click: bool = False) -> None:
        if not self.cursor:
            return
        expr = MOVE_JS % (json.dumps(round(float(x), 1)), json.dumps(round(float(y), 1)),
                          "true" if click else "false")
        try:
            if not self._in_world(tab, expr) and self.ensure_marker(tab):
                self._in_world(tab, expr)
        except B.CDPError:
            pass

    def glide(self, tab: B.Tab, x: float, y: float) -> None:
        """Move her pointer (and the page's hover) to (x, y). The real mouse doesn't move."""
        x0, y0 = getattr(tab, "pointer", None) or (max(0.0, x - 160), max(0.0, y + 90))
        for px, py in glide_path(x0, y0, x, y, GLIDE_STEPS if self.cursor else 1):
            self._point(tab, px, py)
            self.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": px, "y": py, "button": "none",
                                                   "clickCount": 0}, tab)
            if self.glide_step_s:
                time.sleep(self.glide_step_s)
        tab.pointer = (float(x), float(y))

    def _mouse_click(self, tab: B.Tab, x: float, y: float):
        self.glide(tab, x, y)
        self._point(tab, x, y, click=True)
        for typ in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", {"type": typ, "x": x, "y": y, "button": "left", "clickCount": 1},
                      tab)

    def fill(self, ref: str, text: str, tab: B.Tab | None = None) -> str:
        tab = tab or self.tab()
        try:   # glide to the field first so the user sees where she types
            self._ready(tab)
            info = self._ref(tab, ref)
            if not B.sensitive_field(self.field_info(ref, tab)):
                x, y = self._center(tab, info["backend"], ref)
                self.glide(tab, x, y)
        except B.CDPError as e:
            if e.kind in ("dialog_open", "tab_closed"):
                raise
        return super().fill(ref, text, tab)

    def navigate(self, url: str, tab: B.Tab | None = None, wait: float = 15) -> str:
        from . import never_list
        blk = never_list.check_site(str(url or ""))
        if blk:
            raise B.CDPError("refused", never_list.your_turn(blk, f"open {str(url)[:80]}"))
        out = super().navigate(url, tab, wait)
        cur = tab or self.tabs.get(self.current or "")
        if cur is not None and not cur.closed:
            self.ensure_marker(cur)
        return out

    def _after_action(self, tab: B.Tab, what: str) -> str:
        nav = tab.navigated
        out = super()._after_action(tab, what)
        if tab.navigated != nav:
            self.ensure_marker(tab)
        return out

    def bring_to_front(self, tab: B.Tab | None = None) -> None:
        tab = tab or self.tab()
        for m, p, t in (("Target.activateTarget", {"targetId": tab.target_id}, None), ("Page.bringToFront", {}, tab)):
            try:
                self.call(m, p, t)
            except B.CDPError:
                pass

    def sign_in(self, url: str, ask=None) -> str:
        """Open url in her window for the user to sign in; ask(question, options) waits for 'done'."""
        tab = self.open(url)
        self.bring_to_front(tab)
        host = B.site_of(tab.url or url) or "the site"
        q = sign_in_card(host)
        ans = ask(q, [SIGN_IN_DONE, SIGN_IN_NOT_NOW]) if ask else None
        if not ans or not re.match(r"(?i)^\s*(done|yes|ok|okay|signed|finished|تم|نعم)", str(ans)):
            raise B.CDPError("refused", f"you didn't finish signing in to {host}; I'll wait until you do")
        return f"signed in to {host} in Merope's window"

    def quit_launched(self):
        super().quit_launched()
        self._ctx.clear()


def sign_in_card(host: str) -> str:
    return (f"Sign in to {host} here, in my window (the one marked \"Merope\"). I never see or type your password. "
            "Then say done.")


# ================================================================================================ the gate
# Steps that commit something: the categories that always need the user's yes and a one-use permit.
COMMIT_CATS = ("purchase", "send", "delete", "account", "security")
SUBMIT_KEYS = B.SUBMIT_KEYS


def commit_category(words: str) -> str:
    from . import guard as G
    for cat in ("security", "purchase", "account", "delete", "send"):
        if words and G.STEP_WORDS[cat].search(words):
            return cat
    return ""


class Driver:
    """What run_steps needs from a browser (own window or the extension). Every method raises on failure."""

    def open(self, url: str) -> str: ...
    def snapshot(self, query: str = "") -> str: ...
    def read_text(self, ref: str | None = None) -> str: ...
    def find(self, role: str, name: str) -> str: ...
    def info(self, ref: str) -> dict: ...          # {role, name, tag, editable, type, ...}
    def click(self, ref: str) -> str: ...
    def type(self, ref: str, text: str) -> str: ...
    def press(self, key: str) -> str: ...
    def wait_for(self, text: str, timeout: float = 10) -> str: ...
    def scroll(self, direction: str) -> str: ...
    def page_url(self) -> str: ...
    def sign_in(self, url: str, ask) -> str: ...


class OwnDriver(Driver):
    """Driver over an OwnBrowser (its current Merope tab)."""

    def __init__(self, b: OwnBrowser):
        self.b = b

    def open(self, url):
        from . import never_list
        blk = never_list.check_site(url)
        if blk:
            raise B.CDPError("refused", never_list.your_turn(blk, f"open {str(url)[:80]}"))
        return self.b.describe_tab(self.b.open(url))

    def snapshot(self, query=""):
        return self.b.snapshot(self.b.tab(), query)

    def read_text(self, ref=None):
        return self.b.read_text(ref, self.b.tab())

    def find(self, role, name):
        tab = self.b.tab()
        self.b.snapshot(tab)
        roles = {role} if isinstance(role, str) and role else set(role or ())
        want = " ".join(str(name or "").lower().split())
        for ref, info in tab.refs.items():
            if roles and info.get("role") not in roles:
                continue
            if not want or want in " ".join(str(info.get("name") or "").lower().split()):
                return ref
        return ""

    def info(self, ref):
        tab = self.b.tab()
        got = dict(self.b._ref(tab, ref))
        try:
            got.update(self.b.field_info(ref, tab))
        except B.CDPError:
            pass
        return got

    def click(self, ref):
        return self.b.click(ref, self.b.tab())

    def type(self, ref, text):
        return self.b.fill(ref, text, self.b.tab())

    def press(self, key):
        return self.b.press(key, self.b.tab())

    def wait_for(self, text, timeout=10):
        return self.b.wait_for(text, None, False, timeout, self.b.tab())

    def scroll(self, direction):
        return self.b.scroll(direction, self.b.tab())

    def page_url(self):
        return self.b.page_url()

    def sign_in(self, url, ask):
        from . import never_list
        blk = never_list.check_site(url)
        if blk:
            raise B.CDPError("refused", never_list.your_turn(blk, f"sign in at {str(url)[:80]}"))
        return self.b.sign_in(url, ask)


class Stop(Exception):
    """The run must stop here (a no, the never-list, a missing permit); never retried on another tier."""


def run_steps(driver: Driver, steps: list[dict], *, confirm=None, ask=None, step_event=None,
              tool: str = "browser") -> list[str]:
    """Run page steps through the gate. confirm(text, detail) -> bool is the Halo's one-click yes; ask(question,
    options) -> answer is for the sign-in card. Raises Stop on a refusal, OwnBrowserError / CDPError on failure."""
    from . import never_list
    from . import permits as P
    out: list[str] = []
    typed: dict = {}                     # the last field typed into: {name, text, multiline}
    n = len(steps)
    for i, st in enumerate(steps, 1):
        st = dict(st or {})
        op = str(st.get("op") or "").strip()
        if op not in OPS:
            raise Stop(f"'{op}' isn't allowed in Merope's browser (only {', '.join(OPS)})")
        if step_event:
            step_event(i, n, _label(st))
        if op in ("open", "navigate", "sign_in"):
            blk = never_list.check_site(str(st.get("url") or ""))
            if blk:
                raise Stop(never_list.your_turn(blk, f"open {str(st.get('url'))[:80]}"))
        if op in ("open", "navigate"):
            out.append(driver.open(str(st.get("url") or "")))
            continue
        if op == "sign_in":
            out.append(driver.sign_in(str(st.get("url") or ""), ask))
            continue
        if op == "snapshot":
            out.append(driver.snapshot(str(st.get("query") or "")))
            continue
        if op == "read_text":
            out.append(driver.read_text(st.get("ref")))
            continue
        if op == "wait_for":
            out.append(driver.wait_for(str(st.get("text") or ""), float(st.get("timeout") or 10)))
            continue
        if op == "scroll":
            out.append(driver.scroll(str(st.get("direction") or "down")))
            continue
        url = driver.page_url()
        blk = never_list.check_site(url)
        if blk:
            raise Stop(never_list.your_turn(blk, _label(st)))
        host = B.site_of(url) or "this site"
        ref = str(st.get("ref") or "")
        if op in ("find", "click", "type") and not ref:
            ref = driver.find(st.get("role") or "", str(st.get("name") or ""))
            if not ref:
                raise B.CDPError("bad_request", f"no {st.get('role') or 'element'} named '{st.get('name')}' on "
                                                f"{host}")
        if op == "find":
            out.append(ref)
            continue
        if op == "type":
            text = str(st.get("text") or "")
            info = driver.info(ref)
            why = B.sensitive_field(info)
            if why:
                msg = f"{ref} on {host} is {why}: this is yours to type."
                if str(info.get("type") or "").lower() == "password":
                    msg += " " + sign_in_card(host)
                raise Stop(msg)
            out.append(driver.type(ref, text))
            typed = {"name": str(info.get("ax_name") or info.get("label") or info.get("name") or ""), "text": text,
                     "multiline": bool(info.get("editable") or info.get("tag") == "textarea")}
            continue
        # click / press: is this the moment something is bought, posted, sent, deleted or signed into?
        if op == "click":
            info = driver.info(ref)
            words = " ".join(str(x) for x in (info.get("name"), info.get("ax_name"), info.get("label"),
                                             info.get("aria")) if x)
            cat = commit_category(words) or ("send" if info.get("submit") and typed else "")
            what = f"click {words or ref}"
        else:
            key = str(st.get("key") or "")
            words = typed.get("name", "")
            cat = ""
            if key.lower().replace(" ", "") in SUBMIT_KEYS and typed:
                from . import guard as G
                if typed.get("multiline") or G.DRIVE_WORDS["send"].search(typed.get("name", "")):
                    cat = "send"
            what = f"press {key}"
        if cat:
            args = {"site": host, "category": cat, "target": words[:120], "text": typed.get("text", "")}
            again = P.spent(tool, args)
            from . import guard as G
            text = (f"{G.STEP_REASONS[cat]} On {host}: {what}"
                    + (f" (\"{typed['text'][:80]}\")" if typed.get("text") else "") + "."
                    + (" I already did this once in the last half hour. Again?" if again else ""))
            if not (confirm and confirm(text, {"risk": "external", "category": cat, "site": host, "again": again})):
                raise Stop(f"you didn't OK it, so I stopped before: {what} on {host}")
            P.issue(tool, args)
            if not P.consume(tool, args):     # spent right before the commit, keyed over exactly this target
                raise Stop(f"the approval for {what} on {host} was already used")
        out.append(driver.click(ref) if op == "click" else driver.press(str(st.get("key") or "")))
        if cat:
            typed = {}
    return out


def _label(st: dict) -> str:
    op = str(st.get("op") or "")
    what = st.get("name") or st.get("url") or st.get("key") or st.get("text") or st.get("ref") or ""
    verbs = {"open": "Opening", "navigate": "Opening", "snapshot": "Reading the page", "read_text": "Reading",
             "find": "Looking for", "click": "Clicking", "type": "Typing into", "press": "Pressing",
             "wait_for": "Waiting for", "scroll": "Scrolling", "sign_in": "Waiting for you to sign in at"}
    if op == "type":
        what = st.get("name") or st.get("ref") or "a field"
    return f"{verbs.get(op, op)} {str(what)[:60]}".strip()


# ================================================================================================ router port
class RouterPort:
    """tiers/router.py's view of the browser route: has() and run(url, steps, dry_run, confirm, step_event).
    The extension (browser_ext.ExtPort) is used instead when config browser.mode is "extension" and it is paired."""

    def __init__(self, cfg: dict | None = None, *, browser_factory=None, ask=None, ext=None):
        self.cfg = dict(cfg or {})
        self._factory = browser_factory or (lambda: OwnBrowser(self.cfg))
        self.ask = ask
        self.ext = ext
        self._b: OwnBrowser | None = None

    def mode(self) -> str:
        return str(self.cfg.get("mode") or "own").lower()

    def has(self) -> bool:
        if self.mode() == "off":
            return False
        if self.mode() == "extension":
            return bool(self.ext is not None and self.ext.has())
        return pick_browser(self.cfg) is not None or self._b is not None

    def browser(self) -> OwnBrowser:
        if self._b is None:
            self._b = self._factory()
        return self._b

    def run(self, url: str, steps: list[dict], dry_run: bool = False, confirm=None, step_event=None) -> dict:
        steps = [dict(s) for s in steps or []]
        if url:
            steps = [{"op": "open", "url": url}] + steps
        bad = [s.get("op") for s in steps if s.get("op") not in OPS]
        if bad:
            raise Stop(f"'{bad[0]}' isn't allowed in Merope's browser")
        if dry_run:
            return {"ok": True, "steps": steps, "dry_run": True, "where": self.mode()}
        if self.mode() == "extension" and self.ext is not None:
            return self.ext.run("", steps, dry_run=False, confirm=confirm, step_event=step_event)
        b = self.browser()
        with b.lock:
            out = run_steps(OwnDriver(b), steps, confirm=confirm, ask=self.ask, step_event=step_event)
        return {"ok": True, "results": out, "where": b.where}


# ================================================================================================ Settings
def settings_schema(ext_folder: str) -> list[dict]:
    return [
        {"title": "Her window", "rows": [
            {"type": "info", "text": "Merope browses in a Chrome or Edge window of her own, marked \"Merope ·\" with "
                                     "a banner on top. It has its own profile, so it never sees your browser's "
                                     "cookies or passwords. Her pointer moves inside that window; your mouse stays "
                                     "yours."},
            {"type": "choice", "key": "browser.mode", "default": "own", "style": "segmented",
             "title": "Where she browses", "subtitle": "Her own window, or your browser through the extension",
             "options": [{"value": "own", "label": "Her window"}, {"value": "extension", "label": "Your browser"},
                         {"value": "off", "label": "Off"}]},
            {"type": "choice", "key": "browser.prefer", "default": "", "title": "Browser",
             "subtitle": "Which installed browser her window uses",
             "options": [{"value": "", "label": "Chrome, else Edge"}, {"value": "chrome", "label": "Chrome"},
                         {"value": "edge", "label": "Edge"}]},
            {"type": "toggle", "key": "browser.cursor", "default": True, "title": "Show her pointer",
             "subtitle": "A cyan pointer glides to each button before she clicks it"},
            {"type": "button", "label": "Open her window", "action": "openWindow", "variant": "primary",
             "title": "Sign in to a site for her", "subtitle": "Opens her window. Sign in there, then tell her done."},
        ]},
        {"title": "In your own browser (optional)", "advanced": True,
         "footer": "The extension only asks for tabs, tab groups and scripting on the tab you click it on. It loads "
                   "no code from the internet and talks only to this computer.", "rows": [
            {"type": "toggle", "key": "browser.extension.enabled", "default": False,
             "title": "Let the Merope extension connect", "subtitle": "Starts a private connection on this computer"},
            {"type": "button", "label": "Show folder", "action": "path:" + ext_folder,
             "title": "1. Find the extension", "subtitle": ext_folder},
            {"type": "info", "text": "2. In Chrome open chrome://extensions (Edge: edge://extensions), switch on "
                                     "Developer mode, press Load unpacked and pick that folder."},
            {"type": "button", "label": "Show code", "action": "pairCode", "variant": "primary",
             "title": "3. Pair it", "subtitle": "Click the Merope extension, type the code and port shown here "
                                              "(the code works once, for 15 minutes)"},
            {"type": "info", "text": "4. Tabs Merope opens go into a cyan \"Merope\" tab group. To let her work in "
                                     "one of your tabs, click the extension on that tab and press Let Merope use "
                                     "this tab."},
            {"type": "button", "label": "Unpair", "action": "unpair", "variant": "danger",
             "title": "Forget the extension", "subtitle": "It must be paired again with a new code"},
        ]},
    ]


def register_ui(app) -> None:
    """Settings > Merope's browser (a schema page)."""
    from PySide6.QtCore import QObject, Slot

    from . import browser_ext
    folder = str(browser_ext.EXT_DIR)

    class BrowserBackend(QObject):
        @Slot()
        def openWindow(self):  # noqa: N802
            def go():
                try:
                    b = B.browser()
                    tab = b.open("about:blank")
                    if isinstance(b, OwnBrowser):
                        b.bring_to_front(tab)
                except Exception as e:  # noqa: BLE001
                    app.bridge.toast(f"Couldn't open her window: {str(e)[:160]}", "danger")
            import threading
            threading.Thread(target=go, daemon=True).start()

        @Slot()
        def pairCode(self):  # noqa: N802
            br = browser_ext.bridge(app)
            if br is None:
                app.bridge.toast("Switch on \"Let the Merope extension connect\" first.", "info")
                return
            code = br.new_code()
            app.bridge.toast(f"Pairing code {code} · port {br.port} (works once, 15 minutes)", "info")

        @Slot()
        def unpair(self):
            br = browser_ext.bridge(app)
            if br is not None:
                br.unpair()
            app.bridge.toast("The extension is unpaired.", "info")

    app.add_settings_page("browser", "Merope's browser", "Her own window, her pointer, and the optional extension",
                          schema=settings_schema(folder), backend=lambda a: BrowserBackend(), icon="globe")
