"""Stack custom steps and conditional branches onto an existing skill (CLAUDE.md §0.7).

All edits go to the Tier 3 route's steps, are schema-validated, and bump the version when saved.
"""
from __future__ import annotations

import copy
from typing import Any

from ..tiers import skill as sk


def _ax_route(data: dict) -> dict:
    for r in data.get("routes") or []:
        if r.get("kind") in ("ax", "dom"):
            return r
    raise sk.SkillError("skill has no Tier 3 route to stack onto")


def _index(steps: list[dict], at: int | str | None) -> int:
    if at is None:
        return len(steps)
    if isinstance(at, int):
        return max(0, min(len(steps), at))
    for i, st in enumerate(steps):
        if st.get("id") == at or st.get("label") == at:
            return i + 1
    raise sk.SkillError(f"no step '{at}'")


def add_step(skill: sk.Skill, step: dict, *, after: int | str | None = None,
             new_params: dict[str, dict] | None = None) -> sk.Skill:
    data = copy.deepcopy(skill.data)
    r = _ax_route(data)
    r["steps"].insert(_index(r["steps"], after), step)
    if new_params:
        data.setdefault("params", {}).update(new_params)
    return _checked(data, skill)


def add_branch(skill: sk.Skill, cond: dict[str, Any], then: list[dict], otherwise: list[dict] | None = None, *,
               after: int | str | None = None, new_params: dict[str, dict] | None = None) -> sk.Skill:
    br: dict[str, Any] = {"branch": {"if": cond, "then": then}}
    if otherwise:
        br["branch"]["else"] = otherwise
    return add_step(skill, br, after=after, new_params=new_params)


def _checked(data: dict, old: sk.Skill) -> sk.Skill:
    errs = sk.validate(data)
    if errs:
        raise sk.SkillError("stacked skill is invalid: " + "; ".join(errs[:5]))
    return sk.Skill(data, old.path)
