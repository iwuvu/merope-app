"""What the Tier router calls for a skill route of kind "http".

    call_route(route, params, dry_run=False, confirm=halo_confirm) -> {"ok", "tier_used", "status", "data", "error"}

route is either {"synth_op": "<site>/<op_id>"} (a learned operation in data_dir/synth_ops) or an inline
{"request": {"method", "url", "headers", "query", "body", "cookies_ref"}} whose strings may hold {{param}} templates.
Writes pass the confirm gate and the idempotency ledger; dry_run returns the masked request and sends nothing.
"""
from __future__ import annotations

import hashlib
import json
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import DATA_DIR, OPS_DIRNAME
from .guards import DuplicateWrite, Guard, WriteRefused
from .learn import learn_from_samples
from .operation import READ_METHODS, Operation, RenderError, placeholders
from .repair import Relearn, Repairer
from .replay import Replayer
from .store import OperationStore


def _result(ok: bool, tier: str | None = None, status: int | None = None, data: Any = None,
            error: str | None = None) -> dict:
    return {"ok": ok, "tier_used": tier, "status": status, "data": data, "error": error}


def inline_operation(req: dict) -> Operation:
    method = str(req.get("method") or "GET").upper()
    url = str(req.get("url") or "")
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https") or not u.netloc:
        raise RenderError(f"inline request needs an http(s) url (got {url[:80]!r})")
    body = req.get("body")
    kind = req.get("body_kind") or ("json" if isinstance(body, (dict, list)) else "text" if body is not None else None)
    query = dict(req.get("query") or {})
    headers = {str(k).lower(): v for k, v in (req.get("headers") or {}).items()}
    names = placeholders(url) | placeholders(query) | placeholders(headers) | placeholders(body)
    write = bool(req.get("write")) if "write" in req else method not in READ_METHODS
    digest = hashlib.sha256(json.dumps([method, url, query, body], sort_keys=True, default=str).encode()).hexdigest()
    return Operation(id=f"inline_{digest[:12]}", site=u.netloc, method=method, url_template=url, query=query,
                     headers=headers, body=body, body_kind=kind,
                     params={n: {"type": "string", "source": "inline", "required": True} for n in sorted(names)},
                     cookies_ref=req.get("cookies_ref"), write=write, description=f"{method} {u.netloc}{u.path}")


def _coerce_inline(op: Operation, params: dict) -> dict:
    """Inline params keep the caller's types (a whole-string {{x}} in a JSON body stays a number)."""
    for k, v in params.items():
        if k in op.params and not isinstance(v, str):
            op.params[k]["type"] = ("boolean" if isinstance(v, bool) else "integer" if isinstance(v, int)
                                    else "number" if isinstance(v, float) else "object" if isinstance(v, dict)
                                    else "array" if isinstance(v, list) else "string")
    return {k: v for k, v in params.items() if k in op.params}


def call_route(route: dict, params: dict, *, dry_run: bool, confirm: Callable[[str, dict], bool],
               data_dir: str | Path | None = None, replayer: Replayer | None = None,
               relearn: Relearn | None = None, guard: Guard | None = None) -> dict:
    data_dir = Path(data_dir or DATA_DIR)
    params = dict(params or {})
    store = OperationStore(data_dir / OPS_DIRNAME)
    try:
        if route.get("synth_op"):
            site, _, op_id = str(route["synth_op"]).rpartition("/")
            op = store.get(site, op_id) if site and op_id else None
            if op is None:
                return _result(False, error=f"no learned operation {route['synth_op']!r}")
        elif isinstance(route.get("request"), dict):
            op = inline_operation(route["request"])
            params = _coerce_inline(op, params)
        else:
            return _result(False, error="route needs synth_op or request")
        op.validate_args(params)
    except RenderError as e:
        return _result(False, error=str(e))
    guard = guard or Guard(data_dir, confirm)
    if dry_run:
        try:
            return _result(True, data=guard.dry_run(op, params))
        except RenderError as e:
            return _result(False, error=str(e))
    try:
        key = guard.before(op, params)
    except (WriteRefused, DuplicateWrite) as e:
        return _result(False, error=str(e))
    replayer = replayer or Replayer()
    if route.get("synth_op"):
        res = Repairer(store, replayer, relearn).run(op, params)
    else:
        res = replayer.replay(op, params)
    guard.after(key, res.ok, res.status)
    out = _result(res.ok, res.tier_used, res.status, res.data, res.error)
    if res.repaired:
        out["repaired"] = True
    return out


def learn(site: str, har_a, har_b, inputs_a: dict, inputs_b: dict, data_dir: str | Path | None = None,
          *, cookies_ref: str | None = None) -> list[dict]:
    """Learn from two HAR runs and save each operation (new version if one exists). Returns short summaries."""
    store = OperationStore(Path(data_dir or DATA_DIR) / OPS_DIRNAME)
    out = []
    for op in learn_from_samples(har_a, har_b, inputs_a, inputs_b, site=site, cookies_ref=cookies_ref):
        store.save(op, new_version=bool(store.versions(site, op.id)))
        out.append({"op": op.key, "version": op.version, "method": op.method, "params": sorted(op.params),
                    "derived": [d["name"] for d in op.derive], "volatile": [v["name"] for v in op.volatile],
                    "write": op.write, "notes": op.notes})
    return out
