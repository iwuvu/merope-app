"""Official MCP Registry -> index (primary source, ADR-001).

GET {base}/v0.1/servers (falls back to /v0/servers on 404)?limit=100&cursor=..&updated_since=<RFC3339>. Each item is {server: {...}, _meta:
{"io.modelcontextprotocol.registry/official": {status, isLatest, publishedAt, updatedAt}}}. One row per server name
(the latest version wins); a latest version with status "deleted" removes the row. Incremental: the start time of the
last complete sync is kept in index meta "registry.last_sync" and sent as updated_since next time.
Base URL: env MEROPE_MCP_REGISTRY_URL, default https://registry.modelcontextprotocol.io.
"""
from __future__ import annotations

import os
import time
import urllib.parse
from datetime import datetime, timezone

from . import _http
from .index import McpIndex

DEFAULT_BASE = "https://registry.modelcontextprotocol.io"
OFFICIAL = "io.modelcontextprotocol.registry/official"
KIND_ORDER = ("npm", "pypi", "oci", "nuget", "cargo", "mcpb")
META_LAST = "registry.last_sync"
META_RESUME = "registry.resume"            # {cursor, since, started} of a pass that stopped early
HEADERS = {"Accept": "application/json", "User-Agent": "merope-registry-harvester/1.0"}


def base_url() -> str:
    return (os.environ.get("MEROPE_MCP_REGISTRY_URL") or DEFAULT_BASE).rstrip("/")


def rfc3339(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _install(packages: list) -> dict | None:
    pkgs = [p for p in packages or [] if isinstance(p, dict) and p.get("identifier")]
    if not pkgs:
        return None
    pkgs.sort(key=lambda p: KIND_ORDER.index(p.get("registryType")) if p.get("registryType") in KIND_ORDER else 99)
    p = pkgs[0]
    args = [str(a.get("value") or a.get("default") or "") for a in p.get("packageArguments") or []
            if isinstance(a, dict) and a.get("type") == "positional" and (a.get("value") or a.get("default"))]
    env = [{"name": v.get("name"), "secret": bool(v.get("isSecret")), "required": bool(v.get("isRequired"))}
           for v in p.get("environmentVariables") or [] if isinstance(v, dict) and v.get("name")]
    return {"kind": p.get("registryType"), "package": p.get("identifier"), "version": p.get("version"),
            "transport": ((p.get("transport") or {}).get("type") or "stdio"), "runtime_hint": p.get("runtimeHint"),
            "args": args, "env": env}


def parse_server(item: dict) -> dict | None:
    """One registry list item -> index entry (None if it isn't a server)."""
    s = item.get("server") if isinstance(item, dict) else None
    if not isinstance(s, dict) or not s.get("name"):
        return None
    meta = ((item.get("_meta") or {}).get(OFFICIAL)) or {}
    remotes = [r for r in s.get("remotes") or [] if isinstance(r, dict) and r.get("url")]
    remotes.sort(key=lambda r: 0 if r.get("type") == "streamable-http" else 1)
    remote = remotes[0] if remotes else {}
    inst = _install(s.get("packages") or [])
    tags = ["official-registry"]
    if inst:
        tags.append(f"pkg:{inst['kind']}")
    if remote:
        tags.append("remote")
    return {
        "id": f"registry:{s['name']}",
        "name": s["name"],
        "title": s.get("title") or "",
        "description": s.get("description") or "",
        "source": "registry",
        "repo_url": (s.get("repository") or {}).get("url"),
        "install": inst,
        "remote_url": remote.get("url"),
        "remote_type": remote.get("type"),
        "remote_headers": [h.get("name") for h in remote.get("headers") or [] if isinstance(h, dict)],
        "license": None,
        "updated_at": meta.get("updatedAt") or meta.get("publishedAt"),
        "tags": tags,
        "version": s.get("version"),
        "homepage": s.get("websiteUrl"),
        "status": meta.get("status") or "active",
        "is_latest": bool(meta.get("isLatest", True)),
    }


def parse_page(doc: dict) -> tuple[list[dict], str | None]:
    entries = [e for e in (parse_server(i) for i in (doc or {}).get("servers") or []) if e]
    return entries, ((doc or {}).get("metadata") or {}).get("nextCursor")


def apply_entries(index: McpIndex, entries: list[dict]) -> tuple[int, int]:
    """Write a parsed page. Returns (written, deleted)."""
    written = deleted = 0
    for e in entries:
        if e.get("status") == "deleted":
            if e.get("is_latest") and index.mark_deleted(e["id"]):
                deleted += 1
            continue
        written += bool(index.upsert(e, commit=False))
    index.db.commit()
    return written, deleted


def sync_registry(index: McpIndex, *, base: str | None = None, fetch: _http.Fetch | None = None,
                  max_pages: int | None = None, limit: int = 100, timeout: float = 30.0, full: bool = False,
                  now=time.time) -> dict:
    """Pull the registry into the index. Report: {source, status: ok|partial|error, written, deleted, pages, error}."""
    fetch = fetch or _http.fetch
    base = (base or base_url()).rstrip("/")
    started = now()
    since = None if full else index.get_meta(META_LAST)
    resume = index.get_meta(META_RESUME) or {}
    cursor = None
    if resume.get("cursor") and (full or resume.get("since") == since):
        cursor, since, started = resume["cursor"], resume.get("since"), float(resume.get("started") or started)
    rep: dict = {"source": "registry", "status": "ok", "written": 0, "deleted": 0, "pages": 0, "error": "",
                 "updated_since": since, "resumed": bool(cursor)}
    api = "v0.1"
    while True:
        q = {"limit": str(limit)}
        if cursor:
            q["cursor"] = cursor
        if since:
            q["updated_since"] = since
        r = fetch(f"{base}/{api}/servers?{urllib.parse.urlencode(q)}", HEADERS, timeout)
        if r.status == 404 and api == "v0.1" and not rep["pages"]:
            api = "v0"                        # older deployments only serve /v0
            r = fetch(f"{base}/{api}/servers?{urllib.parse.urlencode(q)}", HEADERS, timeout)
        if r.status != 200:
            rep["status"] = "partial" if rep["pages"] or rep["resumed"] else "error"
            rep["error"] = r.error or f"HTTP {r.status}"
            break
        try:
            entries, cursor = parse_page(r.json())
        except ValueError as e:
            rep["status"] = "partial" if rep["pages"] else "error"
            rep["error"] = f"bad JSON: {e}"
            break
        w, d = apply_entries(index, entries)
        rep["written"] += w
        rep["deleted"] += d
        rep["pages"] += 1
        if not cursor:
            break
        if max_pages and rep["pages"] >= max_pages:
            rep["status"] = "partial"
            rep["error"] = f"stopped after {max_pages} pages; the next run resumes here"
            break
    rep["api"] = api
    if rep["status"] == "ok":
        index.set_meta(META_LAST, rfc3339(started))
        index.set_meta(META_RESUME, None)
    elif rep["pages"]:
        # next time: continue from the next page (or retry the one that failed), keeping this pass's start time
        index.set_meta(META_RESUME, {"cursor": cursor, "since": since, "started": started})
    return rep
