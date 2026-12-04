"""Automated API synthesis (CLAUDE.md §0.2, §1.3): traffic -> deterministic operations, api-anything model.

Preferred engine for websites is the real goodnight000/api-anything (MIT), wrapped by apianything.py. This package
is the native fallback and the engine for desktop-app HAR/mitm captures:

    har.py        load + normalize HAR entries (XHR/fetch/GraphQL)
    learn.py      2-sample diff -> Operation (params, derived values, volatile generators, shape signature)
    operation.py  the Operation spec (+ render)
    store.py      versioned operation files per site
    replay.py     raw HTTP -> in-page fetch -> DOM (reads only) ladder
    repair.py     schema-drift repair, saved only after a successful replay
    guards.py     confirm gate, idempotency ledger, dry run masking, rate limit
    cookies.py    cookie jars by reference, values only in the secrets store
    auth_flows.py authenticated flows on a persistent browser profile (Notte pattern, native; Notte is SSPL)
    mcp_server.py learned operations as MCP tools (official SDK MCPServer)
    api.py        call_route(): what the Tier router calls for an "http" skill route

Notte is SSPL (ADR-001): pattern only, never a dependency.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
OPS_DIRNAME = "synth_ops"
