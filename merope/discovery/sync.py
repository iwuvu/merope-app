"""Sync every free source into the local index (CLAUDE.md §1.1), 24 h TTL per source.

    python -m merope.discovery.sync [--sources raw,registry] [--refresh] [--max-pages N] [--cache-dir DIR]

    raw       registry_harvester.harvest(): awesome-mcp-servers, modelcontextprotocol/servers, public-apis READMEs
    registry  official MCP Registry JSON (/v0.1/servers, /v0 fallback), incremental with updated_since

Cloudflare-protected HTML (glama.ai, mcpservers.org) is never scraped; those sources were removed on purpose.
The cadence is the caller's; within the TTL a source answers "cached" without touching the network.
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from . import _http
from . import registry_harvester as H
from .index import McpIndex
from .registry_sync import sync_registry

ALL_SOURCES = ("raw", "registry")


def sync_all(index: McpIndex | None = None, sources=ALL_SOURCES, timeout: float = 30.0, *,
             fetch: _http.Fetch | None = None, refresh: bool = False, ttl: float = H.TTL,
             cdir=None, options: dict | None = None, now=time.time) -> dict:
    """{source: report}. A source that raises is reported as status "error"; the others still run."""
    index = index or H.open_index(cdir)
    report: dict = {}
    for src in sources:
        t0 = now()
        kw = dict((options or {}).get(src) or {})
        try:
            if src == "raw":
                rep = H.harvest(refresh=refresh, fetch=fetch, cdir=cdir, ttl=ttl, index=index, timeout=timeout)
                rep["status"] = "ok" if all(s["status"] != "error" for s in rep["sources"].values()) else "partial"
            elif src == "registry":
                last = index.get_meta("status.registry") or {}
                if not refresh and last.get("status") == "ok" and now() - float(last.get("at", 0)) < ttl:
                    rep = {**last, "status": "cached"}
                else:
                    rep = sync_registry(index, fetch=fetch, timeout=timeout, **kw)
            else:
                rep = {"status": "error", "error": f"unknown source {src!r} (glama/mcpservers were removed: "
                                                   "CLAUDE.md §1 forbids scraping their HTML)"}
        except Exception as e:  # noqa: BLE001 - one bad source must not stop the others
            rep = {"status": "error", "error": f"{type(e).__name__}: {e}"}
        rep["source"] = src
        rep["seconds"] = round(now() - t0, 2)
        if rep["status"] != "cached":
            rep["at"] = now()
        if src == "registry":
            rep["count"] = index.count("registry")
            index.set_meta("status.registry", rep)
        report[src] = rep
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="merope.discovery.sync")
    ap.add_argument("--sources", default=",".join(ALL_SOURCES))
    ap.add_argument("--refresh", action="store_true", help="ignore the 24 h cache")
    ap.add_argument("--max-pages", type=int, default=None, help="registry pages per run (default: all)")
    ap.add_argument("--full", action="store_true", help="ignore updated_since (full registry pull)")
    ap.add_argument("--cache-dir", default=None)
    ap.add_argument("--timeout", type=float, default=30.0)
    a = ap.parse_args(argv)
    opts = {"registry": {"max_pages": a.max_pages, "full": a.full}}
    rep = sync_all(None, [s.strip() for s in a.sources.split(",") if s.strip()], a.timeout, refresh=a.refresh,
                   cdir=a.cache_dir, options=opts)
    sys.stdout.write(json.dumps(rep, indent=1, ensure_ascii=False, default=str) + "\n")
    return 0 if all(r.get("status") in ("ok", "cached", "partial") for r in rep.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
