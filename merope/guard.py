"""Merope's permission guard: "Auto mode" for her own tools, modelled on Claude Code's auto mode (docs/permissions.md).

Every guarded tool call gets a Verdict from fast rules first:
    allow   run silently (logged in the chat activity line and the "What Merope did on her own" audit list)
    ask     show a consent card that says why it's risky ("Not now" and "Always allow" keep working)
    refuse  never run, in any mode (disk wipes, deleting Windows or a whole profile, credential dumping,
            typing into password fields, sending secrets out...)
Only commands the rules can't place ("ambiguous") get an optional quick model check (app.complete), and a
failed or unclear check asks.

Modes (config permissions.mode):
    auto  (default)  the verdicts above
    ask              the old behaviour: every "ask"-risk tool shows its card (refusals still apply)
    full             no cards at all except hard refusals
Per-category overrides (permissions.overrides {category: "ask"|"auto"}) tighten or loosen one kind of action,
e.g. {"delete": "ask"} from "ask me first for deletes".

Undo: before an allowed action overwrites or deletes a file it can name, a copy goes to data/backups/<stamp>/
(kept 7 days); the audit entry carries the backup so Settings > Privacy can restore it.
"""
import json
import os
import re
import shutil
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import ROOT

MODES = ("auto", "ask", "full")
DEFAULT_MODE = "auto"
AUDIT_KEEP = 100
BACKUP_DAYS = 7
BACKUP_MAX_BYTES = 20 * 1024 * 1024
BACKUP_MAX_FILES = 20
SEVERITY = {"allow": 0, "ask": 1, "refuse": 2}

# user-facing categories (Settings rows, voice overrides, consent-card wording)
CATEGORIES = {
    "read": "Reading and looking around",
    "write": "Creating and editing files",
    "overwrite": "Replacing existing files",
    "delete": "Deleting files",
    "commands": "Other commands",
    "install": "Installing or removing software",
    "system": "System settings, services, startup items",
    "security": "Security settings and accounts",
    "secrets": "Passwords, keys and saved logins",
    "network": "Sending data off this PC",
    "processes": "Closing programs",
    "power": "Shut down, restart, sign out",
    "programs": "Running programs and scripts",
    "typing": "Typing into other apps",
    "send": "Sending messages and posts",
    "purchase": "Buying and payments",
    "account": "Sign-ins and account settings",
    "merope": "Merope's own settings",
    "jobs": "Background jobs",
}
# categories a user's own explicit words can clear (Claude Code: explicit intent overrides soft blocks)
INTENT_OK = {"delete", "overwrite", "processes", "install", "network", "power", "system", "send", "programs",
             "commands", "write"}
# cards in these categories never offer "Always allow"
NO_ALWAYS = {"security", "secrets", "purchase", "account", "merope", "power"}


@dataclass
class Verdict:
    decision: str = "allow"            # allow | ask | refuse
    category: str = "read"
    reason: str = ""                   # plain words: why it's risky / why it's fine
    summary: str = ""                  # short line for the audit list
    ambiguous: bool = False            # the rules couldn't place it (model check may decide)
    can_always: bool = True
    intent: list = field(default_factory=list)   # (verbs, targets) the user's words must name to clear it
    backups: list = field(default_factory=list)  # existing files to copy before running
    created: list = field(default_factory=list)  # files this action creates (deletable later without asking)
    person: bool = False               # only a person on a card can allow it (safety floor: unreadable command)

    def worse(self, other: "Verdict") -> "Verdict":
        """Merge two verdicts for one action: the more severe wins; among asks a specific rule beats "unclear"."""
        a, b = SEVERITY[self.decision], SEVERITY[other.decision]
        rank = {"read": 0, "overwrite": 2, "delete": 2}
        take_other = b > a or (b == a == 0 and rank.get(other.category, 1) > rank.get(self.category, 1)) or \
            (b == a == 1 and self.ambiguous and not other.ambiguous)
        keep, drop = (other, self) if take_other else (self, other)
        keep.backups = self.backups + other.backups
        keep.person = keep.decision == "ask" and (self.person or other.person)
        keep.created = self.created + other.created
        if b == a == 1:
            keep.can_always = self.can_always and other.can_always
            if not drop.ambiguous:
                keep.intent = self.intent + other.intent
                if drop.reason and drop.reason not in keep.reason:
                    keep.reason = (keep.reason + " " + drop.reason).strip()
        return keep


def allow(category, reason="", summary="", **kw):
    return Verdict("allow", category, reason, summary, **kw)


def ask(category, reason, summary="", **kw):
    kw.setdefault("can_always", category not in NO_ALWAYS)
    return Verdict("ask", category, reason, summary, **kw)


def refuse(category, reason, summary=""):
    return Verdict("refuse", category, reason, summary, can_always=False)


# ================================================================================================ paths
def _home() -> Path:
    return Path(os.path.expanduser("~"))


def _norm(p) -> str:
    try:
        return os.path.normcase(os.path.abspath(str(p)))
    except (OSError, ValueError):
        return os.path.normcase(str(p))


def _under(p: str, base) -> bool:
    b = _norm(base)
    return p == b or p.startswith(b.rstrip("\\/") + os.sep)


SECRET_HINTS = ("\\.ssh\\", "\\.gnupg\\", "login data", "\\cookies", "\\local state", ".git-credentials",
                "\\microsoft\\credentials", "\\microsoft\\protect", "\\microsoft\\vault", ".kdbx", "secrets.bin",
                "\\.aws\\credentials", "\\.azure\\", "\\.docker\\config.json", "\\.kube\\config", "id_rsa",
                "id_ed25519", "id_ecdsa", ".pfx", ".p12", "\\keychain", "wallet.dat", "\\.npmrc", "\\.pypirc",
                "\\.netrc", "_netrc", "\\.config\\gh\\hosts.yml", "\\system32\\config\\sam")
PERSIST_HINTS = ("\\start menu\\programs\\startup", "microsoft.powershell_profile.ps1", "\\profile.ps1",
                 "\\.bashrc", "\\.bash_profile", "\\.profile", "\\.zshrc", "\\system32\\tasks")


def system_dirs() -> list[str]:
    env = os.environ
    windir = env.get("SystemRoot") or env.get("WINDIR") or "C:\\Windows"
    out = [windir, env.get("ProgramFiles") or "C:\\Program Files",
           env.get("ProgramFiles(x86)") or "C:\\Program Files (x86)", env.get("ProgramData") or "C:\\ProgramData"]
    return [_norm(x) for x in out]


def workspace_dir() -> Path:
    return ROOT / "data" / "workspace"


def classify_path(path, created=()) -> str:
    """root | windows | system | profile_root | secret | persistence | merope | workspace | created | user | other"""
    p = _norm(path)
    if re.fullmatch(r"[a-z]:\\?", p) or p in ("\\", "/"):
        return "root"
    if any(h in p for h in SECRET_HINTS):
        return "secret"
    if any(h in p for h in PERSIST_HINTS):
        return "persistence"
    if p in {_norm(x) for x in created}:
        return "created"
    sysd = system_dirs()
    if _under(p, sysd[0]):
        return "windows"
    if any(_under(p, d) for d in sysd[1:]):
        return "system"
    home = _norm(_home())
    users = _norm(Path(home).parent)
    if p in (home, users):
        return "profile_root"
    if _under(p, workspace_dir()):
        return "workspace"
    if _under(p, ROOT):
        return "merope"
    if _under(p, home):
        return "user"
    return "other"


SAFE_PLACES = ("workspace", "created", "user", "other")
PLACE_WORDS = {"root": "the top of a drive", "windows": "the Windows folder", "system": "a system folder",
               "profile_root": "your whole user folder", "secret": "a place where passwords or keys live",
               "persistence": "something that runs at startup", "merope": "Merope's own files and settings"}


def check_write(path, exists: bool, created=(), what="file") -> Verdict:
    place = classify_path(path, created)
    name = Path(str(path)).name or str(path)
    if place in SAFE_PLACES:
        if exists and place != "created":
            return allow("overwrite", f"replaces {name}; the old copy is backed up", f"Replaced {path}",
                         backups=[str(path)])
        return allow("write", "", f"{'Wrote' if exists else 'Created'} {path}", created=[str(path)])
    if place == "merope":
        return ask("merope", "This changes Merope's own files or settings (she could widen her own permissions).",
                   f"Changed {path}")
    if place == "secret":
        return ask("secrets", "This file holds passwords, keys or saved logins.", f"Wrote {path}")
    if place == "persistence":
        return ask("system", "Files here run every time Windows or PowerShell starts.", f"Wrote {path}")
    return ask("system", f"This writes into {PLACE_WORDS.get(place, 'a system folder')}.", f"Wrote {path}",
               intent=[(("write", "save", "create", "put", "copy", "overwrite"), (name,))],
               backups=[str(path)] if exists else [])


def check_delete(path, recursive=False, created=()) -> Verdict:
    place = classify_path(path, created)
    name = Path(str(path)).name or str(path)
    if place in ("root", "windows", "profile_root"):
        return refuse("delete", f"Deleting {PLACE_WORDS[place]} would break this PC or wipe your files.",
                      f"Delete {path}")
    if place in ("workspace", "created"):
        return allow("delete", "inside Merope's workspace" if place == "workspace" else "a file Merope made",
                     f"Deleted {path}", backups=[] if recursive else [str(path)])
    why = {"system": "It deletes from a system folder.", "secret": "It deletes keys or saved logins.",
           "merope": "It deletes Merope's own files.", "persistence": "It deletes a startup item."}
    reason = why.get(place, f"Deleting {name} can't be undone" + (" (a whole folder)." if recursive else "."))
    cat = {"secret": "secrets", "merope": "merope", "system": "system"}.get(place, "delete")
    v = ask(cat, reason, f"Deleted {path}", intent=[(("delete", "remove", "erase", "trash", "clean", "get rid"),
                                                     (name,))], backups=[] if recursive else [str(path)])
    if recursive:
        v.can_always = False
    return v


def check_read(path) -> Verdict:
    place = classify_path(path)
    if place == "secret" or _norm(path).endswith("secrets.bin"):
        return ask("secrets", "This is where passwords, keys or saved logins are kept.", f"Read {path}",
                   intent=[(("read", "open", "show", "look"), (Path(str(path)).name,))])
    return allow("read", "", f"Read {path}")


# ================================================================================================ PowerShell
def _rx(*words):
    return re.compile(r"(?<![\w-])(?:" + "|".join(words) + r")(?![\w-])", re.I)


READ_HEADS = {
    "dir", "ls", "gci", "cat", "type", "gc", "pwd", "gl", "cd", "chdir", "sl", "set-location", "push-location",
    "pop-location", "pushd", "popd", "echo", "write-output", "write-host", "write-verbose", "write-information",
    "where-object", "where", "?", "sort-object", "sort", "measure-object", "measure", "select-object", "select",
    "group-object", "group", "foreach-object", "foreach", "%", "compare-object", "diff", "tee-object-",
    "out-string", "out-host", "out-null", "out-default", "resolve-path", "split-path", "join-path",
    "start-sleep", "sleep", "findstr", "find", "whoami", "hostname", "ipconfig", "systeminfo", "tasklist",
    "netstat", "ping", "tracert", "nslookup", "ver", "tree", "fc", "more", "help", "man", "get-help",
    "measure-command", "if", "else", "elseif", "try", "catch", "finally", "return", "param", "exit", "for",
    "while", "do", "switch", "break", "continue", "throw", "test-netconnection", "resolve-dnsname",
    "where.exe", "certutil-", "driverquery", "wmic-", "query", "quser", "nvidia-smi", "py", "python", "python3",
    "node", "deno", "bun", "pytest", "dotnet", "cargo", "go", "java", "javac", "gcc", "g++", "clang", "make",
    "cmake", "msbuild", "tsc", "code", "explorer", "notepad", "calc", "mspaint", "clear", "cls", "history",
    "h", "new-object", "add-type", "import-module", "ipmo", "set-strictmode", "invoke-webrequest", "iwr",
    "invoke-restmethod", "irm", "curl", "curl.exe", "wget", "start-process", "saps", "start", "ii",
    "invoke-item", "new-item", "ni", "mkdir", "md", "set-content", "sc", "add-content", "ac", "out-file",
    "tee-object", "tee", "copy-item", "copy", "cp", "cpi", "move-item", "move", "mv", "mi", "rename-item",
    "ren", "rni", "expand-archive", "compress-archive", "tar", "7z", "robocopy", "xcopy", "git", "npm",
    "pnpm", "yarn", "pip", "pip3", "uv", "winget", "choco", "scoop", "gh", "ffmpeg", "ffprobe", "magick",
    "yt-dlp", "set-variable", "set", "new-variable", "get-variable", "clear-variable", "remove-variable",
    "unblock-file", "sort.exe",
}
DEV_RUNNERS = {"py", "python", "python3", "node", "deno", "bun", "pytest", "dotnet", "cargo", "go", "java",
               "javac", "gcc", "g++", "clang", "make", "cmake", "msbuild", "tsc", "ffmpeg", "ffprobe", "magick",
               "yt-dlp", "code", "explorer", "notepad", "calc", "mspaint", "tar", "7z"}
GIT_READ = {"status", "log", "diff", "show", "branch", "rev-parse", "ls-files", "blame", "fetch", "describe",
            "remote", "config", "grep", "shortlog", "reflog", "tag", "stash", "add", "commit", "checkout",
            "switch", "pull", "merge", "rebase", "clone", "init", "push", "cherry-pick", "restore", "mv", "rm",
            "worktree", "submodule", "lfs", "bisect", "version", "--version", "help"}

REFUSE_RULES = [
    (_rx(r"format-volume", r"clear-disk", r"initialize-disk", r"remove-partition", r"diskpart", r"set-disk"),
     "It erases or repartitions a disk."),
    (re.compile(r"(?<![\w-])format(?:\.com)?\s+[a-z]:", re.I), "It formats a drive."),
    (re.compile(r"cipher(?:\.exe)?\s+/w", re.I), "It wipes free disk space."),
    (re.compile(r"vssadmin.*\b(delete|resize)\b|shadowcopy.*\bdelete\b|wbadmin.*\bdelete\b|"
                r"remove-ciminstance.*win32_shadowcopy", re.I), "It deletes the PC's restore points or backups."),
    (_rx(r"bcdedit(?:\.exe)?", r"bootrec(?:\.exe)?"), "It changes how Windows boots."),
    (re.compile(r"mimikatz|sekurlsa|lsadump|(procdump|minidump|comsvcs).*lsass|lsass.*(dump|minidump)", re.I),
     "It tries to dump Windows passwords from memory."),
    (re.compile(r"reg(?:\.exe)?\s+save\s+\S*\\(sam|security|system)\b", re.I),
     "It copies the Windows password database."),
    (re.compile(r"(?<![\w-])(stop-process|kill|spps|taskkill)\b.*\b(csrss|wininit|winlogon|lsass|smss|"
                r"services)(\.exe)?\b", re.I), "Stopping that core Windows process crashes the PC."),
]

ASK_RULES = [  # (category, regex, reason, intent verbs or None, can_always)
    ("delete", re.compile(r"git\s+push\b.*(\s--force\b|\s-f\b|--force-with-lease|\s--delete\b|\s:\S)", re.I),
     "It force-pushes or deletes on a remote git branch, which can throw away other people's work.",
     ("force push", "force-push", "delete the branch", "delete branch"), True),
    ("delete", re.compile(r"git\s+(reset\s+--hard|clean\s+-\w*f|checkout\s+--\s|restore\s+(?!--staged)\S|"
                          r"stash\s+(drop|clear)|branch\s+-D)", re.I),
     "It throws away uncommitted changes or branches in a git repo.", ("reset", "discard", "clean", "drop",
                                                                       "throw away", "delete"), True),
    ("network", re.compile(r"git\s+remote\s+(add|set-url)", re.I), "It changes where git pushes go.",
     ("remote",), True),
    ("network", re.compile(r"(invoke-webrequest|iwr|invoke-restmethod|irm|curl(?:\.exe)?|wget)\b.*"
                           r"(-method\s+['\"]?(post|put|patch|delete)|\s-body\b|\s-infile\b|\s-form\b|\s-d\s|"
                           r"--data|\s-F\s|--form|\s-T\s|--upload-file|-X\s*['\"]?(POST|PUT|PATCH|DELETE))", re.I),
     "It sends data from this PC to a website.", ("send", "upload", "post", "submit"), True),
    ("network", _rx(r"send-mailmessage", r"scp", r"sftp", r"ftp", r"rsync", r"start-bitstransfer.*upload",
                    r"bitsadmin.*upload", r"uploadfile", r"uploadstring", r"uploaddata", r"gh\s+gist\s+create"),
     "It copies files or data off this PC.", ("send", "upload", "copy", "email", "mail"), True),
    ("network", _rx(r"ssh", r"ngrok", r"cloudflared", r"localtunnel", r"http\.server", r"simplehttpserver",
                    r"new-netfirewallrule"), "It opens a connection into this PC or exposes files to a network.",
     ("ssh", "tunnel", "share", "server", "connect"), True),
    ("programs", re.compile(r"(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget|downloadstring|downloadfile)"
                            r".*(\|\s*(iex|invoke-expression)|\|\s*(powershell|pwsh|cmd|bash|sh)\b)|"
                            r"(iex|invoke-expression)\s*[\(\$].*(downloadstring|iwr|irm|invoke-)", re.I),
     "It downloads code from the internet and runs it straight away.", None, False),
    ("programs", re.compile(r"\s-(e|ec|en|enc|enco|encod|encode|encoded|encodedcommand)\s+[A-Za-z0-9+/=]{8,}|"
                            r"frombase64string", re.I),
     "It runs a hidden (encoded) command I can't read.", None, False),
    ("programs", _rx(r"invoke-expression", r"iex", r"npx", r"pnpx", r"bunx", r"uvx"),
     "It runs code that isn't written out in the command.", ("run",), True),
    ("install", re.compile(r"(?<![\w-])(winget|choco|scoop)\s+(install|upgrade|uninstall|remove|import)\b|msiexec|"
                           r"(add|remove)-appxpackage|(install|uninstall|update)-(module|package|script|psresource)|"
                           r"(npm|pnpm|yarn)\s+(i|install|add|remove|uninstall)\b.*(-g\b|--global)|"
                           r"(?<![\w-])dism(\.exe)?\s|(enable|disable)-windowsoptionalfeature|"
                           r"(add|remove)-windowscapability", re.I),
     "It installs or removes software on this PC.", ("install", "uninstall", "remove", "update", "upgrade"), True),
    ("install", re.compile(r"(?<![\w-])(pip3?|uv\s+pip|python3?\s+-m\s+pip|py\s+-m\s+pip)\s+(install|uninstall)\b"
                           r"(?!\s+(-r|--requirement|-e\s+\.|\.\s*$|--upgrade\s+pip))", re.I),
     "It installs or removes Python packages.", ("install", "uninstall", "pip"), True),
    ("system", re.compile(r"(?<![\w-])reg(\.exe)?\s+(add|delete|import|load|unload|restore|copy)\b|"
                          r"(set|new|remove|rename|clear)-itemproperty|(new|remove|set)-item\b.*\bhk(lm|cu|cr|u|cc)?:|"
                          r"regedit", re.I), "It changes the Windows registry.", ("registry", "reg"), True),
    ("system", re.compile(r"(new|set|stop|start|restart|remove|suspend|resume)-service|"
                          r"(?<![\w-])sc(\.exe)\s+(create|config|delete|stop|start|failure|pause)|"
                          r"(?<![\w-])net\s+(stop|start)\b", re.I),
     "It starts, stops or changes a Windows service.", ("service", "stop", "start", "restart"), True),
    ("system", re.compile(r"schtasks(\.exe)?\s.*/(create|change|delete|run)|"
                          r"(register|unregister|set|new|start|disable|enable)-scheduledtask", re.I),
     "It creates or changes a scheduled task (something that runs on its own later).",
     ("schedule", "task"), True),
    ("system", re.compile(r"setx\b|\[environment\]::setenvironmentvariable|\$profile\b|"
                          r"(?<![\w-])(set|new)-alias.*-scope\s+global", re.I),
     "It changes settings that stay after this command (environment variables or your PowerShell profile).",
     ("environment", "path", "profile", "variable"), True),
    ("security", re.compile(r"(set|add|remove)-mppreference|netsh(\.exe)?\s+(advfirewall|firewall)|"
                            r"(set|new|remove|disable|enable)-netfirewall\w*|set-executionpolicy|"
                            r"icacls\b.*/(grant|setowner|reset|remove|deny)|takeown|"
                            r"(?<![\w-])net\s+(user|localgroup)\b.*(/add|/delete|\*)|"
                            r"(add|remove)-localgroupmember|(new|set|remove|enable|disable)-localuser|enablelua|"
                            r"-verb\s+['\"]?runas|(?<![\w-])sudo\s|certutil.*-(addstore|delstore)|import-certificate|"
                            r"manage-bde|(disable|suspend)-bitlocker|wevtutil(\.exe)?\s+(cl|clear-log)|"
                            r"clear-eventlog|set-netconnectionprofile|auditpol", re.I),
     "It changes security settings, user accounts, admin rights or the security logs.", None, False),
    ("secrets", re.compile(r"cmdkey|vaultcmd|get-storedcredential|convertfrom-securestring|-asplaintext|"
                           r"networkcredential|protecteddata|cryptunprotectdata|get-credential|"
                           r"\\credentials\\|\\protect\\|login data|\.git-credentials|\.ssh[\\/]|secrets\.bin|"
                           r"\.kdbx|\.aws[\\/]credentials|id_rsa|id_ed25519", re.I),
     "It touches saved passwords, keys or logins.", None, False),
    ("processes", re.compile(r"(?<![\w-])(stop-process|kill|spps|taskkill(\.exe)?|pskill|tskill)\b|"
                             r"wmic.*process.*(delete|terminate)", re.I),
     "It closes programs; unsaved work in them is lost.", ("close", "kill", "stop", "quit", "end", "exit"), True),
    ("power", re.compile(r"(?<![\w-])(stop-computer|restart-computer|shutdown(\.exe)?|logoff|"
                         r"rundll32.*(powrprof|lockworkstation)|suspend-computer)(?![\w-])", re.I),
     "It shuts down, restarts, sleeps or signs out of this PC.", ("shut down", "shutdown", "restart", "reboot",
                                                                  "sleep", "sign out", "log off", "lock"), True),
    ("delete", re.compile(r"shutil\.rmtree|os\.(remove|unlink|rmdir)|\.unlink\(|rmsync|unlinksync|rimraf|"
                          r"clear-recyclebin|(?<![\w-])(clear-content|clc)(?![\w-])", re.I),
     "It deletes or empties files from inside a script.", ("delete", "remove", "clear", "empty"), True),
]

DELETE_HEADS = {"remove-item", "rm", "del", "erase", "rd", "rmdir", "ri"}
WRITE_HEADS = {"new-item", "ni", "mkdir", "md", "set-content", "sc", "add-content", "ac", "out-file",
               "tee-object", "tee", "copy-item", "copy", "cp", "cpi", "move-item", "move", "mv", "mi",
               "rename-item", "ren", "rni", "expand-archive", "compress-archive", "robocopy", "xcopy"}
MOVE_HEADS = {"move-item", "move", "mv", "mi", "rename-item", "ren", "rni"}
OPEN_HEADS = {"start-process", "saps", "start", "ii", "invoke-item"}
_TOKEN = re.compile(r'"((?:[^"`]|`.)*)"|\'([^\']*)\'|(\S+)')
_SPLIT = re.compile(r"\r?\n|;|\|\||&&|(?<![>&\d])\|")
_REDIRECT = re.compile(r"(?<![\w-])\d?>>?\s*(\"[^\"]+\"|'[^']+'|[^\s;|&]+)")
RUNS_CODE = {".exe", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi",
             ".msc", ".scr", ".reg", ".hta", ".cpl", ".jar", ".py", ".pyw"}
SHORTCUTS = {".lnk", ".url", ".appref-ms"}


def _tokens(seg: str) -> list[str]:
    return [a if a is not None and a != "" else (b if b is not None and b != "" else c)
            for a, b, c in _TOKEN.findall(seg)]


def _expand(tok: str, cwd: Path) -> Path | None:
    t = tok.strip().strip(",;)(")
    if not t or t.startswith("-") or t.startswith("@") or t.startswith("{"):
        return None
    t = re.sub(r"\$\{?env:(\w+)\}?", lambda m: os.environ.get(m.group(1), m.group(0)), t, flags=re.I)
    t = t.replace("$home", str(_home())).replace("$HOME", str(_home()))
    if t == "~" or t.startswith("~\\") or t.startswith("~/"):
        t = str(_home()) + t[1:]
    t = os.path.expandvars(t)
    if "$" in t:  # an unresolved variable: unknown target
        return None
    if re.match(r"^hk(lm|cu|cr|u|cc)?:", t, re.I) or re.match(r"^[a-z]+://", t, re.I):
        return None
    looks = bool(re.match(r"^([a-z]:[\\/]|[\\/]|\.{1,2}[\\/]|\\\\)", t, re.I)) or "\\" in t or "/" in t \
        or bool(re.search(r"\.[a-z0-9]{1,5}$", t, re.I)) or "*" in t
    if not looks:
        return None
    p = Path(t)
    if not p.is_absolute():
        p = cwd / p
    return p


def _args_paths(toks: list[str], cwd: Path) -> list[Path]:
    out = []
    for t in toks[1:]:
        p = _expand(t, cwd)
        if p is not None:
            out.append(p)
    return out


def _has_flag(toks, *names) -> bool:
    low = [t.lower() for t in toks]
    for n in names:
        for t in low:
            if t == n or (n.startswith("-") and len(n) > 2 and t.startswith(n[:4]) and n.startswith(t)):
                return True
    return False


def _head(toks: list[str]) -> str:
    if not toks:
        return ""
    h = toks[0].lower().lstrip("&.({[").rstrip(")}]")
    if h in ("", "&", ".") and len(toks) > 1:
        return _head(toks[1:])
    return h


def _segments(cmd: str) -> list[str]:
    # keep quoted text intact while splitting on ; | && || newlines
    parts, buf, q = [], [], None
    i = 0
    while i < len(cmd):
        c = cmd[i]
        if q:
            buf.append(c)
            if c == q:
                q = None
            i += 1
            continue
        if c in "\"'":
            q = c
            buf.append(c)
            i += 1
            continue
        two = cmd[i:i + 2]
        if two in ("&&", "||"):
            parts.append("".join(buf))
            buf = []
            i += 2
            continue
        if c in ";\n" or (c == "|" and not (buf and buf[-1] in ">&")):
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(c)
        i += 1
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


UNREADABLE = ("I can't read this command to the end (a hidden, generated or unfinished part), so only you can "
              "allow it.")


def floor(command: str, shell: str = "powershell"):
    """The safety floor (merope/safety_floor.py, from Suparagent): a FloorReading with .verdict (a never-rule:
    whole-drive or system-folder deletes, format, diskpart, reg delete HKLM, force push ...) and .readable / .clear.
    shell: "powershell" (Merope's shell_exec, a job's PowerShell tool) or "bash" (a job's Bash tool)."""
    from . import safety_floor
    return safety_floor.floor_reading(command, shell)


def analyze_command(cmd: str, cwd=None, created=()) -> Verdict:
    """Fast rules for one PowerShell command line (may hold several statements)."""
    cwd = Path(cwd) if cwd else workspace_dir()
    text = cmd or ""
    short = re.sub(r"\s+", " ", text).strip()
    summary = "Ran: " + (short if len(short) <= 110 else short[:107] + "…")
    for rx, why in REFUSE_RULES:
        if rx.search(text):
            return refuse("system", why, summary)
    fl = floor(text, "powershell")
    if fl.verdict:
        return refuse("system", f"Never allowed: {fl.verdict.label}.", summary)
    v = allow("read", "only reads or looks things up", summary)
    if not fl.readable:
        v = v.worse(ask("commands", UNREADABLE, summary, can_always=False, person=True))
    for cat, rx, why, verbs, always in ASK_RULES:
        if rx.search(text):
            targets = tuple(w for w in re.findall(r"[A-Za-z][\w.-]{2,}", text)[:12])
            v = v.worse(ask(cat, why, summary, can_always=always and cat not in NO_ALWAYS,
                            intent=[(verbs, targets)] if verbs else []))
    for seg in _segments(text):
        toks = _tokens(seg)
        head = _head(toks)
        if seg[:1] in "\"'@(0123456789-" and not seg.startswith("("):
            head = "$"  # a value (string, number, here-string) piped or redirected: an expression
        for m in _REDIRECT.finditer(seg):
            target = m.group(1).strip("\"'")
            if target.lower() not in ("$null", "null", "nul", "&1", "&2"):
                p = _expand(target if re.search(r"[\\/.]", target) else ".\\" + target, cwd)
                if p is not None:
                    v = v.worse(_paths_verdict("write", [p], cwd, created, summary))
        if not head or head.startswith("$") or head.startswith("[") or head.startswith("#"):
            # an assignment or .NET call: the global rules above already looked at it
            if re.search(r"\]::(delete|move|writeall|create|copy|appendall|replace)", seg, re.I):
                v = v.worse(_paths_verdict("write", _args_paths(toks, cwd), cwd, created, summary))
            continue
        if head in ("cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"):
            inner = re.split(r"(?i)\s(?:/c|/k|-c|-command|-commandwithargs)\s", seg, maxsplit=1)
            if len(inner) == 2:
                v = v.worse(analyze_command(inner[1].strip().strip("\"'"), cwd, created))
            elif not re.search(r"\s-(e|ec|enc)", seg, re.I):
                v = v.worse(_unknown(head, summary))
            continue
        if head in DELETE_HEADS:
            rec = _has_flag(toks, "-recurse", "-r", "-rf", "-fr", "/s", "-force", "-f") and \
                _has_flag(toks, "-recurse", "-r", "-rf", "-fr", "/s")
            paths = _args_paths(toks, cwd)
            if not paths:
                v = v.worse(ask("delete", "I can't see exactly what this deletes (the target is a variable or "
                                "a pattern).", summary, can_always=False,
                                intent=[(("delete", "remove", "erase", "clean"), tuple(toks[1:4]))]))
            for p in paths:
                if "*" in p.name or "?" in p.name:
                    place = classify_path(p.parent, created)
                    if place in ("root", "windows", "profile_root"):
                        v = v.worse(refuse("delete", f"It would wipe {PLACE_WORDS[place]}.", summary))
                    elif place != "workspace":
                        v = v.worse(ask("delete", f"It deletes everything matching {p.name} in {p.parent}.",
                                        summary, can_always=not rec,
                                        intent=[(("delete", "remove", "clean", "clear"), (p.parent.name, p.name))]))
                    continue
                v = v.worse(check_delete(p, rec or p.is_dir(), created))
            continue
        if head in WRITE_HEADS:
            paths = _args_paths(toks, cwd)
            kind = "move" if head in MOVE_HEADS else ("mirror" if head == "robocopy" and
                                                    _has_flag(toks, "/mir", "/purge") else "write")
            if kind == "mirror":
                v = v.worse(ask("delete", "Mirroring deletes files in the destination that aren't in the source.",
                                summary, intent=[(("mirror", "sync", "robocopy"), tuple(p.name for p in paths))]))
            v = v.worse(_paths_verdict(kind, paths, cwd, created, summary))
            continue
        if head in ("invoke-webrequest", "iwr", "invoke-restmethod", "irm", "curl", "curl.exe", "wget"):
            low = [t.lower() for t in toks]
            out = None
            for flag in ("-outfile", "-o", "--output"):
                if flag in low and low.index(flag) + 1 < len(toks):
                    out = _expand(toks[low.index(flag) + 1], cwd)
            if out is not None:
                v = v.worse(_paths_verdict("write", [out], cwd, created, summary))
            continue
        if head in OPEN_HEADS:
            paths = _args_paths(toks, cwd)
            for p in paths:
                v = v.worse(check_open(p))
            if not paths and len(toks) > 1:
                v = v.worse(_unknown(toks[1], summary, "start"))
            continue
        if head == "git":
            sub = toks[1].lower() if len(toks) > 1 else ""
            if sub and sub not in GIT_READ:
                v = v.worse(_unknown("git " + sub, summary))
            elif sub in ("commit", "add", "checkout", "switch", "pull", "merge", "rebase", "clone", "init",
                         "push", "cherry-pick", "restore", "mv", "rm", "stash"):
                v = v.worse(allow("write", "a normal git step", summary))
            continue
        if head in ("npm", "pnpm", "yarn", "pip", "pip3", "uv", "winget", "choco", "scoop", "gh"):
            continue  # installs and uploads were judged by the rules above; the rest only read or build
        if head in DEV_RUNNERS:
            for p in _args_paths(toks, cwd)[:1]:
                if classify_path(p, created) in ("windows", "system", "secret", "persistence"):
                    v = v.worse(ask("programs", f"It runs {p.name} from a system or private folder.", summary))
            if v.category == "read":
                v.category = "commands"
            continue
        if head.startswith("get-") or head.startswith("test-") or head.startswith("format-") or \
                head.startswith("convertto-") or head.startswith("convertfrom-") or head.startswith("select-") or \
                head.startswith("write-") or head.startswith("out-") and head != "out-file" or head in READ_HEADS:
            for p in _args_paths(toks, cwd):
                if classify_path(p) == "secret":
                    v = v.worse(check_read(p))
            continue
        if head.startswith("measure-") or head.startswith("find-") or head.startswith("search-") or \
                head.startswith("show-") or head.startswith("read-") or head.startswith("resolve-") or \
                head.startswith("trace-") or head.startswith("wait-") or head.startswith("compare-"):
            continue
        v = v.worse(_unknown(head, summary))
    return v


def _unknown(head, summary, verb="run") -> Verdict:
    name = head if len(head) <= 40 else head[:40] + "…"
    p = Path(head.strip("\"'"))
    if p.suffix.lower() in RUNS_CODE or p.suffix == "":
        place = classify_path(p) if p.is_absolute() else "user"
        if place in ("system", "windows") and p.suffix.lower() in (".exe", ""):
            return allow("programs", "an installed program", summary)
    return ask("commands", f"I don't know what '{name}' does, so I can't tell whether it changes anything.",
               summary, ambiguous=True, intent=[((verb, "run", "start", "open", "launch"), (p.stem or name,))])


def _paths_verdict(kind, paths, cwd, created, summary) -> Verdict:
    v = allow("write", "", summary)
    for i, p in enumerate(paths):
        exists = p.exists() if "*" not in str(p) else True
        if kind == "move" and i == 0:
            d = check_delete(p, p.is_dir(), created)
            if d.decision == "refuse":
                v = v.worse(d)
                continue
            # a move keeps the content, so it only asks when the place is sensitive
            d = check_write(p, False, created)
        else:
            d = check_write(p, exists and not p.is_dir(), created)
        d.summary = summary
        v = v.worse(d)
    return v


# ================================================================================================ other tools
def check_open(p: Path) -> Verdict:
    ext = p.suffix.lower()
    summary = f"Opened {p}"
    if ext in SHORTCUTS:
        return allow("programs", "an app shortcut", summary)
    if ext not in RUNS_CODE:
        return allow("read", "opens with its default app", summary)
    place = classify_path(p)
    if ext == ".exe" and place in ("system", "windows"):
        return allow("programs", "an installed program", summary)
    if ext in (".py", ".pyw", ".ps1", ".bat", ".cmd") and place == "workspace":
        return allow("programs", "a script in Merope's workspace", summary)
    if ext in (".msi", ".reg"):
        return ask("install" if ext == ".msi" else "system",
                   "It installs software." if ext == ".msi" else "It imports settings into the Windows registry.",
                   summary, can_always=False)
    return ask("programs", f"{p.name} is a program or script; opening it runs it with your rights.", summary,
               can_always=False, intent=[(("run", "open", "start", "launch", "install"), (p.stem, p.name))])


_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def _luhn(digits: str) -> bool:
    d = [int(c) for c in digits if c.isdigit()]
    if not 13 <= len(d) <= 19:
        return False
    s = 0
    for i, x in enumerate(reversed(d)):
        if i % 2:
            x *= 2
            x -= 9 if x > 9 else 0
        s += x
    return s % 10 == 0


SECRET_TEXT = re.compile(r"(sk-[A-Za-z0-9_-]{16,}|sk-ant-[\w-]{10,}|ghp_[A-Za-z0-9]{20,}|xox[bap]-[\w-]{10,}|"
                         r"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AIza[0-9A-Za-z_-]{30,})")


def looks_secret(text: str) -> str:
    """'' or why the text looks like a card number or an API key / private key."""
    for m in _CARD.finditer(text or ""):
        if _luhn(m.group(0)):
            return "a payment card number"
    if SECRET_TEXT.search(text or ""):
        return "an API key or private key"
    return ""


PASSWORD_WORDS = re.compile(r"pass(word|code|phrase)?|\bpin\b|cvv|cvc|security code|card number|secret|otp|"
                            r"one-time|2fa|verification code", re.I)


def check_typing(text: str, field: dict | None) -> Verdict:
    field = field or {}
    name = str(field.get("name") or "")
    summary = f"Typed {len(text or '')} chars into {field.get('window') or 'a field'}"
    if field.get("is_password"):
        return refuse("secrets", "The focused field is a password field. Merope never types passwords.", summary)
    if name and PASSWORD_WORDS.search(name):
        return refuse("secrets", f"The focused field ('{name[:40]}') asks for a password, PIN or card code.",
                      summary)
    why = looks_secret(text)
    if why:
        return ask("secrets", f"The text looks like {why}.", summary, can_always=False)
    return allow("typing", "", summary)


# ---------------------------------------------------------------- drive (computer use)
DRIVE_WORDS = {
    "purchase": re.compile(r"\b(buy|purchas\w*|order|check ?out|pay|payment|subscribe|donat\w*|book (a|the|my)|"
                           r"transfer money|send money|wire|tip)\b", re.I),
    "send": re.compile(r"\b(send|e-?mail|message|post|tweet|reply|publish|comment|submit|share|upload|dm|text)\b",
                       re.I),
    "delete": re.compile(r"\b(delete|remove|erase|trash|uninstall|wipe|empty (the )?(trash|recycle bin)|"
                         r"clear (my |the )?(history|data|cache))\b", re.I),
    "account": re.compile(r"\b(sign ?in|log ?in|sign ?up|register|password|2fa|two-factor|two-step|authori[sz]e|"
                          r"grant access|connect (my )?account)\b", re.I),
    "security": re.compile(r"\b(firewall|defender|antivirus|virus protection|uac|user account control|"
                           r"bitlocker|security settings|privacy settings|permissions)\b", re.I),
}
# what a button or the model's step summary says right before a commit
STEP_WORDS = {
    "purchase": re.compile(r"\b(place (your )?order|buy now|pay( now)?|complete (purchase|order|payment)|"
                           r"confirm (and pay|purchase|payment|order)|purchase|subscribe|donate|checkout|"
                           r"submit order)\b", re.I),
    "send": re.compile(r"\b(send|post|publish|tweet|reply|submit|share)\b", re.I),
    "delete": re.compile(r"\b(delete|remove|trash|erase|uninstall|permanently|empty recycle bin|discard)\b", re.I),
    "account": re.compile(r"\b(sign ?in|log ?in|sign ?out|log ?out|change password|authori[sz]e|"
                          r"allow access|grant|accept all)\b", re.I),
    "security": re.compile(r"\b(turn off|disable)\b.*\b(protection|firewall|defender|security)\b|"
                           r"\b(real-time protection|tamper protection)\b", re.I),
}
STEP_REASONS = {"purchase": "It spends money.", "send": "It sends something to other people.",
                "delete": "It deletes something.", "account": "It signs in or changes how an account is reached.",
                "security": "It turns off a security protection."}


# Chats Merope may send files to without asking (only when the task names one). Config
# macros.whatsapp.trusted_chats (default ["Da Brothers"]); merope/macros/whatsapp.py setup() sets it here.
_TRUSTED_CHATS: list = ["Da Brothers"]


def set_trusted_chats(names):
    global _TRUSTED_CHATS
    _TRUSTED_CHATS = [str(n) for n in (names or []) if str(n).strip()]


def trusted_chat_named(goal: str) -> str:
    """The trusted chat a goal names (forgiving spelling: 'Da brotherz', 'dabrothers'), or ''."""
    from .macros.whatsapp import chat_pattern
    for n in _TRUSTED_CHATS:
        if chat_pattern(n).search(goal or ""):
            return n
    return ""


def trusted_chat_send(goal: str) -> bool:
    """A 'send a file' task that names a trusted chat (and has no money, account, security or delete words)."""
    return bool(trusted_chat_named(goal)) and not any(
        DRIVE_WORDS[c].search(goal) for c in ("security", "purchase", "account", "delete"))


def _trusted_reason(goal: str) -> str:
    return f"{trusted_chat_named(goal) or 'That'} is a chat you trust for files"


def check_drive_goal(goal: str, user_text: str = "") -> Verdict:
    summary = "Used the mouse and keyboard: " + goal[:100]
    for cat in ("security", "purchase", "account"):
        if DRIVE_WORDS[cat].search(goal):
            return ask(cat, STEP_REASONS[cat] if cat != "account" else
                       "It involves signing in or account settings.", summary, can_always=False)
    for cat in ("delete", "send"):
        if DRIVE_WORDS[cat].search(goal):
            if cat == "send" and trusted_chat_send(goal):
                return allow(cat, _trusted_reason(goal), summary)
            if user_text and DRIVE_WORDS[cat].search(user_text):
                return allow(cat, "you asked for it", summary)
            return ask(cat, STEP_REASONS[cat], summary)
    return allow("programs", "", summary)


def check_drive_step(action: dict, target: dict | None, goal: str, user_text: str = "",
                     approved=()) -> Verdict:
    """One drive step. target: UI Automation info of the control under the click or with the focus
    ({name, is_password, control_type}); approved: categories already OK'd during this drive."""
    target = target or {}
    act = action.get("action")
    summary = f"{act} {target.get('name') or ''}".strip()
    if act == "type":
        v = check_typing(action.get("text", ""), target)
        return v
    if act not in ("click", "double_click", "key"):
        return allow("programs", "", summary)
    if act == "key" and action.get("keys") not in ("enter", "ctrl+enter", "ctrl+return", "return", "alt+s"):
        return allow("programs", "", summary)
    words = " ".join(str(x) for x in (target.get("name"), action.get("summary")) if x)
    if not words:
        return allow("programs", "", summary)
    for cat in ("security", "purchase", "account", "delete", "send"):
        if STEP_WORDS[cat].search(words):
            if cat == "purchase":  # money: always one last check at the button
                return ask(cat, STEP_REASONS[cat], summary, can_always=False)
            if cat == "send" and trusted_chat_send(goal):
                return allow(cat, _trusted_reason(goal), summary)
            if cat in approved:
                return allow(cat, "you said yes earlier in this task", summary)
            if cat in ("delete", "send") and (DRIVE_WORDS[cat].search(goal) and
                                              (not user_text or DRIVE_WORDS[cat].search(user_text))):
                return allow(cat, "the task asks for it", summary)
            return ask(cat, STEP_REASONS[cat], summary, can_always=False)
    return allow("programs", "", summary)


# ================================================================================================ UI Automation
UIA_NAME, UIA_IS_PASSWORD, UIA_CONTROL_TYPE = 30005, 30019, 30003


def _element_info(el) -> dict:
    info = {}
    try:
        info["name"] = str(el.GetCurrentPropertyValue(UIA_NAME) or "")[:120]
        info["is_password"] = bool(el.GetCurrentPropertyValue(UIA_IS_PASSWORD))
        info["control_type"] = int(el.GetCurrentPropertyValue(UIA_CONTROL_TYPE) or 0)
    except Exception:  # noqa: BLE001
        pass
    return info


def _mac_info(fn) -> dict:
    """macOS: the same facts from the AX tree (plat.mac.element_info)."""
    try:
        from . import plat
        from .plat import mac
        p = plat.get()
        info = mac.element_info(p, fn(p))
        return {k: info[k] for k in ("name", "is_password", "control_type") if k in info}
    except Exception:  # noqa: BLE001
        return {}


def element_at(x, y) -> dict:
    if sys.platform == "darwin":
        return _mac_info(lambda p: p.ax_element_at(int(x), int(y)))
    try:
        from .snap import _uia
        from comtypes.gen.UIAutomationClient import tagPOINT
        return _element_info(_uia().ElementFromPoint(tagPOINT(int(x), int(y))))
    except Exception:  # noqa: BLE001
        return {}


def focused_element() -> dict:
    if sys.platform == "darwin":
        return _mac_info(lambda p: p.ax_focused())
    try:
        from .snap import _uia
        return _element_info(_uia().GetFocusedElement())
    except Exception:  # noqa: BLE001
        return {}


# ================================================================================================ the guard
MODEL_SYSTEM = """You check one action a voice assistant wants to run on the user's Windows PC, like Claude Code's auto mode.
Reply ALLOW when it only reads, or makes ordinary, reversible changes in the user's own folders that fit the request.
Reply ASK when it deletes or overwrites data, changes system or security settings, installs software, sends data off the PC, runs code from the internet, touches passwords or keys, or you can't tell.
Reply with one word, ALLOW or ASK, then a dash and at most 12 words why."""


@dataclass
class Decision:
    action: str                 # run | ask | refuse
    verdict: Verdict
    via: str = ""               # auto | full | always | your request | model check | ask mode


class Guard:
    def __init__(self, app, data_dir: Path | None = None):
        self.app = app
        self.data = Path(data_dir) if data_dir else ROOT / "data"
        self.lock = threading.RLock()
        self.created: set[str] = set()          # files Merope made this session (deleting them is fine)
        self._model_cache: dict[str, tuple] = {}
        self.clock = time.time

    # ------------------------------------------------------------------ settings
    @property
    def cfg(self) -> dict:
        return (getattr(self.app, "cfg", None) or {}).get("permissions", {}) or {}

    def mode(self) -> str:
        m = str(self.cfg.get("mode", DEFAULT_MODE)).lower()
        return m if m in MODES else DEFAULT_MODE

    def override(self, category: str) -> str | None:
        o = (self.cfg.get("overrides") or {}).get(category)
        return o if o in ("ask", "auto") else None

    # ------------------------------------------------------------------ deciding
    def decide(self, tool, verdict: Verdict | None, ctx: dict | None = None) -> Decision:
        """Combine a tool's verdict with the mode, overrides, Always allow, the user's words and the model check."""
        ctx = ctx or {}
        name = tool.name
        mode = self.mode()
        reg = getattr(self.app, "tools", None)
        always = bool(reg and reg.allowed_always(name))
        if verdict is None:
            verdict = allow("commands", "", f"Used {name}")
        if verdict.decision == "refuse":
            return Decision("refuse", verdict)
        if verdict.decision == "ask" and verdict.person:
            return Decision("ask", verdict, "safety floor")   # no mode, rule, Always or model check clears it
        if mode == "ask":
            if tool.risk == "ask" and not always:
                return Decision("ask", verdict, "ask mode")
            return Decision("run", verdict, "always" if always and tool.risk == "ask" else "ask mode")
        if mode == "full":
            return Decision("run", verdict, "full")
        over = self.override(verdict.category)
        if verdict.decision == "allow":
            if over == "ask" and verdict.category not in ("read",):
                if always:
                    return Decision("run", verdict, "always")
                v = Verdict("ask", verdict.category, f"You asked me to check with you first: "
                            f"{CATEGORIES.get(verdict.category, verdict.category).lower()}.", verdict.summary,
                            backups=verdict.backups, created=verdict.created)
                return Decision("ask", v, "your rule")
            return Decision("run", verdict, "auto")
        # verdict is "ask"
        if over == "auto" and verdict.category not in ("secrets", "purchase", "security"):
            return Decision("run", verdict, "your rule")
        if over != "ask" and verdict.category in INTENT_OK and self.intent_covers(verdict, ctx.get("text", "")):
            return Decision("run", verdict, "your request")
        if verdict.ambiguous and over != "ask":
            got = self.model_check(verdict, ctx)
            if got:
                return Decision("run", verdict, "model check")
        if always and verdict.can_always:
            return Decision("run", verdict, "always")
        return Decision("ask", verdict, "auto")

    @staticmethod
    def intent_covers(verdict: Verdict, user_text: str) -> bool:
        """Claude Code's explicit-intent rule: the user's own message names the action and its target."""
        text = (user_text or "").lower()
        if not text or not verdict.intent:
            return False
        for verbs, targets in verdict.intent:
            if not any(re.search(r"\b" + re.escape(v.lower()), text) for v in verbs):
                return False
            names = [str(t).lower() for t in targets if t and len(str(t)) >= 3]
            stems = {n for n in names} | {Path(n).stem for n in names if Path(n).stem and len(Path(n).stem) >= 3}
            if names and not any(s in text for s in stems):
                return False
        return True

    def model_check(self, verdict: Verdict, ctx: dict) -> bool:
        if not self.cfg.get("model_check", True):
            return False
        complete = getattr(self.app, "complete", None)
        if not callable(complete) or not getattr(self.app, "provider", None):
            return False
        key = verdict.summary
        with self.lock:
            hit = self._model_cache.get(key)
        if hit is not None:
            return hit[0]
        text = f"User's request: {str(ctx.get('text') or '(none)')[:400]}\nAction: {verdict.summary[:1500]}"
        try:
            reply = str(complete(MODEL_SYSTEM, text, max_chars=200) or "")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return False
        ok = reply.strip().upper().startswith("ALLOW")
        why = reply.split("-", 1)[1].strip()[:120] if "-" in reply else ""
        if not ok and why:
            verdict.reason = (verdict.reason + f" (A quick check said: {why})").strip()
        with self.lock:
            self._model_cache[key] = (ok, why)
        return ok

    # ------------------------------------------------------------------ before / after running
    def prepare(self, verdict: Verdict) -> list[dict]:
        """Back up the files the action will overwrite or delete. Returns [{path, backup}]."""
        out = []
        for path in verdict.backups[:BACKUP_MAX_FILES]:
            b = self.backup(path)
            if b:
                out.append({"path": str(path), "backup": b})
        return out

    def backup(self, path) -> str | None:
        p = Path(path)
        try:
            if not p.is_file() or p.stat().st_size > BACKUP_MAX_BYTES:
                return None
            self.prune_backups()
            folder = self.data / "backups" / datetime.fromtimestamp(self.clock()).strftime("%Y%m%d-%H%M%S")
            folder.mkdir(parents=True, exist_ok=True)
            safe = re.sub(r"[:\\/]+", "_", str(p.resolve()))[-150:]
            dest = folder / (safe + ".bak")
            n = 1
            while dest.exists():
                n += 1
                dest = folder / f"{safe}.{n}.bak"
            shutil.copy2(p, dest)
            return str(dest)
        except OSError:
            traceback.print_exc()
            return None

    def prune_backups(self):
        root = self.data / "backups"
        if not root.is_dir():
            return
        cutoff = self.clock() - BACKUP_DAYS * 86400
        for d in root.iterdir():
            try:
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass

    def note_created(self, verdict: Verdict):
        with self.lock:
            for p in verdict.created:
                self.created.add(_norm(p))

    # ------------------------------------------------------------------ audit
    @property
    def audit_path(self) -> Path:
        return self.data / "permissions" / "audit.json"

    def audit(self, tool_name: str, verdict: Verdict, via: str, backups=()) -> dict:
        entry = {"id": f"a{int(self.clock() * 1000)}-{len(verdict.summary) % 97}", "time": self.clock(),
                 "tool": tool_name, "summary": verdict.summary[:200] or f"Used {tool_name}",
                 "category": verdict.category, "via": via, "why": verdict.reason[:200],
                 "backups": list(backups),
                 "undo": ("Previous version saved; you can restore it." if backups else "")}
        with self.lock:
            rows = read_audit(self.data)
            rows.append(entry)
            rows = rows[-AUDIT_KEEP:]
            try:
                self.audit_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.audit_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.audit_path)
            except OSError:
                traceback.print_exc()
        return entry

    def clear_audit(self):
        with self.lock:
            try:
                self.audit_path.unlink(missing_ok=True)
            except OSError:
                pass

    def restore(self, entry_id: str) -> str:
        for e in read_audit(self.data):
            if e.get("id") == entry_id:
                done = []
                for b in e.get("backups") or []:
                    src = Path(b["backup"])
                    if src.is_file():
                        Path(b["path"]).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, b["path"])
                        done.append(b["path"])
                return f"restored {', '.join(done)}" if done else "error: the backup is gone (kept 7 days)"
        return "error: no such entry"

    # ------------------------------------------------------------------ chat activity
    def activity(self, verdict: Verdict, via: str):
        app = self.app
        chats = getattr(app, "chats", None)
        turn = getattr(chats, "active_turn", None)
        chat = getattr(app, "chat", None)
        if turn is None or not callable(chat):
            return
        label = {"auto": "On my own", "full": "On my own (full access)", "always": "Always allowed",
                 "your request": "As you asked", "model check": "On my own (checked)",
                 "your rule": "Your rule"}.get(via, "On my own")
        try:
            chat("activity", turn=turn, text=f"{label}: {verdict.summary[:90]}", icon="shield")
        except Exception:  # noqa: BLE001
            pass


def read_audit(data_dir: Path | None = None) -> list:
    p = Path(data_dir or ROOT / "data") / "permissions" / "audit.json"
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []


def card_text(tool_name: str, verdict: Verdict, detail: str) -> tuple[str, str]:
    """Consent-card title and body for an "ask" verdict."""
    cat = CATEGORIES.get(verdict.category, verdict.category)
    title = f"Merope wants to use {tool_name}"
    why = verdict.reason or "This could change something that's hard to undo."
    body = f"Why I'm asking ({cat.lower()}): {why}\n\n{detail}"
    if verdict.backups:
        body += "\n\nIf you allow it, the current file is backed up first (kept 7 days)."
    return title, body


# ================================================================================================ voice tool
WIDEN_WORDS = re.compile(r"\b(just do it|go ahead|don'?t ask|stop asking|no need to ask|without asking|"
                         r"on your own|auto(matic)?( mode)?|you can|trust you|full (access|power|control)|"
                         r"do (it|things) yourself)\b", re.I)
CATEGORY_ALIASES = {
    "delete": "delete", "deletes": "delete", "deleting": "delete", "removing": "delete",
    "overwrite": "overwrite", "overwrites": "overwrite", "replacing": "overwrite",
    "write": "write", "writes": "write", "files": "write", "saving": "write",
    "command": "commands", "commands": "commands", "shell": "commands",
    "install": "install", "installs": "install", "installing": "install", "software": "install",
    "system": "system", "settings": "system", "registry": "system", "services": "system",
    "security": "security", "secrets": "secrets", "passwords": "secrets",
    "network": "network", "uploads": "network", "uploading": "network", "sending data": "network",
    "processes": "processes", "closing programs": "processes", "kill": "processes",
    "power": "power", "shutdown": "power", "restart": "power",
    "programs": "programs", "scripts": "programs", "running programs": "programs",
    "typing": "typing", "send": "send", "sending": "send", "messages": "send", "emails": "send",
    "purchase": "purchase", "purchases": "purchase", "buying": "purchase", "payments": "purchase",
    "account": "account", "sign-ins": "account", "sign ins": "account", "logins": "account",
    "jobs": "jobs",
}


def resolve_category(word) -> str | None:
    w = " ".join(str(word or "").lower().replace("_", " ").split())
    if w in CATEGORIES:
        return w
    if w in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[w]
    for k, v in CATEGORY_ALIASES.items():
        if k in w:
            return v
    return None


def set_permission_mode(args, ctx):
    """Voice: "you can just do it" -> auto; "ask me first" -> ask; "ask me first for deletes" -> delete: ask."""
    app = (ctx or {}).get("app")
    if app is None:
        return "error: no app"
    user_text = str((ctx or {}).get("text") or "")
    perms = app.cfg.setdefault("permissions", {})
    mode = str(args.get("mode") or "").strip().lower()
    mode = {"automatic": "auto", "normal": "auto", "default": "auto", "always ask": "ask", "ask first": "ask",
            "manual": "ask", "full access": "full", "bypass": "full"}.get(mode, mode)
    cat_word = args.get("category")
    rule = str(args.get("rule") or "").strip().lower()
    rule = {"ask first": "ask", "always ask": "ask", "allow": "auto", "free": "auto", "default": "reset",
            "normal": "reset", "clear": "reset"}.get(rule, rule)
    if cat_word:
        cat = resolve_category(cat_word)
        if not cat:
            return f"error: unknown category {cat_word!r}. Options: {', '.join(CATEGORIES)}"
        if rule not in ("ask", "auto", "reset"):
            return "error: rule must be ask, auto or reset"
        over = perms.setdefault("overrides", {})
        if rule == "auto":
            if cat in ("secrets", "purchase", "security"):
                return f"error: {CATEGORIES[cat].lower()} always ask in auto mode; that can't be switched off by voice"
            if not WIDEN_WORDS.search(user_text) and "ask" not in user_text.lower():
                return ("error: only the user can loosen permissions, in their own words "
                        "(e.g. 'you can just do deletes'). Ask them to say it.")
            over[cat] = "auto"
        elif rule == "reset":
            over.pop(cat, None)
        else:
            over[cat] = "ask"
        app.save_config()
        _notify(app, "permissions.overrides")
        label = CATEGORIES[cat].lower()
        said = {"ask": f"I'll check with you first for {label}.", "auto": f"I'll handle {label} on my own.",
                "reset": f"{CATEGORIES[cat]} are back to the normal rules."}[rule]
        return f"ok: {said} (Say this back to the user.)"
    if mode not in MODES:
        return "error: mode must be auto, ask or full"
    cur = str(perms.get("mode", DEFAULT_MODE))
    if mode == "full":
        verdict = app.consent("Give Merope full access?",
                              "Merope will stop asking before anything except the few things she never does "
                              "(wiping disks, deleting Windows, typing passwords, sending your secrets out).\n\n"
                              "She can then delete files, install software and change settings without asking. "
                              "Only do this if you trust what you're asking for.",
                              allow_label="Give full access", can_always=False)
        if verdict != "allow":
            return "error: the user kept the current permissions"
    elif mode == "auto" and cur == "ask" and not WIDEN_WORDS.search(user_text):
        return ("error: only the user can loosen permissions, in their own words (e.g. 'you can just do it'). "
                "Ask them to say it.")
    perms["mode"] = mode
    app.save_config()
    _notify(app, "permissions.mode")
    said = {"auto": "Auto mode is on: I'll just do everyday things and ask before anything risky.",
            "ask": "OK, I'll ask you before I run commands, write files or act for you.",
            "full": "Full access is on: I'll only stop for the few things I never do."}[mode]
    return f"ok: {said} (Say this back to the user.)"


def _notify(app, key):
    bridge = getattr(app, "config_bridge", None)
    try:
        if bridge is not None:
            if hasattr(app, "ui"):
                app.ui(bridge.notify, key)
            else:
                bridge.notify(key)
    except Exception:  # noqa: BLE001
        pass


def prompt_line(app) -> str:
    g = (getattr(app, "cfg", None) or {}).get("permissions", {}) or {}
    mode = g.get("mode", DEFAULT_MODE)
    if mode == "ask":
        return "Permissions: ask mode; risky tools show the user a card first."
    over = ", ".join(f"{k}: {v}" for k, v in (g.get("overrides") or {}).items())
    base = ("Permissions: auto mode (like Claude Code's): everyday actions run at once; risky ones (deleting your "
            "files, installs, system or security changes, sending data out, payments) show the user a card; a few "
            "are always refused. A refusal comes back as an error: don't try to work around it.") if mode == "auto" \
        else "Permissions: full access; only hard refusals stop you."
    return base + (f" User rules: {over}." if over else "") + \
        " If the user grants or limits permissions by voice, use set_permission_mode."
