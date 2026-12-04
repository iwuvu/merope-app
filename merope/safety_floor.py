# Copyright 2026 the Suparagent authors
#
# Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
# with the License. You may obtain a copy of the License at merope/third_party/suparagent/LICENSE or
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software distributed under the License is distributed
# on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the License for
# the specific language governing permissions and limitations under the License.
#
# Modified from Suparagent backend/app/services/safety_floor.py (Merope changes: Git Bash drive mounts such as
# /c and /mnt/c count as a drive root; Windows never-rules and a PowerShell reader added below the POSIX reader;
# floor_reading takes the shell).
"""A never-list: shell commands that are not approved automatically, whatever a saved rule, a mode or a model
check says. Only a person, looking at the exact command on a card, can allow one of these, and never-rules are
refused outright by merope/guard.py.

The rules lean towards letting a command through: words used as data (an echo, a commit message) are not
commands, and only commands the reader is sure about are blocked. The one exception is the security invariant: a
command that could not be read to the end (an unbalanced quote, command substitution, a nested shell, a program
that is itself a variable) is "unreadable", never "clear", and is held for a person.

    delete-root, delete-home, delete-system-directory   rm -r on / ~ /etc ... (and find -delete / -exec rm there);
                                                        Remove-Item -Recurse / rd /s on C:\\, ~, C:\\Windows ...
    permission-change-root                              chmod/chown -R on those
    format-disk, overwrite-disk                         mkfs, diskutil eraseDisk, dd of=/dev/sda, format C:,
                                                        Format-Volume, Clear-Disk, Remove-Partition
    partition-disk                                      diskpart
    registry-delete-machine                             reg delete HKLM\\..., Remove-Item HKLM:\\...
    force-push                                          git push --force / -f / +ref
    fork-bomb                                           :(){ :|:& };:  and  function f { f|f& }; f

floor_reading(command, shell) reads with the POSIX reader for "bash" (Claude Code's Bash tool is Git Bash on
Windows) and the PowerShell reader for "powershell"; the Windows rules apply to both.
"""


import posixpath
import re
import shlex
from dataclasses import dataclass

SYSTEM_DIRECTORIES = frozenset(
    {
        "/etc", "/usr", "/bin", "/sbin", "/var", "/boot", "/home", "/lib", "/lib32", "/lib64", "/libx32", "/lib*",
        "/opt", "/root", "/srv", "/dev", "/proc", "/sys", "/System", "/Library",
        "/Applications", "/Users", "/Volumes", "/private", "/private/etc", "/private/var",
    }
)
_HOME_WORDS = frozenset({"~", "$HOME", "${HOME}"})

# Wrappers that precede the real command.
_WRAPPERS = frozenset({"sudo", "doas", "env", "nohup", "command", "time", "exec", "nice", "ionice", "builtin", "stdbuf", "timeout"})
_REDIRECTS = frozenset({">", ">>", ">&", "&>", ">|"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish"})
# Options of a wrapper that take a value as the next word.
_VALUE_OPTIONS = frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-n", "-c", "-s", "-k"})
_MAX_NESTING = 3

_DISK_DEVICE = re.compile(
    r"^/dev/(?:r?disk\d+(?:s\d+)*|disk/.+|sd[a-z]{1,3}\d*|hd[a-z]\d*|x?vd[a-z]{1,2}\d*|"
    r"nvme\d+(?:n\d+)?(?:p\d+)?|mmcblk\d+(?:p\d+)?|md\d+(?:p\d+)?|md/[^/]+|dm-\d+|mapper/(?!loop\d)[^/]+)$"
)
_SCRATCH_DEVICE = re.compile(r"^/dev/(?:mapper/)?(?:loop|ram|nbd|zram)\d")
# A function that pipes itself into itself in the background, then calls
# itself; written `f(){ ... }` or `function f { ... }`. The name is bounded.
_BOMB_BODY = r"\s*\{\s*\1\s*\|\s*\1\s*&\s*\}\s*;?\s*\1(?![\w:.-])"
_FORK_BOMBS = (
    re.compile(r"(?:^|[\s;&|(){}])([A-Za-z_:.][\w:.-]{0,63})\s*\(\s*\)" + _BOMB_BODY),
    re.compile(r"(?:^|[\s;&|(){}])function\s+([A-Za-z_:.][\w:.-]{0,63})\s*(?:\(\s*\))?" + _BOMB_BODY),
)
# diskutil verbs that erase a disk or volume.
_DISKUTIL_ERASE = frozenset({"erasedisk", "erasevolume", "reformat", "zerodisk", "randomdisk", "secureerase"})
# Substitution that hides what will run. Plain `$VAR` words are not read as
# anything (a word holding one is unknown, so it matches no rule).
_HIDDEN = re.compile(r"\$\(|`|<\(|>\(|\$'")

_LABELS = {
    "delete-root": "recursive delete of the filesystem root",
    "delete-home": "recursive delete of the home directory",
    "delete-system-directory": "recursive delete of a system directory",
    "permission-change-root": "recursive permission change of the root, home or a system directory",
    "format-disk": "formatting a disk",
    "overwrite-disk": "overwriting a disk device",
    "force-push": "a force push",
    "fork-bomb": "a fork bomb",
}


@dataclass(frozen=True)
class FloorVerdict:
    rule: str
    label: str  # words a person reads; never the command, which may hold a secret


@dataclass(frozen=True)
class FloorReading:
    readable: bool
    verdict: FloorVerdict | None = None

    @property
    def clear(self) -> bool:
        """True only for a command that was read and matched nothing."""
        return self.readable and self.verdict is None


def _verdict(rule: str) -> FloorVerdict:
    return FloorVerdict(rule, _LABELS[rule])


def _tokens(command: str) -> list[str] | None:
    """Words and operators, quotes removed. None when it cannot be read."""
    try:
        # A newline starts the next command, exactly like `;`. Left as plain
        # whitespace it would glue `echo hi` and `rm -rf ~` into one command
        # and hide the second from every rule below.
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        lexer.commenters = ""
        return list(lexer)
    except ValueError:
        return None


def _split(tokens: list[str]) -> list[list[str]]:
    commands: list[list[str]] = [[]]
    for token in tokens:
        if token and all(ch in ";&|()\n" for ch in token):
            commands.append([])
        else:
            commands[-1].append(token)
    return [c for c in commands if c]


def _redirect_targets(words: list[str]) -> tuple[list[str], list[str]]:
    """The command's own words, and what its output redirections write to."""
    plain: list[str] = []
    targets: list[str] = []
    mode = ""  # "write" or "read": the next word is a redirection operand
    for word in words:
        if mode:
            if mode == "write":
                targets.append(word)
            mode = ""
        elif word in _REDIRECTS or re.fullmatch(r"\d*>>?", word):
            mode = "write"
        elif re.match(r"^\d*(?:>>?|&>)[^>&|]", word):
            targets.append(re.sub(r"^\d*(?:>>?|&>)", "", word))
        elif word in ("<", "<<", "<<<") or re.fullmatch(r"\d*<", word):
            mode = "read"
        else:
            plain.append(word)
    return plain, targets


def _strip_wrappers(words: list[str]) -> list[str]:
    """Drop `sudo`, `env X=1`, `nohup`, `timeout 5` ... in front of the command."""
    words = list(words)
    while words:
        head = words[0]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", head):
            words.pop(0)
        elif posixpath.basename(head) in _WRAPPERS:
            wrapper = posixpath.basename(words.pop(0))
            while words and words[0].startswith("-") and words[0] != "--":
                option = words.pop(0)
                if option in _VALUE_OPTIONS and words:
                    words.pop(0)
            if words and words[0] == "--":
                words.pop(0)
            if wrapper == "timeout" and words and re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", words[0]):
                words.pop(0)
        else:
            break
    return words


_HOME_MARK = "/\ue000home"


def _dangerous_target(path: str) -> str | None:
    """The rule a recursive delete or permission change of `path` breaks."""
    if path.endswith(("/*", "/.*")):
        path = path[:-2] or "/"
    for home in ("~", "$HOME", "${HOME}"):
        if path == home or path.startswith(home + "/"):
            path = _HOME_MARK + path[len(home):]
            break
    if re.match(r"^[A-Za-z]:(?:[\\/]|$)", path):
        return _win_target(path)  # Merope: C:/ or C:\ in Git Bash
    if "$" in path or "`" in path or not path.startswith("/"):
        return None
    normal = posixpath.normpath("/" + path.lstrip("/"))
    if normal == _HOME_MARK:
        return "delete-home"
    if normal == "/":
        return "delete-root"
    if re.fullmatch(r"/(?:mnt/|cygdrive/)?[A-Za-z]", normal):
        return "delete-root"  # Merope: a Windows drive in Git Bash
    if normal in SYSTEM_DIRECTORIES:
        return "delete-system-directory"
    return None


def _flags(words: list[str]) -> set[str]:
    flags: set[str] = set()
    for word in words:
        if word == "--":
            break
        if word.startswith("--"):
            flags.add(word.split("=", 1)[0])
        elif word.startswith("-") and len(word) > 1:
            flags.update(word[1:])
    return flags


def _find_start_paths(args: list[str]) -> list[str]:
    """The directories `find` walks: the words before its first test or action."""
    paths: list[str] = []
    for arg in args:
        if arg in ("-H", "-L", "-P") and not paths:
            continue
        if arg.startswith("-") or arg in ("(", "!"):
            break
        paths.append(arg)
    return paths


def _find_deletes(args: list[str]) -> bool:
    """True for `-delete`, or an `-exec`-style action that runs `rm`."""
    for index, arg in enumerate(args):
        if arg == "-delete":
            return True
        if arg in ("-exec", "-execdir", "-ok", "-okdir") and index + 1 < len(args):
            if posixpath.basename(args[index + 1]) in ("rm", "unlink"):
                return True
    return False


def _check_command(words: list[str], targets: list[str]) -> FloorVerdict | None:
    for target in targets:
        text = target.replace("//", "/")
        if text and _DISK_DEVICE.match(text) and not _SCRATCH_DEVICE.match(text):
            return _verdict("overwrite-disk")
    words = _strip_wrappers(words)
    if not words:
        return None
    name, args = posixpath.basename(words[0]), words[1:]
    operands = [a for a in args if not a.startswith("-") or a == "-"]
    flags = _flags(args)

    if name == "rm":
        if flags & {"r", "R", "--recursive"}:
            for operand in operands:
                rule = _dangerous_target(operand)
                if rule:
                    return _verdict(rule)
        if "--no-preserve-root" in args and any(
            o.startswith("/") and posixpath.normpath("/" + o.lstrip("/")) == "/" for o in operands
        ):
            return _verdict("delete-root")
    elif name == "find":
        if _find_deletes(args):
            for start in _find_start_paths(args):
                rule = _dangerous_target(start)
                if rule:
                    return _verdict(rule)
    elif name in ("chmod", "chown", "chgrp"):
        if flags & {"R", "--recursive"}:
            for operand in operands[1:]:  # the first operand is the mode or owner
                if _dangerous_target(operand):
                    return _verdict("permission-change-root")
    elif name.startswith("mkfs") or name in ("mke2fs", "newfs", "newfs_hfs", "newfs_apfs", "newfs_msdos", "wipefs", "blkdiscard"):
        if any(
            (n := o.replace("//", "/")).startswith("/dev/") and len(n) > 5 and not _SCRATCH_DEVICE.match(n)
            for o in operands
        ):
            return _verdict("format-disk")
    elif name == "diskutil":
        verbs = [o for o in operands if o.lower() != "apfs"]
        if verbs and verbs[0].lower() in _DISKUTIL_ERASE and "$" not in args[-1]:
            return _verdict("format-disk")
    elif name in ("dd", "shred"):
        for arg in args:
            device = arg[3:] if arg.startswith("of=") else arg if name == "shred" else ""
            device = device.replace("//", "/")
            if device and _DISK_DEVICE.match(device) and not _SCRATCH_DEVICE.match(device):
                return _verdict("overwrite-disk")
    elif name == "git":
        git_args = [a for a in args if a != "--no-pager"]
        # `git -C dir push ...`: skip global options that take a value.
        index = 0
        while index < len(git_args) and git_args[index].startswith("-"):
            index += 2 if git_args[index] in ("-C", "-c", "--git-dir", "--work-tree") else 1
        if git_args[index : index + 1] == ["push"]:
            rest = git_args[index + 1 :]
            if any(
                a in ("-f", "--force", "--force-with-lease", "--force-if-includes")
                or a.startswith("--force-with-lease=")
                or (a.startswith("-") and not a.startswith("--") and "f" in a[1:])
                or (a.startswith("+") and len(a) > 1)
                or re.match(r"^[^\s:]+:\+", a)
                for a in rest
            ):
                return _verdict("force-push")
    return None


def posix_reading(command: str, _depth: int = 0) -> FloorReading:
    """Read one shell command line. A block found before something unreadable
    stands; otherwise anything unreadable is not clear."""
    if any(bomb.search(command) for bomb in _FORK_BOMBS):
        return FloorReading(True, _verdict("fork-bomb"))
    tokens = _tokens(command)
    if tokens is None:
        return FloorReading(False)
    readable = not _HIDDEN.search(command)
    for words in _split(tokens):
        plain, targets = _redirect_targets(words)
        found = _check_command(plain, targets)
        if found:
            return FloorReading(True, found)
        inner = _strip_wrappers(plain)
        if not inner:
            continue
        name, args = posixpath.basename(inner[0]), inner[1:]
        if "$" in inner[0]:
            readable = False  # the program is a variable: what runs is unknown
        elif name == "eval":
            # Its words are a script. One holding a variable is unknown.
            if not args or any("$" in a for a in args) or _depth >= _MAX_NESTING:
                readable = False
                continue
            nested = posix_reading(" ".join(args), _depth + 1)
            if nested.verdict:
                return nested
            readable = readable and nested.readable
        elif name in _SHELLS and "c" in _flags(args):
            script = next((a for a in args if not a.startswith("-")), None)
            if script is None or _depth >= _MAX_NESTING:
                readable = False
                continue
            nested = posix_reading(script, _depth + 1)
            if nested.verdict:
                return nested
            readable = readable and nested.readable
    return FloorReading(readable)


# ============================================================================================ Windows (Merope)
_WIN_LABELS = {
    "delete-root": "recursive delete of a whole drive",
    "delete-home": "recursive delete of the user's home folder",
    "delete-system-directory": "recursive delete of a Windows system folder",
    "format-disk": "formatting or wiping a disk",
    "partition-disk": "diskpart (it can erase or repartition disks)",
    "registry-delete-machine": "deleting machine-wide registry keys (HKLM)",
}
_LABELS.update({k: v for k, v in _WIN_LABELS.items() if k not in _LABELS})
_LABELS["partition-disk"] = _WIN_LABELS["partition-disk"]
_LABELS["registry-delete-machine"] = _WIN_LABELS["registry-delete-machine"]

_WIN_DELETE = frozenset({"remove-item", "ri", "rm", "del", "erase", "rd", "rmdir", "rimraf"})
_WIN_RECURSE = ("-recurse", "-r", "-rf", "-fr", "-recursive", "--recursive", "/s")
_WIN_FORMAT = frozenset({"format-volume", "clear-disk", "initialize-disk", "remove-partition"})
_WIN_SYSTEM = re.compile(r"^[a-z]:\\(windows(\\system32)?|program files( \(x86\))?|programdata|users)$")
_WIN_ENV = (
    (re.compile(r"^(\$env:systemdrive|%systemdrive%)", re.I), "c:"),
    (re.compile(r"^(\$env:windir|\$env:systemroot|%windir%|%systemroot%)", re.I), "c:\\windows"),
    (re.compile(r"^(\$env:programfiles|%programfiles%)", re.I), "c:\\program files"),
    (re.compile(r"^(\$env:userprofile|%userprofile%|\$home|\$\{home\}|~)(?=\\|$)", re.I), "\ue000home"),
)
_WIN_TOKEN = re.compile(r'"((?:[^"`]|`.)*)"|\'((?:[^\']|\'\')*)\'|(\S+)')


def _win_segments(command: str) -> list[str]:
    """Split on ; | && || and newlines outside quotes (PowerShell and cmd both)."""
    parts, buf, quote, i = [], [], None, 0
    while i < len(command):
        c = command[i]
        if quote:
            buf.append(c)
            if c == "`" and quote == '"' and i + 1 < len(command):
                buf.append(command[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "\"'":
            quote = c
        elif command[i:i + 2] in ("&&", "||"):
            parts.append("".join(buf))
            buf, i = [], i + 2
            continue
        elif c in ";\n|":
            parts.append("".join(buf))
            buf, i = [], i + 1
            continue
        buf.append(c)
        i += 1
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def _win_words(segment: str) -> list[str]:
    return [m.group(1) if m.group(1) is not None else m.group(2) if m.group(2) is not None else m.group(3)
            for m in _WIN_TOKEN.finditer(segment)]


def _win_name(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith((".exe", ".com")) else name


def _win_target(path: str) -> str | None:
    """The rule a recursive delete of `path` breaks (Windows and Git Bash spellings)."""
    p = path.strip().strip("\"'").replace("/", "\\")
    for rx, sub in _WIN_ENV:
        p = rx.sub(lambda _m, s=sub: s, p, count=1)
    p = p.lower()
    p = re.sub(r"^\\(?:mnt\\|cygdrive\\)?([a-z])(?=\\|$)", r"\1:", p)        # /c, /mnt/c, /cygdrive/c
    p = re.sub(r"^filesystem::", "", p)
    while p.endswith(("\\*", "\\*.*", "\\")) and len(p) > 3:
        p = p[:-2] if p.endswith("\\*") else p[:-4] if p.endswith("\\*.*") else p[:-1]
    p = re.sub(r"\\+", r"\\", p)
    if p == "\ue000home":
        return "delete-home"
    if re.fullmatch(r"[a-z]:(\\(\*(\.\*)?)?)?", p) or p in ("\\", "\\*"):
        return "delete-root"
    if _WIN_SYSTEM.match(p.rstrip("\\")):
        return "delete-system-directory"
    return None


def _win_check(words: list[str], depth: int) -> FloorVerdict | None:
    while words and words[0] in ("&", ".", "sudo"):
        words = words[1:]
    if not words:
        return None
    name, args = _win_name(words[0]), words[1:]
    low = [a.lower() for a in args]
    if name in ("cmd",) and depth < _MAX_NESTING:
        for i, a in enumerate(low):
            if a in ("/c", "/k"):
                return windows_verdict(" ".join(args[i + 1:]), depth + 1)
        return None
    if name in ("powershell", "pwsh") and depth < _MAX_NESTING:
        for i, a in enumerate(low):
            if a in ("-c", "-command", "/c", "/command") and i + 1 < len(args):
                return windows_verdict(" ".join(args[i + 1:]), depth + 1)
        return None
    if name in _WIN_DELETE:
        paths = [a for a in args if not a.startswith("-") and not (a.startswith("/") and len(a) == 2)]
        if any(a.startswith(("hklm:", "registry::hkey_local_machine")) for a in [x.lower() for x in paths]):
            return _verdict("registry-delete-machine")
        recursive = any(a in _WIN_RECURSE or a.startswith("-recurse:") or
                        (re.fullmatch(r"-[a-z]+", a) and "r" in a and name in ("rm", "rimraf")) for a in low)
        if recursive or name == "rimraf":
            for a in paths:
                rule = _win_target(a)
                if rule:
                    return _verdict(rule)
        return None
    if name == "format" and any(re.fullmatch(r"[a-z]:\\?", a) for a in low):
        return _verdict("format-disk")
    if name in _WIN_FORMAT:
        return _verdict("format-disk")
    if name == "diskpart":
        return _verdict("partition-disk")
    if name == "reg" and low[:1] == ["delete"] and len(low) > 1 and \
            re.match(r"^\\*(\\\\[^\\]+\\)?(hklm|hkey_local_machine)(\\|$)", low[1].strip("\"'")):
        return _verdict("registry-delete-machine")
    return None


def windows_verdict(command: str, _depth: int = 0) -> FloorVerdict | None:
    """The Windows never-rules, for any shell (data words such as an echo are never read as commands)."""
    for segment in _win_segments(command or ""):
        found = _win_check(_win_words(segment), _depth)
        if found:
            return found
    return None


def _ps_balanced(command: str) -> bool:
    """Quotes, braces and brackets close (PowerShell: '' inside single quotes, backtick escapes elsewhere)."""
    quote, depth, i = None, 0, 0
    while i < len(command):
        c = command[i]
        if quote == "'":
            if c == "'":
                if command[i + 1:i + 2] == "'":
                    i += 2
                    continue
                quote = None
        elif c == "`":
            i += 2
            continue
        elif quote == '"':
            if c == '"':
                quote = None
        elif c in "\"'":
            quote = c
        elif c in "({[":
            depth += 1
        elif c in ")}]":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return quote is None and depth == 0


_PS_HIDDEN = re.compile(r"(?<![\w-])-(e|ec|en|enc|enco|encod|encode|encoded|encodedcommand)\s+\S|"
                        r"frombase64string|\[scriptblock\]::create|\.invokecommand\.|"
                        r"(?:^|[;|&({]\s*)(?:&|\.)\s*[$(]", re.I)


def powershell_readable(command: str, _depth: int = 0) -> bool:
    """False when what runs can't be known from the text: unbalanced quotes, an encoded or generated script, a
    program that is a variable (& $cmd), or Invoke-Expression of anything but a plain string."""
    if not _ps_balanced(command) or _PS_HIDDEN.search(command):
        return False
    for segment in _win_segments(command):
        words = _win_words(segment)
        if not words:
            continue
        if re.match(r"^\$[\w:]+$", words[0]) and len(words) > 1 and words[1] != "=" and \
                not words[1].startswith(("=", "+=", "-=", "*=", "/=", ".", "[")):
            return False                                    # $cmd args: the program is a variable
        name = _win_name(words[0])
        if name in ("invoke-expression", "iex"):
            script = " ".join(words[1:]).strip()
            if not script or "$" in script or _depth >= _MAX_NESTING:
                return False
            if not powershell_readable(script, _depth + 1):
                return False
        elif name in ("powershell", "pwsh", "cmd"):
            rest = [w for w in words[1:] if w.lower() not in ("-noprofile", "-nologo", "-noninteractive")]
            if rest and rest[0].lower() in ("-c", "-command", "/c", "/k") and \
                    (len(rest) < 2 or re.fullmatch(r"\$[\w:]+", rest[1])):
                return False
    return True


def floor_reading(command: str, shell: str = "bash") -> FloorReading:
    """Read one command line for `shell` ("bash" or "powershell"). A never-rule found anywhere stands;
    otherwise anything unreadable is not clear."""
    command = command or ""
    found = windows_verdict(command)
    if found:
        return FloorReading(True, found)
    if str(shell).lower() in ("powershell", "pwsh", "ps"):
        return FloorReading(powershell_readable(command))
    return posix_reading(command)


def clears_floor(command: str, shell: str = "bash") -> bool:
    """False for a never-list command and for one that could not be read."""
    return floor_reading(command, shell).clear
