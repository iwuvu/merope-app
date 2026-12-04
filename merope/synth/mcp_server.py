"""Learned operations as MCP tools (official mcp SDK v2 MCPServer, stdio).

    python -m merope.synth.mcp_server --site example.com [--data-dir data] [--allow-writes]

Every tool validates its arguments, takes dry_run, and runs Replayer (raw HTTP first; no browser in this process)
behind the guards. A stdio server can't reach the Halo gate, so writes are served only with --allow-writes and
each write call must carry confirmed=true (the calling agent's statement that the user approved that exact write);
the idempotency ledger and rate limit still apply.
"""
from __future__ import annotations

import argparse
import inspect
import json
from pathlib import Path
from typing import Any

from . import DATA_DIR, OPS_DIRNAME
from .auth_flows import compile_flow_to_tools, tool_name
from .guards import DuplicateWrite, Guard, WriteRefused
from .operation import Operation, RenderError
from .repair import Repairer
from .replay import Replayer
from .store import OperationStore

PY_TYPES: dict[str, Any] = {"string": str, "integer": int, "number": float, "boolean": bool, "object": dict,
                            "array": list}


def _tool_fn(op: Operation, store: OperationStore, replayer: Replayer, data_dir: Path):
    def run(**kw) -> str:
        dry = bool(kw.pop("dry_run", False))
        confirmed = bool(kw.pop("confirmed", False))
        args = {k: v for k, v in kw.items() if v is not None}
        guard = Guard(data_dir, (lambda _t, _d: confirmed))
        try:
            if dry:
                return json.dumps(guard.dry_run(op, args), ensure_ascii=False)
            key = guard.before(op, args)
        except (RenderError, WriteRefused, DuplicateWrite) as e:
            return json.dumps({"ok": False, "error": str(e)})
        res = Repairer(store, replayer).run(op, args)
        guard.after(key, res.ok, res.status)
        return json.dumps(res.to_dict(), ensure_ascii=False, default=str)

    params = []
    for name, p in op.params.items():
        typ = PY_TYPES.get(p.get("type", "string"), str)
        req = p.get("required", True)
        params.append(inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY,
                                        default=inspect.Parameter.empty if req else None,
                                        annotation=typ if req else (typ | None)))
    params.append(inspect.Parameter("dry_run", inspect.Parameter.KEYWORD_ONLY, default=False, annotation=bool))
    if op.write:
        params.append(inspect.Parameter("confirmed", inspect.Parameter.KEYWORD_ONLY, default=False, annotation=bool))
    run.__signature__ = inspect.Signature(params, return_annotation=str)  # type: ignore[attr-defined]
    run.__annotations__ = {p.name: p.annotation for p in params} | {"return": str}
    run.__name__ = tool_name(op)
    return run


def build_server(site: str, data_dir: str | Path | None = None, *, allow_writes: bool = False,
                 replayer: Replayer | None = None):
    from mcp.server.mcpserver import MCPServer
    from mcp_types import ToolAnnotations

    data_dir = Path(data_dir or DATA_DIR)
    store = OperationStore(data_dir / OPS_DIRNAME)
    replayer = replayer or Replayer()
    ops = [op for op in store.list_ops(site) if allow_writes or not op.write]
    server = MCPServer(name=f"merope-synth-{site}", version="0.1",
                       instructions=f"Learned operations for {site}. Read-only unless marked WRITE.")
    for op, spec in zip(ops, compile_flow_to_tools(ops), strict=True):
        server.add_tool(_tool_fn(op, store, replayer, data_dir), name=spec["name"], description=spec["description"],
                        annotations=ToolAnnotations(read_only_hint=not op.write, destructive_hint=op.write,
                                                    idempotent_hint=not op.write, open_world_hint=True),
                        structured_output=False)
    return server


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="merope.synth.mcp_server")
    ap.add_argument("--site", required=True)
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--allow-writes", action="store_true")
    a = ap.parse_args(argv)
    build_server(a.site, a.data_dir, allow_writes=a.allow_writes).run("stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
