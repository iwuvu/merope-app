"""Typed JSON-RPC 2.0 plumbing between Shell, Orchestrator and Motor (ADR-001 §2).

The contract lives in protocol/merope-rpc.schema.json; this package builds and checks envelopes against it.
"""
from .protocol import (  # noqa: F401
    PROTOCOL_VERSION,
    DiffUnconfirmed,
    GateMismatch,
    Killed,
    MutexPreempted,
    PermissionMissing,
    RpcError,
    make_error,
    make_notification,
    make_request,
    make_response,
    schema_events,
    schema_methods,
    validate,
)
