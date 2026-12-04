"""Preflight: OS permissions + toolchain, one list of {check, ok, fix_hint, deeplink, group} (CLAUDE.md §4).

OS checks come from the Motor daemon (`merope-motor preflight --json`); if it isn't built yet, a Python fallback
uses the existing plat backends (macOS TCC via plat/mac.py permissions(); Windows DPI/UIA via ctypes/comtypes).
Toolchain checks cover what the tiers need (node for api-anything / Playwright MCP, uv, claude CLI).

    python -m merope.preflight [--json]
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from typing import Any

from .rpc.motor_client import motor_binary

NODE_MIN = (22, 13)


def _c(check: str, ok: bool, fix_hint: str = "", deeplink: str = "", group: str = "os",
       optional: bool = False) -> dict[str, Any]:
    return {"check": check, "ok": bool(ok), "fix_hint": "" if ok else fix_hint, "deeplink": deeplink,
            "group": group, "optional": optional}


def _run(argv: list[str], timeout: float = 8.0) -> str | None:
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (cp.stdout or cp.stderr).strip() if cp.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def os_checks() -> list[dict]:
    exe = motor_binary()
    if exe:
        out = _run([exe, "preflight", "--json"], timeout=15)
        if out:
            try:
                data = json.loads(out)
                items = data if isinstance(data, list) else data.get("checks", [])
                return [{**{"group": "os", "optional": False, "fix_hint": "", "deeplink": ""}, **i} for i in items]
            except ValueError:
                pass
    return _fallback_os_checks() + [_c("motor.daemon", False, "Build the Motor daemon: just build-motor",
                                       group="merope", optional=True)]


def _fallback_os_checks() -> list[dict]:
    if sys.platform == "darwin":
        try:
            from . import plat
            perms = plat.get().permissions()
        except Exception:
            perms = {}
        pane = "x-apple.systempreferences:com.apple.preference.security?Privacy_"
        return [
            _c("macos.accessibility", perms.get("accessibility", False),
               "Allow Merope in System Settings › Privacy & Security › Accessibility", pane + "Accessibility"),
            _c("macos.screen_recording", perms.get("screen_recording", False),
               "Allow Merope in Privacy & Security › Screen Recording", pane + "ScreenCapture"),
            _c("macos.input_monitoring", perms.get("input", False),
               "Allow Merope in Privacy & Security › Input Monitoring", pane + "ListenEvent"),
            _c("macos.apple_events", perms.get("automation", False),
               "Allow Merope to control System Events in Privacy & Security › Automation (checked by the Motor "
               "daemon)", pane + "Automation", optional=True),
        ]
    if sys.platform == "win32":
        import ctypes
        dpi_ok = False
        try:
            ctx = ctypes.windll.user32.GetThreadDpiAwarenessContext()
            dpi_ok = bool(ctypes.windll.user32.AreDpiAwarenessContextsEqual(ctx, ctypes.c_void_p(-4)))
            if not dpi_ok:
                dpi_ok = ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)) != 0
        except (AttributeError, OSError):
            pass
        uia_ok = False
        try:
            import comtypes.client  # noqa: F401
            from comtypes import CoCreateInstance  # noqa: F401
            uia_ok = True
        except Exception:
            pass
        elevated = False
        try:
            elevated = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            pass
        return [
            _c("windows.dpi_per_monitor_v2", dpi_ok, "Merope must run per-monitor DPI aware (app manifest)."),
            _c("windows.uia", uia_ok, "UI Automation (comtypes) is not available; reinstall Merope."),
            _c("windows.integrity", True,
               "" if not elevated else "Running as administrator: elevated apps OK, but drag-and-drop from "
               "normal apps may fail.", group="os", optional=True),
        ]
    return [_c("os.supported", False, "Only Windows and macOS are supported.")]


def _ver(s: str | None) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", s or "")
    return tuple(int(x) for x in m.groups() if x) if m else ()


def toolchain_checks() -> list[dict]:
    node = _ver(_run(["node", "--version"])) if shutil.which("node") else ()
    claude = shutil.which("claude")
    return [
        _c("tool.node", bool(node) and node[:2] >= NODE_MIN,
           f"Install Node.js {NODE_MIN[0]}.{NODE_MIN[1]}+ (api-anything and Playwright MCP need it).",
           "https://nodejs.org/en/download", group="toolchain"),
        _c("tool.uv", bool(shutil.which("uv") or shutil.which("uvx")),
           "Install uv (Python MCP servers run through uvx).", "https://docs.astral.sh/uv/", group="toolchain"),
        _c("tool.claude_cli", bool(claude), "Install Claude Code and sign in (jobs and tasks use it).",
           "https://claude.com/claude-code", group="toolchain"),
        _c("tool.gh", bool(shutil.which("gh")), "Optional: GitHub CLI lets discovery search unofficial SDKs.",
           "https://cli.github.com", group="toolchain", optional=True),
    ]


def run() -> list[dict]:
    return os_checks() + toolchain_checks()


def main() -> int:
    res = run()
    if "--json" in sys.argv:
        print(json.dumps(res, indent=1))
    else:
        for r in res:
            mark = "ok " if r["ok"] else ("-- " if r.get("optional") else "!! ")
            print(f"{mark}{r['check']:<32} {r.get('fix_hint', '')}")
    return 0 if all(r["ok"] or r.get("optional") for r in res) else 1


if __name__ == "__main__":
    raise SystemExit(main())
