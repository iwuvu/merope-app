"""Envelopes, error codes and schema validation for the Merope RPC contract.

Single source of truth: protocol/merope-rpc.schema.json. Nothing here re-declares method params; validate()
checks a message against the schema so a drift between code and contract fails loudly in tests.
"""
from __future__ import annotations

import itertools
import json
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = "1.0.0"
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "protocol" / "merope-rpc.schema.json"

# JSON-RPC standard codes + Merope codes (keep in sync with ErrorResponse.code description in the schema)
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
TARGET_NOT_FOUND = -32004
MUTEX_PREEMPTED = -32010
GATE_MISMATCH = -32011
PERMISSION_MISSING = -32012
DIFF_UNCONFIRMED = -32013
PROTOCOL_MISMATCH = -32014
KILLED = -32015

_ids = itertools.count(1)


class RpcError(Exception):
    code = -32000

    def __init__(self, message: str, data: dict | None = None, code: int | None = None):
        super().__init__(message)
        self.message = message
        self.data = data or {}
        if code is not None:
            self.code = code

    def to_error(self) -> dict:
        return {"code": self.code, "message": self.message, "data": self.data}

    @classmethod
    def from_error(cls, err: dict) -> RpcError:
        code = int(err.get("code", -32000))
        klass = _BY_CODE.get(code, RpcError)
        e = klass(str(err.get("message", "")), err.get("data") or {})
        e.code = code
        return e


class TargetNotFound(RpcError):
    """ax.invoke / ax.set_value / ax.read could not find the element."""
    code = TARGET_NOT_FOUND


class MutexPreempted(RpcError):
    """The user touched the mouse/keyboard: Merope yielded and paused (CLAUDE.md §5)."""
    code = MUTEX_PREEMPTED


class GateMismatch(RpcError):
    """Optical and logical state disagree before a mutating action (CLAUDE.md §2)."""
    code = GATE_MISMATCH


class PermissionMissing(RpcError):
    code = PERMISSION_MISSING


class DiffUnconfirmed(RpcError):
    """The post-action ROI diff did not show the expected change."""
    code = DIFF_UNCONFIRMED


class Killed(RpcError):
    """Esc kill-switch."""
    code = KILLED


_BY_CODE: dict[int, type[RpcError]] = {c.code: c for c in (TargetNotFound, MutexPreempted, GateMismatch, PermissionMissing,
                                                           DiffUnconfirmed, Killed)}


def _meta(trace_id: str | None = None, step_id: str | None = None, tier: int | None = None) -> dict:
    m: dict[str, Any] = {"trace_id": trace_id or uuid.uuid4().hex[:16], "ts": time.time()}
    if step_id:
        m["step_id"] = step_id
    if tier:
        m["tier"] = tier
    return m


def make_request(method: str, params: dict | None = None, *, trace_id: str | None = None,
                 step_id: str | None = None, tier: int | None = None, id: int | str | None = None) -> dict:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": id if id is not None else next(_ids), "method": method,
                           "meta": _meta(trace_id, step_id, tier)}
    if params is not None:
        msg["params"] = params
    return msg


def make_notification(method: str, params: dict | None = None, *, trace_id: str | None = None,
                      step_id: str | None = None, tier: int | None = None) -> dict:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "meta": _meta(trace_id, step_id, tier)}
    if params is not None:
        msg["params"] = params
    return msg


def make_response(id: int | str, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": id, "result": result}


def make_error(id: int | str | None, err: RpcError | dict) -> dict:
    e = err.to_error() if isinstance(err, RpcError) else err
    return {"jsonrpc": "2.0", "id": id, "error": e}


@lru_cache(maxsize=1)
def _schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _validator() -> Any:
    import jsonschema
    return jsonschema.Draft202012Validator(_schema())


def validate(msg: dict) -> list[str]:
    """Return schema errors for a message ([] = valid)."""
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
            for e in _validator().iter_errors(msg)]


def schema_methods() -> list[str]:
    return list(_schema()["$defs"]["MethodParams"]["properties"]["method"]["enum"])


def schema_events() -> list[str]:
    return list(_schema()["$defs"]["EventParams"]["properties"]["method"]["enum"])


def encode_frame(msg: dict) -> bytes:
    """u32 little-endian length prefix + UTF-8 JSON (Orchestrator <-> Motor pipe framing)."""
    body = json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return len(body).to_bytes(4, "little") + body


def decode_frames(buf: bytearray) -> list[dict]:
    """Pop every complete frame from buf (mutates it)."""
    out = []
    while len(buf) >= 4:
        n = int.from_bytes(buf[:4], "little")
        if len(buf) < 4 + n:
            break
        out.append(json.loads(bytes(buf[4:4 + n]).decode("utf-8")))
        del buf[:4 + n]
    return out
