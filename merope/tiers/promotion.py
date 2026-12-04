"""Automatic skill promotion (CLAUDE.md §0.4).

When a Tier 3/4 route of a skill succeeds `promote_after` times (default 2), the tracker reverse-engineers a
faster path and proposes it as a new Tier 1/2 route:

  1. MCP: discovery finds a server for the target app; pick the tool whose name/description best matches.
  2. Unofficial catalog (discovery/unofficial_apis.yaml): url_scheme / cli routes for the app.
  3. Traffic: if two runs captured HAR files, the synthesis engine learns an HTTP operation (2-sample diff).

Candidates are written into skill.promotion.candidates. Applying one (prepending the route, bumping the
version) goes through an approval callback — the Hermes write-approval pattern, shown as a Halo gate — unless
auto_apply is set. A promoted route that later fails just escalates back down the waterfall.
"""
from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import skill as sk

DiscoverFn = Callable[[str], dict]                      # discovery.discover.discover(target, offline=...) -> dict
ListToolsFn = Callable[[str], list[dict]]               # AutoLoader.list_tools(server) -> [{name, description}]
LearnFn = Callable[..., list[Any]]                      # synth.api.learn(site, har_a, har_b, inputs_a, inputs_b)
ApproveFn = Callable[[sk.Skill, dict], bool]


@dataclass
class PromotionResult:
    skill_id: str
    runs: int
    triggered: bool = False
    candidates: list[dict] = field(default_factory=list)
    applied: dict | None = None
    reason: str = ""


def _tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", s.lower()) if len(t) > 2}


class PromotionTracker:
    def __init__(self, data_dir: str | Path, store: sk.SkillStore, *, discover: DiscoverFn | None = None,
                 list_tools: ListToolsFn | None = None, learn: LearnFn | None = None,
                 approve: ApproveFn | None = None, auto_apply: bool = False):
        self.path = Path(data_dir) / "promotion.json"
        self.store = store
        self.discover = discover
        self.list_tools = list_tools
        self.learn = learn
        self.approve = approve
        self.auto_apply = auto_apply
        self._lock = threading.Lock()

    # -- persistence -------------------------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(state, indent=1), encoding="utf-8")

    def runs(self, skill_id: str) -> int:
        return int(self._load().get(skill_id, {}).get("runs_t34", 0))

    # -- entry from the router ---------------------------------------------------------------------------
    def record(self, skill: sk.Skill, tier: int, trace: dict | None = None) -> PromotionResult:
        with self._lock:
            state = self._load()
            ent = state.setdefault(skill.id, {"runs_t34": 0, "traces": []})
            ent["runs_t34"] = int(ent.get("runs_t34", 0)) + 1
            t = dict(trace or {})
            t["tier"] = tier
            ent["traces"] = (ent.get("traces") or [])[-4:] + [t]
            self._save(state)
            runs = ent["runs_t34"]
        res = PromotionResult(skill.id, runs)
        need = int((skill.data.get("promotion") or {}).get("promote_after", 2))
        if any(int(r["tier"]) <= 2 for r in skill.routes if _route_proven(r, skill)):
            res.reason = "already has a working Tier 1/2 route"
            return res
        if runs < need:
            res.reason = f"{runs}/{need} GUI runs"
            return res
        res.triggered = True
        return self.promote(skill, ent.get("traces") or [], res)

    # -- the reverse-engineering pass --------------------------------------------------------------------
    def promote(self, skill: sk.Skill, traces: list[dict], res: PromotionResult | None = None) -> PromotionResult:
        res = res or PromotionResult(skill.id, self.runs(skill.id), triggered=True)
        cands: list[dict] = []
        cands += self._from_discovery(skill)
        cands += self._from_traffic(skill, traces)
        seen: set[str] = set()
        uniq = []
        for c in cands:
            k = json.dumps(c["route"], sort_keys=True)
            if k not in seen:
                seen.add(k)
                uniq.append(c)
        uniq.sort(key=lambda c: (c["route"]["tier"], -c.get("score", 0)))
        res.candidates = uniq
        if not uniq:
            res.reason = "no faster route found yet"
            return res

        data = skill.data
        promo = dict(data.get("promotion") or {})
        promo["runs_t34"] = res.runs
        promo["candidates"] = [{"route": c["route"], "why": c["why"], "score": c.get("score", 0)} for c in uniq[:5]]
        data["promotion"] = promo

        best = uniq[0]
        if self.auto_apply or (self.approve and self.approve(skill, best)):
            existing = [json.dumps(r, sort_keys=True) for r in data["routes"]]
            if json.dumps(best["route"], sort_keys=True) not in existing:
                data["routes"] = [best["route"]] + list(data["routes"])
            prov = dict(data.get("provenance") or {})
            prov["source"] = "promoted"
            data["provenance"] = prov
            promo["candidates"] = [c for c in promo["candidates"] if c["route"] != best["route"]]
            res.applied = best
            res.reason = f"promoted to Tier {best['route']['tier']}: {best['why']}"
        else:
            res.reason = "candidates waiting for approval"
        self.store.save(skill, bump=res.applied is not None)
        return res

    def _from_discovery(self, skill: sk.Skill) -> list[dict]:
        if not self.discover:
            return []
        try:
            found = self.discover(skill.target_name) or {}
        except Exception:
            return []
        out: list[dict] = []
        want = _tokens(skill.id + " " + str((skill.data.get("palette") or {}).get("verb", "")) + " " + skill.data["name"])
        params = list(skill.params_spec)
        for entry in (found.get("mcp") or [])[:5]:
            server = entry.get("name") or entry.get("id")
            if not server:
                continue
            tools = []
            if self.list_tools:
                try:
                    tools = self.list_tools(server) or []
                except Exception:
                    tools = []
            best, best_score = None, 0
            for t in tools:
                score = len(want & _tokens(f"{t.get('name', '')} {t.get('description', '')}"))
                if score > best_score:
                    best, best_score = t, score
            if best is None:
                continue
            props = list((best.get("inputSchema") or best.get("input_schema") or {}).get("properties") or {})
            args = _map_args(props, params)
            out.append({"route": {"tier": 2, "kind": "mcp", "when": {"mcp_available": server}, "server": server,
                                  "tool": best["name"], "args": args},
                        "why": f"MCP server {server} has tool {best['name']}", "score": best_score + 1})
        for entry in (found.get("unofficial") or [])[:3]:
            for nat in entry.get("os_native") or []:
                ex = str(nat.get("example") or "")
                if nat.get("kind") == "url_scheme" and "://" in ex:
                    url = _templatize(ex, params)
                    if url:
                        out.append({"route": {"tier": 1, "kind": "url_scheme", "url": url},
                                    "why": f"{entry.get('app')} link opens the action directly", "score": 1})
        return out

    def _from_traffic(self, skill: sk.Skill, traces: list[dict]) -> list[dict]:
        if not self.learn:
            return []
        hars = [t for t in traces if t.get("har") and t.get("inputs")]
        if len(hars) < 2:
            return []
        a, b = hars[-2], hars[-1]
        try:
            ops = self.learn(skill.target_name, a["har"], b["har"], a["inputs"], b["inputs"])
        except Exception:
            return []
        out = []
        for op in ops or []:
            d = op.to_dict() if hasattr(op, "to_dict") else dict(op)
            if not set(skill.params_spec) & set(d.get("params") or {}):
                continue
            out.append({"route": {"tier": 1, "kind": "http", "synth_op": f"{d.get('site', skill.target_name)}/{d['id']}"},
                        "why": f"learned {d.get('method', '')} {d.get('url_template', '')} from 2 runs", "score": 3})
        return out


def _route_proven(route: dict, skill: sk.Skill) -> bool:
    """A Tier 1/2 route counts as proven unless it is gated on an MCP server nobody installed."""
    return not (route.get("when") or {}).get("mcp_available") or (skill.data.get("provenance") or {}).get(
        "source") == "promoted"


def _map_args(tool_props: list[str], params: list[str]) -> dict:
    """Map tool input names to skill params by token overlap (recipient<-contact, message<-text...)."""
    syn = {"to": {"contact", "recipient", "chat", "user", "phone", "email", "to"},
           "text": {"text", "message", "body", "content", "msg"},
           "subject": {"subject", "title"}}
    out: dict[str, str] = {}
    for prop in tool_props:
        pt = _tokens(prop) | {prop.lower()}
        for p in params:
            group = next((g for g in syn.values() if p.lower() in g), {p.lower()})
            if pt & group or p.lower() in pt:
                out[prop] = "{{" + p + "}}"
                break
    return out


def _templatize(example: str, params: list[str]) -> str | None:
    """'whatsapp://send?phone=123&text=hi' -> 'whatsapp://send?phone={{contact}}&text={{text}}'."""
    if "?" not in example:
        return None
    base, q = example.split("?", 1)
    parts = []
    used = False
    for kv in q.split("&"):
        k = kv.split("=", 1)[0]
        mapped = _map_args([k], params).get(k)
        if mapped:
            used = True
            parts.append(f"{k}={mapped}")
        else:
            parts.append(kv)
    return f"{base}?{'&'.join(parts)}" if used else None
