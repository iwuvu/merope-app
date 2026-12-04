"""files: find a file by name, reveal it in Explorer/Finder, put it on the clipboard as a copied file, open it.

resolve_file() is shared with the other recipes (whatsapp.send_file, mail): an exact path, or a name searched in
Desktop, Documents and Downloads (OneDrive's too). Several matches -> NeedsYou with the list; it never guesses.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import failed, finished, needs_you

NAME = "files"
MAX_DEPTH = 3
MAX_ENTRIES = 40000
SEARCH_S = 4.0
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "$recycle.bin", "appdata", ".cache"}
EXTS = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv", "zip", "rar", "7z", "png", "jpg",
        "jpeg", "gif", "heic", "mp4", "mov", "mp3", "m4a", "wav", "html", "htm", "md", "json", "py", "exe", "apk",
        "psd", "ai", "svg", "odt", "rtf", "epub", "key", "pages", "numbers"}
WORDS_IGNORED = {"the", "a", "an", "file", "my", "on", "in", "from", "document", "doc", "desktop", "folder"}


def search_roots(home: Path | None = None) -> list[Path]:
    home = Path(home or Path.home())
    names = ["Desktop", "Documents", "Downloads"]
    roots = [home / n for n in names]
    for od in sorted(home.glob("OneDrive*")):
        roots += [od / "Desktop", od / "Documents"]
    seen, out = set(), []
    for r in roots:
        try:
            key = os.path.normcase(str(r.resolve()))
        except OSError:
            continue
        if r.is_dir() and key not in seen:
            seen.add(key)
            out.append(r)
    return out


def _tokens(s: str) -> list[str]:
    return [t for t in re.split(r"[^\w]+", (s or "").lower().replace("_", " ")) if t]


def looks_like_path(spec: str) -> bool:
    return bool(re.search(r"[\\/]", spec)) or bool(re.match(r"^[a-zA-Z]:", spec)) or spec.startswith("~")


def find(query: str, roots=None, max_depth: int = MAX_DEPTH, limit: int = 30) -> list[dict]:
    """Files whose name holds every word of query (a word like "pdf" filters by extension). Best first:
    exact name, then name starting with the query, then all words."""
    q = (query or "").strip().strip('"')
    toks = [t for t in _tokens(Path(q).name) if t not in WORDS_IGNORED]
    exts = {t for t in toks if t in EXTS}
    m = re.search(r"\.(\w{1,5})$", q)
    if m and m.group(1).lower() in EXTS:
        exts.add(m.group(1).lower())
    words = [t for t in toks if t not in exts] or toks
    if not words:
        return []
    qn = q.lower()
    out, seen = [], 0
    t_end = time.monotonic() + SEARCH_S
    for root in roots if roots is not None else search_roots():
        base_depth = len(Path(root).parts)
        for dirpath, dirnames, filenames in os.walk(root):
            if time.monotonic() > t_end or seen > MAX_ENTRIES:
                break
            depth = len(Path(dirpath).parts) - base_depth
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in SKIP_DIRS] \
                if depth < max_depth else []
            for fn in filenames:
                seen += 1
                low = fn.lower()
                stem, ext = os.path.splitext(low)
                ext = ext.lstrip(".")
                if exts and ext not in exts:
                    continue
                ftoks = " ".join(_tokens(stem))
                if not all(w in ftoks for w in words):
                    continue
                if low == qn or stem == qn or stem == Path(qn).stem:
                    score = 3
                elif stem.replace("_", " ").startswith(" ".join(words)) or stem.startswith(qn):
                    score = 2
                else:
                    score = 1
                p = Path(dirpath) / fn
                try:
                    st = p.stat()
                except OSError:
                    continue
                out.append({"path": str(p), "name": fn, "score": score, "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda d: (-d["score"], -d["mtime"]))
    return out[:limit]


def _fmt(d: dict) -> str:
    kb = d["size"] / 1024
    size = f"{kb / 1024:.1f} MB" if kb > 1024 else f"{kb:.0f} KB"
    when = datetime.fromtimestamp(d["mtime"]).strftime("%d %b %H:%M")
    return f"{d['path']} ({size}, {when})"


def resolve_file(spec, roots=None):
    """-> (path, None) when one file is meant, else (None, result) with NeedsYou (several) or Failed (none)."""
    spec = str(spec or "").strip().strip('"')
    if not spec:
        return None, failed("say which file (a path or a name)")
    if looks_like_path(spec):
        p = Path(os.path.expandvars(os.path.expanduser(spec)))
        if p.is_file():
            return str(p.resolve()), None
        if p.is_dir():
            return None, failed(f"{p} is a folder, not a file")
        spec = p.name   # a path that doesn't exist: look for its name instead
    hits = find(spec, roots)
    if not hits:
        where = ", ".join(str(r) for r in (roots if roots is not None else search_roots()))
        return None, failed(f"no file matching '{spec}' in {where}")
    best = [h for h in hits if h["score"] == hits[0]["score"]]
    if len(best) == 1 and (hits[0]["score"] >= 2 or len(hits) == 1):
        return best[0]["path"], None
    pick = (best if len(best) > 1 else hits)[:8]
    return None, needs_you(f"Several files match '{spec}'. Which one?\n" +
                           "\n".join(f"{i + 1}. {_fmt(h)}" for i, h in enumerate(pick)),
                           detail="several files match; I won't guess",
                           candidates=[h["path"] for h in pick])


# ------------------------------------------------------------------------------------------- actions
def a_find(ctx, args):
    q = args.get("name") or args.get("query") or args.get("path") or ""
    hits = find(str(q))
    if not hits:
        return failed(f"nothing matching '{q}' in Desktop, Documents or Downloads")
    return finished([_fmt(h) for h in hits[:10]], f"{len(hits)} file(s) match '{q}'")


def _same(a, b) -> bool:
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def copy_to_clipboard(ctx, path: str):
    """Put the file on the clipboard and prove it by reading the clipboard back. -> (ok, evidence)."""
    p = ctx.p
    ok = bool(p.set_clipboard_files([path]))
    try:
        listed = list(p.clipboard_files() or [])
    except Exception:  # noqa: BLE001
        listed = []
    if any(_same(path, x) for x in listed):
        return True, f"clipboard holds the file {path}"
    return False, f"the clipboard doesn't hold {path} (set returned {ok}, clipboard lists {listed[:3]})"


def a_copy(ctx, args):
    path, err = resolve_file(args.get("path") or args.get("name"))
    if err:
        return err
    ok, ev = copy_to_clipboard(ctx, path)
    return finished([ev], "copied as a file; paste attaches it") if ok else failed(ev)


def a_reveal(ctx, args):
    path, err = resolve_file(args.get("path") or args.get("name"))
    if err:
        return err
    try:
        if ctx.mac:
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["explorer", "/select,", path], creationflags=0x08000000)
    except OSError as e:
        return failed(f"couldn't open the folder: {e}")
    ev = [f"asked {'Finder' if ctx.mac else 'Explorer'} to select {path}"]
    for _ in range(20):
        if not ctx.wait(0.25):
            break
        fg = ctx.p.foreground()
        t = f"{getattr(fg, 'title', '')} {getattr(fg, 'app', '')}".lower()
        if Path(path).parent.name.lower() in t or "explorer" in t or "finder" in t:
            ev.append(f"the folder window is in front: '{getattr(fg, 'title', '')}'")
            break
    return finished(ev, f"showing {Path(path).name} in its folder")


def a_open(ctx, args):
    path, err = resolve_file(args.get("path") or args.get("name"))
    if err:
        return err
    if not ctx.p.open_path(path):
        return failed(f"the system couldn't open {path}")
    return finished([f"opened {path} with its default app"], f"opened {Path(path).name}")


ACTIONS = {"find": a_find, "reveal": a_reveal, "copy_to_clipboard": a_copy, "copy": a_copy, "open": a_open}


def guard(action, args, ctx, g):
    from .. import guard as G
    if action == "open":
        path, err = resolve_file(args.get("path") or args.get("name"))
        if path:
            return G.check_open(Path(path))
    return G.allow("read", "", f"files.{action}")
