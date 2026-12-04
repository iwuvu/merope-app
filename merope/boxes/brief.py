"""The PC's Claude Code command line -> a brief a box agent accepts.

jobs.py builds one command for every run (jobs_core.build_command). A box can't use it as it is (PC paths, the PC's
MCP servers and their secrets), so it is read back into plain fields; the box agent builds its own command from
them with only known flags. The PC's MCP connections are dropped on purpose: their tokens stay on the PC, and the
box has its own browser. The job folder's PC path becomes "{BOX_JOB_DIR}", which the box fills in.
"""
from __future__ import annotations

import json

JOB_DIR_MARK = "{BOX_JOB_DIR}"
VALUE_FLAGS = {"--output-format", "--model", "--permission-mode", "--add-dir", "--tools", "--allowedTools",
               "--append-system-prompt", "--setting-sources", "--input-format", "--permission-prompt-tool",
               "--settings", "--resume", "--mcp-config"}


def from_command(cmd: list[str], host_folder: str = "") -> dict:
    vals: dict[str, list[str]] = {}
    prompt = None
    i = 1
    while i < len(cmd):
        a = cmd[i]
        if a == "-p":
            if i + 1 < len(cmd) and not str(cmd[i + 1]).startswith("--"):
                prompt = cmd[i + 1]
                i += 1
        elif a in VALUE_FLAGS and i + 1 < len(cmd):
            vals.setdefault(a, []).append(cmd[i + 1])
            i += 1
        i += 1

    def one(flag, default=None):
        v = vals.get(flag)
        return v[-1] if v else default

    def listed(flag):
        return [t for t in (one(flag) or "").split(",") if t and not t.startswith("mcp__")]

    if prompt and host_folder:
        prompt = prompt.replace(host_folder, JOB_DIR_MARK)
    return {"prompt": prompt, "live": one("--input-format") == "stream-json", "model": one("--model", "sonnet"),
            "permission_mode": one("--permission-mode", "acceptEdits"), "tools": listed("--tools"),
            "allowed": listed("--allowedTools"), "system": one("--append-system-prompt", ""),
            "settings": one("--settings"), "resume": one("--resume")}


def mark_folder(line: str, host_folder: str) -> str:
    """A stdin line (JSON) with the PC folder path replaced by the box's mark (raw and JSON-escaped forms)."""
    if not host_folder:
        return line
    esc = json.dumps(host_folder)[1:-1]
    return line.replace(esc, JOB_DIR_MARK).replace(host_folder, JOB_DIR_MARK)
