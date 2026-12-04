"""HAR loading and normalization. mitmproxy flow files are not read directly: export them as HAR (mitmproxy
"Export > HAR", or `mitmdump -s savehar.py`) or turn them into OpenAPI with mitmproxy2swagger (ADR-001).

Normalized entry (dict):
    index, method, url, scheme, host, origin, path, segments, query {k: v | [v..]}, headers {lower: v} (volatile and
    cookie headers removed), secret_headers {lower: v}, req_cookies {name: v}, body, body_kind (json|form|text|None),
    status, resp_headers, resp_body, resp_kind (json|html|text), set_cookies {name: v}, mime, resource_type,
    graphql {operationName, query, mutation} | None, time_ms, started
"""
from __future__ import annotations

import base64
import json
import re
import urllib.parse
from pathlib import Path
from typing import Any

VOLATILE_HEADERS = {
    "cookie", "content-length", "host", "connection", "accept-encoding", "user-agent", "referer", "origin",
    "if-none-match", "if-modified-since", "cache-control", "pragma", "priority", "te", "upgrade-insecure-requests",
    "x-client-data", "traceparent", "tracestate", "baggage", "sentry-trace", "dnt", "accept-language",
    "x-requested-with",
}
SECRET_HEADERS = {"authorization", "proxy-authorization", "x-api-key", "x-auth-token", "x-access-token",
                  "api-key", "apikey", "x-amz-security-token"}
API_RESOURCE_TYPES = {"xhr", "fetch"}


def load_har(src: str | Path | dict) -> list[dict]:
    if isinstance(src, dict):
        doc = src
    else:
        doc = json.loads(Path(src).read_text(encoding="utf-8-sig"))
    entries = (doc.get("log") or {}).get("entries") or []
    return [normalize(e, i) for i, e in enumerate(entries)]


def _headers(lst) -> dict:
    out: dict[str, str] = {}
    for h in lst or []:
        n = str(h.get("name", "")).lower()
        if not n or n.startswith(":"):
            continue
        out[n] = str(h.get("value", "")) if n not in out else out[n] + ", " + str(h.get("value", ""))
    return out


def _parse_cookie_header(v: str) -> dict:
    out = {}
    for part in (v or "").split(";"):
        if "=" in part:
            k, _, val = part.strip().partition("=")
            out[k.strip()] = val.strip()
    return out


def _content_text(c: dict) -> str:
    text = c.get("text") or ""
    if text and c.get("encoding") == "base64":
        try:
            text = base64.b64decode(text).decode("utf-8", "replace")
        except ValueError:
            pass
    return text


def parse_body(text: str, mime: str) -> tuple[Any, str | None]:
    if text is None or text == "":
        return None, None
    mime = (mime or "").lower()
    if "json" in mime or text.lstrip()[:1] in ("{", "["):
        try:
            return json.loads(text), "json"
        except ValueError:
            pass
    if "x-www-form-urlencoded" in mime:
        q = urllib.parse.parse_qs(text, keep_blank_values=True)
        return {k: v[0] if len(v) == 1 else v for k, v in q.items()}, "form"
    if "html" in mime:
        return text, "html"
    return text, "text"


def _graphql(body: Any) -> dict | None:
    items = body if isinstance(body, list) else [body]
    first = items[0] if items else None
    if not isinstance(first, dict):
        return None
    q: str = first["query"] if isinstance(first.get("query"), str) else ""
    if "{" not in q and not (first.get("operationName") and ("variables" in first or "extensions" in first)):
        return None
    mutation = bool(re.match(r"\s*mutation\b", q))
    return {"operationName": first.get("operationName"), "query": q, "mutation": mutation}


def normalize(e: dict, index: int = 0) -> dict:
    req, resp = e.get("request") or {}, e.get("response") or {}
    url = req.get("url", "")
    u = urllib.parse.urlsplit(url)
    all_h = _headers(req.get("headers"))
    cookies = {c["name"]: c.get("value", "") for c in req.get("cookies") or [] if c.get("name")}
    if not cookies and "cookie" in all_h:
        cookies = _parse_cookie_header(all_h["cookie"])
    headers = {k: v for k, v in all_h.items() if k not in VOLATILE_HEADERS and k not in SECRET_HEADERS
               and not k.startswith("sec-")}
    secret = {k: v for k, v in all_h.items() if k in SECRET_HEADERS}
    q: dict[str, Any] = {}
    for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True):
        q[k] = v if k not in q else (q[k] if isinstance(q[k], list) else [q[k]]) + [v]
    pd = req.get("postData") or {}
    body, body_kind = parse_body(pd.get("text") or "", pd.get("mimeType") or all_h.get("content-type", ""))
    if body is None and pd.get("params"):
        body, body_kind = {p["name"]: p.get("value", "") for p in pd["params"]}, "form"
    rh = _headers(resp.get("headers"))
    content = resp.get("content") or {}
    mime = content.get("mimeType") or rh.get("content-type", "")
    rbody, rkind = parse_body(_content_text(content), mime)
    set_cookies = {c["name"]: c.get("value", "") for c in resp.get("cookies") or [] if c.get("name")}
    if not set_cookies:
        for h in resp.get("headers") or []:
            if str(h.get("name", "")).lower() == "set-cookie":
                k, _, rest = str(h.get("value", "")).partition("=")
                set_cookies[k.strip()] = rest.split(";", 1)[0].strip()
    path = u.path or "/"
    return {
        "index": index, "method": str(req.get("method", "GET")).upper(), "url": url, "scheme": u.scheme,
        "host": u.netloc, "origin": f"{u.scheme}://{u.netloc}", "path": path,
        "segments": [urllib.parse.unquote(s) for s in path.strip("/").split("/")] if path.strip("/") else [],
        "query": q, "headers": headers, "secret_headers": secret, "req_cookies": cookies,
        "body": body, "body_kind": body_kind, "status": int(resp.get("status") or 0), "resp_headers": rh,
        "resp_body": rbody, "resp_kind": rkind, "set_cookies": set_cookies, "mime": mime,
        "resource_type": str(e.get("_resourceType") or e.get("resourceType") or "").lower(),
        "graphql": _graphql(body) if body_kind == "json" else None,
        "time_ms": float(e.get("time") or 0), "started": e.get("startedDateTime"),
    }


def is_api(entry: dict) -> bool:
    """XHR/fetch, a JSON response, a JSON request body, or GraphQL."""
    if entry["graphql"]:
        return True
    if entry["resource_type"] in API_RESOURCE_TYPES:
        return True
    if entry["resource_type"] in ("document", "script", "stylesheet", "image", "font", "media"):
        return False
    return entry["resp_kind"] == "json" or entry["body_kind"] == "json"


def api_entries(entries: list[dict]) -> list[dict]:
    return [e for e in entries if is_api(e)]
