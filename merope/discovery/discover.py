"""The pre-build discovery pipeline (CLAUDE.md §1, zero-paywall / raw-first), run before any connector is written:

    1. local cache search (quick_search, no network): 🏠 local free MCP servers first, then no-auth public APIs,
       then apiKey/OAuth APIs, ☁️ remote servers last; each MCP hit carries its zero-cost launch command
       (from its README entry, the registry package, a cached repo README, or fetched on demand for the top few)
    2. curated catalog of unofficial APIs / MCP servers / URL schemes (discovery/unofficial_apis.yaml), fuzzy match
    3. free GitHub fallback when the cache has no MCP hit: api.github.com search (unauthenticated) + raw README launch
       commands; the `gh` CLI is used only if that fails and gh is installed
    4. synthesis suggestion: website -> api-anything learn (merope.synth as fallback); desktop app -> mitmproxy

    python -m merope.discovery.discover <app_or_task> [--json] [--refresh] [--offline]
The result is also written to data_dir/discovery/<slug>.json.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import CATALOG_PATH, DATA_DIR, _http
from . import registry_harvester as H
from .index import McpIndex

GH_FIELDS = "fullName,description,stargazersCount,updatedAt,licenseInfo,url"
MATCH_MIN = 0.78
ON_DEMAND_READMES = 3


def slug(target: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(target).lower()).strip("-")[:80] or "target"


def _norm(s: str) -> str:
    s = re.sub(r"^https?://", "", str(s or "").lower())
    s = re.sub(r"^www\.", "", s).split("/")[0] if "." in s.split("/")[0] else s
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def is_website(target: str) -> bool:
    t = str(target).strip().lower()
    return bool(re.match(r"^https?://", t) or re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/.*)?$", t))


# ---------------------------------------------------------------------------------------------- catalog
def load_catalog(path: Path | str | None = None) -> list[dict]:
    """The unofficial-API catalog as a list of app dicts. A missing/broken file is an empty catalog."""
    p = Path(path) if path else CATALOG_PATH
    try:
        import yaml
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - absent file, no yaml, bad yaml: discovery still runs
        return []
    if isinstance(doc, dict):
        for key in ("apps", "entries", "catalog"):
            if isinstance(doc.get(key), list):
                doc = doc[key]
                break
        else:
            doc = [dict(v, app=v.get("app", k)) for k, v in doc.items() if isinstance(v, dict)]
    return [e for e in doc or [] if isinstance(e, dict) and e.get("app")]


def match_catalog(target: str, catalog: list[dict]) -> list[dict]:
    t = _norm(target)
    words = set(t.split())
    hits = []
    for e in catalog:
        best = 0.0
        for n in [e.get("app"), *(e.get("aliases") or [])]:
            n = _norm(str(n or ""))
            if not n:
                continue
            if n == t or n in words:
                score = 1.0
            elif len(n) >= 3 and (re.search(rf"\b{re.escape(n)}\b", t) or re.search(rf"\b{re.escape(t)}\b", n)):
                score = 0.9
            else:
                score = difflib.SequenceMatcher(None, n, t).ratio()
            best = max(best, score)
        if best >= MATCH_MIN:
            hits.append({**e, "match": round(best, 3)})
    hits.sort(key=lambda h: -h["match"])
    return hits


# ---------------------------------------------------------------------------------------------- GitHub
def gh_cli_search(target: str, *, runner: Callable[..., Any] | None = None, limit: int = 10,
                  timeout: float = 30.0) -> list[dict]:
    """Optional: `gh search repos` when the gh CLI is installed (used only if the free REST search fails)."""
    if runner is None:
        if not shutil.which("gh"):
            return []
        runner = subprocess.run
    try:
        p = runner(["gh", "search", "repos", f"{target} mcp server", "--json", GH_FIELDS, "-L", str(limit)],
                   capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        rows = json.loads(p.stdout or "[]") if getattr(p, "returncode", 1) == 0 else []
    except Exception:  # noqa: BLE001
        return []
    return [{"repo": r.get("fullName"), "url": r.get("url"), "stars": r.get("stargazersCount") or 0,
             "description": r.get("description") or "", "updated_at": r.get("updatedAt"),
             "license": (r.get("licenseInfo") or {}).get("key"), "launch": []} for r in rows]


# ---------------------------------------------------------------------------------------------- synthesis
def synth_suggestion(target: str, catalog_hits: list[dict]) -> dict:
    platforms = {str(p).lower() for h in catalog_hits for p in (h.get("platforms") or [])}
    if is_website(target) or "web" in platforms:
        url = target if re.match(r"^https?://", target) else f"https://{target}" if is_website(target) else ""
        from ..synth.apianything import learn_command
        return {"kind": "website", "engine": "api-anything", "action": "learn",
                "command": learn_command(url or "https://<site>/<path with {param}>", {"param": "<value 1>"},
                                         {"param": "<value 2>"}, {"param": "<value 3>"}),
                "env": {"API_ANYTHING_LOCAL_ONLY": "1"},
                "fallback": "merope.synth: capture two HAR runs, then merope.synth.api.learn(site, har_a, har_b, "
                            "inputs_a, inputs_b)",
                "why": "no free MCP server or API found: learn the site's own XHR/fetch traffic from 2 sample runs"}
    return {"kind": "desktop", "engine": "mitmproxy", "action": "capture",
            "steps": ["mitmdump -w flows.mitm  (route the app through the proxy, trust its CA)",
                      "run the task twice with different inputs, exporting each run as HAR",
                      "mitmproxy2swagger -i flows.mitm -o spec.yaml -p <api base url>  (OpenAPI draft)",
                      "merope.synth.api.learn(site, run_a.har, run_b.har, inputs_a, inputs_b)"],
            "why": "desktop app without an API: capture its traffic and synthesize operations"}


# ---------------------------------------------------------------------------------------------- ranking
def _refs(value) -> list:
    if value is None or value is False:
        return []
    return value if isinstance(value, list) else [value]


def _ref_text(item) -> str:
    if isinstance(item, dict):
        for k in ("name", "repo", "package", "url", "command", "scheme", "id"):
            if item.get(k):
                return str(item[k])
        return json.dumps(item, ensure_ascii=False)[:200]
    return str(item)


def rank_routes(results: list[dict], unofficial: list, github: list, synth: dict) -> list[dict]:
    routes: list[dict] = []
    seen: set[tuple] = set()

    def add(tier, kind, ref, why, **extra):
        key = (kind, str(ref))
        if key in seen or not ref:
            return
        seen.add(key)
        routes.append({"tier": tier, "kind": kind, "ref": ref, "why": why, **{k: v for k, v in extra.items() if v}})

    for app in unofficial:
        for r in _refs(app.get("recommended")):
            add(2 if "mcp" in str(r).lower() else 1, "recommended", _ref_text(r),
                f"catalog's recommended route for {app['app']}", detail=r if isinstance(r, dict) else None)
        for r in _refs(app.get("tier1")):
            add(1, "unofficial_api", _ref_text(r), f"unofficial API/CLI for {app['app']} (catalog)",
                detail=r if isinstance(r, dict) else None)
        for r in _refs(app.get("os_native")):
            add(1, "os_native", _ref_text(r), f"OS-native route for {app['app']} (URL scheme/COM/AppleScript)",
                detail=r if isinstance(r, dict) else None)
        for r in _refs(app.get("tier2_mcp")):
            add(2, "mcp_catalog", _ref_text(r), f"MCP server listed for {app['app']} (catalog)",
                detail=r if isinstance(r, dict) else None)
    for r in results:
        if r["group"] == 4:
            continue
        if r["kind"] == "api":
            add(1, "public_api", r["name"], f"{r['group_label']}: {r.get('category')}, auth {r.get('auth')}",
                url=r.get("url"))
        else:
            add(2, "mcp", r["id"], f"{r['group_label']} ({', '.join(r.get('sources') or [r['source']])})",
                launch=r.get("launch"), repo=r.get("repo_url"))
    for g in github[:3]:
        add(2, "github_mcp", g["repo"], f"GitHub search: {g['stars']} stars, license {g.get('license') or 'unknown'}"
                                        " (audit before use)", launch=(g.get("launch") or [{}])[0].get("text"),
            url=g.get("url"))
    for r in results:
        if r["group"] == 4:
            add(2, "mcp_remote", r["id"], "☁️ remote server: only with your approval (may cost money)",
                launch=r.get("launch"), repo=r.get("repo_url"))
    add(1, "synth", synth.get("engine"), synth.get("why", ""))
    return routes


# ---------------------------------------------------------------------------------------------- pipeline
def _enrich_launch(results: list[dict], index: McpIndex, *, fetch, cdir) -> None:
    """Fetch raw READMEs for the top few MCP hits that have no launch command yet (24 h cached)."""
    n = 0
    for r in results:
        if r["kind"] != "mcp" or r.get("launch_source") != "unknown" or n >= ON_DEMAND_READMES:
            continue
        e = index.get(r["id"]) or {}
        owner, repo = H._owner_repo(e.get("repo_url"))
        if not owner or not repo:
            continue
        n += 1
        sub = e["repo_url"].split(f"{owner}/{repo}/", 1)[-1] if "/tree/" in (e.get("repo_url") or "") else None
        cmds = H.repo_launch(owner, repo, subdir=sub, fetch=fetch, cdir=cdir)
        if cmds:
            r["launch"], r["launch_source"] = cmds[0]["text"], "github-readme"


def discover(target: str, *, offline: bool = False, refresh: bool = False, index: McpIndex | None = None,
             catalog_path: Path | str | None = None, data_dir: Path | str | None = None, cdir: Path | str | None = None,
             fetch: _http.Fetch | None = None, gh_runner: Callable[..., Any] | None = None, limit: int = 10,
             write: bool = True) -> dict:
    target = str(target).strip()
    data_dir = Path(data_dir or DATA_DIR)
    if refresh and not offline:
        from .sync import sync_all
        sync_all(index, refresh=True, fetch=fetch, cdir=cdir)
    idx = index or H.open_index(cdir)
    q = _norm(target) if is_website(target) else target
    qs = H.quick_search(q, limit, cdir=cdir, index=idx)
    results = qs["results"]
    if not offline:
        _enrich_launch(results, idx, fetch=fetch, cdir=cdir)
    unofficial = match_catalog(target, load_catalog(catalog_path))
    github: list[dict] = []
    gh_status = "skipped (offline)" if offline else "skipped (cache had MCP hits)"
    if not offline and not any(r["kind"] == "mcp" and r["group"] != 4 for r in results):
        res = H.search_github_free(q, fetch=fetch, cdir=cdir)
        github, gh_status = res["items"], res["status"] + (f": {res['error']}" if res.get("error") else "")
        if not github and res["status"] in ("error", "rate_limited"):
            github = gh_cli_search(q, runner=gh_runner)
            gh_status += " -> gh CLI" if github else ""
    synth = synth_suggestion(target, unofficial)
    out = {"target": target, "offline": offline, "search_ms": qs["ms"],
           "mcp": [r for r in results if r["kind"] == "mcp"], "apis": [r for r in results if r["kind"] == "api"],
           "results": results, "unofficial": unofficial, "github": github, "github_status": gh_status,
           "synth_suggestion": synth, "ranked_routes": rank_routes(results, unofficial, github, synth)}
    if write:
        p = data_dir / "discovery" / f"{slug(target)}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        out["path"] = str(p)
    return out


def _print_human(res: dict) -> None:
    w = sys.stdout.write
    w(f"{res['target']}: local search {res['search_ms']} ms, {len(res['results'])} results\n")
    for i, r in enumerate(res["results"], 1):
        w(f"{i:2}. [{r['group_label']}] {r['name']}  ({r['source']})\n")
        if r["kind"] == "api":
            w(f"     {r.get('url')}  auth={r.get('auth')}  {r.get('category')}\n")
        else:
            w(f"     launch: {r.get('launch')}\n")
        if r.get("description"):
            w(f"     {r['description'][:140]}\n")
    if res["unofficial"]:
        w("catalog: " + ", ".join(a["app"] for a in res["unofficial"]) + "\n")
    if res["github"]:
        w(f"GitHub ({res['github_status']}):\n")
        for g in res["github"][:5]:
            w(f"  - {g['repo']} ({g['stars']}★)  launch: {(g.get('launch') or [{}])[0].get('text', H.UNKNOWN_LAUNCH)}\n")
    w(f"synth: {res['synth_suggestion']['engine']} ({res['synth_suggestion']['kind']})\n")
    if res.get("path"):
        w(f"saved: {res['path']}\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="merope.discovery.discover")
    ap.add_argument("target", nargs="+", help="app or task")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--refresh", action="store_true", help="re-fetch the raw sources now (ignore the 24 h cache)")
    ap.add_argument("--offline", action="store_true", help="local cache only")
    ap.add_argument("--catalog", default=None)
    ap.add_argument("--data-dir", default=None)
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    res = discover(" ".join(a.target), offline=a.offline, refresh=a.refresh, catalog_path=a.catalog,
                   data_dir=a.data_dir)
    res["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    if a.json:
        sys.stdout.write(json.dumps(res, indent=1, ensure_ascii=False, default=str) + "\n")
    else:
        _print_human(res)
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(main())
