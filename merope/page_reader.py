"""Page / document text from the window in front, via Windows UI Automation (like HeyClicky's PageReads +
UiaPageText), sent with a turn when the question is about reading something or when text is selected.

Order of preference:
  1. the selection (focused element's or the document's TextPattern.GetSelection): the strongest signal
  2. the document under the window: TextPattern.DocumentRange.GetText (browsers: the Document element)
  3. a walk of the control view collecting Name/Value of text-ish elements, de-duplicated and capped

Runs on a worker thread with its own COM apartment and a deadline (~400 ms) so a slow app can't stall a turn.
config.json: "page_reader": {"mode": "auto" | "always" | "off", "max_chars": 4000, "deadline_ms": 400}
"""
import concurrent.futures
import re
import sys
import threading
import time

from . import snap, winutil

TEXT_CHARS = 4000
SEL_CHARS = 2000

# UIA ids
TreeScope_Descendants = 4
P_BoundingRect, P_ControlType, P_Name, P_IsPassword, P_IsTextPattern, P_Value = 30001, 30003, 30005, 30019, 30040, 30045
TextPatternId, ValuePatternId = 10014, 10002
CT_DOCUMENT, CT_EDIT = 50030, 50004
TEXTISH = {50020: "Text", 50004: "Edit", 50005: "Hyperlink", 50007: "ListItem", 50029: "DataItem",
           50030: "Document", 50035: "HeaderItem", 50024: "TreeItem", 50034: "Header", 50025: "Custom"}
BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "iexplore", "chromium", "thorium"}

READ_WORDS = re.compile(
    r"\b(read|reads|reading|summar\w*|tl;?dr|this (page|article|post|email|e-mail|mail|message|document|doc|"
    r"text|paragraph|thread|chat|code|file|pdf|site|website|tab|section|list|table|comment|review)|"
    r"selected|selection|highlighted|explain (this|that|it)|translat\w*|what does (it|this|that) say|"
    r"reply to|respond to|answer (this|that)|proofread|rewrite|key points|gist)\b", re.I)

_pool = None
_pool_lock = threading.Lock()
_last_other = {"hwnd": 0}  # last foreground window that isn't Merope's (for typed questions in the panel)


def wants_page(text: str) -> bool:
    return bool(READ_WORDS.search(text or ""))


# ------------------------------------------------------------------------------------------------ UIA reading
_PUA = re.compile(r"[-\U000f0000-\U000fffff]")
_JUNK = re.compile(r"^\s*(\W\s*|[A-Za-z_]\w*(\.[A-Za-z_`]\w*){2,})$")  # lone symbols, .NET type names


def _clean(s) -> str:
    if not s:
        return ""
    s = str(s).replace("\r", "\n").replace(chr(0x200B), "").replace(chr(0xFEFF), "")
    s = _PUA.sub("", s)  # icon-font glyphs
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = "\n".join(ln for ln in s.split("\n") if not _JUNK.match(ln))
    s = re.sub(r"\n\s*\n\s*\n+", "\n\n", s)
    return s.strip()


def _text_pattern(el):
    from comtypes.gen.UIAutomationClient import IUIAutomationTextPattern
    try:
        p = el.GetCurrentPattern(TextPatternId)
        return p.QueryInterface(IUIAutomationTextPattern) if p else None
    except Exception:  # noqa: BLE001
        return None


def _selection(tp) -> str:
    try:
        arr = tp.GetSelection()
        out = []
        for i in range(arr.Length):
            t = _clean(arr.GetElement(i).GetText(SEL_CHARS))
            if t:
                out.append(t)
        return "\n".join(out)[:SEL_CHARS]
    except Exception:  # noqa: BLE001
        return ""


def _largest(uia, root, cond):
    """The element matching cond with the biggest on-screen area (one cross-process call via a cache)."""
    cr = uia.CreateCacheRequest()
    cr.AddProperty(P_BoundingRect)
    arr = root.FindAllBuildCache(TreeScope_Descendants, cond, cr)
    best, best_a = None, 0
    for i in range(min(arr.Length, 200)):
        el = arr.GetElement(i)
        try:
            r = el.CachedBoundingRectangle
            a = max(r.right - r.left, 0) * max(r.bottom - r.top, 0)
        except Exception:  # noqa: BLE001
            continue
        if a > best_a:
            best, best_a = el, a
    return best


def _walk_text(uia, root, cap, deadline) -> str:
    """Name/Value of text-ish elements under root in tree order (top to bottom), de-duplicated."""
    cond = None
    for ct in TEXTISH:
        c = uia.CreatePropertyCondition(P_ControlType, ct)
        cond = c if cond is None else uia.CreateOrCondition(cond, c)
    cond = uia.CreateAndCondition(uia.ControlViewCondition, cond)
    cr = uia.CreateCacheRequest()
    for pid in (P_Name, P_ControlType, P_Value, P_IsPassword):
        cr.AddProperty(pid)
    arr = root.FindAllBuildCache(TreeScope_Descendants, cond, cr)
    seen, out, total = set(), [], 0
    for i in range(arr.Length):
        if time.perf_counter() > deadline or total >= cap:
            break
        el = arr.GetElement(i)
        try:
            if el.GetCachedPropertyValue(P_IsPassword):
                continue
            ct = el.CachedControlType
            vals = [el.CachedName]
            if ct in (50004, 50030):
                vals.append(el.GetCachedPropertyValue(P_Value))
        except Exception:  # noqa: BLE001
            continue
        for v in vals:
            v = _clean(v if isinstance(v, str) else "")
            if len(v) < 2 or v.lower() in seen:
                continue
            seen.add(v.lower())
            out.append(v)
            total += len(v) + 1
    return "\n".join(out)[:cap]


def read_window(hwnd, need_text=True, cap=TEXT_CHARS, deadline_s=0.4) -> dict:
    """Read one top-level window. Returns {title, app, selection, text, source, ms}. Runs on the caller's thread
    (use read_foreground for the deadline-guarded version)."""
    t0 = time.perf_counter()
    deadline = t0 + deadline_s * 0.9
    pid = winutil.window_pid(hwnd)
    info = {"title": winutil.window_title(hwnd), "app": winutil.app_name(pid), "selection": "", "text": "",
            "source": "", "focused": ""}
    uia = snap._uia()  # thread-local, initialises COM on this worker thread
    root = uia.ElementFromHandle(hwnd)
    if not root:
        return info
    browser = info["app"].lower() in BROWSERS

    # 1. focused element: its selection or value (skip password fields and other processes)
    try:
        foc = uia.GetFocusedElement()
        if foc and foc.CurrentProcessId == pid and not foc.GetCurrentPropertyValue(P_IsPassword):
            tp = _text_pattern(foc)
            if tp:
                info["selection"] = _selection(tp)
            if foc.CurrentControlType == CT_EDIT and not browser:
                v = _clean(foc.GetCurrentPropertyValue(P_Value))
                info["focused"] = v[:SEL_CHARS]
    except Exception:  # noqa: BLE001
        pass

    # 2. the document: browsers -> the Document control; otherwise the largest element with a TextPattern
    #    (Word's page, Notepad's edit, a terminal buffer), not the first small one (a tab title)
    doc = None
    try:
        if browser:
            doc = root.FindFirst(TreeScope_Descendants, uia.CreatePropertyCondition(P_ControlType, CT_DOCUMENT))
        else:
            doc = _largest(uia, root, uia.CreateOrCondition(
                uia.CreatePropertyCondition(P_ControlType, CT_DOCUMENT),
                uia.CreatePropertyCondition(P_IsTextPattern, True)))
    except Exception:  # noqa: BLE001
        doc = None
    dtp = _text_pattern(doc) if doc else None
    if dtp and not info["selection"]:
        info["selection"] = _selection(dtp)
    if not need_text:
        info["ms"] = round((time.perf_counter() - t0) * 1000)
        return info
    if dtp and time.perf_counter() < deadline:
        try:
            info["text"] = _clean(dtp.DocumentRange.GetText(cap + 200))[:cap]
            info["source"] = "document"
        except Exception:  # noqa: BLE001
            pass
    # 3. fall back to walking the controls
    if len(info["text"]) < 40 and time.perf_counter() < deadline:
        try:
            walked = _walk_text(uia, doc if (doc and browser) else root, cap, deadline)
            if len(walked) > len(info["text"]):
                info["text"], info["source"] = walked, "walk"
        except Exception:  # noqa: BLE001
            pass
    if not info["text"] and info["focused"]:
        info["text"], info["source"] = info["focused"], "focused"
    info["ms"] = round((time.perf_counter() - t0) * 1000)
    return info


def read_window_mac(pid, need_text=True, cap=TEXT_CHARS, deadline_s=0.4) -> dict:
    """read_window on macOS through the AX tree (plat.mac): "hwnd" is the app's pid. The focused element's
    selection (AXSelectedText) and value, then the window's visible text (AXValue / titles of text-ish elements)."""
    from . import plat
    p = plat.get()
    t0 = time.perf_counter()
    deadline = t0 + deadline_s * 0.9
    fg = p.foreground()
    info = {"title": fg.title if fg.pid == pid else "", "app": winutil.app_name(pid), "selection": "", "text": "",
            "source": "", "focused": ""}
    browser = info["app"].lower().replace(" ", "") in BROWSERS_MAC
    try:
        foc = p.ax_focused()
        if foc is not None and foc.pid == pid and "Secure" not in "".join(p.ax_raw_role(foc)):
            info["selection"] = _clean(p.ax_selected_text())[:SEL_CHARS]
            if foc.role == "Edit" and not browser:
                info["focused"] = _clean(foc.value)[:SEL_CHARS]
    except Exception:  # noqa: BLE001
        pass
    if need_text and time.perf_counter() < deadline:
        try:
            info["text"] = _clean(p.ax_window_text(pid, cap, max(0.05, deadline - time.perf_counter())))[:cap]
            info["source"] = "walk" if info["text"] else ""
        except Exception:  # noqa: BLE001
            pass
    if need_text and not info["text"] and info["focused"]:
        info["text"], info["source"] = info["focused"], "focused"
    info["ms"] = round((time.perf_counter() - t0) * 1000)
    return info


BROWSERS_MAC = {"safari", "googlechrome", "chrome", "firefox", "microsoftedge", "brave", "bravebrowser", "arc",
                "opera", "vivaldi", "chromium"}


def target_hwnd() -> int:
    """The foreground window, or the last non-Merope one if Merope's own window is in front."""
    hwnd = winutil.foreground_hwnd()
    if hwnd and winutil.window_pid(hwnd) not in snap.skip_pids:
        _last_other["hwnd"] = hwnd
        return hwnd
    h = _last_other["hwnd"]
    if sys.platform == "darwin":
        return h if h and winutil.is_window(h) else 0
    return h if h and winutil.user32.IsWindow(h) else 0


def read_foreground(need_text=True, cap=TEXT_CHARS, deadline_s=0.4) -> dict | None:
    """Deadline-guarded read of the window in front. None if it's Merope's, there's none, or it was too slow."""
    global _pool
    hwnd = target_hwnd()
    if not hwnd or winutil.window_pid(hwnd) in snap.skip_pids:
        return None
    with _pool_lock:
        if _pool is None:
            _pool = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="page-reader")
    reader = read_window_mac if sys.platform == "darwin" else read_window
    fut = _pool.submit(reader, hwnd, need_text, cap, deadline_s)
    try:
        return fut.result(timeout=deadline_s)
    except concurrent.futures.TimeoutError:
        print(f"[page] slow app, skipped after {deadline_s * 1000:.0f} ms", flush=True)
        return None
    except Exception as e:  # noqa: BLE001
        print(f"[page] {type(e).__name__}: {e}", flush=True)
        return None


def format_context(info: dict, with_text: bool) -> str | None:
    head = f'[Window in front: "{info.get("title", "")[:120]}" ({info.get("app", "")})]'
    parts = []
    if info.get("selection"):
        parts.append("Selected text (what the user most likely means):\n" + info["selection"])
    if with_text and info.get("text"):
        t = info["text"]
        more = " (truncated)" if len(t) >= TEXT_CHARS - 1 else ""
        parts.append(f"Page text{more}:\n" + t)
    if not parts:
        return None
    return head + "\n" + "\n\n".join(parts)


# ------------------------------------------------------------------------------------------------ plugin
def setup(app):
    def tracker():  # remembers the last non-Merope foreground window, for questions typed in the panel
        while True:
            try:
                target_hwnd()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.5)

    threading.Thread(target=tracker, daemon=True, name="page-fg").start()

    def context(text, shot):
        pc = app.cfg.get("page_reader", {})
        mode = pc.get("mode", "auto")
        if mode == "off":
            return None
        cap = int(pc.get("max_chars", TEXT_CHARS))
        want = mode == "always" or wants_page(text)
        info = read_foreground(need_text=want, cap=cap, deadline_s=float(pc.get("deadline_ms", 400)) / 1000)
        if not info:
            return None
        out = format_context(info, with_text=want)
        print(f"[page] {info.get('app')} sel={len(info.get('selection', ''))} text={len(info.get('text', ''))} "
              f"via {info.get('source') or '-'} in {info.get('ms')} ms{' (sent)' if out else ''}", flush=True)
        return out

    app.add_context(context, label="Read the page")
