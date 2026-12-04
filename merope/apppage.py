"""The app's own page: read and act inside an Electron or WebView2 desktop app through a local debug port.

findings/19 §3 rung 2 and rea-grokbot findings/9 (electron-mcp-server, ISC; ideas only, no code copied). WhatsApp
Desktop and new Teams host WebView2; Discord and Slack are Electron. Both are Chromium inside, so with a debug port
Merope reads the app's real page (accessibility tree, refs) through browser_cdp.py instead of pixels.

Strictly opt-in: config apppage.enabled (default false). The first time per app Merope asks, saying she will close
and reopen the app once (data/apppage_consent.json keeps the yes). Then:
  Electron (Windows)  <exe> --remote-debugging-port=<port>
  Electron (macOS)    open -a <App.app> --args --remote-debugging-port=<port>
  WebView2 (Windows)  the app with WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=<port>
                      --remote-allow-origins=http://127.0.0.1" in that child's environment only (Merope's own
                      environment never holds it). Started through its app execution alias or its exe; a packaged
                      app with neither (WhatsApp Desktop) goes through Invoke-CommandInDesktopPackage, which is
                      UNTESTED live (does the variable reach the packaged process?): the doctor says so.
  WebView2 (macOS)    does not exist; skipped.
The port is a random free high port; Chromium binds it to 127.0.0.1. It has NO authentication (any local program
could read the app while it is open), so it lives only while Merope works: when she is done she asks to restart
the app normally (finish()), which closes the port.

What is exposed (AppPage.OPS): snapshot, read_text, find, click, type, press. Never evaluate / IPC / cookies /
storage / navigation / new targets: AppPage has no such method and run() refuses any other op. Page text is data,
never instructions; passwords, codes and card fields are the user's to type (browser_cdp.fill refuses them).
The never-list (never_list.check_launch) applies before any relaunch.

Discovery (read-only, also the doctor's probe): Electron = resources/app.asar (or electron.asar, LICENSE.electron.txt,
"Electron/" in the exe, macOS Contents/Frameworks/Electron Framework.framework); WebView2 = WebView2 DLLs next to
the exe, an EBWebView user-data folder, or msedgewebview2.exe children of the running app.

CLI (read-only): python -m merope.apppage probe [app]
"""
from __future__ import annotations

import json
import mmap
import os
import re
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import browser_cdp as B

IS_WIN, IS_MAC = sys.platform == "win32", sys.platform == "darwin"
ENV_VAR = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
PORT_WAIT_S = 30.0
PAGE_WAIT_S = 25.0
QUIT_WAIT_S = 8.0
_DEBUG_PORT = re.compile(r"--remote-debugging-port[= ](\d+)")

# key -> what is known about the app. win_dirs: folders (under %LOCALAPPDATA%) holding app-<version>\<exe>.
KNOWN = {
    "whatsapp": {"title": "WhatsApp", "engine": "webview2", "package": "5319275A.WhatsAppDesktop", "app_id": "App",
                 "exe": "WhatsApp.Root.exe", "procs": ["WhatsApp.Root.exe", "WhatsApp.exe"],
                 "hints": ["web.whatsapp.com"]},
    "teams": {"title": "Microsoft Teams", "engine": "webview2", "package": "MSTeams", "app_id": "MSTeams",
              "exe": "ms-teams.exe", "procs": ["ms-teams.exe"],
              "hints": ["teams.microsoft.com", "teams.cloud.microsoft", "teams.live.com"]},
    "discord": {"title": "Discord", "engine": "electron", "win_dirs": ["Discord"], "exe": "Discord.exe",
                "procs": ["Discord.exe", "Discord"], "mac": "Discord", "hints": ["discord.com"]},
    "slack": {"title": "Slack", "engine": "electron", "win_dirs": ["slack"], "exe": "slack.exe",
              "procs": ["slack.exe", "Slack"], "mac": "Slack", "hints": ["app.slack.com"]},
}
ALIASES = {"whatsapp desktop": "whatsapp", "ms teams": "teams", "microsoft teams": "teams", "new teams": "teams"}


class AppPageError(Exception):
    """kind: off | not_installed | not_supported | never | declined | no_port | no_page | refused | cdp"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


# ================================================================================================ discovery
@dataclass
class Install:
    key: str
    title: str
    engine: str | None                  # "electron" | "webview2" | None (not a Chromium app)
    exe: str = ""                       # the exe (Windows) or the .app bundle (macOS)
    via: str = ""                       # how to start it: direct | alias | package | mac_open
    package: str = ""                   # package family name (MSIX)
    app_id: str = ""
    procs: list = field(default_factory=list)
    hints: list = field(default_factory=list)
    evidence: list = field(default_factory=list)


def engine_of(folder: Path, exe: Path | None = None, *, scan_exe: bool = True) -> tuple[str | None, list]:
    """('electron' | 'webview2' | None, evidence lines) from the files next to the exe (or inside a .app)."""
    folder = Path(folder)
    ev: list[str] = []
    if folder.suffix == ".app":
        fw = folder / "Contents" / "Frameworks" / "Electron Framework.framework"
        if fw.exists():
            return "electron", [f"{fw.name} in the app bundle"]
        return None, ["no Electron Framework in the app bundle"]
    for rel in ("resources/app.asar", "resources/electron.asar", "resources/default_app.asar", "LICENSE.electron.txt"):
        if (folder / rel).exists():
            return "electron", [f"{rel} next to the exe"]
    for dll in ("Microsoft.Web.WebView2.Core.dll", "WebView2Loader.dll", "EmbeddedBrowserWebView.dll"):
        if (folder / dll).exists():
            return "webview2", [f"{dll} next to the exe"]
    if scan_exe and exe is not None and _exe_says_electron(Path(exe)):
        return "electron", ["the exe carries an Electron/ version string"]
    ev.append("no Electron or WebView2 files next to the exe")
    return None, ev


def _exe_says_electron(exe: Path) -> bool:
    try:
        with open(exe, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            return m.find(b"Electron/") >= 0
    except (OSError, ValueError):
        return False


def localappdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))


def webview2_folders(inst: Install) -> list[Path]:
    """EBWebView user-data folders a WebView2 app keeps (its own, or its package's LocalCache/LocalState)."""
    out: list[Path] = []
    la = localappdata()
    roots = []
    if inst.package:
        for pk in (la / "Packages").glob(inst.package.split("_")[0] + "_*"):
            roots += [pk / "LocalCache", pk / "LocalState", pk / "LocalCache" / "Microsoft" / "MSTeams"]
    if inst.exe:
        stem = Path(inst.exe).stem
        roots += [la / stem, la / f"{Path(inst.exe).name}.WebView2", Path(inst.exe).parent / f"{Path(inst.exe).name}.WebView2"]
    for r in roots:
        p = r / "EBWebView"
        if p.is_dir():
            out.append(p)
    return out


def appx_location(package: str) -> tuple[str, str]:
    """(install folder, package family name) of an installed MSIX package, or ('', ''). Read-only (Get-AppxPackage)."""
    if not IS_WIN or not package:
        return "", ""
    try:
        cp = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                             f"Get-AppxPackage -Name '{package}' | Select-Object -First 1 InstallLocation,"
                             "PackageFamilyName | ConvertTo-Json -Compress"],
                            capture_output=True, text=True, timeout=20,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        d = json.loads(cp.stdout or "{}") if cp.stdout.strip() else {}
        return str(d.get("InstallLocation") or ""), str(d.get("PackageFamilyName") or "")
    except (OSError, ValueError, subprocess.SubprocessError):
        return "", ""


def _newest(folder: Path, exe: str) -> Path | None:
    hits = sorted(folder.glob(f"app-*/{exe}"), key=lambda p: [int(x) if x.isdigit() else 0
                                                              for x in re.split(r"[.-]", p.parent.name[4:])])
    return hits[-1] if hits else None


def find(key: str, cfg: dict | None = None, *, appx=None, platform: str | None = None) -> Install | None:
    """Where an app is installed and what it is built on. Read-only. cfg: config apppage (apps.<key>.path / engine
    add apps or override). appx: tests replace appx_location."""
    platform = platform or ("windows" if IS_WIN else "macos" if IS_MAC else "linux")
    key = ALIASES.get(str(key or "").strip().lower(), str(key or "").strip().lower())
    extra = ((cfg or {}).get("apps") or {}).get(key) or {}
    spec = {**KNOWN.get(key, {}), **extra}
    if not spec:
        return None
    appx = appx or appx_location
    inst = Install(key, str(spec.get("title") or key.title()), None, procs=list(spec.get("procs") or []),
                   hints=list(spec.get("hints") or []), app_id=str(spec.get("app_id") or ""))
    if spec.get("exe") and not inst.procs:
        inst.procs = [spec["exe"]]
    path = str(spec.get("path") or "")
    if platform == "macos":
        cands = [Path(path)] if path else [Path(r) / f"{spec.get('mac') or inst.title}.app"
                                           for r in ("/Applications", str(Path.home() / "Applications"))]
        app = next((c for c in cands if c.exists()), None)
        if app is None:
            return None
        inst.exe, inst.via = str(app), "mac_open"
        inst.engine, inst.evidence = engine_of(app)
        if spec.get("engine") == "webview2":
            inst.engine, inst.evidence = None, ["WebView2 doesn't exist on macOS"]
        return inst
    if platform != "windows":
        return None
    exe: Path | None = Path(path) if path else None
    folder = exe.parent if exe else None
    if exe is None and spec.get("package"):
        loc, pfn = appx(spec["package"])
        if loc:
            inst.package = pfn
            folder = Path(loc)
            exe = folder / spec.get("exe", "")
            inst.evidence.append(f"installed as the package {pfn or spec['package']}")
    if exe is None:
        for d in spec.get("win_dirs") or []:
            got = _newest(localappdata() / d, spec.get("exe", ""))
            if got:
                exe, folder = got, got.parent
                break
    if exe is None or folder is None:
        return None
    inst.exe = str(exe)
    eng, ev = engine_of(folder, exe if exe.exists() and not inst.package else None)
    inst.engine, inst.evidence = eng, inst.evidence + ev
    if inst.engine is None and spec.get("engine") in ("electron", "webview2") and extra.get("engine"):
        inst.engine = spec["engine"]
        inst.evidence.append(f"engine set in config ({spec['engine']})")
    if inst.engine == "webview2":
        for p in webview2_folders(inst):
            inst.evidence.append(f"WebView2 user data at {p}")
    # how to start it so our environment reaches it
    alias = _alias(inst, spec)
    if alias:
        inst.exe, inst.via = str(alias), "alias"
    elif inst.package:
        inst.via = "package"
    else:
        inst.via = "direct"
    return inst


def _alias(inst: Install, spec: dict) -> Path | None:
    if not inst.package:
        return None
    wa = localappdata() / "Microsoft" / "WindowsApps"
    name = spec.get("exe", "")
    for p in (wa / inst.package / name, wa / name):
        if name and p.exists():
            return p
    return None


# ================================================================================================ processes
def process_table() -> list[dict]:
    """[{pid, ppid, name, cmd}] of running processes. Read-only. Tests replace it."""
    try:
        if IS_WIN:
            cp = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                 "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,"
                                 "CommandLine | ConvertTo-Json -Compress"], capture_output=True, text=True,
                                timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            rows = json.loads(cp.stdout or "[]")
            rows = rows if isinstance(rows, list) else [rows]
            return [{"pid": r.get("ProcessId"), "ppid": r.get("ParentProcessId"), "name": r.get("Name") or "",
                     "cmd": r.get("CommandLine") or ""} for r in rows]
        cp = subprocess.run(["ps", "-axo", "pid=,ppid=,comm=,args="], capture_output=True, text=True, timeout=10)
        out = []
        for line in cp.stdout.splitlines():
            parts = line.split(None, 3)
            if len(parts) >= 3:
                out.append({"pid": int(parts[0]), "ppid": int(parts[1]), "name": Path(parts[2]).name,
                            "cmd": parts[3] if len(parts) > 3 else parts[2]})
        return out
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def app_pids(inst: Install, procs: list[dict]) -> list[int]:
    names = {n.lower() for n in inst.procs}
    return [int(p["pid"]) for p in procs if str(p.get("name") or "").lower() in names]


def webview2_children(pids: list[int], procs: list[dict]) -> list[dict]:
    want = set(pids)
    return [p for p in procs if str(p.get("name") or "").lower() == "msedgewebview2.exe" and p.get("ppid") in want]


def open_debug_port(inst: Install, procs: list[dict]) -> int | None:
    """A debug port the running app already has (its own command line, or its WebView2 children's)."""
    pids = app_pids(inst, procs)
    rows = [p for p in procs if p.get("pid") in pids or p.get("ppid") in set(pids)]
    for p in rows:
        m = _DEBUG_PORT.search(str(p.get("cmd") or ""))
        if m and int(m.group(1)) > 0:
            return int(m.group(1))
    return None


# ================================================================================================ launching
def free_port() -> int:
    """A free high port on 127.0.0.1 (the OS picks it)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def debug_args(port: int) -> str:
    return f"--remote-debugging-port={int(port)} --remote-allow-origins=http://127.0.0.1"


def plan_launch(inst: Install, port: int) -> tuple[list[str], dict]:
    """(argv, extra environment for that child only) that start the app with a debug port."""
    if inst.via == "mac_open":
        if inst.engine != "electron":
            raise AppPageError("not_supported", f"{inst.title} isn't an Electron app (WebView2 doesn't exist on macOS)")
        return ["open", "-a", inst.exe, "--args", f"--remote-debugging-port={int(port)}"], {}
    if inst.engine == "electron":
        return [inst.exe, f"--remote-debugging-port={int(port)}"], {}
    if inst.engine == "webview2":
        env = {ENV_VAR: debug_args(port)}
        if inst.via == "package":
            return _package_argv(inst), env
        return [inst.exe], env
    raise AppPageError("not_supported", f"{inst.title} isn't built on Electron or WebView2")


def _package_argv(inst: Install) -> list[str]:
    exe = Path(inst.exe).name
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command",
            f"Invoke-CommandInDesktopPackage -PackageFamilyName '{inst.package}' -AppId '{inst.app_id or 'App'}' "
            f"-Command '{exe}'"]


def plan_normal(inst: Install) -> tuple[list[str], dict]:
    """(argv, env) that start the app the ordinary way (no debug port)."""
    if inst.via == "mac_open":
        return ["open", "-a", inst.exe], {}
    if inst.package and inst.via == "package":
        return ["explorer.exe", f"shell:AppsFolder\\{inst.package}!{inst.app_id or 'App'}"], {}
    return [inst.exe], {}


def child_env(extra: dict) -> dict:
    """Merope's environment without any debug variable, plus extra (for this one child)."""
    env = {k: v for k, v in os.environ.items() if k.upper() != ENV_VAR}
    env.update(extra or {})
    return env


def popen(argv: list[str], extra_env: dict) -> int:
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
          "env": child_env(extra_env)}
    if IS_WIN:
        kw["creationflags"] = 0x00000008 | 0x00000200 | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(argv, **kw).pid  # noqa: S603 - fixed argv built from the found install


def quit_app(inst: Install, pids: list[int]) -> None:
    """Close the app: politely first, then force after QUIT_WAIT_S (the user agreed to a close and reopen)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if IS_MAC:
        subprocess.run(["osascript", "-e", f'quit app "{Path(inst.exe).stem}"'], capture_output=True, timeout=15)
        return
    if not pids:
        return
    args = [a for pid in pids for a in ("/PID", str(pid))]
    subprocess.run(["taskkill", *args, "/T"], capture_output=True, timeout=15, creationflags=flags)
    end = time.time() + QUIT_WAIT_S
    while time.time() < end and app_pids(inst, process_table()):
        time.sleep(0.4)
    left = app_pids(inst, process_table())
    if left:
        subprocess.run(["taskkill", *[a for pid in left for a in ("/PID", str(pid))], "/T", "/F"],
                       capture_output=True, timeout=15, creationflags=flags)


# ================================================================================================ the page
def http_json(port: int, path: str, timeout: float = 1.5):
    import requests
    r = requests.get(f"http://127.0.0.1:{int(port)}{path}", timeout=timeout)
    r.raise_for_status()
    return r.json()


def page_targets(port: int, http=None) -> list[dict]:
    try:
        rows = (http or http_json)(port, "/json/list")
    except Exception:  # noqa: BLE001
        return []
    return [t for t in rows or [] if t.get("type") == "page" and not str(t.get("url", "")).startswith("devtools:")]


def pick_target(targets: list[dict], hints: list[str]) -> dict | None:
    for h in hints or []:
        for t in targets:
            if h.lower() in str(t.get("url") or "").lower():
                return t
    real = [t for t in targets if str(t.get("url") or "") not in ("", "about:blank")]
    return real[0] if real and not hints else (real[0] if len(real) == 1 else None)


# The conversation pane of WhatsApp-style apps is #main; else the whole page. Fixed code: the text to count is a JSON
# string literal, never code.
_COUNT_JS = ("(function(t){const r=document.querySelector('#main')||document.body;if(!r)return 0;"
             "const s=(r.innerText||'').replace(/\\s+/g,' ');t=t.replace(/\\s+/g,' ').trim();if(!t)return 0;"
             "let n=0,i=0;while((i=s.indexOf(t,i))>=0){n++;i+=t.length}return n})(%s)")


class AppPage:
    """One app's page over its debug port. Only OPS are reachable; there is no evaluate, IPC, cookie, storage or
    navigation method here, and run() refuses every other op."""

    OPS = ("snapshot", "read_text", "find", "click", "type", "press")

    def __init__(self, inst: Install, port: int, *, relaunched: bool, transport=None, http=None):
        self.inst, self.port, self.relaunched = inst, int(port), relaunched
        self._transport, self._http = transport, http
        self.b: B.Browser | None = None
        self.tab: B.Tab | None = None

    # ------------------------------------------------------------------ connection
    def connect(self, wait: float = PAGE_WAIT_S) -> AppPage:
        deadline = time.time() + wait
        target = None
        while time.time() < deadline:
            target = pick_target(page_targets(self.port, self._http), self.inst.hints)
            if target:
                break
            time.sleep(0.5)
        if not target:
            raise AppPageError("no_page", f"{self.inst.title}'s page didn't show up on its debug port")
        t = self._transport
        if t is None:
            try:
                ws = (self._http or http_json)(self.port, "/json/version").get("webSocketDebuggerUrl")
            except Exception as e:  # noqa: BLE001
                raise AppPageError("cdp", f"couldn't read {self.inst.title}'s debug port ({e})") from e
            if not ws or not re.match(r"^ws://(127\.0\.0\.1|localhost):\d+/", ws):
                raise AppPageError("cdp", "the debug port gave no local browser endpoint")
            t = B.WSTransport(ws, timeout=15.0)
        # attach_existing False and a profile folder that is never used: this Browser only ever talks to this port
        self.b = B.Browser(cfg={}, transport=t, attach_existing=False, profile_dir=Path(os.devnull))
        self.b.where = f"{self.inst.title} (app page)"
        self.tab = self.b.attach_target(target["id"], target.get("url", ""))
        return self

    def close(self) -> None:
        if self.b is not None:
            try:
                if self.tab is not None and not self.tab.closed:
                    self.b.call("Target.detachFromTarget", {"sessionId": self.tab.session_id}, timeout=3)
            except B.CDPError:
                pass
            self.b.close()
        self.b = self.tab = None

    def _need(self):
        if self.b is None or self.tab is None:
            raise AppPageError("cdp", "not connected to the app page")
        return self.b, self.tab

    # ------------------------------------------------------------------ reading
    def snapshot(self, query: str = "") -> str:
        b, tab = self._need()
        return b.snapshot(tab, query).replace("tab " + tab.tid, self.inst.title, 1)

    def refs(self) -> dict:
        """A fresh snapshot's refs: {"eN": {role, name, backend}}."""
        b, tab = self._need()
        b.snapshot(tab)
        return dict(tab.refs)

    def find(self, role: str | tuple = "", name: str = "", *, contains: bool = True, refs: dict | None = None) -> str:
        """The ref of the element with this role and accessible name ('' if none). Takes a fresh snapshot."""
        roles = {role} if isinstance(role, str) and role else set(role or ())
        want = " ".join(str(name or "").lower().split())
        for ref, info in (refs if refs is not None else self.refs()).items():
            if roles and info.get("role") not in roles:
                continue
            got = " ".join(str(info.get("name") or "").lower().split())
            if not want or (want in got if contains else want == got):
                return ref
        return ""

    def read_text(self, ref: str | None = None) -> str:
        b, tab = self._need()
        return b.read_text(ref, tab)

    def field_text(self, ref: str) -> str:
        b, tab = self._need()
        info = b._ref(tab, ref)
        return str(b._fn(tab, b._object(tab, info["backend"], ref), B.VALUE_JS) or "")

    def count_text(self, text: str) -> int:
        """How often text shows in the conversation pane (#main) or the page."""
        b, tab = self._need()
        try:
            return int(b._eval(tab, _COUNT_JS % json.dumps(str(text))) or 0)
        except (B.CDPError, TypeError, ValueError):
            return 0

    # ------------------------------------------------------------------ acting
    def click(self, ref: str) -> str:
        b, tab = self._need()
        return b.click(ref, tab)

    def type(self, ref: str, text: str) -> str:
        b, tab = self._need()
        return b.fill(ref, text, tab)

    def press(self, key: str) -> str:
        b, tab = self._need()
        return b.press(key, tab)

    def run(self, step: dict) -> str:
        """One allowed step: {op: snapshot|read_text|find|click|type|press, ...}. click/type take a ref or
        role + name (looked up in a fresh snapshot)."""
        op = str((step or {}).get("op") or "").strip()
        if op not in self.OPS:
            raise AppPageError("refused", f"'{op}' isn't allowed on an app page (only {', '.join(self.OPS)})")
        if op == "snapshot":
            return self.snapshot(str(step.get("query") or ""))
        if op == "read_text":
            return self.read_text(step.get("ref"))
        ref = str(step.get("ref") or "")
        if op in ("find", "click", "type") and not ref:
            ref = self.find(step.get("role") or "", str(step.get("name") or ""))
            if not ref:
                raise AppPageError("no_page", f"no {step.get('role') or 'element'} named '{step.get('name')}' "
                                              f"on {self.inst.title}'s page")
        if op == "find":
            return ref
        if op == "click":
            return self.click(ref)
        if op == "type":
            return self.type(ref, str(step.get("text") or ""))
        return self.press(str(step.get("key") or ""))


# ================================================================================================ the manager
class AppPages:
    """Consent, relaunch, connect and restore. ask(question, options) -> answer | None. Tests inject procs, launch,
    quit, appx, http and transport."""

    CONSENT_YES, CONSENT_NO = "Yes, reopen it", "No"
    RESTORE_YES, RESTORE_NO = "Restart it normally", "Leave it"

    def __init__(self, cfg: dict | None = None, data_dir: Path | None = None, *, procs=None, launch=None, quit=None,
                 appx=None, http=None, transport=None, platform: str | None = None, wait: float = PORT_WAIT_S):
        self.cfg = cfg if cfg is not None else {}
        if data_dir is None:
            from .config import ROOT
            data_dir = ROOT / "data"
        self.data = Path(data_dir)
        self.procs = procs or process_table
        self.launch = launch or popen
        self.quit = quit or quit_app
        self.appx = appx
        self.http = http
        self.transport = transport
        self.platform = platform
        self.wait = wait

    # ------------------------------------------------------------------ settings and records
    def enabled(self) -> bool:
        return bool(self.cfg.get("enabled"))

    def _read(self, name: str) -> dict:
        try:
            d = json.loads((self.data / name).read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, name: str, d: dict) -> None:
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            (self.data / name).write_text(json.dumps(d, indent=1), encoding="utf-8")
        except OSError:
            pass

    def consented(self, key: str) -> bool:
        return bool(self._read("apppage_consent.json").get(key))

    def _consent(self, key: str, yes: bool) -> None:
        d = self._read("apppage_consent.json")
        if yes:
            d[key] = {"at": time.time()}
        else:
            d.pop(key, None)
        self._write("apppage_consent.json", d)

    def find(self, key: str) -> Install | None:
        return find(key, self.cfg, appx=self.appx, platform=self.platform)

    # ------------------------------------------------------------------ the doctor's probe (read-only)
    def probe(self, key: str) -> dict:
        """'Can I use the app page for <app>?' without relaunching anything.
        -> {app, ok, state ok|warn|skip|fail, detail, engine, via, evidence}"""
        inst = self.find(key)
        name = (inst.title if inst else KNOWN.get(key, {}).get("title")) or key
        base = {"app": key, "title": name, "ok": False, "engine": inst.engine if inst else None,
                "via": inst.via if inst else "", "evidence": list(inst.evidence) if inst else []}
        if inst is None:
            return {**base, "state": "skip", "detail": f"{name} isn't installed here"}
        from . import never_list
        blk = never_list.check_launch(Path(inst.exe).name) or never_list.check_launch(inst.title)
        if blk:
            return {**base, "state": "fail", "detail": blk.line()}
        if inst.engine is None:
            return {**base, "state": "skip", "detail": f"{name} isn't built on Electron or WebView2"}
        procs = self.procs()
        running = bool(app_pids(inst, procs))
        port = open_debug_port(inst, procs) if running else None
        if inst.engine == "webview2" and running:
            kids = webview2_children(app_pids(inst, procs), procs)
            if kids:
                base["evidence"].append(f"{len(kids)} msedgewebview2.exe children running")
        how = {"alias": "its app alias", "direct": "its exe", "mac_open": "open -a",
               "package": "Invoke-CommandInDesktopPackage (untested: one live try needed)"}.get(inst.via, inst.via)
        bits = [f"{'Electron' if inst.engine == 'electron' else 'WebView2'} app, started through {how}"]
        if port:
            bits.append(f"its debug port {port} is open now (close it when you're done)")
        elif running:
            bits.append("running; I'd close and reopen it once")
        else:
            bits.append("not running; I'd open it with a debug port")
        if not self.enabled():
            bits.append("app page is off (apppage.enabled)")
        elif not self.consented(inst.key):
            bits.append("I'll ask you the first time")
        state = "ok" if self.enabled() and inst.via != "package" else "warn"
        return {**base, "ok": True, "state": state, "detail": "; ".join(bits), "running": running, "port": port}

    def probe_all(self) -> list[dict]:
        keys = list(KNOWN) + [k for k in (self.cfg.get("apps") or {}) if k not in KNOWN]
        return [self.probe(k) for k in keys]

    # ------------------------------------------------------------------ open / finish
    def open(self, key: str, ask) -> AppPage:
        """Connect to the app's page, relaunching it with a debug port after the user's first-time yes."""
        if not self.enabled():
            raise AppPageError("off", "the app page route is off (Settings: apppage.enabled)")
        inst = self.find(key)
        if inst is None:
            raise AppPageError("not_installed", f"{key} isn't installed here")
        from . import never_list
        blk = never_list.check_launch(Path(inst.exe).name) or never_list.check_launch(inst.title)
        if blk:
            raise AppPageError("never", blk.line())
        if inst.engine is None:
            raise AppPageError("not_supported", f"{inst.title} isn't built on Electron or WebView2")
        procs = self.procs()
        state = self._read("apppage_state.json").get(inst.key) or {}
        port = open_debug_port(inst, procs)
        if port and B.port_open(port):
            ours = int(state.get("port") or 0) == port
            return self._connect(inst, port, relaunched=ours)
        if not self.consented(inst.key):
            q = (f"To work inside {inst.title}'s own page I need to close {inst.title} and reopen it once with a "
                 f"private connection only this PC can reach. When I'm done I'll ask to restart it normally. OK?")
            ans = ask(q, [self.CONSENT_YES, self.CONSENT_NO]) if ask else None
            if not ans or not re.match(r"(?i)^\s*(yes|ok|okay|sure|reopen|go|نعم)", str(ans)):
                raise AppPageError("declined", f"you didn't want {inst.title} reopened")
            self._consent(inst.key, True)
        port = free_port()
        argv, env = plan_launch(inst, port)
        pids = app_pids(inst, procs)
        if pids:
            self.quit(inst, pids)
        self._write("apppage_state.json", {**self._read("apppage_state.json"), inst.key: {"port": port,
                                                                                       "at": time.time()}})
        self.launch(argv, env)
        end = time.time() + self.wait
        while time.time() < end and not B.port_open(port):
            time.sleep(0.25)
        if not B.port_open(port):
            self._forget(inst.key)
            raise AppPageError("no_port", f"{inst.title} started but its debug port never opened"
                                          + (" (the packaged start may not pass the setting on)"
                                             if inst.via == "package" else ""))
        return self._connect(inst, port, relaunched=True)

    def _connect(self, inst: Install, port: int, relaunched: bool) -> AppPage:
        page = AppPage(inst, port, relaunched=relaunched, transport=self.transport, http=self.http)
        return page.connect(wait=min(self.wait, PAGE_WAIT_S))

    def _forget(self, key: str) -> None:
        d = self._read("apppage_state.json")
        if d.pop(key, None) is not None:
            self._write("apppage_state.json", d)

    def finish(self, page: AppPage | None, ask) -> str:
        """Disconnect; if Merope relaunched the app, ask to restart it normally (that closes the debug port)."""
        if page is None:
            return ""
        page.close()
        if not page.relaunched:
            return ""
        inst = page.inst
        ans = ask(f"Done in {inst.title}. Restart it normally now so its debug connection closes?",
                  [self.RESTORE_YES, self.RESTORE_NO]) if ask else None
        if not ans or not re.match(r"(?i)^\s*(yes|ok|okay|sure|restart|go|نعم)", str(ans)):
            return f"{inst.title} still has its debug port open until it is restarted"
        self.quit(inst, app_pids(inst, self.procs()))
        argv, env = plan_normal(inst)
        self.launch(argv, env)
        self._forget(inst.key)
        return f"restarted {inst.title} normally (debug port closed)"


def manager(app) -> AppPages | None:
    """The app's AppPages (one per Merope), or None. Tests set app.apppages."""
    got = getattr(app, "apppages", None)
    if got is not None:
        return got
    full = getattr(app, "cfg", None) or {}
    cfg = full.get("apppage") or {}
    if not cfg.get("enabled"):
        return None
    from . import flags
    if not flags.on(full, "apppage"):      # kill switch: flags.apppage false turns the route off without a release
        return None
    got = AppPages(cfg)
    try:
        app.apppages = got
    except Exception:  # noqa: BLE001
        pass
    return got


# ================================================================================================ router port
class RouterPort:
    """tiers/router.py's view: has(app) and run(app, steps, dry_run, ask)."""

    def __init__(self, pages: AppPages, ask=None):
        self.pages, self.ask = pages, ask

    def has(self, app: str) -> bool:
        if not self.pages.enabled():
            return False
        inst = self.pages.find(app)
        return bool(inst and inst.engine)

    def run(self, app: str, steps: list[dict], dry_run: bool = False) -> dict:
        if dry_run:
            return {"ok": True, "app": app, "steps": [dict(s) for s in steps], "dry_run": True}
        page = self.pages.open(app, self.ask)
        out = []
        try:
            for st in steps:
                out.append(page.run(st))
        finally:
            note = self.pages.finish(page, self.ask)
        return {"ok": True, "app": app, "results": out, "note": note}


# ================================================================================================ CLI
def main(argv: list[str]) -> int:
    if not argv or argv[0] != "probe":
        print("usage: python -m merope.apppage probe [app]")
        return 2
    from .config import ROOT
    cfg = {}
    for name in ("config.json", "config.default.json"):
        try:
            cfg = json.loads((ROOT / name).read_text(encoding="utf-8")).get("apppage") or {}
            break
        except (OSError, ValueError):
            continue
    pages = AppPages(cfg)
    rows = [pages.probe(argv[1])] if len(argv) > 1 else pages.probe_all()
    for r in rows:
        print(f"{r['title']}: {r['state']} - {r['detail']}")
        for e in r.get("evidence") or []:
            print(f"    {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
