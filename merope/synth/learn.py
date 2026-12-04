"""Two-sample learning (the api-anything model): run the same task twice with different inputs, capture HAR for each,
then diff every aligned request leaf.

    equal in both runs                          -> constant
    equals the given input in each run          -> parameter (named by the input key; substrings too)
    differs, not an input, found in an EARLIER  -> derive rule {from: request, json_path | cookie | regex},
      response of the SAME run (JSON leaf,          checked against run B before it is accepted
      Set-Cookie, HTML/meta text)
    epoch ms/s, uuid, long hex                  -> volatile, generated at run time
    anything else                               -> kept from run B, listed in op.notes as unresolved

Cookies and secret headers go to the jar named cookies_ref (secrets store), never into the spec.
"""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from typing import Any

from . import cookies as jars
from .har import api_entries, load_har
from .operation import PH, READ_METHODS, Operation, shape_of

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
HEX = re.compile(r"^[0-9a-f]{16,64}$", re.I)
DYN_SEG = re.compile(r"^(\d+|[0-9a-f]{16,}|[0-9a-f]{8}-[0-9a-f-]{27,})$", re.I)
MIN_DEP_LEN = 4                 # shorter values are too ambiguous to trace back to a response


def _entries(src) -> list[dict]:
    if isinstance(src, list):
        return src
    return load_har(src if isinstance(src, (dict, Path)) else Path(src))


def _is_epoch_ms(s: str) -> bool:
    return s.isdigit() and len(s) == 13 and 10**12 <= int(s) < 41 * 10**11


def _is_epoch_s(s: str) -> bool:
    return s.isdigit() and len(s) == 10 and 10**9 <= int(s) < 41 * 10**8


def volatile_kind(a: str, b: str) -> str | None:
    if _is_epoch_ms(a) and _is_epoch_ms(b):
        return "epoch_ms"
    if _is_epoch_s(a) and _is_epoch_s(b):
        return "epoch_s"
    if UUID.match(a) and UUID.match(b):
        return "uuid"
    if HEX.match(a) and HEX.match(b) and len(a) == len(b):
        return f"hex:{len(a)}"
    return None


def flatten(v: Any, path: tuple = ()):
    if isinstance(v, dict):
        for k, x in v.items():
            yield from flatten(x, path + (k,))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from flatten(x, path + (i,))
    else:
        yield path, v


def get_path(v: Any, path) -> Any:
    for p in path:
        if isinstance(v, dict) and p in v or isinstance(v, list) and isinstance(p, int) and -len(v) <= p < len(v):
            v = v[p]
        else:
            return None
    return v


def extract(entry: dict, rule: dict) -> str | None:
    """Apply a derive rule's extraction to a response (normalized entry, or the replayer's dict of the same keys)."""
    if "json_path" in rule:
        v = get_path(entry.get("resp_body"), rule["json_path"])
        return None if v is None or isinstance(v, (dict, list)) else str(v)
    if "cookie" in rule:
        return (entry.get("set_cookies") or {}).get(rule["cookie"])
    if "regex" in rule:
        body = entry.get("resp_body")
        text = body if isinstance(body, str) else ""
        m = re.search(rule["regex"], text)
        return m.group(1) if m else None
    return None


def _ident(s: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", str(s)).strip("_").lower()
    return s or "v"


class _Ctx:
    def __init__(self, ents_a, ents_b, inputs_a, inputs_b, keys_b):
        self.ents_a, self.ents_b = ents_a, ents_b
        self.ia = {k: v for k, v in inputs_a.items()}
        self.ib = {k: v for k, v in inputs_b.items()}
        self.keys_b = keys_b
        self.params: dict = {}
        self.derive: list = []
        self.volatile: list = []
        self.notes: list = []
        self.ea: dict = {}
        self.eb: dict = {}
        self.allow_derive = True

    def _name(self, hint: str, taken) -> str:
        base = "_" + _ident(hint)
        name, n = base, 2
        while name in taken:
            name, n = f"{base}{n}", n + 1
        return name

    # ------------------------------------------------------------------ the leaf classifier
    def leaf(self, va: Any, vb: Any, hint: str) -> Any:
        if va == vb:
            return vb
        sa, sb = str(va), str(vb)
        if isinstance(va, (dict, list)) or isinstance(vb, (dict, list)):
            self.notes.append(f"{hint}: structure differs between runs; kept run B")
            return vb
        for k in self.ia:
            if k in self.ib and str(self.ia[k]) == sa and str(self.ib[k]) == sb:
                self._param(k, self.ia[k], vb)
                return "{{" + k + "}}"
        for k in self.ia:
            xa, xb = str(self.ia.get(k, "")), str(self.ib.get(k, ""))
            if xa and xb and xa in sa:
                cand = sa.replace(xa, "{{" + k + "}}")
                if cand.replace("{{" + k + "}}", xb) == sb:
                    self._param(k, "", vb, typ="string")
                    return cand
        if self.allow_derive and len(sa) >= MIN_DEP_LEN:
            name = self._derive(sa, sb, hint)
            if name:
                return "{{" + name + "}}"
        vk = volatile_kind(sa, sb)
        if vk:
            name = self._name(hint if hint else "v", {v["name"] for v in self.volatile})
            self.volatile.append({"name": name, "generator": vk, "where": hint})
            return "{{" + name + "}}"
        self.notes.append(f"unresolved dynamic value at {hint}; kept run B's value")
        return vb

    def _param(self, k: str, sample: Any, vb: Any, typ: str | None = None):
        if typ is None:
            typ = ("boolean" if isinstance(sample, bool) else "integer" if isinstance(sample, int)
                   else "number" if isinstance(sample, float) else "string")
            if typ == "string" and isinstance(vb, bool):
                typ = "boolean"
            elif typ == "string" and isinstance(vb, int):
                typ = "integer"
        self.params.setdefault(k, {"type": typ, "source": self._where, "required": True})

    _where = "request"

    # ------------------------------------------------------------------ dependency search
    def _candidates(self, src: dict, value: str):
        body = src.get("resp_body")
        if src.get("resp_kind") == "json":
            for path, leaf in flatten(body):
                if leaf is not None and not isinstance(leaf, bool) and str(leaf) == value:
                    yield {"json_path": list(path)}
        for name, v in (src.get("set_cookies") or {}).items():
            if v == value:
                yield {"cookie": name}
        if isinstance(body, str):
            i = body.find(value)
            if i > 0:
                pre = body[max(0, i - 60):i]
                lt = pre.rfind("<")
                pre = pre[lt:] if lt >= 0 else pre[-30:]
                yield {"regex": re.escape(pre) + r"([^\"'<>\s&]+)"}

    def _derive(self, sa: str, sb: str, hint: str) -> str | None:
        for src_a in reversed(self.ents_a[: self.ea["index"]]):
            for rule in self._candidates(src_a, sa):
                src_b = self._partner(src_a)
                if src_b is None or extract(src_b, rule) != sb:
                    continue
                for d in self.derive:          # the same value used twice: one rule
                    if d["from_request_index"] == src_a["index"] and {k: d.get(k) for k in rule} == rule:
                        return d["name"]
                name = self._name(hint, {d["name"] for d in self.derive} | set(self.params))
                req = request_template(src_a, src_b, self.ia, self.ib)
                self.derive.append({"name": name, "from_request_index": src_a["index"], "from": req, **rule})
                return name
        return None

    def _partner(self, src_a: dict) -> dict | None:
        """The run-B entry that plays src_a's role: same alignment key and occurrence, before eb."""
        key = align_key(src_a, self.ia)
        nth = sum(1 for e in self.ents_a[: src_a["index"]] if align_key(e, self.ia) == key)
        found = [e for e in self.ents_b[: self.eb["index"]] if align_key(e, self.ib) == key]
        return found[nth] if nth < len(found) else (found[-1] if found else None)


def align_key(e: dict, inputs: dict) -> tuple:
    vals = {str(v): k for k, v in inputs.items() if str(v)}
    segs = []
    for s in e["segments"]:
        if s in vals:
            segs.append("{" + vals[s] + "}")
        elif DYN_SEG.match(s):
            segs.append("{}")
        else:
            segs.append(s)
    gq = (e.get("graphql") or {}).get("operationName") or ""
    return (e["method"], e["host"], tuple(segs), gq)


def _quote_tpl(s: str) -> str:
    parts = PH.split(s)
    out = []
    for i, p in enumerate(parts):
        out.append("{{" + p + "}}" if i % 2 else urllib.parse.quote(p, safe=""))
    return "".join(out)


def _diff_struct(ctx: _Ctx, a: Any, b: Any, hint: str) -> Any:
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: (_diff_struct(ctx, a[k], b[k], f"{hint}.{k}" if hint else str(k)) if k in a else b[k])
                for k in b}
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [_diff_struct(ctx, x, y, f"{hint}[{i}]") for i, (x, y) in enumerate(zip(a, b, strict=True))]
    return ctx.leaf(a, b, hint)


def _build(ctx: _Ctx, ea: dict, eb: dict) -> dict:
    ctx.ea, ctx.eb = ea, eb
    segs = []
    ctx._where = "path"
    if len(ea["segments"]) == len(eb["segments"]):
        for i, (sa, sb) in enumerate(zip(ea["segments"], eb["segments"], strict=True)):
            v = ctx.leaf(sa, sb, f"path{i}")
            segs.append(_quote_tpl(str(v)))
    else:
        segs = [urllib.parse.quote(s, safe="") for s in eb["segments"]]
        ctx.notes.append("path length differs between runs; kept run B's path")
    path = "/" + "/".join(segs) + ("/" if eb["path"].endswith("/") and segs else "")
    ctx._where = "query"
    query = {k: _diff_struct(ctx, ea["query"].get(k), v, k) if k in ea["query"] else v
             for k, v in eb["query"].items()}
    ctx._where = "body"
    body = _diff_struct(ctx, ea["body"], eb["body"], "body") if ea["body_kind"] == eb["body_kind"] else eb["body"]
    ctx._where = "header"
    headers = {k: ctx.leaf(ea["headers"][k], v, k) if k in ea["headers"] else v for k, v in eb["headers"].items()}
    return {"method": eb["method"], "url_template": eb["origin"] + path, "query": query, "headers": headers,
            "body": body, "body_kind": eb["body_kind"]}


def request_template(src_a: dict, src_b: dict, inputs_a: dict, inputs_b: dict) -> dict:
    """A prerequisite request (for a derive rule), templated with params and volatile values only."""
    c = _Ctx([], [], inputs_a, inputs_b, None)
    c.allow_derive = False
    t = _build(c, src_a, src_b)
    t["volatile"] = c.volatile
    t["params"] = c.params
    return t


def _op_id(e: dict, taken: set) -> str:
    gq = (e.get("graphql") or {}).get("operationName")
    if gq:
        base = _ident(gq)
    else:
        static = [s for s in e["segments"] if not DYN_SEG.match(s)][-2:]
        base = _ident(f"{e['method'].lower()}_{'_'.join(static) or 'root'}")
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    taken.add(name)
    return name


def learn_from_samples(har_a, har_b, inputs_a: dict, inputs_b: dict, *, site: str | None = None,
                       cookies_ref: str | None = None, save_cookies: bool = True) -> list[Operation]:
    ents_a, ents_b = _entries(har_a), _entries(har_b)
    api_a, api_b = api_entries(ents_a), api_entries(ents_b)
    keys_b: dict[tuple, list] = {}
    for e in api_b:
        keys_b.setdefault(align_key(e, inputs_b), []).append(e)
    site = site or (api_b[0]["host"] if api_b else (api_a[0]["host"] if api_a else "site"))
    ref = cookies_ref or f"synth:{site}"
    ops: list[Operation] = []
    taken: set[str] = set()
    jar: dict = {}
    secret: dict = {}
    for ea in api_a:
        bucket = keys_b.get(align_key(ea, inputs_a)) or []
        if not bucket:
            continue
        eb = bucket.pop(0)
        ctx = _Ctx(ents_a, ents_b, inputs_a, inputs_b, keys_b)
        t = _build(ctx, ea, eb)
        jar.update(eb["req_cookies"])
        secret.update(eb["secret_headers"])
        for d in ctx.derive:                 # the prerequisite request's own inputs are the op's inputs too
            for k, p in (d["from"].get("params") or {}).items():
                ctx.params.setdefault(k, p)
        gq = eb.get("graphql") or {}
        write = bool(gq.get("mutation")) if gq else eb["method"] not in READ_METHODS
        shape_src = eb["resp_body"] if eb["resp_kind"] == "json" else ea["resp_body"] if ea["resp_kind"] == "json" \
            else None
        ops.append(Operation(
            id=_op_id(eb, taken), site=site, method=eb["method"], url_template=t["url_template"], query=t["query"],
            headers=t["headers"], body=t["body"], body_kind=t["body_kind"], params=ctx.params, derive=ctx.derive,
            volatile=ctx.volatile, cookies_ref=ref if (eb["req_cookies"] or eb["secret_headers"]) else None,
            secret_headers=sorted(eb["secret_headers"]), write=write,
            response_shape=shape_of(shape_src) if shape_src is not None else None,
            graphql_op=gq.get("operationName"), description=f"{eb['method']} {urllib.parse.urlsplit(eb['url']).path}",
            notes=sorted(set(ctx.notes))))
    if save_cookies:
        if jar:
            jars.save_jar(ref, jar)
        if secret:
            jars.save_headers(ref, secret)
    return ops
