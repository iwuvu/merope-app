"""Cookie jars by reference. Operation specs only name a jar (cookies_ref); the values live in Merope's encrypted
secrets store (merope.secrets: DPAPI on Windows, Keychain on macOS) under "synth.jar.<ref>" (cookies) and
"synth.hdr.<ref>" (secret headers such as Authorization). Tests and machines without a store use MemoryStore.
"""
from __future__ import annotations

import json
import threading
from typing import Protocol


class Store(Protocol):
    def get(self, name: str) -> str: ...
    def set(self, name: str, value: str) -> None: ...


class MemoryStore:
    def __init__(self):
        self.data: dict[str, str] = {}
        self.lock = threading.Lock()

    def get(self, name: str) -> str:
        with self.lock:
            return self.data.get(name, "")

    def set(self, name: str, value: str) -> None:
        with self.lock:
            if value:
                self.data[name] = value
            else:
                self.data.pop(name, None)


class SecretsStore:
    """merope.secrets (encrypted, this OS user only)."""

    def get(self, name: str) -> str:
        from .. import secrets
        return secrets.get_key(name)

    def set(self, name: str, value: str) -> None:
        from .. import secrets
        secrets.set_key(name, value)


_store: Store | None = None
_fallback = MemoryStore()


def set_store(store: Store | None) -> None:
    """Use this store for every jar (None = back to the secrets store)."""
    global _store
    _store = store


def get_store() -> Store:
    if _store is not None:
        return _store
    try:
        from .. import secrets  # noqa: F401
        return SecretsStore()
    except Exception:  # noqa: BLE001 - no DPAPI/Keychain here: keep jars in memory for this process only
        return _fallback


def _key(kind: str, ref: str) -> str:
    if not ref or not str(ref).strip():
        raise ValueError("a jar needs a reference name")
    return f"synth.{kind}.{ref}"


def _load(kind: str, ref: str) -> dict:
    try:
        raw = get_store().get(_key(kind, ref))
        d = json.loads(raw) if raw else {}
        return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
    except (ValueError, OSError):
        return {}


def save_jar(ref: str, cookies: dict) -> None:
    get_store().set(_key("jar", ref), json.dumps({str(k): str(v) for k, v in (cookies or {}).items()}) if cookies
                    else "")


def load_jar(ref: str) -> dict:
    return _load("jar", ref)


def update_jar(ref: str, cookies: dict) -> dict:
    jar = load_jar(ref)
    jar.update(cookies or {})
    save_jar(ref, jar)
    return jar


def save_headers(ref: str, headers: dict) -> None:
    get_store().set(_key("hdr", ref), json.dumps({str(k).lower(): str(v) for k, v in (headers or {}).items()})
                    if headers else "")


def load_headers(ref: str) -> dict:
    return _load("hdr", ref)


def cookie_header(cookies: dict) -> str:
    return "; ".join(f"{k}={v}" for k, v in cookies.items())
