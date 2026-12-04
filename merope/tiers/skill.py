"""Executable skills: *.skill.yaml validated by protocol/skill.schema.json.

The prose SKILL.md (skills.py, Hermes pattern) stays next to these; this file is the machine half.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "protocol" / "skill.schema.json"
BUILTIN_DIR = ROOT / "skills" / "builtin"
SCHEMA_VERSION = 1
_TPL = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
MASK = "•••"


class SkillError(ValueError):
    pass


@lru_cache(maxsize=1)
def _validator() -> Any:
    import jsonschema
    return jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def validate(data: dict) -> list[str]:
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
            for e in _validator().iter_errors(data)]


@dataclass
class Skill:
    data: dict
    path: Path | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return str(self.data["id"])

    @property
    def version(self) -> int:
        return int(self.data.get("version", 1))

    @property
    def safety(self) -> dict:
        return dict(self.data.get("safety") or {})

    @property
    def routes(self) -> list[dict]:
        return list(self.data.get("routes") or [])

    @property
    def params_spec(self) -> dict:
        return dict(self.data.get("params") or {})

    @property
    def target_name(self) -> str:
        """Best human name for the target app/site (used by discovery during promotion)."""
        t = self.data.get("target") or {}
        app = t.get("app") or {}
        name = app.get("win") or app.get("mac") or t.get("url") or self.id.split(".")[0]
        name = re.sub(r"\.exe$", "", str(name), flags=re.I)
        return name.split(".")[-1] if "." in name and "/" not in name else name

    def secret_params(self) -> set[str]:
        return {k for k, v in self.params_spec.items() if v.get("secret")}

    def to_yaml(self) -> str:
        return yaml.safe_dump(self.data, sort_keys=False, allow_unicode=True)


def load(path: str | Path) -> Skill:
    p = Path(path)
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SkillError(f"{p.name}: not a mapping")
    data = migrate(data)
    errs = validate(data)
    if errs:
        raise SkillError(f"{p.name}: " + "; ".join(errs[:5]))
    return Skill(data, p)


def migrate(data: dict) -> dict:
    """Auto-migrate older skill files on load (CLAUDE.md §4 Release). v0 -> v1: 'steps' at top level."""
    d = copy.deepcopy(data)
    if "schema_version" not in d:
        d["schema_version"] = SCHEMA_VERSION
        if "steps" in d and "routes" not in d:
            d["routes"] = [{"tier": 3, "kind": "ax", "steps": d.pop("steps")}]
    return d


def check_params(skill: Skill, params: dict) -> dict:
    """Fill defaults, enforce required/enum/basic types. Returns a new dict."""
    out = dict(params)
    for name, spec in skill.params_spec.items():
        if name not in out or out[name] in (None, ""):
            if "default" in spec:
                out[name] = spec["default"]
            elif spec.get("required"):
                raise SkillError(f"missing parameter: {name}")
            else:
                continue
        v = out[name]
        if "enum" in spec and v not in spec["enum"]:
            raise SkillError(f"{name} must be one of {spec['enum']}")
        t = spec.get("type")
        if t == "integer" and not isinstance(v, int):
            try:
                out[name] = int(v)
            except (TypeError, ValueError) as e:
                raise SkillError(f"{name} must be an integer") from e
        elif t == "number" and not isinstance(v, (int, float)):
            try:
                out[name] = float(v)
            except (TypeError, ValueError) as e:
                raise SkillError(f"{name} must be a number") from e
        elif t == "boolean" and not isinstance(v, bool):
            out[name] = str(v).lower() in ("1", "true", "yes", "on")
    return out


def render(obj: Any, params: dict) -> Any:
    """Replace {{name}} in every string. A string that is exactly one placeholder keeps the param's type."""
    if isinstance(obj, str):
        m = _TPL.fullmatch(obj.strip())
        if m and m.group(1) in params:
            return params[m.group(1)]

        def sub(mm: re.Match) -> str:
            if mm.group(1) not in params:
                raise SkillError(f"template uses unknown parameter {{{{{mm.group(1)}}}}}")
            return str(params[mm.group(1)])
        return _TPL.sub(sub, obj)
    if isinstance(obj, list):
        return [render(x, params) for x in obj]
    if isinstance(obj, dict):
        return {k: render(v, params) for k, v in obj.items()}
    return obj


def mask(obj: Any, secrets: dict) -> Any:
    """Mask secret values anywhere in obj (for logs, the Halo pill and recordings)."""
    vals = [str(v) for v in secrets.values() if v not in (None, "")]
    if not vals:
        return obj
    if isinstance(obj, str):
        for v in vals:
            obj = obj.replace(v, MASK)
        return obj
    if isinstance(obj, list):
        return [mask(x, secrets) for x in obj]
    if isinstance(obj, dict):
        return {k: mask(v, secrets) for k, v in obj.items()}
    return obj


class SkillStore:
    """Built-in skills (read-only, in the repo) + user skills (data/skills_exec, writable)."""

    def __init__(self, user_dir: str | Path, builtin_dir: str | Path | None = BUILTIN_DIR):
        self.user_dir = Path(user_dir)
        self.builtin_dir = Path(builtin_dir) if builtin_dir else None

    def _files(self) -> list[Path]:
        files: dict[str, Path] = {}
        for d in (self.builtin_dir, self.user_dir):
            if d and d.exists():
                for f in sorted(d.glob("*.skill.yaml")):
                    files[f.name] = f        # user copy overrides the builtin of the same id
        return list(files.values())

    def all(self) -> list[Skill]:
        out = []
        for f in self._files():
            try:
                out.append(load(f))
            except (SkillError, yaml.YAMLError):
                continue
        return out

    def get(self, skill_id: str) -> Skill:
        for s in self.all():
            if s.id == skill_id:
                return s
        raise SkillError(f"no skill {skill_id}")

    def save(self, skill: Skill, bump: bool = True) -> Path:
        data = copy.deepcopy(skill.data)
        if bump:
            data["version"] = int(data.get("version", 1)) + 1
        errs = validate(data)
        if errs:
            raise SkillError("refusing to save an invalid skill: " + "; ".join(errs[:5]))
        self.user_dir.mkdir(parents=True, exist_ok=True)
        path = self.user_dir / f"{data['id']}.skill.yaml"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
        tmp.replace(path)
        skill.data, skill.path = data, path
        return path
