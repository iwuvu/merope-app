"""Model tools that act on this PC: shell, files, typing into the focused field, clipboard, URLs and paths.

Permissions (docs/permissions.md): each guarded tool has a classifier (guard_* below, rules in merope/guard.py).
In auto mode (default) everyday calls run at once and risky ones ask; in "ask" mode the old risk levels apply:
shell_exec, file_write, insert_text, edit_typed, open_path ask first; file_read and file_list ask unless the path is
inside Merope's workspace (ROOT/data/workspace); copy_to_clipboard and open_url (http/https only, logged) run at once.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import urlsplit

from .config import ROOT
from .oshelp import startfile
from .tools import Tool

WORKSPACE = ROOT / "data" / "workspace"
SHELL_TIMEOUT_S = 60
READ_CAP = 20 * 1024
WRITE_CAP = 2 * 1024 * 1024
LIST_CAP = 200
RUNS_CODE = {".exe", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi",
             ".msc", ".scr", ".lnk", ".url", ".reg", ".hta", ".cpl", ".jar", ".py", ".pyw", ".appref-ms"}

_app = None
_pending_target = {}  # foreground window seen when the consent card for insert_text was prepared


# ---------------------------------------------------------------- paths
def workspace() -> Path:
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    return WORKSPACE


def resolve(path) -> Path:
    """Expand ~ and %VARS%; relative paths are relative to the workspace."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path is required")
    p = Path(os.path.expandvars(os.path.expanduser(path.strip().strip('"'))))
    if not p.is_absolute():
        p = workspace() / p
    return p


def in_workspace(p: Path) -> bool:
    try:
        real = Path(os.path.realpath(p))
        ws = Path(os.path.realpath(workspace()))
        return real == ws or ws in real.parents
    except (OSError, ValueError):
        return False


def _ask_outside(tool_name: str, title: str, detail: str) -> bool:
    """Consent for reads outside the workspace (honours 'Always allow' and the permission guard)."""
    reg = _app.tools
    if reg.allowed_always(tool_name) or (hasattr(reg, "pre_approved") and reg.pre_approved()):
        return True
    verdict = _app.consent(title, detail)
    if verdict == "always":
        reg.set_always(tool_name)
    return verdict in ("allow", "always")


# ---------------------------------------------------------------- shell_exec
SHELL_MAX_TIMEOUT_S = 300
STDOUT_CAP, ERR_CAP = 4000, 1800   # per stream, head + tail kept
OUT_HEAD = 0.6                      # share of a clipped stream kept from the start
LONG_HINT = ("For work that runs longer than a few minutes use start_job (background) or do_task (a change with "
             "checks), not shell_exec.")
# Scripting the GUI from a shell is blind (nothing checks that the right window or control got the keys) and it
# fights the user's own input. Merope's ways are do_app (app macros), drive (screen steps) and browser (websites).
GUI_SCRIPTING = re.compile(
    r"sendkeys|sendwait|appactivate|wscript\.shell|"
    r"system\.windows\.forms\.(sendkeys|cursor)|\[(system\.)?windows\.forms\.cursor\]|"
    r"osascript[\s\S]*\b(keystroke|key code|click|system events)\b|"
    r"tell\s+application\s+\"?system events|\bcliclick\b|\bxdotool\b|\bydotool\b|\bnircmdc?(\.exe)?\b|"
    r"\bautohotkey\w*(\.exe)?\b|\.ahk\b|\bautoit\w*|\bkeybd_event\b|\bmouse_event\b|\bsetcursorpos\b|"
    r"\bsendinput\b|\bpyautogui\b|\bpynput\b",
    re.I)
GUI_REFUSAL = ("Merope doesn't script clicks or keystrokes from the shell (SendKeys, AppActivate, osascript "
               "keystroke/System Events, cliclick, nircmd, AutoHotkey...): nothing can see or check what they hit. "
               "Use do_app for app tasks (WhatsApp send_file/send_text/open_chat, files, app launch/focus/close), "
               "browser for websites, or drive for a step that needs the screen.")


def gui_scripting(cmd: str) -> bool:
    return bool(GUI_SCRIPTING.search(cmd or ""))


def _clip(s: str, n: int = STDOUT_CAP) -> str:
    """Keep the head and the tail (errors and summaries usually sit at the end)."""
    s = (s or "").rstrip()
    if len(s) <= n:
        return s
    head = int(n * OUT_HEAD)
    tail = n - head
    nl = s.rfind("\n", 0, head)          # cut on line ends when one is near
    head = nl if nl > head * 0.7 else head
    nl = s.find("\n", len(s) - tail)
    tail = len(s) - nl - 1 if 0 <= nl < len(s) - tail * 0.7 else tail
    cut = len(s) - head - tail
    lines = s[head:len(s) - tail].count("\n")
    return s[:head] + f"\n…[{cut} chars, {lines} lines cut]…\n" + s[-tail:]


def _shell_cwd(args) -> Path:
    cwd = args.get("cwd")
    p = resolve(cwd) if cwd else workspace()
    if not p.is_dir():
        raise ValueError(f"folder does not exist: {p}")
    return p


def _shell_timeout(args) -> int:
    t = args.get("timeout_s", args.get("timeout"))
    if t in (None, ""):
        return SHELL_TIMEOUT_S
    try:
        t = int(float(t))
    except (TypeError, ValueError):
        raise ValueError("timeout_s must be a number of seconds") from None
    return max(1, min(SHELL_MAX_TIMEOUT_S, t))


def shell_name() -> str:
    return "PowerShell" if sys.platform.startswith("win") else "zsh"


def shell_argv(cmd: str) -> list:
    """The command line that runs cmd: PowerShell on Windows (no profile, non-interactive, UTF-8 output),
    zsh (else bash, else sh) on macOS/Linux."""
    if not sys.platform.startswith("win"):
        sh = shutil.which("zsh") or shutil.which("bash") or "/bin/sh"
        return [sh, "-c", cmd]
    full = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; $OutputEncoding = [Text.Encoding]::UTF8; "
            "$ProgressPreference = 'SilentlyContinue'; " + cmd)
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", full]


def _kill_tree(proc):
    try:
        if sys.platform.startswith("win"):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=0x08000000)
        else:
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def run_shell(cmd: str, cwd, timeout_s: float = SHELL_TIMEOUT_S, cancelled=lambda: False, argv=None) -> dict:
    """Run one shell command. -> {code, out, err, why ("" | "timed out" | "stopped by the user"), seconds}.
    stdin is closed, so anything that waits for input fails at once instead of hanging."""
    kw = {"creationflags": 0x08000000} if sys.platform.startswith("win") else {"start_new_session": True}
    t0 = time.monotonic()
    proc = subprocess.Popen(argv or shell_argv(cmd), cwd=str(cwd), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    box = {}
    t = threading.Thread(target=lambda: box.update(zip(("out", "err"), proc.communicate())), daemon=True)
    t.start()
    end, why = t0 + timeout_s, ""
    while t.is_alive():
        t.join(0.1)
        if t.is_alive() and (time.monotonic() > end or cancelled()):
            why = "timed out" if time.monotonic() > end else "stopped by the user"
            _kill_tree(proc)
            t.join(5)
            break
    dec = lambda b: (b or b"").decode("utf-8", errors="replace").replace("\r\n", "\n")  # noqa: E731
    return {"code": proc.returncode, "out": dec(box.get("out")), "err": dec(box.get("err")), "why": why,
            "seconds": round(time.monotonic() - t0, 2)}


def format_shell(r: dict, cwd, timeout_s) -> str:
    """The result the model reads. The first line says OK or FAILED so a non-zero exit is never missed."""
    code, out, err, why = r["code"], r["out"], r["err"], r["why"]
    if why == "timed out":
        head = (f"FAILED: timed out after {timeout_s} s and was stopped (exit code {code}). Nothing shows it "
                f"finished. {LONG_HINT}")
    elif why:
        head = f"FAILED: {why} (exit code {code})."
    elif code != 0:
        head = f"FAILED: exit code {code}."
    elif err.strip():
        head = "OK: exit code 0, but stderr is not empty: read it before you say it worked."
    else:
        head = "OK: exit code 0."
    parts = [head, f"shell: {shell_name()} | cwd: {cwd} | {r.get('seconds', 0)} s"]
    parts.append("stdout:\n" + _clip(out) if out.strip() else "stdout: (empty)")
    if err.strip():
        parts.append("stderr:\n" + _clip(err, ERR_CAP))
    return "\n".join(parts)


def shell_describe(args):
    try:
        cwd = _shell_cwd(args)
    except ValueError as e:
        cwd = f"(invalid: {e})"
    try:
        limit = _shell_timeout(args)
    except ValueError:
        limit = SHELL_TIMEOUT_S
    return f"Run this {shell_name()} command?\n\nFolder: {cwd}\n\n{args.get('command', '')}\n\nTime limit: {limit} s"


def shell_exec(args, ctx):
    cmd = args.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        return "error: command is required"
    if len(cmd) > 8000:
        return "error: command is too long (max 8000 chars)"
    if gui_scripting(cmd):
        return "error: refused: " + GUI_REFUSAL
    try:
        cwd = _shell_cwd(args)
        limit = _shell_timeout(args)
    except ValueError as e:
        return f"error: {e}"
    cancelled = (ctx or {}).get("cancelled") or (lambda: False)
    try:
        r = run_shell(cmd, cwd, limit, cancelled)
    except OSError as e:
        return f"FAILED: could not start {shell_name()}: {e}"
    return format_shell(r, cwd, limit)


# ---------------------------------------------------------------- files
def _decode(raw: bytes) -> str | None:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if b"\x00" in raw[:4096]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as e:
        if e.start >= len(raw) - 3:  # a multi-byte char cut by the size cap
            return raw[:e.start].decode("utf-8", errors="replace")
        return raw.decode("cp1252", errors="replace")


def file_read(args, ctx):
    p = resolve(args.get("path"))
    if not p.is_file():
        return f"error: no such file: {p}"
    if not in_workspace(p) and not _ask_outside(
            "file_read", "Merope wants to read a file", f"Read this file?\n\n{p}\n\n(first {READ_CAP // 1024} KB)"):
        return "error: the user did not allow this"
    try:
        offset = max(0, int(args.get("offset") or 0))
    except (TypeError, ValueError):
        return "error: offset must be a number"
    size = p.stat().st_size
    with open(p, "rb") as f:
        f.seek(offset)
        raw = f.read(READ_CAP)
    text = _decode(raw)
    if text is None:
        return f"error: {p.name} isn't a text file ({size} bytes)"
    more = size - offset - len(raw)
    tail = f"\n…[{more} more bytes; read again with offset {offset + len(raw)}]" if more > 0 else ""
    return f"{p} ({size} bytes)\n{text}{tail}"


def file_list(args, ctx):
    p = resolve(args.get("path") or str(workspace()))
    if not p.is_dir():
        return f"error: no such folder: {p}"
    if not in_workspace(p) and not _ask_outside(
            "file_list", "Merope wants to list a folder", f"List the files in this folder?\n\n{p}"):
        return "error: the user did not allow this"
    rows = []
    try:
        entries = sorted(os.scandir(p), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
    except OSError as e:
        return f"error: {e}"
    for e in entries[:LIST_CAP]:
        try:
            if e.is_dir(follow_symlinks=False):
                rows.append(f"[dir]  {e.name}")
            else:
                rows.append(f"{e.stat().st_size:>10}  {e.name}")
        except OSError:
            rows.append(f"?  {e.name}")
    extra = f"\n…{len(entries) - LIST_CAP} more" if len(entries) > LIST_CAP else ""
    return f"{p}: {len(entries)} entries\n" + "\n".join(rows) + extra


def write_describe(args):
    try:
        p = resolve(args.get("path"))
    except ValueError as e:
        return f"(invalid path: {e})"
    content = args.get("content") if isinstance(args.get("content"), str) else ""
    lines = content.splitlines()
    preview = "\n".join(lines[:8]) + (f"\n…({len(lines) - 8} more lines)" if len(lines) > 8 else "")
    mode = "Append to" if args.get("append") else ("Overwrite" if p.exists() else "Create")
    where = "" if in_workspace(p) else "\n(outside Merope's workspace)"
    return f"{mode} this file?\n\n{p}{where}\n{len(content)} chars:\n\n{preview}"


def file_write(args, ctx):
    p = resolve(args.get("path"))
    content = args.get("content")
    if not isinstance(content, str):
        return "error: content must be a string"
    if len(content.encode("utf-8")) > WRITE_CAP:
        return "error: content is too large (max 2 MB)"
    if p.is_dir():
        return f"error: {p} is a folder"
    p.parent.mkdir(parents=True, exist_ok=True)
    if args.get("append"):
        with open(p, "a", encoding="utf-8", newline="") as f:
            f.write(content)
        return f"appended {len(content)} chars to {p}"
    tmp = p.with_name(p.name + ".merope-write")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    os.replace(tmp, p)
    return f"wrote {len(content)} chars to {p}"


# ---------------------------------------------------------------- typing, clipboard, opening things
def insert_describe(args):
    from . import winput
    fg = winput.foreground()
    _pending_target.clear()
    _pending_target.update(fg, at=time.time())
    text = args.get("text") if isinstance(args.get("text"), str) else ""
    shown = text if len(text) <= 1500 else text[:1500] + f"…(+{len(text) - 1500} chars)"
    return f"Type this into \"{fg.get('title') or 'the focused window'}\"?\n\n{shown}"


def insert_text(args, ctx):
    from . import winput
    text = args.get("text")
    if not isinstance(text, str) or not text:
        return "error: text is required"
    if len(text) > 20000:
        return "error: text is too long (max 20000 chars)"
    target = dict(_pending_target) if time.time() - _pending_target.get("at", 0) < 300 else winput.foreground()
    _pending_target.clear()
    if not target.get("hwnd"):
        return "error: no window has the keyboard focus"
    if winput.is_own_window(target):
        return "error: the focused window is Merope itself; use copy_to_clipboard instead"
    res = winput.paste_text(text, target["hwnd"])
    if not res["ok"]:
        return f"error: {res['error']}"
    winput.record_insert(target["hwnd"], text, "insert_text", res.get("window") or target.get("title", ""))
    return f"pasted {len(text)} chars into \"{res['window']}\"" + ("" if res["restored"] else
                                                                     " (clipboard not restored)")


EDIT_MAX_AGE_S = 30 * 60  # edit_typed only offers to change text typed in the last 30 minutes


def _short(t: str, n: int = 700) -> str:
    return t if len(t) <= n else t[:n] + f"…(+{len(t) - n} chars)"


def edit_describe(args):
    from . import winput
    rec = winput.last_insert(EDIT_MAX_AGE_S)
    new = args.get("new_text") if isinstance(args.get("new_text"), str) else ""
    if not rec:
        return f"Change the text I typed?\n\n(nothing typed recently)\n\nAfter:\n{_short(new)}"
    return (f"Change the text I typed into \"{rec.get('window') or 'that window'}\"?\n\n"
            f"Before:\n{_short(rec['text'])}\n\nAfter:\n{_short(new)}")


def edit_typed(args, ctx, ops=None):
    from . import winput
    new = args.get("new_text")
    if not isinstance(new, str) or not new:
        return "error: new_text is required"
    if len(new) > 20000:
        return "error: new_text is too long (max 20000 chars)"
    rec = winput.last_insert(EDIT_MAX_AGE_S)
    if not rec:
        return "error: I haven't typed anything in the last 30 minutes; use insert_text instead"
    if new == rec["text"]:
        return "ok: the text is already like that"
    res = winput.replace_inserted(rec, new, ops)
    if not res["ok"]:
        return f"error: {res['error']}"
    winput.record_insert(rec["hwnd"], new, "edit_typed", res.get("window") or rec.get("window", ""))
    how = {"uia": "selected it", "shift_left": "selected it with the keyboard", "undo": "undid it"}.get(res["method"], "")
    return f"replaced {len(rec['text'])} chars with {len(new)} chars in \"{res['window']}\" ({how}, then pasted)"


def _typed_recently() -> bool:
    from . import winput
    return bool(winput.last_insert(EDIT_MAX_AGE_S))


def edit_hint() -> str:
    """Prompt extra while there is recent typed text: what it was, so "make it shorter" has something to edit."""
    from . import winput
    rec = winput.last_insert(EDIT_MAX_AGE_S)
    if not rec:
        return ""
    mins = int((time.time() - rec["time"]) // 60)
    when = "just now" if mins < 1 else f"{mins} min ago"
    return (f"You typed into \"{rec.get('window') or 'a window'}\" {when}: {json.dumps(_short(rec['text'], 600))}. "
            "If the user asks to change text you typed, use edit_typed.")


def copy_to_clipboard(args, ctx):
    from . import winput
    text = args.get("text")
    if not isinstance(text, str) or not text:
        return "error: text is required"
    if len(text) > 1_000_000:
        return "error: text is too long"
    return "copied to the clipboard" if winput.set_text(text, private=False) else "error: clipboard write failed"


def valid_url(url) -> str | None:
    """Returns an error message, or None if url is a plain http(s) URL."""
    if not isinstance(url, str) or not url.strip():
        return "url is required"
    u = url.strip()
    if len(u) > 4000 or any(ord(c) < 33 or c in '"<>\\^`{|}' for c in u):
        return "url has spaces or characters that aren't allowed"
    try:
        parts = urlsplit(u)
    except ValueError:
        return "not a valid url"
    if parts.scheme.lower() not in ("http", "https"):
        return "only http and https links can be opened"
    if not parts.hostname:
        return "url has no host"
    return None


def open_url(args, ctx):
    url = args.get("url")
    err = valid_url(url)
    if err:
        return f"error: {err}"
    url = url.strip()
    print(f"[open_url] {url}", flush=True)
    _app.log("sys", f"opened {url}")
    startfile(url)   # os.startfile on Windows, `open` on macOS
    return f"opened {url}"


def open_describe(args):
    try:
        p = resolve(args.get("path"))
    except ValueError as e:
        return f"(invalid path: {e})"
    warn = "\n\nWARNING: this file type RUNS a program or script." if p.suffix.lower() in RUNS_CODE else ""
    return f"Open this with its default app?\n\n{p}{warn}"


def open_path(args, ctx):
    p = resolve(args.get("path"))
    if not p.exists():
        return f"error: no such file or folder: {p}"
    reg = _app.tools
    if p.suffix.lower() in RUNS_CODE and reg.allowed_always("open_path") and not (
            hasattr(reg, "pre_approved") and reg.pre_approved()):
        # "Always allow" never extends to launching programs
        if _app.consent("Merope wants to run a program", open_describe(args), can_always=False) != "allow":
            return "error: the user did not allow this"
    startfile(p)
    return f"opened {p}"


# ---------------------------------------------------------------- permission classifiers (merope/guard.py)
def guard_shell(args, ctx, g):
    from . import guard as G
    cmd = args.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        return G.allow("commands", "nothing to run", "Ran nothing")
    if gui_scripting(cmd):
        return G.refuse("gui_script", GUI_REFUSAL, "Refused GUI scripting from the shell")
    try:
        cwd = _shell_cwd(args)
    except ValueError:
        cwd = workspace()
    return G.analyze_command(cmd, cwd, g.created)


def guard_write(args, ctx, g):
    from . import guard as G
    try:
        p = resolve(args.get("path"))
    except ValueError:
        return G.allow("write", "", "Wrote nothing")
    exists = p.is_file()
    if args.get("append") and exists:
        v = G.check_write(p, True, g.created)
        if v.decision == "allow":  # appending keeps what's there; still back it up for undo
            v.category, v.reason, v.summary = "write", "", f"Appended to {p}"
        return v
    return G.check_write(p, exists, g.created)


def guard_read(args, ctx, g):
    from . import guard as G
    try:
        p = resolve(args.get("path") or str(workspace()))
    except ValueError:
        return G.allow("read", "", "Read nothing")
    return G.check_read(p)


def guard_open(args, ctx, g):
    from . import guard as G
    try:
        p = resolve(args.get("path"))
    except ValueError:
        return G.allow("read", "", "Opened nothing")
    return G.check_open(p)


def guard_insert(args, ctx, g):
    from . import guard as G
    from . import winput
    fg = {}
    try:
        fg = winput.foreground() or {}
    except Exception:  # noqa: BLE001
        pass
    field = G.focused_element()
    field["window"] = fg.get("title") or ""
    text = args.get("text") if isinstance(args.get("text"), str) else ""
    return G.check_typing(text, field)


def guard_edit(args, ctx, g):
    from . import guard as G
    new = args.get("new_text") if isinstance(args.get("new_text"), str) else ""
    why = G.looks_secret(new)
    if why:
        return G.ask("secrets", f"The new text looks like {why}.", "Changed typed text", can_always=False)
    return G.allow("typing", "", f"Changed the text I typed ({len(new)} chars)")


def setup(app):
    global _app
    _app = app
    try:
        workspace()
    except OSError:
        traceback.print_exc()
    from . import guard as G
    r = app.tools.register
    r(Tool("shell_exec", f"run a {shell_name()} command in cwd (default: your workspace); the first line says OK or "
           "FAILED with the exit code, then stdout and stderr. timeout_s default 60, max 300; longer work: start_job. "
           "Never for clicks or keystrokes", '{"command": str, "cwd"?: str, "timeout_s"?: int}', "ask", shell_exec,
           shell_describe, guard=guard_shell))
    r(Tool("file_read", "read a text file (20 KB at a time)", '{"path": str, "offset"?: int}', "safe", file_read,
           guard=guard_read))
    r(Tool("file_list", "list a folder", '{"path": str}', "safe", file_list, guard=guard_read))
    r(Tool("file_write", "write or append a text file", '{"path": str, "content": str, "append"?: bool}', "ask",
           file_write, write_describe, guard=guard_write))
    r(Tool("insert_text", "type text into the user's focused field", '{"text": str}', "ask", insert_text,
           insert_describe, guard=guard_insert))
    r(Tool("edit_typed", "replace the text you last typed into a field (shorter, warmer, fixed...) in place",
           '{"new_text": str}', "ask", edit_typed, edit_describe, guard=guard_edit))   # always listed: a stable prompt
    app.add_prompt_extra(edit_hint, dynamic=True)
    r(Tool("copy_to_clipboard", "put text on the clipboard", '{"text": str}', "safe", copy_to_clipboard))
    r(Tool("open_url", "open an http(s) link in the browser", '{"url": str}', "safe", open_url))
    r(Tool("open_path", "open a file or folder with its default app", '{"path": str}', "ask", open_path,
           open_describe, guard=guard_open))
    r(Tool("set_permission_mode",
           "change how freely you act when the user grants or limits it by voice ('you can just do it' -> auto, "
           "'always ask me first' -> ask; 'ask me first for deletes' -> category delete, rule ask)",
           '{"mode"?: "auto|ask|full", "category"?: str, "rule"?: "ask|auto|reset"}', "safe",
           G.set_permission_mode))
    app.add_prompt_extra(lambda: G.prompt_line(app))
    app.add_prompt_extra(lambda: f"Relative file paths are in your workspace {WORKSPACE}.")
    r(Tool("switch_model", "change which AI model answers (when the user asks to switch model/brain)",
           '{"to": "sonnet|haiku|opus|local|claude api|gpt|gemini|openrouter|chatgpt|<preset name>"}', "safe",
           switch_model))
    r(Tool("current_model", "say which AI model is answering now", "{}", "safe", current_model))


# ---------------------------------------------------------------------------------------------- model switching
# Spoken names -> (provider preset, model or None to keep the preset's model)
MODEL_ALIASES = {
    "sonnet": ("Claude subscription (Claude Code)", "sonnet"),
    "claude": ("Claude subscription (Claude Code)", "sonnet"),
    "claude sonnet": ("Claude subscription (Claude Code)", "sonnet"),
    "default": ("Claude subscription (Claude Code)", "sonnet"),
    "subscription": ("Claude subscription (Claude Code)", None),
    "haiku": ("Claude subscription (Claude Code)", "haiku"),
    "claude haiku": ("Claude subscription (Claude Code)", "haiku"),
    "opus": ("Claude subscription (Claude Code)", "opus"),
    "claude opus": ("Claude subscription (Claude Code)", "opus"),
    "local": ("Local (Ollama)", None), "ollama": ("Local (Ollama)", None), "qwen": ("Local (Ollama)", None),
    "offline": ("Local (Ollama)", None),
    "claude api": ("Anthropic (Claude API)", None), "anthropic": ("Anthropic (Claude API)", None),
    "gpt": ("OpenAI", None), "openai": ("OpenAI", None), "gpt api": ("OpenAI", None),
    "chatgpt": ("ChatGPT subscription (Codex CLI)", None), "codex": ("ChatGPT subscription (Codex CLI)", None),
    "gemini": ("Google Gemini", None), "openrouter": ("OpenRouter", None),
    "grok": ("xAI (Grok)", None), "xai": ("xAI (Grok)", None), "mistral": ("Mistral", None),
    "deepseek": ("DeepSeek", None), "groq": ("Groq", None),
    "custom": ("Rented GPU / custom server", None), "rented": ("Rented GPU / custom server", None),
}


def _resolve_model(name: str):
    from .providers import PRESETS
    key = " ".join(str(name).lower().replace("-", " ").split())
    changed = True
    while changed:  # strip filler words in any order: "switch to the local model" -> "local"
        before = key
        for pre in ("please ", "switch to ", "change to ", "use ", "the ", "my ", "a "):
            key = key.removeprefix(pre)
        for suf in (" please", " model", " one", " instead"):
            key = key.removesuffix(suf)
        key = key.strip()
        changed = key != before
    if key in MODEL_ALIASES:
        return MODEL_ALIASES[key]
    for preset in PRESETS:
        if preset.lower() == key or preset.lower().startswith(key):
            return preset, None
    return None


def current_model(args, ctx):
    from .providers import settings_for
    app = ctx["app"]
    name = app.cfg.get("provider", "Local (Ollama)")
    return f"{name}, model {settings_for(app.cfg, name).get('model') or 'default'}"


def switch_model(args, ctx):
    from . import secrets
    from .providers import PRESETS, settings_for
    app = ctx["app"]
    target = _resolve_model(args.get("to", ""))
    if not target:
        return "error: unknown model. Options: sonnet, haiku, opus, local, claude api, gpt, gemini, openrouter, chatgpt, grok, mistral, deepseek, groq"
    preset, model = target
    s = settings_for(app.cfg, preset)
    if s.get("needs_key") and not secrets.get_key(PRESETS[preset]["id"]):
        return f"error: {preset} needs an API key first. The user can add it in Settings > Models."
    if s["kind"] in ("claude_cli", "codex_cli") and not shutil.which("claude" if s["kind"] == "claude_cli" else "codex"):
        return f"error: {preset} needs its command-line app installed on this PC."
    app.cfg["provider"] = preset
    if model:
        app.cfg.setdefault("providers", {}).setdefault(preset, {})["model"] = model
    app.save_config()
    app.reload_provider()  # the next round of this turn already uses the new model
    return f"switched to {current_model({}, ctx)}"
