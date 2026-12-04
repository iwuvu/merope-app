"""The never-list for screen control: apps Merope never drives, whatever the goal, mode or a saved rule says.

Behaviour copied from Grok Bot's computer use (findings/18, rea-grokbot findings/2 §3; no Grok Bot code): terminals
and shells, script editors, password managers, the OS's own settings, and Merope herself are off limits. When a
drive meets one she does not refuse the whole task: she says which step she needs and hands that step to the user
with a "Your turn" card (merope/drive.py Driver._your_turn), then carries on from the screen as it is.

Detection uses facts, never the window's words alone (a browser tab titled "PowerShell tutorial" is fine):
    Windows   the process image name (plat Window.app), the top-level window class (GetClassNameW), and for UWP
              frames (ApplicationFrameHost.exe) the process of the hosted CoreWindow (Settings is SystemSettings.exe);
              Control Panel is explorer.exe + a "Control Panel" title.
    macOS     the bundle id (NSRunningApplication); there is no window class, so that rule is skipped.
    Merope    her own process, its children (the overlay, helpers) and snap.skip_pids.

check(ident) -> Block | None. identity(window, p) builds ident from a plat Window; tests pass a dict.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass

# category -> (why, what the user is asked to do)
CATEGORIES = {
    "terminal": ("it runs shell commands", "a terminal or shell"),
    "script": ("it runs scripts", "a script editor"),
    "passwords": ("it holds passwords", "a password manager"),
    "settings": ("it changes system settings", "the system settings"),
    "self": ("it is me", "Merope's own window"),
    "browser": ("it is the browser's own settings or code", "the browser's own pages"),
}

# Windows process image names (lower case, with .exe)
WIN_EXE = {
    "terminal": {"cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe", "openconsole.exe",
                 "conhost.exe", "wsl.exe", "wslhost.exe", "bash.exe", "mintty.exe", "alacritty.exe",
                 "wezterm-gui.exe", "hyper.exe", "tabby.exe", "kitty.exe", "putty.exe", "kitty-terminal.exe",
                 "warp.exe", "ghostty.exe", "cmder.exe", "conemu.exe", "conemu64.exe", "fluent terminal.exe"},
    "script": {"powershell_ise.exe", "wscript.exe", "cscript.exe", "mshta.exe", "autohotkey.exe",
               "autohotkey64.exe", "autohotkeyu64.exe"},
    "passwords": {"1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe", "dashlane.exe",
                  "lastpass.exe", "nordpass.exe", "proton pass.exe", "protonpass.exe", "roboform.exe",
                  "enpass.exe", "keeperpasswordmanager.exe", "credentialuibroker.exe", "consent.exe"},
    "settings": {"systemsettings.exe", "control.exe", "regedit.exe", "regedt32.exe", "mmc.exe", "msconfig.exe",
                 "gpedit.exe", "systempropertiesadvanced.exe", "systempropertiescomputername.exe",
                 "systempropertiesprotection.exe", "systempropertiesremote.exe", "systempropertiesperformance.exe",
                 "useraccountcontrolsettings.exe", "netplwiz.exe", "secpol.exe", "lusrmgr.exe", "taskschd.exe",
                 "services.exe", "compmgmt.exe", "devmgmt.exe", "diskmgmt.exe", "windowsdefender.exe",
                 "securityhealthhost.exe"},
}

# Windows top-level window classes
WIN_CLASS = {
    "terminal": {"consolewindowclass", "cascadia_hosting_window_class", "pseudoconsolewindow", "mintty",
                 "virtualconsoleclass", "putty"},
    "settings": {"regedit_regedit", "mmcmainframe"},
}

# Control Panel runs inside explorer.exe: a CabinetWClass window whose title is Control Panel's
CONTROL_PANEL_TITLES = ("control panel", "all control panel items", "system and security", "user accounts",
                        "network and internet", "programs and features", "hardware and sound")

# macOS bundle ids (lower case). Prefix entries end with ".".
MAC_BUNDLE = {
    "terminal": {"com.apple.terminal", "com.googlecode.iterm2", "dev.warp.warp-stable", "dev.warp.warp",
                 "net.kovidgoyal.kitty", "com.mitchellh.ghostty", "io.alacritty", "org.alacritty",
                 "com.github.wez.wezterm", "co.zeit.hyper", "org.tabby", "com.qvacua.vimr", "com.panic.prompt3"},
    "script": {"com.apple.scripteditor2", "com.apple.automator", "com.apple.shortcuts",
               "com.latenightsw.scriptdebugger8", "com.apple.automator.runner"},
    "passwords": {"com.1password.1password", "com.agilebits.onepassword7", "com.agilebits.onepassword-osx",
                  "com.bitwarden.desktop", "org.keepassxc.keepassxc", "com.apple.keychainaccess",
                  "com.apple.passwords", "com.dashlane.dashlanephonefinal", "com.lastpass.lastpassmacdesktop",
                  "com.nordsec.nordpass", "me.proton.pass.electron", "com.apple.securityagent",
                  "com.apple.coreservices.uiagent", "com.apple.localauthentication.uiagent"},
    "settings": {"com.apple.systempreferences", "com.apple.settings", "com.apple.preference.",
                 "com.apple.systemsettings.", "com.apple.diskutility", "com.apple.activitymonitor"},
}

# localized names as a last fallback (Mac without a bundle id, Windows without an image name)
NAMES = {
    "terminal": {"terminal", "iterm", "iterm2", "windows terminal", "command prompt", "windows powershell",
                 "powershell", "warp", "kitty", "ghostty", "alacritty", "wezterm"},
    "script": {"script editor", "automator", "shortcuts", "windows powershell ise", "powershell ise"},
    "passwords": {"1password", "bitwarden", "keepass", "keepassxc", "keychain access", "passwords", "dashlane",
                  "lastpass", "nordpass", "proton pass"},
    "settings": {"system settings", "system preferences", "settings", "control panel", "registry editor"},
}

# app names the model may "launch" or URLs it may open that land in a never-listed app
LAUNCH_WORDS = {
    "terminal": ("terminal", "cmd", "command prompt", "powershell", "pwsh", "iterm", "warp", "wsl", "bash", "shell"),
    "script": ("script editor", "powershell ise", "automator", "shortcuts", "autohotkey"),
    "passwords": ("1password", "bitwarden", "keepass", "keychain", "password", "dashlane", "lastpass", "nordpass"),
    "settings": ("settings", "control panel", "regedit", "registry", "system preferences", "msconfig", "gpedit",
                 "services.msc", "mmc"),
}
URL_SCHEMES = {"ms-settings:": "settings", "x-apple.systempreferences:": "settings",
               "onepassword:": "passwords", "bitwarden:": "passwords", "keepassxc:": "passwords",
               "wt:": "terminal", "ssh:": "terminal", "telnet:": "terminal"}


# Web pages Merope's own browser never drives (own_browser.py, browser_ext.py, the browser tool): the browser's
# own pages and code links, and password-manager web vaults. A host entry also covers its subdomains.
WEB_SCHEMES = {"chrome:": "browser", "edge:": "browser", "brave:": "browser", "chrome-extension:": "browser",
               "extension:": "browser", "devtools:": "browser", "view-source:": "browser", "javascript:": "browser",
               "file:": "browser", "chrome-search:": "browser", "chrome-untrusted:": "browser"}
WEB_HOSTS = {
    "passwords": ("vault.bitwarden.com", "vault.bitwarden.eu", "1password.com", "1password.eu", "1password.ca",
                  "lastpass.com", "passwords.google.com", "passwords.google", "keepersecurity.com",
                  "app.dashlane.com", "app.nordpass.com", "pass.proton.me", "roboform.com"),
}


@dataclass
class Block:
    category: str
    app: str          # what to call it in a sentence ("Windows Terminal", "1Password")
    why: str          # "it runs shell commands"
    kind: str         # "a terminal or shell"

    def line(self) -> str:
        return f"{self.app} is off limits to me ({self.why})"


def _base(name: str) -> str:
    return os.path.basename(str(name or "").replace("\\", "/")).strip().lower()


def _pretty(ident: dict) -> str:
    title = str(ident.get("title") or "").strip()
    app = str(ident.get("name") or ident.get("app") or "").strip()
    if app.lower().endswith(".exe"):
        app = app[:-4]
    if app and app == app.lower():
        app = app[0].upper() + app[1:]
    nice = {"cmd": "Command Prompt", "powershell": "PowerShell", "pwsh": "PowerShell",
            "windowsterminal": "Windows Terminal", "systemsettings": "Settings", "regedit": "Registry Editor",
            "powershell_ise": "PowerShell ISE", "applicationframehost": "Settings"}
    return nice.get(app.lower(), app) or title[:40] or "That window"


def own_pids() -> set:
    """Merope's process, its children (the overlay, helpers) and the pids snap already skips."""
    pids = {os.getpid()}
    try:
        import psutil
        me = psutil.Process()
        pids.update(c.pid for c in me.children(recursive=True))
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import snap
        pids.update(int(p) for p in getattr(snap, "skip_pids", ()) or ())
    except Exception:  # noqa: BLE001
        pass
    return pids


def check(ident: dict, own: set | None = None) -> Block | None:
    """ident: {app (image name or localized name), title, pid, cls (Windows class), bundle (macOS), host (UWP),
    own (bool)}. The Block when it is on the never-list, else None."""
    if not ident:
        return None
    pid = int(ident.get("pid") or 0)
    if ident.get("own") or (pid and pid in (own if own is not None else own_pids())):
        return Block("self", "Merope", *CATEGORIES["self"])
    app = _base(ident.get("app"))
    host = _base(ident.get("host"))
    cls = str(ident.get("cls") or "").strip().lower()
    bundle = str(ident.get("bundle") or "").strip().lower()
    title = str(ident.get("title") or "").strip().lower()
    for cat in ("terminal", "script", "passwords", "settings"):
        exes = WIN_EXE.get(cat, set())
        if app in exes or host in exes:
            name = ident.get("host") if host in exes else ident.get("app")
            return Block(cat, _pretty({**ident, "app": os.path.basename(str(name).replace("\\", "/"))}),
                         *CATEGORIES[cat])
        if cls and cls in WIN_CLASS.get(cat, set()):
            return Block(cat, _pretty(ident), *CATEGORIES[cat])
        if bundle:
            for b in MAC_BUNDLE.get(cat, ()):
                if bundle == b or (b.endswith(".") and bundle.startswith(b)):
                    return Block(cat, _pretty(ident), *CATEGORIES[cat])
    if app == "explorer.exe" and (cls in ("cabinetwclass", "") and
                                  any(title == t or title.startswith(t + " ") or title.endswith("\\" + t)
                                      for t in CONTROL_PANEL_TITLES)):
        return Block("settings", "Control Panel", *CATEGORIES["settings"])
    if app == "applicationframehost.exe" and title in ("settings", "einstellungen", "paramètres", "configuración",
                                                       "الإعدادات"):
        return Block("settings", "Settings", *CATEGORIES["settings"])
    if not app.endswith(".exe") and not bundle and app:      # a localized name only (Mac without AppKit, tests)
        for cat, names in NAMES.items():
            if app in names:
                return Block(cat, _pretty(ident), *CATEGORIES[cat])
    return None


def check_launch(name: str) -> Block | None:
    """A launch / open_url / open_path target that opens a never-listed app ("PowerShell", "ms-settings:display")."""
    t = " ".join(str(name or "").lower().split())
    if not t:
        return None
    for scheme, cat in URL_SCHEMES.items():
        if t.startswith(scheme):
            return Block(cat, name.split(":", 1)[0] if cat != "settings" else "Settings", *CATEGORIES[cat])
    if t.startswith(("http://", "https://", "file:", "mailto:")):
        return None
    b = _base(t)
    for cat, exes in WIN_EXE.items():
        if b in exes or b + ".exe" in exes:
            return Block(cat, _pretty({"app": b}), *CATEGORIES[cat])
    if b.endswith(".msc") or b.endswith(".cpl"):
        return Block("settings", "Settings", *CATEGORIES["settings"])
    if b.endswith((".ps1", ".bat", ".cmd", ".sh", ".command", ".vbs", ".applescript", ".scpt", ".ahk")):
        return Block("script", name.strip()[:40], *CATEGORIES["script"])
    for cat, words in LAUNCH_WORDS.items():
        for w in words:
            if t == w or t == w + ".app" or t.startswith(w + " ") and cat != "settings":
                return Block(cat, name.strip()[:40], *CATEGORIES[cat])
    for cat, names in NAMES.items():
        if t in names or t.removesuffix(".app") in names:
            return Block(cat, name.strip()[:40], *CATEGORIES[cat])
    return None


def check_site(url: str) -> Block | None:
    """A web address Merope's own browser must not drive: the browser's own pages (chrome://, edge://, about: other
    than about:blank, extensions, devtools, view-source:, javascript:, file:) and password-manager vaults."""
    u = str(url or "").strip()
    low = u.lower()
    if not low or low in ("about:blank", "about:blank#blocked"):
        return None
    for scheme, cat in WEB_SCHEMES.items():
        if low.startswith(scheme):
            return Block(cat, "the browser's " + scheme.rstrip(":") + " page", *CATEGORIES[cat])
    if low.startswith("about:"):
        return Block("browser", "the browser's " + low[:20] + " page", *CATEGORIES["browser"])
    from urllib.parse import urlsplit
    try:
        host = (urlsplit(u if "://" in u else "https://" + u).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    for cat, hosts in WEB_HOSTS.items():
        for h in hosts:
            if host == h or host.endswith("." + h):
                return Block(cat, host, *CATEGORIES[cat])
    return None


# ------------------------------------------------------------------------------------------- live identity
def identity(w, p=None) -> dict:
    """A plat Window (or None) -> the ident check() reads. Never raises; missing facts stay empty."""
    if w is None:
        return {}
    ident = {"app": str(getattr(w, "app", "") or ""), "title": str(getattr(w, "title", "") or ""),
             "pid": int(getattr(w, "pid", 0) or 0), "cls": "", "bundle": "", "host": ""}
    try:
        if p is not None and p.is_own_window(w):
            ident["own"] = True
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "win32":
        h = getattr(w, "handle", None)
        try:
            ident["cls"] = win_class(int(h)) if h else ""
            if _base(ident["app"]) == "applicationframehost.exe" and h:
                ident["host"] = win_hosted_exe(int(h))
        except Exception:  # noqa: BLE001
            pass
    elif sys.platform == "darwin":
        ident["bundle"] = mac_bundle(ident["pid"])
    return ident


def win_class(hwnd: int) -> str:  # pragma: no cover - Windows only
    import ctypes
    buf = ctypes.create_unicode_buffer(256)
    n = ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
    return buf.value if n else ""


def win_hosted_exe(hwnd: int) -> str:  # pragma: no cover - Windows only
    """A UWP frame (ApplicationFrameHost) hosts a CoreWindow of the real app: that app's image name."""
    import ctypes
    from ctypes import wintypes as wt
    user32 = ctypes.windll.user32
    found = []
    me = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(me))

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(child, _):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(child, ctypes.byref(pid))
        if pid.value and pid.value != me.value:
            found.append(pid.value)
            return False
        return True
    user32.EnumChildWindows(hwnd, cb, 0)
    if not found:
        return ""
    try:
        import psutil
        return psutil.Process(found[0]).name()
    except Exception:  # noqa: BLE001
        return ""


def win_root_at(x: int, y: int):  # pragma: no cover - Windows only
    """The top-level window under a screen point: (hwnd, pid, image name)."""
    import ctypes
    from ctypes import wintypes as wt
    user32 = ctypes.windll.user32
    h = user32.WindowFromPoint(wt.POINT(int(x), int(y)))
    if not h:
        return None
    root = user32.GetAncestor(h, 2) or h   # GA_ROOT
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(root, ctypes.byref(pid))
    name = ""
    try:
        import psutil
        name = psutil.Process(pid.value).name()
    except Exception:  # noqa: BLE001
        pass
    n = user32.GetWindowTextLengthW(root)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(root, buf, n + 1)
    from .plat.base import Window
    return Window(handle=root, title=buf.value, app=name, pid=pid.value)


def mac_bundle(pid: int) -> str:  # pragma: no cover - macOS only
    if not pid:
        return ""
    try:
        import AppKit
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
        return str(app.bundleIdentifier() or "") if app is not None else ""
    except Exception:  # noqa: BLE001
        return ""


def at_point(x: int, y: int, p=None) -> dict:
    """The ident of the window under a screen pixel. macOS: {} (the foreground check covers it)."""
    if sys.platform != "win32":
        return {}
    try:
        w = win_root_at(x, y)
        return identity(w, p) if w else {}
    except Exception:  # noqa: BLE001
        return {}


def your_turn(block: Block, step: str) -> str:
    """The Your-turn card's words: what is blocked, why, and the one step the user is asked to do."""
    step = " ".join(str(step or "").split()).rstrip(".")
    ask = f"Please do this step yourself: {step}." if step else f"Please do this part in {block.app} yourself."
    return (f"Your turn: {block.line()}; I never drive {block.kind}. {ask} "
            "Tell me when you're done and I'll carry on from there.")
