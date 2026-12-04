"""Merope keeps herself up to date from GitHub (plugin).

Every `update.check_minutes` (default 60, plus up to 5 minutes of random jitter) she looks at the newest commit on the repo's branch. When it is newer than
what she runs, she brings the new code in, installs new Python packages if requirements.txt changed, then restarts
once she is idle (merope/restart.py saves and resumes running jobs, and never cuts her off mid-sentence).

Two ways in, picked on their own:
  git      Merope runs from a git checkout (the Windows dev folder): `git fetch` + a fast-forward-only merge.
           Skipped when the checkout has uncommitted changes to tracked files, local commits, or another branch.
  archive  Merope runs from a package (Merope.app on the Mac, Merope-Setup.exe on Windows). She reads the public
           update feed (update.feed: latest.json in github.com/iwuvu/merope-releases, written by the release
           workflow): no key, no GitHub account. latest.json names the version, the commit and a tarball of the
           merope/ folder with its sha256; a download whose sha256 doesn't match is never unpacked. Only if the
           feed can't be read and a GitHub key is saved does she fall back to the private repo's API tarball.
           Only the merope/ folder is used. data/, models/, .venv/, config.json and the
           secrets are never touched. Files the old version shipped and the new one doesn't are removed
           (.manifest lists what the last update shipped). The optional key: Keychain/secrets "github", else env
           GITHUB_TOKEN, else data/github-token (moved into the Keychain on first use).

Channels (archive mode): the feed carries "channels": {"stable": {...}, "beta": {...}} (each {version, sha, epoch,
bundle, sha256}); its top-level fields are the stable build, for copies older than v1.6.2. update.channel "stable"
(default) takes stable; "beta" takes the newer of beta and stable. This Windows PC is the beta channel, the Mac and
everyone else stable. Feed controls: "withdrawn": [versions or shas] is never installed, and a copy running a withdrawn
build is offered the newest good one even if it is older; "min_version" / "max_age_days" force an update on copies
below that version or older than that many days (even with automatic updates off). Builds that failed their check
after update (merope/update_guard.py) are never installed again either.

Never at a bad moment: a downloaded update is applied, and she restarts, only when no voice conversation, running
job, open approval card or question, or speech is going on (busy_reason); otherwise she waits and tries again.

BUILD (in Merope's folder) = "<commit sha> <commit epoch>": what the package or the last update holds.
Config: "update": {"enabled": true, "check_minutes": 60, "channel": "stable", "repo": "iwuvu/Merope", "branch": "main"}.
The `update_merope` tool lets her check or update when asked.
"""
import hashlib
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import traceback
import urllib.request
from datetime import datetime
from pathlib import Path

from . import errors
from .config import ROOT

FEED = "https://raw.githubusercontent.com/iwuvu/merope-releases/main/latest.json"
DEFAULTS = {"enabled": True, "check_minutes": 60, "channel": "stable", "repo": "iwuvu/Merope", "branch": "main",
            "feed": FEED}
CHANNELS = ("stable", "beta")
JITTER_S = 300                         # up to 5 minutes added to each wait, so copies don't all ask at once
RETRY_BUSY_S = 120                     # an update waiting for a quiet moment looks again this soon
SUBDIR = "merope"                      # the folder of the repo that is Merope
BUILD = ROOT / "BUILD"
MANIFEST = ROOT / ".manifest"
TOKEN_FILE = ROOT / "data" / "github-token"
# top-level names in Merope's folder an archive update never writes or deletes
KEEP = {"data", "models", ".venv", "config.json", "secrets.bin", "bin", "python", "BUILD", ".manifest",
        ".setup-done", "Merope.exe", "launcher", "versions"}
VERSIONS = ROOT / "versions"           # archive mode: the code before each update, newest kept (rollback)
KEEP_VERSIONS = 5
SEEN = ROOT / "data" / "update_seen.json"   # the build she last started with (the "I just updated" notice)
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
IDLE_CHECKS = 3                        # idle this many checks in a row (10 s apart) before restarting

_lock = threading.Lock()
state = {"last_check": 0.0, "status": "not checked yet", "pending_restart": False, "running": "", "deferred": "",
         "forced": False}


def log(msg):
    print(f"[update] {msg}", flush=True)


def settings(cfg: dict | None) -> dict:
    s = {**DEFAULTS, **((cfg or {}).get("update") or {})}
    if str(s.get("channel") or "").lower() not in CHANNELS:
        s["channel"] = "stable"
    s["channel"] = str(s["channel"]).lower()
    return s


def next_wait(s: dict, rng=random) -> float:
    """Seconds to the next check: check_minutes (at least 5) plus up to JITTER_S of jitter."""
    try:
        minutes = int(s.get("check_minutes") or DEFAULTS["check_minutes"])
    except (TypeError, ValueError):
        minutes = DEFAULTS["check_minutes"]
    return max(5, minutes) * 60 + rng.uniform(0, JITTER_S)


# ------------------------------------------------------------------------------------------------ what runs now
def read_build(path: Path | None = None) -> tuple[str, int]:
    path = path or BUILD
    try:
        sha, _, t = path.read_text(encoding="utf-8").strip().partition(" ")
        return sha, int(t or 0)
    except (OSError, ValueError):
        return "", 0


def write_build(sha: str, epoch: int, path: Path = BUILD):
    path.write_text(f"{sha} {int(epoch)}\n", encoding="utf-8")


def repo_root() -> Path | None:
    """The git checkout Merope runs from, or None (a package)."""
    top = ROOT.parent
    return top if (top / ".git").exists() and shutil.which("git") else None


def mode() -> str:
    return "git" if repo_root() else "archive"


# ------------------------------------------------------------------------------------------------ git mode
def _git(*args, timeout=60) -> str:
    r = subprocess.run(["git", "-C", str(repo_root()), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, creationflags=NO_WINDOW,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if r.returncode:
        raise RuntimeError(f"git {args[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def git_check(branch: str) -> dict:
    _git("fetch", "--quiet", "origin", branch, timeout=120)
    head, remote = _git("rev-parse", "HEAD"), _git("rev-parse", f"origin/{branch}")
    behind = int(_git("rev-list", "--count", f"HEAD..origin/{branch}") or 0)
    ahead = int(_git("rev-list", "--count", f"origin/{branch}..HEAD") or 0)
    on = _git("rev-parse", "--abbrev-ref", "HEAD")
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no"))
    blocked = ("local changes not committed" if dirty else f"{ahead} local commit(s) not pushed" if ahead
               else f"on branch {on}, not {branch}" if on != branch else "")
    return {"current": head, "latest": remote, "behind": behind, "blocked": blocked}


def git_apply(info: dict, branch: str) -> dict:
    old = info["current"]
    _git("merge", "--ff-only", "--quiet", f"origin/{branch}")
    changed = _git("diff", "--name-only", old, "HEAD").splitlines()
    ours = [c for c in changed if c.startswith(SUBDIR + "/")]
    return {"code_changed": bool(ours), "requirements": f"{SUBDIR}/requirements.txt" in changed,
            "files": len(ours)}


# ------------------------------------------------------------------------------------------------ archive mode
def token() -> str:
    from . import secrets
    try:
        tok = secrets.get_key("github")
    except Exception:  # noqa: BLE001
        tok = ""
    tok = tok or os.environ.get("GITHUB_TOKEN", "")
    if not tok and TOKEN_FILE.exists():
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
        try:   # into the Keychain / DPAPI store, then the plain file goes
            secrets.set_key("github", tok)
            if secrets.get_key("github") == tok:
                TOKEN_FILE.unlink()
        except Exception:  # noqa: BLE001
            pass
    return tok


def _api(url: str, tok: str, accept="application/vnd.github+json", timeout=60) -> bytes:
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "merope-updater",
                                               "X-GitHub-Api-Version": "2022-11-28",
                                               **({"Authorization": f"Bearer {tok}"} if tok else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def archive_check(repo: str, branch: str, tok: str) -> dict:
    if not tok:
        raise RuntimeError("no GitHub key for updates (the repo is private): add one in the Mac setup window, "
                           "or tell me to save it as the 'github' key")
    c = json.loads(_api(f"https://api.github.com/repos/{repo}/commits/{branch}", tok))
    when = c["commit"]["committer"]["date"]
    epoch = int(datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp())
    cur, cur_t = read_build()
    newer = c["sha"] != cur and epoch >= cur_t
    return {"current": cur, "latest": c["sha"], "latest_t": epoch, "behind": 1 if newer else 0, "blocked": ""}


def current_version(root: Path | None = None) -> str:
    try:
        return ((root or ROOT) / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def vtuple(v) -> tuple:
    """'v1.6.2' / '1.6.2-beta.1' -> (1, 6, 2); unreadable -> ()."""
    import re
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", str(v or ""))
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def _entry(e) -> dict | None:
    """A feed entry {version, sha, epoch, bundle, sha256}, checked, or None."""
    if not isinstance(e, dict) or not e.get("sha") or not e.get("bundle") or not e.get("sha256"):
        return None
    try:
        return {"version": str(e.get("version") or ""), "sha": str(e["sha"]), "epoch": int(e["epoch"]),
                "bundle": str(e["bundle"]), "sha256": str(e["sha256"]).lower()}
    except (KeyError, TypeError, ValueError):
        return None


def _withdrawn(feed: dict) -> set:
    w = feed.get("withdrawn") or []
    return {str(x).strip().lstrip("v").lower() for x in w if str(x).strip()} if isinstance(w, list) else set()


def is_withdrawn(withdrawn: set, version: str = "", sha: str = "") -> bool:
    if version and version.strip().lstrip("v").lower() in withdrawn:
        return True
    sha = (sha or "").lower()
    return bool(sha) and any(len(w) >= 7 and sha.startswith(w) for w in withdrawn)


def pick_release(feed: dict, channel: str, cur_sha: str, cur_t: int, cur_version: str = "", bad=(),
                 now: float | None = None) -> dict:
    """Which build this copy should run, from the feed. Pure (tests use fake feeds and clocks).

    Returns {"entry": the build to install or None, "behind": 0/1, "forced": bool, "current_withdrawn": bool,
             "why": short reason}."""
    now = time.time() if now is None else now
    chans = feed.get("channels") if isinstance(feed.get("channels"), dict) else {}
    stable = _entry(chans.get("stable")) or _entry(feed)
    beta = _entry(chans.get("beta"))
    cands = [e for e in ([beta, stable] if channel == "beta" else [stable]) if e]
    if not cands:
        raise ValueError("the update feed has no build for this channel")
    withdrawn, bad = _withdrawn(feed), set(bad or ())
    good = [e for e in cands if not is_withdrawn(withdrawn, e["version"], e["sha"]) and e["sha"] not in bad]
    cur_wd = is_withdrawn(withdrawn, cur_version, cur_sha)
    out = {"entry": None, "behind": 0, "forced": False, "current_withdrawn": cur_wd, "why": ""}
    if not good:
        out["why"] = "every build on this channel is withdrawn"
        return out
    best = max(good, key=lambda e: e["epoch"])
    out["entry"] = best
    if best["sha"] == cur_sha:
        out["why"] = "up to date"
        return out
    newer = best["epoch"] >= cur_t
    if not (newer or cur_wd):
        out["why"] = "this copy is newer than the feed"
        return out
    out["behind"] = 1
    ch = chans.get(channel) if isinstance(chans.get(channel), dict) else {}
    floor = ch.get("min_version") or feed.get("min_version")
    try:
        max_age = float(ch.get("max_age_days") or feed.get("max_age_days") or 0)
    except (TypeError, ValueError):
        max_age = 0.0
    if cur_wd:
        out["forced"], out["why"] = True, "withdrawn"
    elif floor and cur_version and vtuple(cur_version) and vtuple(cur_version) < vtuple(floor):
        out["forced"], out["why"] = True, f"below min_version {floor}"
    elif max_age > 0 and cur_t and now - cur_t > max_age * 86400:
        out["forced"], out["why"] = True, f"older than {max_age:g} days"
    else:
        out["why"] = "newer build"
    return out


def feed_check(url: str, channel: str = "stable", bad=(), now: float | None = None) -> dict:
    """The public update feed (no key): latest.json, {"version", "sha", "epoch", "bundle", "sha256"} at the top
    (stable) plus "channels", "withdrawn", "min_version", "max_age_days"."""
    try:
        f = json.loads(_api(url, "", accept="application/json", timeout=30))
    except ValueError as e:
        raise RuntimeError(errors.tag("MER-E0102", f"the update feed is not valid JSON ({str(e)[:80]})")) from e
    cur, cur_t = read_build()
    try:
        pick = pick_release(f if isinstance(f, dict) else {}, channel, cur, cur_t, current_version(), bad, now)
    except ValueError as e:
        raise RuntimeError(errors.tag("MER-E0102", str(e))) from e
    e = pick["entry"] or {"sha": cur, "epoch": cur_t, "bundle": "", "sha256": "", "version": ""}
    bundle = e["bundle"]
    if bundle and not bundle.startswith("https://"):
        bundle = url.rsplit("/", 1)[0] + "/" + bundle.lstrip("/")
    return {"current": cur, "latest": e["sha"], "latest_t": e["epoch"], "behind": pick["behind"], "blocked": "",
            "bundle": bundle, "sha256": e["sha256"], "version": e["version"], "forced": pick["forced"],
            "current_withdrawn": pick["current_withdrawn"], "why": pick["why"], "channel": channel}


def feed_download(info: dict) -> bytes:
    blob = _api(info["bundle"], "", accept="application/octet-stream", timeout=300)
    got = hashlib.sha256(blob).hexdigest()
    if got != info["sha256"]:
        raise RuntimeError(errors.tag("MER-E0103", f"the update download was damaged (sha256 {got[:12]}, expected "
                                                   f"{info['sha256'][:12]}); nothing was changed"))
    return blob


def _safe_rel(name: str) -> str | None:
    """Member path inside merope/ (or None to skip): no absolute paths, no '..', nothing under KEEP."""
    parts = name.split("/", 1)
    if len(parts) < 2 or not parts[1].startswith(SUBDIR + "/"):
        return None
    rel = parts[1][len(SUBDIR) + 1:]
    bits = rel.split("/")
    if not rel or rel.startswith("/") or ".." in bits or bits[0] in KEEP or "__pycache__" in bits:
        return None
    return rel


def unpack(blob: bytes, dest: Path) -> list[str]:
    """Write the merope/ files of a GitHub tarball over dest; returns the relative paths written."""
    written = []
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            rel = _safe_rel(m.name)
            if rel is None:
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".new")
            with tf.extractfile(m) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out)
            if m.mode & 0o111:
                os.chmod(tmp, 0o755)
            _replace(tmp, target)
            written.append(rel)
    return written


def _replace(tmp: Path, target: Path):
    """os.replace, except a running program (the web shell, shell/win-x64/merope-shell.exe) can't be overwritten on
    Windows: it can be renamed though, so move it aside (*.old-<n>, removed by web_shell.clean_old on the next
    start) and put the new one in its place."""
    try:
        os.replace(tmp, target)
    except PermissionError:
        aside = target.with_name(f"{target.name}.old-{time.time_ns()}")
        os.replace(target, aside)
        os.replace(tmp, target)


def prune(old: list[str], new: list[str], dest: Path) -> int:
    """Remove files the previous update shipped that the new one doesn't."""
    gone = 0
    keep = set(new)
    for rel in old:
        if rel in keep or rel.split("/")[0] in KEEP or ".." in rel.split("/"):
            continue
        p = dest / rel
        try:
            if p.is_file():
                p.unlink()
                gone += 1
        except OSError:
            pass
    return gone


def _digest(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return ""


def snapshot(dest: Path, old: list[str], versions: Path | None = None) -> Path | None:
    """Copy the files the current version shipped (+ BUILD, .manifest) to versions/<sha7>/ before an update."""
    versions = versions or dest / "versions"
    sha = read_build(dest / "BUILD")[0][:7] or time.strftime("%Y%m%d-%H%M%S")
    snap = versions / sha
    if snap.exists():
        return snap
    for rel in [o for o in old if o] + ["BUILD", ".manifest"]:
        src = dest / rel
        if ".." in rel.split("/") or not src.is_file():
            continue
        (snap / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, snap / rel)
    (snap / ".taken").write_text(str(time.time()), encoding="utf-8")
    olds = sorted((d for d in versions.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime)
    for d in olds[:-KEEP_VERSIONS]:
        shutil.rmtree(d, ignore_errors=True)
    return snap


def list_versions(versions: Path = VERSIONS) -> list[str]:
    if not versions.exists():
        return []
    return [d.name for d in sorted((d for d in versions.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime,
                                   reverse=True)]


def rollback(dest: Path = ROOT, name: str | None = None) -> str:
    """Put back the newest (or the named) saved version; the current code is saved first so this can be undone."""
    versions = dest / "versions"
    names = list_versions(versions)
    if not names:
        return "no earlier version is saved on this computer yet (they're kept from the first update on)"
    pick = name if name in names else names[0]
    snap = versions / pick
    try:
        cur = (dest / ".manifest").read_text(encoding="utf-8").split("\n")
    except OSError:
        cur = []
    if read_build(dest / "BUILD")[0][:7] != pick:
        snapshot(dest, cur, versions)
    files = [str(f.relative_to(snap)).replace("\\", "/") for f in snap.rglob("*") if f.is_file()]
    files = [f for f in files if f != ".taken"]
    for rel in files:
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(snap / rel, dest / rel)
    prune([c for c in cur if c], files, dest)
    state["paused_until_newer"] = True
    return f"rolled back to {pick}"


def archive_apply(info: dict, repo: str, tok: str, dest: Path = ROOT) -> dict:
    blob = (feed_download(info) if info.get("bundle")
            else _api(f"https://api.github.com/repos/{repo}/tarball/{info['latest']}", tok, timeout=300))
    return apply_blob(info, blob, dest)


def apply_blob(info: dict, blob: bytes, dest: Path = ROOT) -> dict:
    req_before = _digest(dest / "requirements.txt")
    try:
        old = (dest / ".manifest").read_text(encoding="utf-8").split("\n")
    except OSError:
        old = []
    from_sha, from_version = read_build(dest / "BUILD")[0], current_version(dest)
    snapshot(dest, old)
    try:
        new = unpack(blob, dest)
    except (OSError, tarfile.TarError) as e:
        raise RuntimeError(errors.tag("MER-E0104", f"writing the new files failed ({str(e)[:120]})")) from e
    if not new:
        raise RuntimeError(errors.tag("MER-E0104", f"the download had no {SUBDIR}/ folder"))
    removed = prune([o for o in old if o], new, dest)
    (dest / ".manifest").write_text("\n".join(sorted(new)) + "\n", encoding="utf-8")
    write_build(info["latest"], info["latest_t"], dest / "BUILD")
    try:     # the first start of the new build checks itself (merope/update_guard.py)
        from .update_guard import Guard
        Guard(dest / "data").mark_applied(info["latest"], from_sha, info.get("version", ""), from_version)
    except OSError:
        pass
    return {"code_changed": True, "requirements": _digest(dest / "requirements.txt") != req_before,
            "files": len(new), "removed": removed}


# ------------------------------------------------------------------------------------------------ packages
def install_requirements() -> str:
    py = ROOT / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    uv = shutil.which("uv") or (str(ROOT / "bin" / "uv") if (ROOT / "bin" / "uv").exists() else None)
    cmd = ([uv, "pip", "install", "--python", str(py), "-r", "requirements.txt"] if uv
           else [str(py), "-m", "pip", "install", "-q", "-r", "requirements.txt"])
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=1800, creationflags=NO_WINDOW,
                       env={**os.environ, "UV_PYTHON_INSTALL_DIR": str(ROOT / "python")})
    if r.returncode:
        raise RuntimeError(errors.tag("MER-E0105", "installing new packages failed: "
                                      + (r.stderr or r.stdout).strip()[-400:]))
    return "packages installed"


# ------------------------------------------------------------------------------------------------ the check
def bad_builds() -> set:
    """Builds that failed their check after update on this computer (never installed again)."""
    try:
        from .update_guard import Guard
        return Guard(ROOT / "data").bad()
    except Exception:  # noqa: BLE001
        return set()


def check(cfg: dict | None, apply: bool = True, busy=None, only_forced: bool = False) -> str:
    """One check (and update, if apply). Returns a line for the log / the tool result.

    busy: a function returning why now is a bad moment ("" when free); the update then waits (state["deferred"]).
    only_forced: automatic updates are off; still take an update the feed forces (withdrawn / min_version /
    max_age_days)."""
    if not _lock.acquire(blocking=False):
        return "an update check is already running"
    try:
        s = settings(cfg)
        state["last_check"] = time.time()
        state["deferred"] = ""
        state["forced"] = False
        m = mode()
        tok = ""
        if m == "git":
            info = git_check(s["branch"])
        else:
            try:
                info = feed_check(s["feed"], s["channel"], bad_builds())
            except Exception as e:  # noqa: BLE001
                if "MER-E0102" not in str(e):
                    errors.log("MER-E0101", str(e)[:200], prefix="[update]")
                tok = token()
                if not tok:
                    raise RuntimeError(errors.tag("MER-E0101", f"couldn't reach the update feed ({str(e)[:120]}); "
                                                  "I'll try again in a while")) from e
                info = archive_check(s["repo"], s["branch"], tok)
        forced = bool(info.get("forced"))
        state["forced"] = forced
        if info.get("current_withdrawn"):
            errors.log("MER-E0108", f"running {info['current'][:7]}; offered {info['latest'][:7]}", prefix="[update]")
        elif forced:
            errors.log("MER-E0109", info.get("why", ""), prefix="[update]")
        if not info["behind"]:
            state["status"] = f"up to date ({info['current'][:7] or 'unknown build'})"
            return state["status"]
        name = info.get("version") or info["latest"][:7]
        if info["blocked"]:
            state["status"] = f"an update is out ({info['latest'][:7]}) but I can't take it: {info['blocked']}"
            return state["status"]
        if not apply or (only_forced and not forced):
            state["status"] = f"an update is out: {name} (running {info['current'][:7] or '?'})"
            return state["status"]
        why_busy = busy() if busy else ""
        if why_busy:
            state["deferred"] = why_busy
            state["status"] = f"{name} is ready; I'll install it when I'm free ({why_busy})"
            return state["status"]
        state["running"] = "updating"
        res = git_apply(info, s["branch"]) if m == "git" else archive_apply(info, s["repo"], tok)
        note = ""
        if res.get("requirements"):
            note = "; " + install_requirements()
        if res.get("code_changed"):
            state["pending_restart"] = True
        state["status"] = (f"updated to {info['latest'][:7]} ({res.get('files', 0)} files{note})"
                           + ("; restarting when I'm free" if res.get("code_changed") else ""))
        return state["status"]
    except Exception as e:  # noqa: BLE001
        state["status"] = f"update check failed: {str(e)[:300]}"
        return state["status"]
    finally:
        state["running"] = ""
        _lock.release()


# ------------------------------------------------------------------------------------------------ a quiet moment
def busy_reason(app) -> str:
    """Why now is a bad moment to apply an update or restart ("" when free): a voice conversation, her speaking,
    a running job, an open approval card or question. Never restart into any of these."""
    def safe(fn):
        try:
            return fn()
        except Exception:  # noqa: BLE001
            return False
    if safe(lambda: getattr(app, "in_call", False)) or safe(
            lambda: any(w.window_open() for w in (getattr(app, "wake", None) or []) if hasattr(w, "window_open"))):
        return "in a voice conversation"
    if safe(lambda: getattr(getattr(app, "speaker", None), "playing", False)):
        return "speaking"
    if safe(lambda: not app.is_idle()):
        return "talking with you"
    if safe(lambda: bool(getattr(getattr(app, "consents", None), "_queue", None))) or             safe(lambda: bool(getattr(getattr(app, "live_approvals", None), "open", None))) or             safe(lambda: app.asks.pending()):
        return "waiting for your answer"
    if safe(lambda: bool(getattr(getattr(app, "jobs", None), "running", None))):
        return "a task is running"
    return ""


# ------------------------------------------------------------------------------------------------ "I just updated"
def current_id() -> str:
    if mode() == "git":
        try:
            return _git("rev-parse", "HEAD")
        except Exception:  # noqa: BLE001
            return ""
    return read_build()[0]


def whats_new(changelog: Path = ROOT / "CHANGELOG.md") -> tuple[str, str]:
    """(version, headline) from the newest '## vX.Y.Z · date: headline' entry of the changelog."""
    try:
        for ln in changelog.read_text(encoding="utf-8").splitlines():
            if ln.startswith("## v"):
                head = ln[3:]
                ver = head.split()[0]
                return ver, head.split(":", 1)[1].strip() if ":" in head else ""
    except OSError:
        pass
    return "", ""


def _bullet(ln: str) -> str:
    """'- **Tap to talk.** Tap the key...' -> 'Tap to talk.'; a plain bullet -> its first sentence (<= 120 chars)."""
    import re
    t = ln.strip()[2:].strip()
    m = re.match(r"\*\*(.+?)\*\*", t)
    if m:
        return m.group(1).strip()
    t = t.replace("**", "")
    first = re.split(r"(?<=[.!?])\s", t, maxsplit=1)[0]
    return first if len(first) <= 120 else first[:117].rstrip() + "..."


def whats_new_digest(changelog: Path | None = None, shown: int = 2) -> dict:
    """The newest changelog entry, folded: {"version", "headline", "lines": first `shown` bullets, "more": N}."""
    changelog = changelog or ROOT / "CHANGELOG.md"
    out = {"version": "", "headline": "", "lines": [], "more": 0}
    try:
        text = changelog.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    bullets, inside = [], False
    for ln in text:
        if ln.startswith("## v"):
            if inside:
                break
            inside = True
            head = ln[3:]
            out["version"] = head.split()[0]
            out["headline"] = head.split(":", 1)[1].strip() if ":" in head else ""
        elif inside and ln.lstrip().startswith(("- ", "* ")) and not ln.startswith((" ", "\t")):
            bullets.append(_bullet(ln))
    out["lines"] = [b for b in bullets if b][:shown]
    out["more"] = max(0, len([b for b in bullets if b]) - len(out["lines"]))
    return out


def format_whats_new(d: dict) -> str:
    """One headline + the first lines, the rest folded: 'v1.6.1: Headline\n- A\n- B\nAnd 4 more.'"""
    if not d.get("version"):
        return "I couldn't read my changelog."
    out = [f"{d['version']}: {d['headline']}" if d.get("headline") else d["version"]]
    out += [f"- {x}" for x in d.get("lines", [])]
    if d.get("more"):
        out.append(f"And {d['more']} more.")
    return "\n".join(out)


def _tell(app, line: str, phone: bool = True):
    """One chat note + a short spoken line (+ Telegram when paired), once she is idle."""
    for _ in range(60):
        try:
            if app.is_idle():
                break
        except Exception:  # noqa: BLE001
            break
        time.sleep(5)
    try:
        app.log("sys", line)
        app.speak(line.split("\n")[0])
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    link = getattr(app, "telegram", None)
    if phone and link is not None and getattr(link, "bot", None) and link.cfg.get("owner"):
        link.notify(f"✦ {line}", only_owner=True)


def _announce_rollback(app):
    """The start after an automatic rollback (merope/update_guard.py): say once what happened."""
    try:
        from .update_guard import Guard
        n = Guard(ROOT / "data").take_notice()
    except Exception:  # noqa: BLE001
        n = None
    if not n:
        return
    bad = n.get("bad_version") or (n.get("bad_sha") or "")[:7] or "the new version"
    back = n.get("to_version") or n.get("to") or "the version before"
    time.sleep(20)
    _tell(app, f"The update to {bad} didn't start properly twice, so I went back to {back}. "
               "I won't install that build again; a newer one will come by itself. (MER-E0106)")


def _announce_if_updated(app):
    """After a restart into new code: one chat note and one short spoken line (and Telegram, if paired)."""
    cur = current_id()
    try:
        seen = json.loads(SEEN.read_text(encoding="utf-8")).get("id", "")
    except (OSError, ValueError):
        seen = ""
    if not cur or cur == seen:
        return
    try:
        SEEN.parent.mkdir(parents=True, exist_ok=True)
        SEEN.write_text(json.dumps({"id": cur, "at": time.time()}), encoding="utf-8")
    except OSError:
        pass
    if not seen:      # first start ever: nothing to announce
        return
    d = whats_new_digest()
    ver, headline = d["version"], d["headline"]
    line = f"I just updated to {ver or 'a new version'}" + (f": {headline}." if headline else ".")
    time.sleep(25)    # after she has settled in
    for _ in range(60):
        try:
            if app.is_idle():
                break
        except Exception:  # noqa: BLE001
            break
        time.sleep(5)
    folded = "".join(f"\n- {x}" for x in d["lines"]) + (f"\nAnd {d['more']} more." if d["more"] else "")
    try:
        app.log("sys", line + folded + "\nAsk me \"what's new?\" for the details.")
        app.speak(line)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    link = getattr(app, "telegram", None)
    if link is not None and getattr(link, "bot", None) and link.cfg.get("owner"):
        link.notify(f"✦ {line}{folded}", only_owner=True)


def restart_mode(s: dict, sys_platform: str = sys.platform) -> str:
    """"idle": restart by herself once she's idle (Windows default). "next_launch": the new code waits on disk and
    loads the next time she's opened (macOS default: a Mac app that relaunches by itself looks like a crash, and
    `open -a` makes launchd her parent). Config update.restart overrides."""
    mode = str(s.get("restart") or "").lower()
    if mode in ("idle", "next_launch"):
        return mode
    return "next_launch" if sys_platform == "darwin" else "idle"


def _defer_restart(app):
    state["pending_restart"] = False
    if state.get("deferred_told"):
        return
    state["deferred_told"] = True
    try:
        app.log("sys", "Merope updated herself. The new version loads the next time you open her "
                       "(or say 'restart yourself').")
    except Exception:  # noqa: BLE001
        pass


def _restart_when_idle(app, sleep=time.sleep):
    """Restart once she has been free (busy_reason empty) for IDLE_CHECKS checks in a row, 10 s apart: never
    during a voice conversation, a running job, an open approval card or question, or while she speaks."""
    calm = 0
    while state["pending_restart"]:
        sleep(10)
        calm = 0 if busy_reason(app) else calm + 1
        if calm >= IDLE_CHECKS:
            state["pending_restart"] = False
            try:
                app.log("sys", "Merope updated herself from GitHub. Restarting to load the new version.")
            except Exception:  # noqa: BLE001
                pass
            from . import restart
            restart.restart_now()
            return


def _loop(app):
    time.sleep(90)   # let her finish starting first
    while True:
        s = settings(app.cfg)
        # automatic updates off: still check, and take only an update the feed forces (withdrawn / too old)
        msg = check(app.cfg, busy=lambda: busy_reason(app), only_forced=not s["enabled"])
        log(msg)
        if state["pending_restart"]:
            if restart_mode(s) == "next_launch":
                _defer_restart(app)
            else:
                _restart_when_idle(app)
        time.sleep(RETRY_BUSY_S if state.get("deferred") else next_wait(s))


def tool_fn(app):
    def update_merope(args, ctx):
        op = str(args.get("op") or "check").lower()
        if op == "status":
            when = time.strftime("%H:%M", time.localtime(state["last_check"])) if state["last_check"] else "never"
            return (f"mode {mode()}, channel {settings(app.cfg)['channel']}, build {read_build()[0][:7] or '?'}"
                    f" ({current_version() or '?'}), last check {when}: {state['status']}")
        if op == "whats_new":
            return format_whats_new(whats_new_digest())
        if op == "check":
            return check(app.cfg, apply=False)
        if op == "versions":
            v = list_versions()
            return ("saved versions (newest first): " + ", ".join(v)) if v else \
                "no earlier version saved yet" + (" (this copy uses git: every version is in its history)"
                                                  if mode() == "git" else "")
        if op == "rollback":
            if mode() == "git":
                return "this copy runs from git: roll back with git, or ask me to do it as a task"
            msg = rollback(name=args.get("version"))
            if msg.startswith("rolled back"):
                app.cfg.setdefault("update", {})["enabled"] = False   # don't update straight back
                try:
                    app.save_config()
                except Exception:  # noqa: BLE001
                    pass
                state["pending_restart"] = True
                threading.Thread(target=_restart_when_idle, args=(app,), daemon=True).start()
                msg += "; automatic updates are paused until you turn them on again (say 'update yourself')"
            return msg
        if op == "update":
            app.cfg.setdefault("update", {})["enabled"] = True
            msg = check(app.cfg, apply=True)
            if state["pending_restart"]:
                threading.Thread(target=_restart_when_idle, args=(app,), daemon=True, name="update-restart").start()
            return msg
        return "error: op is check, update, status, whats_new, versions or rollback"
    return update_merope


SCHEMA = [
    {"title": "Updates", "rows": [
        {"type": "info", "key": "update.status", "text": "Merope looks for a new version every hour."},
        {"type": "toggle", "key": "update.enabled", "default": True,
         "title": "Update myself automatically",
         "subtitle": "I restart only when we're not talking, nothing is running and no card is open"},
        {"type": "choice", "key": "update.channel", "default": "stable", "style": "segmented",
         "title": "Update channel", "subtitle": "Beta gets new versions first; a build moves to Stable after a day",
         "options": [{"value": "stable", "label": "Stable"}, {"value": "beta", "label": "Beta"}]},
        {"type": "button", "label": "Check now", "variant": "primary", "action": "checkNow",
         "title": "Look for a new version", "subtitle": "No account or key needed"},
        {"type": "button", "label": "Restart now", "action": "restartNow",
         "title": "Load a downloaded update", "subtitle": "Otherwise it loads the next time you open me"},
        {"type": "button", "label": "Go back", "action": "rollback",
         "title": "Go back to the previous version", "subtitle": "I keep my last 5 versions on this computer"},
        {"type": "button", "label": "All versions", "action": "url:https://github.com/iwuvu/merope-releases",
         "title": "Every release, forever", "subtitle": "Older versions are never overwritten"},
    ]},
]


def _backend(app):
    from PySide6.QtCore import QObject, Slot

    def status(msg):
        app.cfg.setdefault("update", {})["status"] = f"{msg} (checked {time.strftime('%H:%M')})"
        try:
            app.ui(app.config_bridge.notify, "update.status")
        except Exception:  # noqa: BLE001
            pass

    class UpdatesBackend(QObject):
        @Slot()
        def checkNow(self):  # noqa: N802
            def go():
                status("checking...")
                status(tool_fn(app)({"op": "update"}, {}))
            threading.Thread(target=go, daemon=True).start()

        @Slot()
        def restartNow(self):  # noqa: N802
            from . import restart
            threading.Thread(target=restart.restart_now, daemon=True, name="update-restart-now").start()

        @Slot()
        def rollback(self):
            threading.Thread(target=lambda: status(tool_fn(app)({"op": "rollback"}, {})), daemon=True).start()
    return UpdatesBackend()


def setup(app):
    from .tools import Tool
    try:
        app.cfg.setdefault("update", {})["status"] = f"Running {read_build()[0][:7] or current_id()[:7] or '?'}."
        app.add_settings_page("updates", "Updates", "New versions, and going back", schema=SCHEMA,
                              backend=_backend, icon="open")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    app.tools.register(Tool(
        "update_merope", "check GitHub for a newer version of yourself, or update now (you restart by yourself "
        "when idle afterwards), or tell what's new in this version. Updates also happen on their own every hour.",
        '{"op": "check|update|status|whats_new|versions|rollback", "version"?: str}', "safe", tool_fn(app)))
    threading.Thread(target=_announce_if_updated, args=(app,), daemon=True, name="update-notice").start()
    threading.Thread(target=_announce_rollback, args=(app,), daemon=True, name="update-rollback-notice").start()
    try:
        log(f"mode {mode()}, channel {settings(app.cfg)['channel']}, build {read_build()[0][:7] or '?'}")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    threading.Thread(target=_loop, args=(app,), daemon=True, name="updater").start()


def shutdown(app):
    """Quitting cancels a restart that was waiting for a quiet moment (it would bring her back after a quit)."""
    state["pending_restart"] = False
