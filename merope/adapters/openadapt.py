"""OpenAdapt adapter: the core demonstration recorder (CLAUDE.md §6). Wrapped, not re-implemented.

OpenAdapt (MIT, `uvx --python 3.12 openadapt@latest`) records a real desktop demonstration and writes
`meta.json` + `events.jsonl` + `frames/`. `compile` turns that recording into a bundle that replays without
tokens, with before-click checks, same-screen verification and a halt on drift.

Merope's part:

* `Recorder` starts and stops `openadapt record` (Ctrl-C ends a recording; Esc / task.abort kills it);
* `ingest()` converts OpenAdapt events into REA `Event`s so `rea.prune` can drop wasted clicks, and
  `rea.abstract` can find hotkeys and api-anything shortcuts and turn it into a Merope skill;
* `compile_cmd` / `serve_cmd` build the zero-token bundle and expose it as local MCP tools (`mcpify serve`).

Windows: `openadapt mcpify serve` needs openadapt-verify, which imports `fcntl` (POSIX only) and crashes on
Windows (checked 2026-12-03). There the REA skill that Merope writes, which is also zero-token, takes its place,
and `serve_cmd()` returns None with that reason.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..rea.trace import Event, normalise

SPEC = os.environ.get("MEROPE_OPENADAPT_SPEC", "openadapt@latest")
BADGE = "Verified ✓"
MCPIFY_WINDOWS_BLOCKER = "openadapt mcpify needs fcntl (POSIX only); using Merope's REA skill instead"


def base_cmd() -> list[str]:
    return ["uvx", "--python", "3.12", SPEC]


def backend() -> str:
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


def record_cmd(out_dir: str | Path, *, params: dict[str, str] | None = None, secrets: list[str] | None = None,
               window: str | None = None, capture_network: bool = False) -> list[str]:
    cmd = [*base_cmd(), "record", "--backend", backend(), "--out", str(out_dir), "--yes"]
    for k, v in (params or {}).items():
        cmd += ["--param", f"{k}={v}"]
    for f in secrets or []:
        cmd += ["--secret", f]                     # OpenAdapt masks it; Merope never stores the value
    if window:
        cmd += ["--window", window]
    if capture_network:
        cmd.append("--capture-network")            # feeds api-anything promotion (Tier 1)
    return cmd


def compile_cmd(rec_dir: str | Path, bundle: str | Path, name: str) -> list[str]:
    return [*base_cmd(), "compile", str(rec_dir), "--out", str(bundle), "--name", name]


def serve_cmd(compiled_dir: str | Path) -> list[str] | None:
    if sys.platform == "win32":
        return None
    return [*base_cmd(), "mcpify", "serve", "--from-compiled", str(compiled_dir)]


def mcp_entry(compiled_dir: str | Path) -> dict | None:
    """AutoLoader entry for the compiled demos (POSIX only)."""
    cmd = serve_cmd(compiled_dir)
    if not cmd:
        return None
    return {"id": "openadapt:compiled", "name": "openadapt-compiled", "source": "local", "license": "MIT",
            "install": {"command": "uvx", "args": cmd[1:]}}


# ---------------------------------------------------------------------------------------------------- recorder
@dataclass
class RecordResult:
    ok: bool
    out_dir: str
    argv: list[str]
    dry_run: bool = False
    killed: bool = False
    error: str = ""


class Recorder:
    """One live recording. dry_run builds the command without starting anything."""

    def __init__(self, out_dir: str | Path, **kw: Any):
        self.out_dir = Path(out_dir)
        self.argv = record_cmd(self.out_dir, **kw)
        self.proc: subprocess.Popen | None = None
        self.killed = threading.Event()

    def start(self, *, dry_run: bool = False) -> RecordResult:
        if dry_run:
            return RecordResult(ok=True, out_dir=str(self.out_dir), argv=self.argv, dry_run=True)
        self.out_dir.parent.mkdir(parents=True, exist_ok=True)
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        self.proc = subprocess.Popen(self.argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, creationflags=flags)
        return RecordResult(ok=True, out_dir=str(self.out_dir), argv=self.argv)

    def stop(self, timeout: float = 30.0) -> RecordResult:
        """Finish normally: OpenAdapt converts the capture on Ctrl-C."""
        if self.proc is None:
            return RecordResult(ok=True, out_dir=str(self.out_dir), argv=self.argv, dry_run=True,
                                killed=self.killed.is_set())
        sig = getattr(signal, "CTRL_BREAK_EVENT", signal.SIGINT)
        try:
            self.proc.send_signal(sig)
            _, err = self.proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            _, err = self.proc.communicate()
        ok = self.proc.returncode == 0 and (self.out_dir / "events.jsonl").exists()
        return RecordResult(ok=ok, out_dir=str(self.out_dir), argv=self.argv,
                            error="" if ok else (err or b"").decode("utf-8", "replace")[-300:])

    def kill(self) -> None:
        """Esc kill-switch: stop now, keep nothing half-written in the skill store."""
        self.killed.set()
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=5)
            if self.proc.stderr:
                self.proc.stderr.close()


# ---------------------------------------------------------------------------------------------------- ingest
def _element(ev: dict) -> dict | None:
    st = ev.get("structural")
    if not isinstance(st, dict):
        return None
    el = {"role": st.get("role", ""), "name": st.get("name", "")}
    if st.get("automation_id"):
        el["automation_id"] = st["automation_id"]
    return el


def _window(ev: dict) -> dict:
    st = ev.get("structural") or {}
    return {"title": st["window_name"]} if isinstance(st, dict) and st.get("window_name") else {}


def to_events(rows: list[dict]) -> list[Event]:
    """OpenAdapt flow events (click/double_click/right_click/drag/scroll/type/key/hotkey) -> REA raw events."""
    out: list[Event] = []
    for r in rows:
        k, t = r.get("kind"), float(r.get("t", 0.0))
        x, y, el, win = float(r.get("x") or 0), float(r.get("y") or 0), _element(r), _window(r)
        if k in ("click", "double_click", "right_click"):
            btn = "right" if k == "right_click" else "left"
            for n in range(2 if k == "double_click" else 1):
                dt = n * 0.08
                out.append(Event(t=t + dt, kind="mouse_down", x=x, y=y, button=btn, element=el, window=win))
                out.append(Event(t=t + dt + 0.04, kind="mouse_up", x=x, y=y, button=btn, element=el, window=win))
        elif k == "drag":
            out.append(Event(t=t, kind="mouse_down", x=x, y=y, element=el, window=win))
            out.append(Event(t=t + 0.2, kind="mouse_move", x=float(r.get("end_x") or x), y=float(r.get("end_y") or y)))
            out.append(Event(t=t + 0.25, kind="mouse_up", x=float(r.get("end_x") or x),
                             y=float(r.get("end_y") or y), window=win))
        elif k == "scroll":
            out.append(Event(t=t, kind="wheel", x=x, y=y, dx=float(r.get("dx") or 0), dy=float(r.get("dy") or 0)))
        elif k == "type":
            secret = bool(r.get("secret"))
            out.append(Event(t=t, kind="text", text="•" * 8 if secret else str(r.get("text", "")), secret=secret,
                             element=el, window=win))
        elif k in ("key", "hotkey"):
            mods = [str(m).lower() for m in r.get("modifiers") or []]
            key = str(r.get("key", ""))
            for i, m in enumerate(mods):
                out.append(Event(t=t + i * 0.01, kind="key_down", key=m))
            out.append(Event(t=t + 0.03, kind="key_down", key=key, mods=mods))
            out.append(Event(t=t + 0.05, kind="key_up", key=key, mods=mods))
            for m in reversed(mods):
                out.append(Event(t=t + 0.06, kind="key_up", key=m))
    return normalise(out)


def load_recording(rec_dir: str | Path) -> tuple[list[Event], dict]:
    p = Path(rec_dir)
    rows = [json.loads(ln) for ln in (p / "events.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    meta_p = p / "meta.json"
    meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
    return to_events(rows), meta


def to_skill(rec_dir: str | Path, *, skill_id: str, name: str, discover: Any = None) -> tuple[dict, Any]:
    """Recording -> REA prune/abstract -> Merope skill dict (shown as a diff; saved only on approval)."""
    from ..rea.abstract import abstract
    from ..rea.prune import prune
    evs, meta = load_recording(rec_dir)
    acts, stats = prune(evs)
    hints = {k: v for k, v in (meta.get("params") or {}).items() if isinstance(v, str)}   # name -> literal
    data = abstract(acts, stats, skill_id=skill_id, name=name, platform=backend(), param_hints=hints,
                    discover=discover, goal=meta.get("task_description"))
    data.setdefault("provenance", {})["recorder"] = {"engine": "openadapt", "spec": SPEC,
                                                     "recording": str(Path(rec_dir).name)}
    return data, stats
