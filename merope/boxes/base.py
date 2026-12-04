"""The Box interface: a computer a sister's job can run on, and `host` (this PC, today's behaviour).

    status()                 -> BoxStatus (ready?, a plain detail line, the parts)
    ensure()                 -> BoxStatus after trying to bring it up (a box agent restarts its own parts)
    stop()                   -> stop what this box runs for Merope (running jobs are stopped, not lost)
    exec(argv)               -> not offered remotely: a box only runs Claude Code jobs (no remote shell)
    run_job(brief, ...)      -> a Popen-like process running the Claude Code job inside the box
    files_in / files_out     -> input/ files go with the brief; output/ files come back after the run
    screen()                 -> what the viewer needs (local relay address + VNC password), or None
    handoff_end / takeover   -> the user's turn on the box screen, and giving it back
    health()                 -> one doctor row

`host` keeps everything as it was: run_job returns None and jobs.py starts the CLI on this PC itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class BoxStatus:
    name: str
    kind: str                     # "host" | "linux"
    ready: bool
    detail: str                   # one plain sentence for the user
    parts: dict = field(default_factory=dict)
    busy: int = 0

    def as_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "ready": self.ready, "detail": self.detail,
                "parts": dict(self.parts), "busy": self.busy}


class Box:
    kind = "abstract"

    def __init__(self, name: str):
        self.name = name

    @property
    def where(self) -> str:
        """The dock badge: "pc" or "linux"."""
        return "pc" if self.kind == "host" else "linux"

    def status(self, fresh: bool = False) -> BoxStatus:
        raise NotImplementedError

    def ensure(self) -> BoxStatus:
        return self.status(fresh=True)

    def stop(self) -> None:
        return None

    def exec(self, argv: list[str]):
        raise PermissionError("Boxes only run Claude Code jobs; there is no remote shell.")

    def run_job(self, brief: dict, *, stderr=None, host_folder: str = "", on_event=None):
        raise NotImplementedError

    def screen(self) -> dict | None:
        return None

    def takeover(self, on: bool) -> dict:
        return {"ok": False}

    def handoff_end(self, note: str = "") -> bool:
        return False

    def health(self) -> dict:
        st = self.status(fresh=True)
        return {"state": "ok" if st.ready else "fail", "detail": st.detail}


class HostBox(Box):
    """This PC: today's behaviour, the default and the fallback."""
    kind = "host"

    def __init__(self):
        super().__init__("host")

    def status(self, fresh: bool = False) -> BoxStatus:
        return BoxStatus("host", "host", True, "This PC", {})

    def run_job(self, brief: dict, *, stderr=None, host_folder: str = "", on_event=None):
        return None             # jobs.py starts the CLI here as it always did

    def health(self) -> dict:
        return {"state": "ok", "detail": "This PC"}
