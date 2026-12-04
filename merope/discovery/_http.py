"""Small stdlib HTTP GET with a realistic browser User-Agent and jittered backoff on 429/5xx (CLAUDE.md §5)."""
from __future__ import annotations

import random
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
RETRY_STATUS = {429, 500, 502, 503, 504}


@dataclass
class Resp:
    status: int                       # 0 = no answer (network error)
    body: bytes = b""
    headers: dict = field(default_factory=dict)
    error: str = ""

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self):
        import json
        return json.loads(self.body.decode("utf-8"))


class Fetch(Protocol):
    def __call__(self, url: str, headers: dict | None = None, timeout: float = 30.0) -> Resp: ...


def _once(url: str, headers: dict | None, timeout: float) -> Resp:
    h = {"User-Agent": UA, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - http(s) URLs we build ourselves
            return Resp(r.status, r.read(), {k.lower(): v for k, v in r.headers.items()})
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read()
        except Exception:  # noqa: BLE001
            pass
        return Resp(e.code, body, {k.lower(): v for k, v in (e.headers or {}).items()}, f"HTTP {e.code}")
    except Exception as e:  # noqa: BLE001 - DNS, TLS, timeout: one answer shape for callers
        return Resp(0, b"", {}, f"{type(e).__name__}: {e}")


def fetch(url: str, headers: dict | None = None, timeout: float = 30.0, *, retries: int = 2,
          base_delay: float = 1.0, sleep: Callable[[float], None] = time.sleep) -> Resp:
    """GET url. Retries 429/5xx/no-answer with jittered exponential backoff (honours a small Retry-After)."""
    r = Resp(0, error="not tried")
    for attempt in range(retries + 1):
        r = _once(url, headers, timeout)
        if r.status not in RETRY_STATUS and r.status != 0:
            return r
        if attempt == retries:
            break
        delay = base_delay * (2 ** attempt) * random.uniform(0.7, 1.3)
        ra = r.headers.get("retry-after", "")
        if ra.isdigit():
            delay = max(delay, min(float(ra), 30.0))
        sleep(delay)
    return r


def jitter_sleep(lo: float, hi: float, sleep: Callable[[float], None] = time.sleep):
    sleep(random.uniform(lo, hi))
