"""Free raw registry harvester (CLAUDE.md §1.1, zero-paywall / raw-first).

Only static raw files and public JSON are read; Cloudflare-protected HTML (glama.ai, mcpservers.org, the GitHub web
UI) is never scraped, and paid hosted gateways are never the default.

Sources (24 h cache, ETag / If-Modified-Since revalidation, stale cache on network failure):
    awesome      raw punkpeye/awesome-mcp-servers README    -> MCP entries (🏠 local / ☁️ remote / 🎖️ official, ...)
    servers      raw modelcontextprotocol/servers README     -> reference servers (+ archived)
    public_apis  raw public-apis/public-apis README          -> free REST APIs by category and auth, + its MCP table
Unauthenticated GitHub fallback: search_github_free() (api.github.com search, 60 requests/h) and repo_launch()
(raw README of a repo -> `npx` / `uvx` / `docker run` launch commands).

Cache folder: env MEROPE_CACHE_DIR, else ~/.merope/cache. It holds raw/*.md (+ .meta.json), mcp_servers.json,
public_apis.json, github/*.json|md and index.db (SQLite FTS5, also fed by registry_sync).
quick_search(query) reads only that local index (no network) and ranks 🏠 local free MCP servers first, then
no-auth public APIs, then apiKey/OAuth APIs, remote ☁️ servers last.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from . import _http
from .index import McpIndex

UA = "merope-registry-harvester/1.0"
TTL = 24 * 3600
URLS = {
    "awesome": "https://raw.githubusercontent.com/punkpeye/awesome-mcp-servers/main/README.md",
    "servers": "https://raw.githubusercontent.com/modelcontextprotocol/servers/main/README.md",
    "public_apis": "https://raw.githubusercontent.com/public-apis/public-apis/master/README.md",
}
GITHUB_SEARCH = "https://api.github.com/search/repositories"
RAW = "https://raw.githubusercontent.com"
UNKNOWN_LAUNCH = "install command unknown — open repo"
PRUNE_RATIO = 0.5          # prune a source's vanished rows only if the new parse has >= half the old count


def cache_dir(cdir: str | Path | None = None) -> Path:
    p = Path(cdir or os.environ.get("MEROPE_CACHE_DIR") or (Path.home() / ".merope" / "cache"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def _get(fetch, url: str, headers: dict | None = None, timeout: float = 30.0) -> _http.Resp:
    h = {"User-Agent": UA}
    h.update(headers or {})
    return fetch(url, h, timeout)


def _read_json(p: Path, default: Any) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(p: Path, text: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def fetch_cached(key: str, url: str, *, cdir: str | Path | None = None, ttl: float = TTL, refresh: bool = False,
                 fetch: _http.Fetch | None = None, timeout: float = 30.0, now=time.time) -> dict:
    """-> {text, status: cached|fresh|revalidated|stale|error, age, path, error}. Never raises for the network."""
    fetch = fetch or _http.fetch
    d = cache_dir(cdir) / "raw"
    body_p, meta_p = d / f"{key}.md", d / f"{key}.meta.json"
    meta = _read_json(meta_p, {})
    have = body_p.exists()
    age = now() - float(meta.get("fetched_at", 0)) if have else None
    if have and not refresh and age is not None and age < ttl:
        return {"text": body_p.read_text(encoding="utf-8"), "status": "cached", "age": age, "path": str(body_p),
                "error": ""}
    cond = {}
    if have and meta.get("etag"):
        cond["If-None-Match"] = meta["etag"]
    if have and meta.get("last_modified"):
        cond["If-Modified-Since"] = meta["last_modified"]
    r = _get(fetch, url, cond, timeout)
    if r.status == 304 and have:
        meta["fetched_at"] = now()
        _write(meta_p, json.dumps(meta))
        return {"text": body_p.read_text(encoding="utf-8"), "status": "revalidated", "age": 0.0,
                "path": str(body_p), "error": ""}
    if r.status == 200 and r.body:
        _write(body_p, r.text())
        _write(meta_p, json.dumps({"url": url, "etag": r.headers.get("etag"),
                                   "last_modified": r.headers.get("last-modified"), "fetched_at": now()}))
        return {"text": r.text(), "status": "fresh", "age": 0.0, "path": str(body_p), "error": ""}
    err = r.error or f"HTTP {r.status}"
    if have:
        return {"text": body_p.read_text(encoding="utf-8"), "status": "stale", "age": age, "path": str(body_p),
                "error": err}
    return {"text": "", "status": "error", "age": None, "path": str(body_p), "error": err}


# ---------------------------------------------------------------------------------------------- launch commands
_START = re.compile(r"(?<![\w/-])(npx|uvx|docker\s+run)\s+")
_PKG = re.compile(r"^@?[A-Za-z0-9][\w.-]*(/[\w.-]+)?(@[\w.^~<>=*-]+)?(==[\w.]+)?$")
_IMAGE = re.compile(r"^[a-z0-9][\w./-]*(:[\w.-]+)?(@sha256:[0-9a-f]+)?$")
_DOCKER_VALUE_FLAGS = {"-e", "--env", "-v", "--volume", "-p", "--publish", "--name", "--mount", "--network", "-w",
                       "--workdir", "--env-file", "-u", "--user", "--entrypoint", "--platform", "-l", "--label"}
_JSON_CFG = re.compile(r'"command"\s*:\s*"([^"]+)"\s*,\s*"args"\s*:\s*(\[[^\]]*\])', re.S)
_PLACEHOLDER = re.compile(r"[<>{}]|your[-_]|\.\.\.|example", re.I)
# generic tools that READMEs run with npx/uvx but that are not the server itself
NOT_SERVERS = {"skills", "npm", "yarn", "pnpm", "node", "tsx", "ts-node", "typescript", "tsc", "mcp", "mcp-remote",
               "@modelcontextprotocol/inspector", "@anthropic-ai/claude-code", "playwright", "create-mcp-server",
               "@smithery/cli", "smithery", "fastmcp", "pip", "uv", "mcp-proxy", "supergateway", "add-mcp"}
SETUP_WORDS = {"auth", "login", "logout", "setup", "init", "install", "add", "configure", "config", "help",
               "--help", "-h", "--version", "-v", "uninstall", "update", "upgrade", "doctor", "register"}


def _base_pkg(pkg: str) -> str:
    """'@scope/name@1.2' -> '@scope/name'; 'name==1.0' -> 'name'."""
    pkg = pkg.split("==")[0]
    if pkg.startswith("@"):
        scope, _, rest = pkg.partition("/")
        return scope + "/" + rest.split("@")[0]
    return pkg.split("@")[0]


_SETUP_EXE = re.compile(r"[-_](setup|login|auth|install|init|configure)$", re.I)


def _setup_call(c: dict) -> bool:
    rest = c["args"][c["args"].index(c["package"]) + 1:] if c["package"] in c["args"] else []
    return bool(rest) and (rest[0].lower() in SETUP_WORDS or bool(_SETUP_EXE.search(rest[0])))


def _cmd(command: str, args: list[str], raw: str) -> dict | None:
    """Validate one command; -> {command, args, kind, package, text} or None."""
    args = [a for a in args if a]
    if command == "npx":
        rest = [a for a in args if not a.startswith("-")]
        if not rest or not _PKG.match(rest[0]) or _PLACEHOLDER.search(rest[0]):
            return None
        pkg = rest[0]
        if _base_pkg(pkg).lower() in NOT_SERVERS or pkg.startswith("create-"):
            return None
        if "-y" not in args and "--yes" not in args:
            args = ["-y", *args]
        return {"command": "npx", "args": args, "kind": "npm", "package": pkg, "text": "npx " + " ".join(args)}
    if command == "uvx":
        rest = [a for a in args if not a.startswith("-")]
        if not rest or not _PKG.match(rest[0]) or _PLACEHOLDER.search(rest[0]) or                 _base_pkg(rest[0]).lower() in NOT_SERVERS:
            return None
        return {"command": "uvx", "args": args, "kind": "pypi", "package": rest[0], "text": "uvx " + " ".join(args)}
    if command == "docker":
        if not args or args[0] != "run":
            return None
        i, image = 1, None
        while i < len(args):
            a = args[i]
            if a in _DOCKER_VALUE_FLAGS:
                i += 2
                continue
            if a.startswith("-"):
                i += 1
                continue
            image = a
            break
        if not image or not _IMAGE.match(image) or _PLACEHOLDER.search(image):
            return None
        if {"-d", "--detach", "-itd", "-dit"} & set(args[:args.index(image)]):
            return None                       # a detached container is a service, not a stdio MCP server
        if "-i" not in args and "--interactive" not in args and "-it" not in args:
            args = ["run", "-i", *args[1:]]
        return {"command": "docker", "args": args, "kind": "oci", "package": image, "text": "docker " + " ".join(args)}
    return None


def extract_launch_commands(text: str) -> list[dict]:
    """`npx -y <pkg>` / `npx <pkg>` / `uvx <pkg>` / `docker run ... <image>` in prose, code blocks and inline code,
    plus "command"/"args" JSON config blocks (cmd /c npx unwrapped). npx/uvx first, docker last; deduplicated."""
    out: list[dict] = []
    seen: set[str] = set()
    text = re.sub(r"[ \t]*\\\r?\n[ \t]*", " ", text or "")      # shell line continuations

    def add(c: dict | None, pos: int):
        if c and c["text"] not in seen:
            seen.add(c["text"])
            c["pos"] = pos
            out.append(c)

    for m in _JSON_CFG.finditer(text or ""):
        try:
            args = [str(a) for a in json.loads(m.group(2))]
        except ValueError:
            continue
        cmd = m.group(1)
        if cmd.lower() in ("cmd", "cmd.exe") and len(args) >= 2 and args[0].lower() == "/c":
            cmd, args = args[1], args[2:]
        add(_cmd(cmd, args, m.group(0)), m.start())
    offset = 0
    for line in (text or "").splitlines(keepends=True):
        here, offset = offset, offset + len(line)
        line = line.rstrip("\r\n")
        for m in _START.finditer(line):
            seg = line[m.start():]
            seg = re.split(r"`|\s\|\s|&&|;|\s#|\)\s|\]\(|</", seg)[0].strip().rstrip(".,)")
            try:
                toks = shlex.split(seg, posix=True)
            except ValueError:
                toks = seg.split()
            if not toks:
                continue
            if toks[0] == "docker":
                add(_cmd("docker", toks[1:], seg), here + m.start())
            else:
                add(_cmd(toks[0], toks[1:], seg), here + m.start())
    # server runs first (a "... auth" / "... setup" call is kept but last), npx/uvx before docker, then README order
    out.sort(key=lambda c: (_setup_call(c), {"npm": 0, "pypi": 0, "oci": 1}.get(c["kind"], 2), c["pos"]))
    for c in out:
        del c["pos"]
    return out


# ---------------------------------------------------------------------------------------------- parsers
LEGEND = {"🎖": "official", "🐍": "python", "📇": "typescript", "🏎": "go", "🦀": "rust", "#⃣": "csharp", "☕": "java",
          "🌊": "c-cpp", "💎": "ruby", "☁": "cloud", "🏠": "local", "📟": "embedded", "🍎": "macos", "🪟": "windows",
          "🐧": "linux"}
LANGS = ("python", "typescript", "go", "rust", "csharp", "java", "c-cpp", "ruby")
OSES = ("macos", "windows", "linux")
_VS = re.compile("[️︎]")
_ITEM = re.compile(r"^\s*[-*]\s+\[([^\]]+)\]\((https?://[^)\s]+)\)(.*)$")
_BADGE = re.compile(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)")
_SEP = re.compile(r"\s[-–—]\s")
_GH = re.compile(r"https?://github\.com/([^/\s#?]+)/([^/\s#?)]+)")


def _owner_repo(url: str | None) -> tuple[str | None, str | None]:
    m = _GH.match(url or "")
    return (m.group(1), re.sub(r"\.git$", "", m.group(2))) if m else (None, None)


def _category(line: str) -> str:
    t = re.sub(r"<a [^>]*></a>", "", line.lstrip("#").strip())
    return re.sub(r"^[^\w&]+", "", t).strip()


def parse_awesome(text: str) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    in_servers, category = False, ""
    for line in text.splitlines():
        if line.startswith("## "):
            in_servers, category = "server implementations" in line.lower(), ""
            continue
        if not in_servers:
            continue
        if line.startswith("### "):
            category = _category(line)
            continue
        m = _ITEM.match(line)
        if not m or not category:
            continue
        name, url, rest = m.group(1).strip(), m.group(2).strip(), _BADGE.sub("", m.group(3))
        parts = _SEP.split(rest, maxsplit=1)
        tag_part, desc = (parts[0], parts[1]) if len(parts) == 2 else (rest, "")
        flat = _VS.sub("", tag_part)
        tags = [t for e, t in LEGEND.items() if e in flat]
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        owner, repo = _owner_repo(url)
        out.append({
            "name": name, "repo_url": f"https://github.com/{owner}/{repo}" if owner else None, "owner": owner,
            "repo": repo, "language": next((t for t in tags if t in LANGS), None),
            "os_support": [t for t in tags if t in OSES], "is_local_free": "local" in tags,
            "is_remote": "cloud" in tags, "official": "official" in tags, "category": category,
            "description": desc.strip(), "source": "awesome", "homepage": url,
            "launch": extract_launch_commands(desc),
        })
    return out


def parse_servers_readme(text: str) -> list[dict]:
    """modelcontextprotocol/servers: reference servers (relative src/ links) and archived ones, with launch commands
    taken from the README's own examples when they name the server's package."""
    cmds = extract_launch_commands(text)
    out, section = [], ""
    for line in text.splitlines():
        if line.startswith("## ") or line.startswith("### "):
            section = line.lower()
            continue
        if "reference servers" not in section and "archived" not in section:
            continue
        m = re.match(r"^\s*[-*]\s+\*\*\[([^\]]+)\]\(([^)\s]+)\)\*\*\s*[-–—]\s*(.*)$", line)
        if not m:
            continue
        name, link, desc = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
        archived = "archived" in section
        url = link if link.startswith("http") else f"https://github.com/modelcontextprotocol/servers/tree/main/{link}"
        sub = link.rstrip("/").split("/")[-1].lower()
        launch = [c for c in cmds if re.search(rf"(server-|mcp-server-){re.escape(sub)}\b", c["package"])]
        launch += [c for c in extract_launch_commands(desc) if c not in launch]
        out.append({
            "name": name, "repo_url": url, "owner": "modelcontextprotocol",
            "repo": "servers-archived" if archived else "servers", "language": None, "os_support": list(OSES),
            "is_local_free": not archived, "is_remote": False, "official": True,
            "category": "Archived reference servers" if archived else "Reference servers", "description": desc,
            "source": "servers", "homepage": url, "launch": launch, "archived": archived, "subdir": link,
        })
    return out


def _cell_link(cell: str) -> tuple[str, str | None]:
    m = re.match(r"\s*\[([^\]]+)\]\(([^)\s]+)\s*\)", cell)
    return (m.group(1).strip(), m.group(2).strip()) if m else (re.sub(r"[`*]", "", cell).strip(), None)


def _auth(cell: str) -> str:
    c = cell.strip().strip("`").lower()
    if c in ("no", "none", ""):
        return "none"
    if c == "apikey":
        return "apiKey"
    if c == "oauth":
        return "OAuth"
    return "other"


def _split_row(line: str) -> list[str]:
    s = line.strip()
    s = s[1:] if s.startswith("|") else s
    s = s[:-1] if s.endswith("|") else s
    return [c.strip() for c in s.split("|")]


def parse_public_apis(text: str) -> tuple[list[dict], list[dict]]:
    """-> (apis, mcp_servers). APIs: the category tables (API | Description | Auth | HTTPS | CORS) after "## Index".
    MCP servers: the "## MCP Servers" table (Name | Description | Auth | Transport | Install)."""
    apis, mcps = [], []
    h2, category = "", ""
    header: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            h2, category, header = line[3:].strip().lower(), "", []
            continue
        if line.startswith("### "):
            category, header = line[4:].strip(), []
            continue
        if "|" not in line:
            continue
        cells = _split_row(line)
        if not header:
            if any(c.lower() in ("api", "name") for c in cells[:1]):
                header = [c.lower() for c in cells]
            continue
        if set(line.replace("|", "").strip()) <= set(":- "):
            continue
        row = dict(zip(header, cells, strict=False))
        if h2 == "mcp servers" and "transport" in row:
            name, url = _cell_link(row.get("name", ""))
            transport = row.get("transport", "").lower()
            owner, repo = _owner_repo(url)
            mcps.append({
                "name": name, "repo_url": f"https://github.com/{owner}/{repo}" if owner else None, "owner": owner,
                "repo": repo, "language": None, "os_support": [], "is_local_free": "stdio" in transport,
                "is_remote": "http" in transport or "sse" in transport, "official": False, "category": "MCP Servers",
                "description": row.get("description", ""), "source": "public_apis", "homepage": url,
                "launch": extract_launch_commands(row.get("description", "")), "auth": _auth(row.get("auth", "")),
            })
        elif category and "https" in row and "auth" in row:
            name, url = _cell_link(row.get("api", ""))
            if not name:
                continue
            apis.append({"name": name, "category": category, "auth": _auth(row.get("auth", "")),
                         "https": row.get("https", "").strip().lower() == "yes",
                         "cors": row.get("cors", "").strip().lower() or "unknown", "url": url,
                         "description": row.get("description", "")})
    return apis, mcps


# ---------------------------------------------------------------------------------------------- index rows
def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9._/-]+", "-", str(s).lower()).strip("-")


def mcp_to_entry(m: dict) -> dict:
    key = f"{m['owner']}/{m['repo']}" if m.get("owner") and m["source"] == "awesome" else m["name"]
    tags = [*(["local"] if m.get("is_local_free") else []), *(["cloud"] if m.get("is_remote") else []),
            *(["official"] if m.get("official") else []), *([m["language"]] if m.get("language") else []),
            *m.get("os_support", []), "cat:" + _slug(m.get("category") or "")]
    if m.get("archived"):
        tags.append("archived")
    first = (m.get("launch") or [None])[0]
    install = ({"kind": first["kind"], "package": first["package"], "version": None, "transport": "stdio",
                "command": first["command"], "args": first["args"]} if first else None)
    return {"id": f"{m['source']}:{_slug(key)}", "name": m["name"], "title": m.get("repo") or m["name"],
            "description": m.get("description") or "", "source": m["source"], "repo_url": m.get("repo_url"),
            "install": install, "remote_url": None, "license": None, "updated_at": None, "tags": tags,
            "kind": "mcp", "homepage": m.get("homepage"), "category": m.get("category"),
            "launch": m.get("launch") or [], "subdir": m.get("subdir"), "auth": m.get("auth")}


def api_to_entry(a: dict) -> dict:
    tags = ["api", f"auth:{a['auth']}", "cat:" + _slug(a["category"]), *(["https"] if a.get("https") else [])]
    return {"id": f"api:{_slug(a['category'])}/{_slug(a['name'])}", "name": a["name"], "title": a["category"],
            "description": a.get("description") or "", "source": "public_apis_api", "repo_url": None,
            "install": None, "remote_url": None, "license": None, "updated_at": None, "tags": tags, "kind": "api",
            "url": a.get("url"), "auth": a["auth"], "https": a.get("https"), "cors": a.get("cors"),
            "category": a["category"]}


# ---------------------------------------------------------------------------------------------- index handle
_INDEXES: dict[str, McpIndex] = {}
_IDX_LOCK = threading.Lock()


def index_path(cdir: str | Path | None = None) -> Path:
    return cache_dir(cdir) / "index.db"


def open_index(cdir: str | Path | None = None) -> McpIndex:
    """A shared, already-open index per cache folder (quick_search stays well under 50 ms)."""
    p = str(index_path(cdir))
    with _IDX_LOCK:
        idx = _INDEXES.get(p)
        if idx is None:
            idx = _INDEXES[p] = McpIndex(p)
        return idx


def close_indexes():
    with _IDX_LOCK:
        for idx in _INDEXES.values():
            idx.close()
        _INDEXES.clear()


def _replace_source(index: McpIndex, source: str, entries: list[dict]) -> dict:
    old = index.ids(source)
    written = index.upsert_many(entries)
    deleted = 0
    new_ids = {e["id"] for e in entries}
    if entries and len(entries) >= PRUNE_RATIO * len(old):
        for gone in old - new_ids:
            deleted += index.mark_deleted(gone)
    return {"written": written, "deleted": deleted}


def harvest(*, refresh: bool = False, fetch: _http.Fetch | None = None, cdir: str | Path | None = None,
            ttl: float = TTL, index: McpIndex | None = None, timeout: float = 30.0) -> dict:
    """Fetch (or reuse) the three raw sources, parse, write mcp_servers.json / public_apis.json, update the index."""
    d = cache_dir(cdir)
    index = index or open_index(d)
    report: dict = {"cache_dir": str(d), "sources": {}}
    mcps: list[dict] = []
    apis: list[dict] = []
    raw = {k: fetch_cached(k, u, cdir=d, ttl=ttl, refresh=refresh, fetch=fetch, timeout=timeout)
           for k, u in URLS.items()}
    parsed: dict[str, list[dict]] = {}
    if raw["awesome"]["text"]:
        parsed["awesome"] = parse_awesome(raw["awesome"]["text"])
    if raw["servers"]["text"]:
        parsed["servers"] = parse_servers_readme(raw["servers"]["text"])
    if raw["public_apis"]["text"]:
        apis, parsed["public_apis"] = parse_public_apis(raw["public_apis"]["text"])
    for rows in parsed.values():
        mcps.extend(rows)
    for key, r in raw.items():
        rep = {"status": r["status"], "error": r["error"], "path": r["path"]}
        if key in parsed:
            rep.update(_replace_source(index, key, [mcp_to_entry(m) for m in parsed[key]]))
            rep["mcp"] = len(parsed[key])
        if key == "public_apis" and r["text"]:
            rep["apis"] = len(apis)
            rep["api_index"] = _replace_source(index, "public_apis_api", [api_to_entry(a) for a in apis])
        report["sources"][key] = rep
        index.set_meta(f"status.{key}", {**rep, "at": time.time()})
    if parsed:
        _write(d / "mcp_servers.json", json.dumps(mcps, ensure_ascii=False))
    if apis:
        _write(d / "public_apis.json", json.dumps(apis, ensure_ascii=False))
    report["mcp_total"] = len(mcps)
    report["mcp_local_free"] = sum(1 for m in mcps if m.get("is_local_free"))
    report["apis_total"] = len(apis)
    report["apis_no_auth"] = sum(1 for a in apis if a["auth"] == "none")
    return report


# ---------------------------------------------------------------------------------------------- GitHub (free)
def _gh_cache(cdir, name: str) -> Path:
    return cache_dir(cdir) / "github" / name


def repo_readme(owner: str, repo: str, *, subdir: str | None = None, fetch: _http.Fetch | None = None,
                cdir: str | Path | None = None, ttl: float = TTL, now=time.time) -> str:
    """Raw README of a repo (main, then master), optionally of a sub-folder; cached 24 h. '' when unreachable."""
    fetch = fetch or _http.fetch
    sub = (subdir or "").strip("/")
    sub = re.sub(r"^tree/[^/]+/", "", sub)
    name = re.sub(r"[^\w.-]+", "_", f"{owner}__{repo}__{sub}") + ".md"
    p = _gh_cache(cdir, name)
    if p.exists() and now() - p.stat().st_mtime < ttl:
        return p.read_text(encoding="utf-8")
    for branch in ("main", "master"):
        url = f"{RAW}/{owner}/{repo}/{branch}/{sub + '/' if sub else ''}README.md"
        r = _get(fetch, url)
        if r.status == 200:
            _write(p, r.text())
            return r.text()
    return p.read_text(encoding="utf-8") if p.exists() else ""


def repo_launch(owner: str, repo: str, **kw) -> list[dict]:
    return extract_launch_commands(repo_readme(owner, repo, **kw))


def search_github_free(query: str, *, fetch: _http.Fetch | None = None, cdir: str | Path | None = None,
                       limit: int = 5, readmes: int = 3, ttl: float = TTL, now=time.time) -> dict:
    """Unauthenticated GitHub repo search for "<query> mcp server" sorted by stars, then the top matches' raw READMEs
    -> launch commands. -> {status: ok|cached|rate_limited|error, items: [...], error}. Cached 24 h."""
    fetch = fetch or _http.fetch
    key = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")[:60] or "q"
    cp = _gh_cache(cdir, f"search_{key}.json")
    cached = _read_json(cp, None)
    if cached and now() - float(cached.get("at", 0)) < ttl:
        return {**cached, "status": "cached"}
    q = urllib.parse.quote_plus(f"{query} mcp server")
    r = _get(fetch, f"{GITHUB_SEARCH}?q={q}&sort=stars&order=desc&per_page={limit}",
             {"Accept": "application/vnd.github+json"})
    if r.status in (403, 429) and (r.headers.get("x-ratelimit-remaining") == "0" or b"rate limit" in r.body.lower()):
        reset = r.headers.get("x-ratelimit-reset")
        msg = "GitHub's unauthenticated limit (60/h) is used up" + (f"; resets at {reset}" if reset else "")
        if cached:
            return {**cached, "status": "rate_limited", "error": msg}
        return {"status": "rate_limited", "items": [], "error": msg}
    if r.status != 200:
        if cached:
            return {**cached, "status": "stale", "error": r.error or f"HTTP {r.status}"}
        return {"status": "error", "items": [], "error": r.error or f"HTTP {r.status}"}
    try:
        items = r.json().get("items") or []
    except ValueError as e:
        return {"status": "error", "items": [], "error": f"bad JSON: {e}"}
    out = []
    for i, it in enumerate(items[:limit]):
        owner, repo = (it.get("full_name") or "/").split("/", 1)
        launch = repo_launch(owner, repo, fetch=fetch, cdir=cdir, ttl=ttl, now=now) if i < readmes else []
        out.append({"repo": it.get("full_name"), "url": it.get("html_url"), "stars": it.get("stargazers_count") or 0,
                    "description": it.get("description") or "", "updated_at": it.get("pushed_at"),
                    "license": (it.get("license") or {}).get("spdx_id"), "launch": launch})
    res = {"status": "ok", "items": out, "error": "", "at": now(), "query": query}
    _write(cp, json.dumps(res, ensure_ascii=False))
    return res


def cached_repo_launch(owner: str | None, repo: str | None, subdir: str | None = None,
                       cdir: str | Path | None = None) -> list[dict]:
    """Launch commands from an already-cached README only (no network: quick_search uses this)."""
    if not owner or not repo:
        return []
    sub = re.sub(r"^tree/[^/]+/", "", (subdir or "").strip("/"))
    p = _gh_cache(cdir, re.sub(r"[^\w.-]+", "_", f"{owner}__{repo}__{sub}") + ".md")
    try:
        return extract_launch_commands(p.read_text(encoding="utf-8"))
    except OSError:
        return []


# ---------------------------------------------------------------------------------------------- quick search
GROUPS = {0: "🏠 local free MCP server", 1: "MCP server", 2: "free public API (no auth)",
          3: "public API (key/OAuth)", 4: "☁️ remote MCP server"}


def _group(e: dict) -> int:
    if e.get("kind") == "api":
        return 2 if e.get("auth") == "none" else 3
    tags = e.get("tags") or []
    inst = e.get("install") or {}
    local = "local" in tags or (inst.get("kind") in ("npm", "pypi", "oci") and inst.get("transport", "stdio") == "stdio")
    if local:
        return 0
    if "cloud" in tags or e.get("remote_url"):
        return 4
    return 1


def launch_for(e: dict, cdir: str | Path | None = None) -> tuple[str, str]:
    """(launch text, where it came from) for an MCP row, local data only."""
    if e.get("launch"):
        return e["launch"][0]["text"], "readme-entry"
    inst = e.get("install") or {}
    if e.get("source") == "registry" and inst.get("kind"):
        try:
            from .autoload import launch_spec
            spec = launch_spec(e)
            if "command" in spec:
                return " ".join([spec["command"], *spec["args"]]), "registry"
        except Exception:  # noqa: BLE001
            pass
    owner, repo = _owner_repo(e.get("repo_url"))
    sub = None
    if e.get("repo_url") and "/tree/" in e["repo_url"]:
        sub = e["repo_url"].split(f"{owner}/{repo}/", 1)[-1]
    cmds = cached_repo_launch(owner, repo, sub, cdir)
    if cmds:
        return cmds[0]["text"], "github-readme"
    if e.get("source") == "registry" and e.get("remote_url"):
        return f"remote: {e['remote_url']} (needs your approval)", "registry-remote"
    return UNKNOWN_LAUNCH + (f": {e.get('repo_url') or e.get('homepage') or ''}".rstrip(": ")), "unknown"


def quick_search(query: str, limit: int = 10, *, cdir: str | Path | None = None,
                 index: McpIndex | None = None) -> dict:
    """Local-only ranked search over the cached index (no network). -> {query, ms, results: [...], count}."""
    idx = index or open_index(cdir)          # opened once per process; not part of the search time
    t0 = time.perf_counter()
    hits = idx.search(query, limit=max(limit * 3, 20))
    rows = []
    for h in hits:
        g = _group(h)
        row = {"group": g, "group_label": GROUPS[g], "kind": h.get("kind") or "mcp", "name": h["name"],
               "description": (h.get("description") or "")[:200], "source": h.get("source"),
               "sources": h.get("sources"), "score": h.get("score"), "id": h["id"]}
        if row["kind"] == "api":
            row.update(url=h.get("url"), auth=h.get("auth"), category=h.get("category"))
        else:
            row["repo_url"] = h.get("repo_url") or h.get("homepage")
            row["launch"], row["launch_source"] = launch_for(h, cdir)
        rows.append(row)
    rows.sort(key=lambda r: (r["group"], -(r["score"] or 0)))
    rows = rows[:limit]
    return {"query": query, "ms": round((time.perf_counter() - t0) * 1000, 2), "count": len(rows), "results": rows}
