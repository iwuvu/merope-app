"""Write safety for synthesized operations (CLAUDE.md §1.3, §2 safeguards):

  * confirm gate   - a write runs only if confirm(action_text, detail) returns True (the Halo 1-click gate)
  * idempotency    - data_dir/synth_idempotency.json; key = op + canonical args hash; a duplicate inside the TTL
                     (default 10 min) is refused with a clear error
  * dry run        - the fully rendered request with cookies, secret headers and secret-looking fields masked
  * rate limit     - per site minimum interval plus random jitter (anti-bot, §5)
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .operation import Operation

DEFAULT_TTL = 600.0
LEDGER_NAME = "synth_idempotency.json"
MASK = "***"
SENSITIVE_KEY = re.compile(r"pass(word|wd|code)?|secret|token|otp|\bpin\b|cvv|cvc|api[_-]?key|session|auth|csrf|"
                           r"xsrf|signature|sig\b|card|ssn", re.I)
SECRET_HEADERS = {"cookie", "authorization", "proxy-authorization", "x-api-key", "x-auth-token", "x-access-token",
                  "x-csrf-token", "x-xsrf-token", "api-key", "apikey"}

Confirm = Callable[[str, dict], bool]


class WriteRefused(Exception):
    pass


class DuplicateWrite(Exception):
    pass


def canonical(args: dict) -> str:
    return json.dumps(args or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def idem_key(op_key: str, args: dict) -> str:
    return hashlib.sha256(f"{op_key}\n{canonical(args)}".encode()).hexdigest()


class IdempotencyLedger:
    def __init__(self, path: str | Path, ttl: float = DEFAULT_TTL, now: Callable[[], float] = time.time):
        self.path, self.ttl, self.now = Path(path), ttl, now
        self.lock = threading.Lock()

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, d: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def claim(self, op_key: str, args: dict) -> str:
        """Record the write before it is sent. Raises DuplicateWrite if the same write ran inside the TTL."""
        k = idem_key(op_key, args)
        with self.lock:
            now = self.now()
            d = {kk: v for kk, v in self._read().items() if now - float(v.get("at", 0)) < self.ttl}
            if k in d:
                age = int(now - float(d[k]["at"]))
                raise DuplicateWrite(f"refused: the same write ({op_key}) with the same arguments ran {age}s ago; "
                                     f"duplicates are blocked for {int(self.ttl)}s")
            d[k] = {"op": op_key, "at": now}
            self._write(d)
        return k

    def release(self, key: str):
        """Forget a claim whose request certainly did not apply (refused before sending, or a 4xx)."""
        with self.lock:
            d = self._read()
            if d.pop(key, None) is not None:
                self._write(d)


class RateLimiter:
    def __init__(self, min_interval: float = 1.0, jitter: tuple[float, float] = (0.1, 0.6),
                 sleep: Callable[[float], None] = time.sleep, now: Callable[[], float] = time.monotonic):
        self.min_interval, self.jitter, self.sleep, self.now = min_interval, jitter, sleep, now
        self.last: dict[str, float] = {}
        self.lock = threading.Lock()

    def wait(self, site: str) -> float:
        with self.lock:
            t = self.now()
            due = self.last.get(site, -1e18) + self.min_interval + random.uniform(*self.jitter)
            delay = max(0.0, due - t)
            self.last[site] = t + delay
        if delay > 0:
            self.sleep(delay)
        return delay


def _mask_tree(v: Any, key: str = "") -> Any:
    if isinstance(v, dict):
        return {k: _mask_tree(x, str(k)) for k, x in v.items()}
    if isinstance(v, list):
        return [_mask_tree(x, key) for x in v]
    if key and SENSITIVE_KEY.search(key) and v not in (None, ""):
        return MASK
    return v


def mask_url(url: str) -> str:
    u = urllib.parse.urlsplit(url)
    if not u.query:
        return url
    q = [(k, MASK if SENSITIVE_KEY.search(k) else v) for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True)]
    return urllib.parse.urlunsplit(u._replace(query=urllib.parse.urlencode(q, safe="*")))


def mask_request(req: dict, op: Operation | None = None) -> dict:
    """A rendered request made safe to show: secrets and cookies never appear."""
    secret = SECRET_HEADERS | {h.lower() for h in (op.secret_headers if op else [])}
    headers: dict[str, Any] = {k: (MASK if k.lower() in secret or SENSITIVE_KEY.search(k) else v)
               for k, v in (req.get("headers") or {}).items()}
    out = {"method": req.get("method"), "url": mask_url(req.get("url", "")), "headers": headers,
           "body": _mask_tree(req.get("body_obj")) if req.get("body_obj") is not None else None}
    if op is not None and op.cookies_ref:
        out["cookies"] = f"<jar {op.cookies_ref!r}: values kept in the secrets store>"
    for h in (op.secret_headers if op else []):
        headers[h] = MASK
    return out


def action_text(op: Operation, req: dict) -> str:
    u = urllib.parse.urlsplit(req.get("url", ""))
    return f"{op.method} {u.netloc}{u.path} ({op.key})"


class Guard:
    def __init__(self, data_dir: str | Path, confirm: Confirm | None = None, *, ttl: float = DEFAULT_TTL,
                 limiter: RateLimiter | None = None, now: Callable[[], float] = time.time):
        self.confirm = confirm
        self.ledger = IdempotencyLedger(Path(data_dir) / LEDGER_NAME, ttl, now)
        self.limiter = limiter or RateLimiter()

    @staticmethod
    def preview_values(op: Operation) -> dict:
        return {d["name"]: f"<derived from request #{d.get('from_request_index')}>" for d in op.derive}

    def dry_run(self, op: Operation, args: dict) -> dict:
        req = op.render(args, self.preview_values(op))
        return {"dry_run": True, "write": op.write, "operation": op.key, "request": mask_request(req, op)}

    def before(self, op: Operation, args: dict) -> str | None:
        """Gate + ledger + rate limit. Returns the idempotency key for a write (None for a read)."""
        key = None
        if op.write:
            if self.confirm is None:
                raise WriteRefused(f"{op.key} is a write and no confirmation gate is available")
            preview = self.dry_run(op, args)
            if self.confirm(action_text(op, preview["request"]), preview) is not True:
                raise WriteRefused(f"refused by user: {op.key}")
            key = self.ledger.claim(op.key, args)
        self.limiter.wait(op.site)
        return key

    def after(self, key: str | None, ok: bool, status: int | None):
        """Release the claim when the write certainly did not apply (a 4xx answer)."""
        if key and not ok and status is not None and 400 <= status < 500:
            self.ledger.release(key)
