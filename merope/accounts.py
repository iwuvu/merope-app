"""Subscription sign-in for the CLI providers (Settings > Models > Account).

Merope never handles the OAuth tokens itself: the official CLIs do the browser sign-in and keep the tokens.
  claude_cli  `claude auth status` (JSON) / `claude auth login` / `claude auth logout`  (your Claude plan)
  codex_cli   `codex login status` / `codex login` / `codex logout`                     (your ChatGPT plan)

status(kind) -> {"kind", "installed", "signedIn", "detail", "canInstall"}
sign_in(kind) opens a console window running the login (or the install, then the login) and returns at once;
the caller polls status() until signedIn. sign_out(kind) runs the logout and returns the new status.
"""
import json
import os
import shutil
import subprocess
import sys

from .oshelp import NEW_CONSOLE, NO_WINDOW, open_terminal  # 0 off Windows (POSIX Popen refuses creationflags)
CLI = {"claude_cli": "claude", "codex_cli": "codex"}
LABEL = {"claude_cli": "Claude", "codex_cli": "ChatGPT"}
# Official installers. Claude Code: the native installer (no Node needed). Codex: npm.
INSTALL = {"claude_cli": ("powershell -NoProfile -ExecutionPolicy Bypass -Command \"irm https://claude.ai/install.ps1 | iex\""
                          if sys.platform == "win32" else "curl -fsSL https://claude.ai/install.sh | bash"),
           "codex_cli": "npm i -g @openai/codex"}
NEEDS_NPM = {"codex_cli"}
EXTRA_DIRS = [os.path.join(os.path.expanduser("~"), ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
PLAN = {"max": "Max", "pro": "Pro", "team": "Team", "enterprise": "Enterprise", "free": "Free"}


def _exe(kind):
    """The CLI on PATH, or where its installer puts it (a Mac app launched from Finder has a short PATH)."""
    if kind not in CLI:
        return None
    path = os.pathsep.join([os.environ.get("PATH", ""), *EXTRA_DIRS])
    return shutil.which(CLI[kind]) or shutil.which(CLI[kind], path=path)


def extend_path() -> None:
    """Startup: add the CLI install folders to PATH so every `which("claude")` finds a fresh install."""
    have = os.environ.get("PATH", "").split(os.pathsep)
    extra = [d for d in EXTRA_DIRS if os.path.isdir(d) and d not in have]
    if extra:
        os.environ["PATH"] = os.pathsep.join([*have, *extra])


def can_install(kind) -> bool:
    return bool(INSTALL.get(kind)) and (kind not in NEEDS_NPM or bool(shutil.which("npm")))


def _env():
    # Never let an API key in the environment decide which account the CLI reports or uses.
    return {k: v for k, v in os.environ.items()
            if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CLAUDECODE")}


def _run(args, timeout=20):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, env=_env(), creationflags=NO_WINDOW)


def supported(kind) -> bool:
    return kind in CLI


def status(kind) -> dict:
    out = {"kind": kind, "installed": False, "signedIn": False, "detail": "",
           "canInstall": can_install(kind)}
    exe = _exe(kind)
    if not exe:
        out["detail"] = f"The {CLI[kind]} app isn't installed on this PC."
        return out
    out["installed"] = True
    try:
        if kind == "claude_cli":
            r = _run([exe, "auth", "status"])
            info = json.loads(r.stdout or "{}")
            out["signedIn"] = bool(info.get("loggedIn"))
            if out["signedIn"]:
                method = info.get("authMethod", "")
                if method == "claude.ai":
                    plan = PLAN.get(str(info.get("subscriptionType", "")).lower(), "")
                    out["detail"] = f"Signed in with your Claude account{' · ' + plan + ' plan' if plan else ''}"
                else:
                    out["detail"] = "Signed in with a Console (API) account: turns bill per token, not your plan"
            else:
                out["detail"] = "Not signed in"
        else:
            r = _run([exe, "login", "status"])
            text = (r.stdout + r.stderr).strip()
            low = text.lower()
            out["signedIn"] = r.returncode == 0 and "not logged in" not in low
            if out["signedIn"]:
                out["detail"] = ("Signed in with your ChatGPT account" if "chatgpt" in low
                                 else "Signed in with an API key: turns bill per token, not your plan"
                                 if "api key" in low else "Signed in")
            else:
                out["detail"] = "Not signed in"
    except Exception as e:  # noqa: BLE001
        out["detail"] = f"Couldn't check the sign-in ({str(e)[:120]})"
    return out


def _console(cmdline: str):
    """A visible console running cmdline; it stays open on failure so the message can be read."""
    # Passed as one string: a list would go through list2cmdline, which escapes inner quotes as \" and cmd.exe
    # then can't find the program. cmd /c "<line>" strips the outer quotes and keeps the inner ones.
    if sys.platform != "win32":   # macOS: a Terminal window (oshelp.open_terminal)
        open_terminal(cmdline, env=_env())
        return
    comspec = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
    subprocess.Popen(f'"{comspec}" /c "{cmdline} || pause"', env=_env(), creationflags=NEW_CONSOLE)


def _hidden(args):
    """Runs a sign-in with no console or Terminal window: the CLI opens the browser and waits for it by itself."""
    subprocess.Popen(args, env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=NO_WINDOW, **({} if sys.platform == "win32" else {"start_new_session": True}))


def sign_in(kind) -> str:
    exe = _exe(kind)
    if exe and kind == "claude_cli":
        # never hidden: Claude Code asks for a code pasted on stdin after the browser step (merope/login.py runs it
        # with pipes and a paste field; this is the visible-window fallback)
        _console(f'"{exe}" auth login' if sys.platform == "win32" else f"'{exe}' auth login")
        return "A Terminal window opened: approve in your browser, then paste the code there and press Return."
    if exe:
        _hidden([exe, "login"])     # Codex: browser login with a local callback, no typed input
        return f"Finish signing in to {LABEL[kind]} in your browser. This page updates when you're done."
    install = INSTALL.get(kind)
    if can_install(kind):
        login = "auth login" if kind == "claude_cli" else "login"
        cli = CLI[kind] if kind in NEEDS_NPM else (
            r"%USERPROFILE%\.local\bin\claude" if sys.platform == "win32" else "~/.local/bin/claude")
        _console(f"{install} && {cli} {login}")
        return f"Installing {CLI[kind]}, then your browser opens to sign in to {LABEL[kind]}."
    raise RuntimeError(f"Install Node.js first, then click Sign in again (it runs `{install}`).")


def sign_out(kind) -> dict:
    exe = _exe(kind)
    if exe:
        _run([exe, "auth", "logout"] if kind == "claude_cli" else [exe, "logout"], timeout=30)
    return status(kind)
