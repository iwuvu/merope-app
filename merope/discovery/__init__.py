"""Live MCP registry auto-loader (CLAUDE.md §1.1, blueprint §2b).

    registry_harvester       raw READMEs (awesome-mcp-servers, modelcontextprotocol/servers, public-apis) -> 24 h cache
                             in ~/.merope/cache (MEROPE_CACHE_DIR), parsed JSON + index; quick_search(); free GitHub
    index.McpIndex           SQLite FTS5 index of MCP servers and free public APIs
    registry_sync            official MCP Registry JSON (/v0.1, /v0 fallback), incremental
    sync.sync_all            pull every source into the index (24 h TTL; cadence is the caller's)
    autoload.AutoLoader      launch an approved server and call its tools through the official mcp SDK v2 client
    discover.discover        the pre-build discovery pipeline: MCP index -> unofficial catalog -> GitHub -> synth

No Cloudflare-protected HTML is scraped (glama.ai, mcpservers.org, GitHub web UI) and no paid gateway is a default
(CLAUDE.md §1, zero-paywall / raw-first). Paths: the app root is merope/ (ROOT); runtime data goes in ROOT/data, the curated catalog of unofficial APIs is
ROOT/discovery/unofficial_apis.yaml (optional).
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
CATALOG_PATH = ROOT / "discovery" / "unofficial_apis.yaml"
