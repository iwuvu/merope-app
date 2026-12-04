"""Replay ladder for a learned operation (CLAUDE.md §1.3):

    1. http       raw HTTP (urllib) with the jar's cookies, realistic browser headers, jittered backoff on 429/5xx
    2. page_fetch `fetch()` run inside a signed-in browser page (CDP Runtime.evaluate on browser_cdp.Browser)
    3. dom        READ-ONLY operations only: open the page and read it (selector text or the AX snapshot)

A 401/403/407, a 429 that outlasts the retries, no answer, or a bot-challenge page escalates to the next tier.
Writes are never retried on 5xx/no answer (the server may have applied them) and never use the DOM tier.
Executors are injectable (tests use fakes).
"""
from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import cookies as jars
from .learn import extract
from .operation import Operation, RenderError

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
BASE_HEADERS = {"user-agent": UA, "accept": "application/json, text/plain, */*",
                "accept-language": "en-US,en;q=0.9"}
ESCALATE_STATUS = {401, 403, 407}
RETRY_STATUS = {429, 500, 502, 503, 504}
TIERS = ("http", "page_fetch", "dom")


@dataclass
class RawResponse:
    status: int
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    url: str = ""
    set_cookies: dict = field(default_factory=dict)
    error: str = ""


@dataclass
class ReplayResult:
    ok: bool
    tier_used: str | None = None
    status: int | None = None
    data: Any = None
    repaired: bool = False
    error: str | None = None
    attempts: list = field(default_factory=list)
    escalate: bool = False                       # this tier failed in a way the next tier may fix

    def to_dict(self) -> dict:
        return {"ok": self.ok, "tier_used": self.tier_used, "status": self.status, "data": self.data,
                "repaired": self.repaired, "error": self.error}


class HttpExecutor(Protocol):
    def send(self, req: dict, timeout: float) -> RawResponse: ...


class PageExecutor(Protocol):
    def fetch(self, req: dict, origin: str, timeout: float) -> RawResponse: ...


class DomExecutor(Protocol):
    def extract(self, page_url: str, selector: str | None, timeout: float) -> Any: ...


# ---------------------------------------------------------------------------------------------- default executors
class UrllibExecutor:
    def send(self, req: dict, timeout: float) -> RawResponse:
        r = urllib.request.Request(req["url"], data=req.get("body"), method=req["method"],
                                   headers=req.get("headers") or {})
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:  # noqa: S310 - learned http(s) URL
                return _raw(resp.status, resp.headers, resp.read(), resp.geturl())
        except urllib.error.HTTPError as e:
            try:
                body = e.read()
            except Exception:  # noqa: BLE001
                body = b""
            return _raw(e.code, e.headers, body, req["url"])
        except Exception as e:  # noqa: BLE001
            return RawResponse(0, url=req["url"], error=f"{type(e).__name__}: {e}")


def _raw(status, headers, body, url) -> RawResponse:
    sc = {}
    for v in (headers.get_all("Set-Cookie") or []) if headers is not None else []:
        k, _, rest = v.partition("=")
        sc[k.strip()] = rest.split(";", 1)[0].strip()
    h = {k.lower(): v for k, v in headers.items()} if headers is not None else {}
    return RawResponse(status, h, body, url, sc)


FETCH_JS = """(async () => {
  const req = %s;
  const r = await fetch(req.url, {method: req.method, headers: req.headers, body: req.body, credentials: 'include'});
  const h = {}; r.headers.forEach((v, k) => { h[k] = v; });
  return {status: r.status, headers: h, body: await r.text(), url: r.url};
})()"""


class CdpPageExecutor:
    """fetch() inside a tab of Merope's persistent-profile browser (merope.browser_cdp.Browser)."""

    def __init__(self, browser):
        self.browser = browser
        self.tabs: dict[str, Any] = {}

    def _tab(self, origin: str):
        t = self.tabs.get(origin)
        if t is None or getattr(t, "closed", False):
            self.browser.connect()
            t = self.browser.open(origin + "/", new=True)
            self.tabs[origin] = t
        return t

    def fetch(self, req: dict, origin: str, timeout: float) -> RawResponse:
        hdr = {k: v for k, v in (req.get("headers") or {}).items()
               if k.lower() not in ("cookie", "user-agent", "accept-encoding", "host", "content-length")}
        payload = {"url": req["url"], "method": req["method"], "headers": hdr,
                   "body": req["body"].decode("utf-8", "replace") if req.get("body") else None}
        tab = self._tab(origin)
        res = self.browser.call("Runtime.evaluate", {"expression": FETCH_JS % json.dumps(payload),
                                                     "awaitPromise": True, "returnByValue": True},
                                tab, timeout=timeout)
        if res.get("exceptionDetails"):
            return RawResponse(0, url=req["url"], error="page fetch threw: " +
                               str((res["exceptionDetails"] or {}).get("text", ""))[:200])
        v = (res.get("result") or {}).get("value") or {}
        return RawResponse(int(v.get("status") or 0), {k.lower(): s for k, s in (v.get("headers") or {}).items()},
                           str(v.get("body") or "").encode(), v.get("url") or req["url"])


class CdpDomExecutor:
    """Read-only page reading: navigate, then a selector's text (or the accessibility snapshot)."""

    def __init__(self, browser):
        self.browser = browser

    def extract(self, page_url: str, selector: str | None, timeout: float) -> Any:
        b = self.browser
        b.connect()
        tab = b.open(page_url, new=True)
        try:
            if selector:
                res = b.call("Runtime.evaluate", {
                    "expression": f"Array.from(document.querySelectorAll({json.dumps(selector)}))"
                                  ".map(e => e.innerText.trim())", "returnByValue": True}, tab, timeout=timeout)
                return (res.get("result") or {}).get("value")
            return b.snapshot(tab)
        finally:
            try:
                b.close_tab(tab)
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------------------------- the replayer
def parse_body(raw: RawResponse) -> tuple[Any, str]:
    text = raw.body.decode("utf-8", "replace") if raw.body else ""
    ct = (raw.headers.get("content-type") or "").lower()
    if "json" in ct or text.lstrip()[:1] in ("{", "["):
        try:
            return json.loads(text), "json"
        except ValueError:
            pass
    return text, "html" if "html" in ct else "text"


def challenged(raw: RawResponse, op: Operation) -> bool:
    """A bot wall answered instead of the API (HTML challenge where JSON was learned)."""
    if raw.status >= 400 or op.response_shape is None:
        return False
    head = raw.body[:6000].lower()
    return (b"<html" in head or b"<!doctype" in head) and any(
        s in head for s in (b"cf-chl", b"captcha", b"just a moment", b"are you a robot", b"px-captcha"))


class Replayer:
    def __init__(self, http: HttpExecutor | None = None, page: PageExecutor | None = None,
                 dom: DomExecutor | None = None, *, max_retries: int = 2, base_delay: float = 0.8,
                 sleep: Callable[[float], None] = time.sleep, timeout: float = 30.0):
        self.http = http if http is not None else UrllibExecutor()
        self.page, self.dom = page, dom
        self.max_retries, self.base_delay, self.sleep, self.timeout = max_retries, base_delay, sleep, timeout

    def tiers_for(self, op: Operation, allow: tuple = TIERS) -> list[str]:
        out = []
        if "http" in allow and self.http is not None:
            out.append("http")
        if "page_fetch" in allow and self.page is not None:
            out.append("page_fetch")
        if "dom" in allow and self.dom is not None and not op.write:
            out.append("dom")
        return out

    def replay(self, op: Operation, args: dict | None = None, *, allow: tuple = TIERS) -> ReplayResult:
        try:
            args = op.validate_args(args or {})
        except RenderError as e:
            return ReplayResult(False, error=str(e))
        jar = jars.load_jar(op.cookies_ref) if op.cookies_ref else {}
        secret = jars.load_headers(op.cookies_ref) if op.cookies_ref else {}
        tiers = self.tiers_for(op, allow)
        if not tiers:
            return ReplayResult(False, error="no replay tier available")
        last = ReplayResult(False, error="not tried")
        for tier in tiers:
            res = self._dom(op, args) if tier == "dom" else self._request_tier(tier, op, args, jar, secret)
            last.attempts.append({"tier": tier, "status": res.status, "error": res.error})
            res.attempts = last.attempts
            if res.ok or not res.escalate:
                return res
            last = res
        return last

    # ------------------------------------------------------------------ one request tier
    def _send(self, tier: str, op: Operation, req: dict) -> RawResponse:
        origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(req["url"]))
        raw = RawResponse(0, error="not sent")
        for attempt in range(self.max_retries + 1):
            raw = self.http.send(req, self.timeout) if tier == "http" else \
                self.page.fetch(req, origin, self.timeout)  # type: ignore[union-attr]
            retry = raw.status == 429 or (not op.write and (raw.status in RETRY_STATUS or raw.status == 0))
            if not retry or attempt == self.max_retries:
                break
            delay = self.base_delay * (2 ** attempt) * random.uniform(0.7, 1.3)
            ra = str(raw.headers.get("retry-after", ""))
            if ra.isdigit():
                delay = max(delay, min(float(ra), 30.0))
            self.sleep(delay)
        return raw

    def _prepare(self, tier: str, req: dict, jar: dict, secret: dict) -> dict:
        h = dict(BASE_HEADERS)
        h.update({k.lower(): v for k, v in req["headers"].items()})
        h.update({k.lower(): v for k, v in secret.items()})
        if tier == "http" and jar:
            h["cookie"] = jars.cookie_header(jar)
        u = urllib.parse.urlsplit(req["url"])
        if req["method"] not in ("GET", "HEAD"):
            h.setdefault("origin", f"{u.scheme}://{u.netloc}")
        return {**req, "headers": h}

    def _resolve_derive(self, tier: str, op: Operation, args: dict, jar: dict, secret: dict):
        derived: dict = {}
        cache: dict[int, dict] = {}
        for d in op.derive:
            idx = d.get("from_request_index", -1)
            if idx not in cache:
                f = d["from"]
                pre = Operation(id="_pre", site=op.site, method=f["method"], url_template=f["url_template"],
                                query=f.get("query") or {}, headers=f.get("headers") or {}, body=f.get("body"),
                                body_kind=f.get("body_kind"), params=f.get("params") or {},
                                volatile=f.get("volatile") or [])
                pargs = {k: v for k, v in args.items() if k in pre.params}
                req = self._prepare(tier, pre.render(pargs, validate=False), jar, secret)
                raw = self._send(tier, pre, req)
                jar.update(raw.set_cookies)
                body, kind = parse_body(raw)
                cache[idx] = {"status": raw.status, "resp_body": body, "resp_kind": kind,
                              "set_cookies": raw.set_cookies, "error": raw.error}
            src = cache[idx]
            v = extract(src, d)
            if v is None:
                return None, src
            derived[d["name"]] = v
        return derived, None

    def _request_tier(self, tier: str, op: Operation, args: dict, jar: dict, secret: dict) -> ReplayResult:
        derived, failed = self._resolve_derive(tier, op, args, jar, secret)
        if derived is None:
            st = failed["status"] if failed else None
            r = ReplayResult(False, tier, st, None, error=f"couldn't derive a dynamic value at {tier} "
                                                          f"(prerequisite answered {st}) {failed.get('error', '') if failed else ''}".strip())
            r.escalate = True
            return r
        try:
            req = self._prepare(tier, op.render(args, derived, validate=False), jar, secret)
        except RenderError as e:
            return ReplayResult(False, tier, None, None, error=str(e))
        raw = self._send(tier, op, req)
        jar.update(raw.set_cookies)
        data, _kind = parse_body(raw)
        if raw.status == 0 or raw.status in ESCALATE_STATUS or raw.status == 429 or challenged(raw, op):
            why = raw.error or ("bot challenge page" if challenged(raw, op) else f"HTTP {raw.status}")
            r = ReplayResult(False, tier, raw.status or None, data, error=f"{tier}: {why}")
            r.escalate = not (op.write and raw.status == 0)
            return r
        if 200 <= raw.status < 400:
            return ReplayResult(True, tier, raw.status, data)
        return ReplayResult(False, tier, raw.status, data, error=f"{tier}: HTTP {raw.status}")

    def _dom(self, op: Operation, args: dict) -> ReplayResult:
        if op.write:
            return ReplayResult(False, "dom", None, None, error="writes never use the DOM fallback")
        recipe = op.dom or {}
        page_url = recipe.get("page_url")
        if not page_url:
            return ReplayResult(False, "dom", None, None, error="no DOM recipe for this operation")
        try:
            from .operation import fill
            url = fill(page_url, args, url_part=True)
            data = self.dom.extract(url, recipe.get("selector"), self.timeout)  # type: ignore[union-attr]
        except Exception as e:  # noqa: BLE001
            return ReplayResult(False, "dom", None, None, error=f"dom: {type(e).__name__}: {e}")
        return ReplayResult(True, "dom", None, data)
