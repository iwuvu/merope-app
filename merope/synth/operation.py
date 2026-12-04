"""The Operation spec: one learned request, deterministic at run time (no LLM).

Templates use {{name}}. A string that is exactly "{{name}}" is replaced by the raw value (keeps JSON types); inside a
longer string the value is inserted as text. Placeholder sources:
  * params   - caller inputs                                  {name: {type, source, required}}
  * derive   - values read from an earlier request's response  [{name, from: {request}, json_path|cookie|regex}]
  * volatile - generated at run time                           [{name, generator: epoch_ms|epoch_s|uuid|hex:N}]
Secrets never live here: cookies_ref names a jar in the secrets store; secret_headers lists header names whose
values come from that jar too.
"""
from __future__ import annotations

import json
import re
import secrets as _secrets
import time
import urllib.parse
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

PH = re.compile(r"\{\{\s*([A-Za-z_][\w.-]*)\s*\}\}")
READ_METHODS = ("GET", "HEAD", "OPTIONS")
SCHEMA_TYPES = {"string": "string", "integer": "integer", "number": "number", "boolean": "boolean",
                "object": "object", "array": "array"}


class RenderError(ValueError):
    pass


@dataclass
class Operation:
    id: str
    site: str
    method: str
    url_template: str
    query: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)
    body: Any = None
    body_kind: str | None = None                # json | form | text | None
    params: dict = field(default_factory=dict)
    derive: list = field(default_factory=list)
    volatile: list = field(default_factory=list)
    cookies_ref: str | None = None
    secret_headers: list = field(default_factory=list)
    write: bool = False
    response_shape: Any = None
    graphql_op: str | None = None
    version: int = 1
    description: str = ""
    dom: dict | None = None                     # read-only DOM fallback: {page_url, selector}
    notes: list = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.site}/{self.id}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Operation:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})

    # ------------------------------------------------------------------ arguments
    def input_schema(self) -> dict:
        props, req = {}, []
        for name, p in self.params.items():
            props[name] = {"type": SCHEMA_TYPES.get(p.get("type", "string"), "string"),
                           "description": f"{p.get('source', 'request')} value"}
            if p.get("required", True):
                req.append(name)
        return {"type": "object", "properties": props, "required": req, "additionalProperties": False}

    def validate_args(self, args: dict) -> dict:
        """Coerce and check caller arguments. Raises RenderError with a readable message."""
        args = dict(args or {})
        unknown = set(args) - set(self.params)
        if unknown:
            raise RenderError(f"unknown argument(s): {', '.join(sorted(unknown))}")
        out = {}
        for name, p in self.params.items():
            if name not in args or args[name] is None:
                if p.get("required", True):
                    raise RenderError(f"missing argument: {name}")
                continue
            out[name] = coerce(args[name], p.get("type", "string"), name)
        return out

    # ------------------------------------------------------------------ rendering
    def render(self, args: dict, derived: dict | None = None, *, validate: bool = True) -> dict:
        """-> {method, url, headers, body (bytes|None), body_obj, body_kind}. Cookies/secret headers are added by
        the replayer from the jar, never here."""
        vals = dict(self.validate_args(args) if validate else (args or {}))
        vals.update(derived or {})
        for v in self.volatile:
            vals.setdefault(v["name"], generate(v.get("generator", "uuid")))
        url = fill(self.url_template, vals, url_part=True)
        q = {k: fill(v, vals) for k, v in (self.query or {}).items()}
        q = {k: v for k, v in q.items() if v is not None}
        if q:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(
                [(k, x) for k, v in q.items() for x in (v if isinstance(v, list) else [v])], doseq=False)
        headers = {k: str(fill(v, vals)) for k, v in (self.headers or {}).items()}
        body_obj = fill(self.body, vals) if self.body is not None else None
        body: bytes | None = None
        if body_obj is not None:
            if self.body_kind == "json":
                body = json.dumps(body_obj, separators=(",", ":"), ensure_ascii=False).encode()
                headers.setdefault("content-type", "application/json")
            elif self.body_kind == "form":
                body = urllib.parse.urlencode(body_obj, doseq=True).encode()
                headers.setdefault("content-type", "application/x-www-form-urlencoded")
            else:
                body = str(body_obj).encode()
        return {"method": self.method.upper(), "url": url, "headers": headers, "body": body, "body_obj": body_obj,
                "body_kind": self.body_kind}


def coerce(v: Any, typ: str, name: str = "") -> Any:
    try:
        if typ == "integer":
            return int(v)
        if typ == "number":
            return float(v)
        if typ == "boolean":
            if isinstance(v, str):
                if v.lower() in ("true", "1", "yes"):
                    return True
                if v.lower() in ("false", "0", "no"):
                    return False
                raise ValueError(v)
            return bool(v)
        if typ in ("object", "array"):
            return v
        return v if isinstance(v, str) else str(v)
    except (TypeError, ValueError) as e:
        raise RenderError(f"argument {name} should be {typ}: {v!r}") from e


def fill(t: Any, vals: dict, url_part: bool = False) -> Any:
    if isinstance(t, str):
        m = PH.fullmatch(t.strip())
        if m and not url_part:
            if m.group(1) not in vals:
                raise RenderError(f"no value for {{{{{m.group(1)}}}}}")
            return vals[m.group(1)]

        def sub(mm):
            if mm.group(1) not in vals:
                raise RenderError(f"no value for {{{{{mm.group(1)}}}}}")
            v = vals[mm.group(1)]
            s = v if isinstance(v, str) else json.dumps(v) if isinstance(v, (dict, list)) else str(v)
            return urllib.parse.quote(s, safe="") if url_part else s
        return PH.sub(sub, t)
    if isinstance(t, dict):
        return {k: fill(v, vals, url_part) for k, v in t.items()}
    if isinstance(t, list):
        return [fill(v, vals, url_part) for v in t]
    return t


def placeholders(t: Any) -> set[str]:
    if isinstance(t, str):
        return set(PH.findall(t))
    if isinstance(t, dict):
        return set().union(*(placeholders(v) for v in t.values())) if t else set()
    if isinstance(t, list):
        return set().union(*(placeholders(v) for v in t)) if t else set()
    return set()


def generate(gen: str) -> Any:
    if gen == "epoch_ms":
        return str(int(time.time() * 1000))
    if gen == "epoch_s":
        return str(int(time.time()))
    if gen.startswith("hex:"):
        n = int(gen.split(":", 1)[1] or 16)
        return _secrets.token_hex((n + 1) // 2)[:n]
    return str(uuid.uuid4())


def shape_of(v: Any, depth: int = 0) -> Any:
    """Recursive type skeleton for drift detection: {"a": "string", "b": ["integer"]}."""
    if depth > 12:
        return "any"
    if isinstance(v, dict):
        return {k: shape_of(x, depth + 1) for k, x in sorted(v.items())}
    if isinstance(v, list):
        kinds = []
        for x in v[:20]:
            s = shape_of(x, depth + 1)
            if s not in kinds:
                kinds.append(s)
        return [merge_shapes(kinds)] if kinds else []
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    if v is None:
        return "null"
    return "string"


def merge_shapes(kinds: list) -> Any:
    if len(kinds) == 1:
        return kinds[0]
    if all(isinstance(k, dict) for k in kinds):
        out: dict = {}
        for k in kinds:
            for key, s in k.items():
                out.setdefault(key, s)
        return out
    if set(kinds) <= {"integer", "number"}:
        return "number"
    return kinds[0]


def shape_matches(expected: Any, actual: Any) -> bool:
    """True when actual still has everything expected had, with compatible types (extra keys are fine)."""
    if expected is None or expected == "any" or expected == "null" or actual == "null":
        return True
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and shape_matches(v, actual[k])
                                                for k, v in expected.items())
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return False
        return not expected or not actual or shape_matches(expected[0], actual[0])
    if {expected, actual} <= {"integer", "number"}:
        return True
    return expected == actual
