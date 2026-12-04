"""`merope <command>` — developer/operator CLI (bin/merope, bin/merope.cmd).

    merope discover <app_or_task> [--json] [--refresh] [--offline]   free MCP servers + public APIs (CLAUDE.md §1)
    merope preflight [--json]                                        OS permissions + toolchain
    merope orchestrator                                              run the Shell's backend
    merope skill run <id> [k=v ...] [--dry-run]                      run a skill through the tier router
"""
from __future__ import annotations

import json
import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = args[0], args[1:]
    if cmd == "discover":
        from .discovery import discover as d
        sys.argv = ["merope discover", *rest]
        return int(d.main() or 0)
    if cmd == "preflight":
        from . import preflight
        sys.argv = ["merope preflight", *rest]
        return preflight.main()
    if cmd in ("orchestrator", "orch"):
        from . import orchestrator
        orchestrator.main()
        return 0
    if cmd == "skill" and rest[:1] == ["run"] and len(rest) >= 2:
        from .orchestrator import ROOT
        from .tiers import skill as sk
        from .tiers.router import Router
        params = dict(a.split("=", 1) for a in rest[2:] if "=" in a)
        store = sk.SkillStore(ROOT / "data" / "skills_exec")
        res = Router(None, emit=lambda m, p: print(f"  [{m}] {json.dumps(p, ensure_ascii=False)}"),
                     confirm=lambda t, d: input(f"{t}  — go ahead? [y/N] ").strip().lower() == "y").run(
            store.get(rest[1]), params, dry_run="--dry-run" in rest)
        print(json.dumps({"ok": res.ok, "tier": res.tier, "error": res.error, "escalations": res.escalations},
                         indent=1, default=str))
        return 0 if res.ok else 1
    print(f"unknown command: {cmd}\n{__doc__}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
