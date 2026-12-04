"""Claude sign-in that works: `claude auth login` with pipes, a paste field in Merope, a Terminal as fallback.

Claude Code 2.1.x prints "If the browser didn't open, visit:\\n<authorize URL>" and then waits on stdin at
"Paste code here if prompted >" for the code the browser shows after approval. A login with stdin at /dev/null
(the old hidden path) can never finish. LoginSession runs it with pipes, finds the URL and the prompt in its output,
writes the pasted code to stdin, and re-checks `claude auth status` when it exits.

Fallback (use_terminal): the same command in a visible Terminal / console (accounts._console), where the user pastes
the code by hand; status is polled until signed in. It starts by itself when the CLI can't be started, prints
nothing, or prints no URL within URL_WAIT_S.

States: starting -> waiting_code (url known) -> verifying -> done | failed | timeout; terminal (fallback running);
cancelled. The pasted code is written to the CLI only: never logged, stored or kept in this object.

    s = LoginSession("claude_cli"); s.start()
    s.poll()  # every ~0.5-1 s from a timer: timeouts, process exit, terminal status
    s.submit(code); s.use_terminal(); s.cancel(); s.snapshot() -> dict for the UI
"""
from __future__ import annotations

import re
import subprocess
import sys
import threading
import time

from . import accounts

URL_WAIT_S = 25          # no authorize URL by then: fall back to a Terminal window
TOTAL_S = 600            # the whole sign-in, then give up with a message
VERIFY_WAIT_S = 45       # after the code was sent: the CLI should exit by then
URL_RE = re.compile(r"https://[^\s\"'<>]*(?:oauth|authorize)[^\s\"'<>]*", re.I)
PROMPT_RE = re.compile(r"paste\s+(?:the\s+)?code", re.I)
PROMPT_CUT_RE = re.compile(r"paste\s+(?:the\s+)?code[^>\n]*>[ \t]*", re.I)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
# a CLI turn failing like this means: signed out (expired, revoked, never signed in)
EXPIRED_RE = re.compile(r"cannot be renewed|failed to authenticate|not logged in|please run /login|"
                        r"invalid api key|oauth token (?:has )?expired|authentication_error|401", re.I)


def parse(text: str) -> dict:
    """{"url": first authorize URL or None, "prompt": the paste prompt was printed, "browser": the CLI said it opens
    the browser itself}."""
    clean = ANSI_RE.sub("", text or "")
    m = URL_RE.search(clean)
    return {"url": m.group(0).rstrip(".,)") if m else None, "prompt": bool(PROMPT_RE.search(clean)),
            "browser": "opening browser" in clean.lower()}


def is_expired_error(text: str) -> bool:
    return bool(EXPIRED_RE.search(str(text or "")))


def error_text(output: str) -> str:
    """The CLI's own words for a failed login: its last meaningful lines (not the URL, not the prompt)."""
    lines = []
    text = PROMPT_CUT_RE.sub(chr(10), ANSI_RE.sub("", output or ""))
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or URL_RE.search(ln) or PROMPT_RE.search(ln) or ln.lower().startswith(("opening browser", "if the browser")):
            continue
        lines.append(ln)
    return " ".join(lines[-3:])[:300] or "The sign-in didn't finish."


def _popen(args, env):
    kw = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "env": env}
    if sys.platform == "win32":
        kw["creationflags"] = accounts.NO_WINDOW
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(args, **kw)


class LoginSession:
    def __init__(self, kind: str = "claude_cli", *, popen=None, status=None, console=None, clock=time.monotonic,
                 open_url=None):
        self.kind = kind
        self._popen = popen or _popen
        self._status = status or accounts.status
        self._console = console or accounts._console
        self._open_url = open_url
        self.clock = clock
        self.state = "idle"
        self.url = None
        self.prompt = False
        self.error = ""
        self.detail = ""
        self.proc = None
        self._out: list[str] = []
        self._lock = threading.Lock()
        self.t0 = self.t_code = 0.0
        self._last_status = 0.0
        self.fallback_reason = ""

    # ---------------------------------------------------------------- start / input
    def start(self) -> str:
        self.cancel(quiet=True)
        self.state, self.url, self.prompt, self.error, self.fallback_reason = "starting", None, False, "", ""
        self._out = []
        self.t0 = self.clock()
        st = self._safe_status()
        if st.get("signedIn"):
            self.state, self.detail = "done", st.get("detail", "")
            return self.state
        exe = accounts._exe(self.kind)
        if not exe:
            return self.use_terminal("not installed")       # the Terminal installs it first (accounts.sign_in)
        args = [exe, "auth", "login"] if self.kind == "claude_cli" else [exe, "login"]
        try:
            self.proc = self._popen(args, accounts._env())
        except OSError as e:
            return self.use_terminal(f"couldn't start the sign-in ({e})")
        threading.Thread(target=self._read, args=(self.proc,), daemon=True, name="login-read").start()
        return self.state

    def _read(self, proc):
        out = proc.stdout
        try:
            while True:
                chunk = out.read1(4096) if hasattr(out, "read1") else out.read(1)
                if not chunk:
                    break
                with self._lock:
                    self._out.append(chunk.decode("utf-8", "replace") if isinstance(chunk, bytes) else chunk)
        except (OSError, ValueError):
            pass

    def output(self) -> str:
        with self._lock:
            return "".join(self._out)

    def submit(self, code: str) -> bool:
        """Write the pasted code to the CLI. Never logged or kept."""
        code = "".join(str(code or "").split())
        if not code or self.proc is None or self.proc.poll() is not None or self.state not in ("waiting_code", "starting"):
            return False
        try:
            self.proc.stdin.write((code + "\n").encode() if not getattr(self.proc.stdin, "encoding", None) else code + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as e:
            self.state, self.error = "failed", f"Couldn't hand the code to Claude Code ({e})."
            return False
        self.state, self.t_code = "verifying", self.clock()
        return True

    def use_terminal(self, reason: str = "") -> str:
        """Fallback: the same login in a visible Terminal / console; status polling marks it done."""
        self._kill()
        self.fallback_reason = reason
        try:
            if accounts._exe(self.kind):
                exe = accounts._exe(self.kind)
                login = "auth login" if self.kind == "claude_cli" else "login"
                self._console(f'"{exe}" {login}' if sys.platform == "win32" else f"'{exe}' {login}")
            else:
                accounts.sign_in(self.kind)    # installs it in a console, then logs in there
        except Exception as e:  # noqa: BLE001
            self.state, self.error = "failed", str(e)[:300]
            return self.state
        self.state = "terminal"
        if not self.t0:
            self.t0 = self.clock()
        return self.state

    def cancel(self, quiet=False):
        self._kill()
        if not quiet:
            self.state = "cancelled"

    def _kill(self):
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass

    # ---------------------------------------------------------------- progress
    def _safe_status(self) -> dict:
        try:
            return self._status(self.kind) or {}
        except Exception:  # noqa: BLE001
            return {}

    def poll(self) -> str:
        """Advance the state machine (call from a UI timer). Returns the state."""
        if self.state in ("idle", "done", "failed", "timeout", "cancelled"):
            return self.state
        now = self.clock()
        if now - self.t0 > TOTAL_S:
            self._kill()
            self.state = "timeout"
            self.error = "The sign-in took longer than 10 minutes and was stopped. Try again when you're ready."
            return self.state
        if self.state == "terminal":
            if now - self._last_status >= 3.0:
                self._last_status = now
                st = self._safe_status()
                if st.get("signedIn"):
                    self.state, self.detail = "done", st.get("detail", "")
            return self.state
        info = parse(self.output())
        if info["url"] and not self.url:
            self.url = info["url"]
            if self._open_url and not info["browser"]:
                try:
                    self._open_url(self.url)
                except Exception:  # noqa: BLE001
                    pass
        self.prompt = self.prompt or info["prompt"]
        if self.state == "starting" and self.url:
            self.state = "waiting_code"
        p = self.proc
        if p is not None and p.poll() is not None:
            return self._exited(p.returncode)
        if self.state == "starting" and now - self.t0 > URL_WAIT_S:
            return self.use_terminal("no sign-in link from Claude Code")
        if self.state == "verifying" and now - self.t_code > VERIFY_WAIT_S:
            self._kill()
            return self._finish_check()
        return self.state

    def _exited(self, code) -> str:
        if self.state == "starting" and not self.url:
            st = self._safe_status()
            if st.get("signedIn"):
                self.state, self.detail = "done", st.get("detail", "")
                return self.state
            return self.use_terminal("Claude Code stopped before showing a sign-in link")
        return self._finish_check()

    def _finish_check(self) -> str:
        st = self._safe_status()
        if st.get("signedIn"):
            self.state, self.detail = "done", st.get("detail", "")
        else:
            self.state, self.error = "failed", error_text(self.output())
        self.proc = None
        return self.state

    def snapshot(self) -> dict:
        return {"state": self.state, "url": self.url or "", "prompt": self.prompt, "error": self.error,
                "detail": self.detail, "fallback": self.fallback_reason, "kind": self.kind}
