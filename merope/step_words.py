"""Human step labels for the island, the helpers dock, the cursor and the halo pill (CLAUDE.md §3.2: human-readable
steps, zero raw log spam). Grok Bot's live labels are short and plain ("Clicking around", "Looking over the
results"); these do the same for the tool names Claude Code helpers, MCP servers and the drive use.

    tool_step("Read", {"file_path": "C:/x/notes.md"})        -> "Reading notes.md"
    tool_step("mcp__computer-use__screenshot", {})            -> "Looking around"
    tool_step("mcp__google-calendar__list_events", {})        -> "Reading Google Calendar"
    action_step("click_element", {"id": 12})                  -> "Clicking around"
"""
from __future__ import annotations

import re

WAITING = "Waiting for you"
THINKING = "Thinking it through"

# Claude Code's own tools -> (label, takes a hint after it)
CORE = {
    "Read": ("Reading", True), "NotebookRead": ("Reading", True), "LS": ("Looking around", False),
    "Glob": ("Looking for files", False), "Grep": ("Searching files for", True),
    "Write": ("Writing", True), "Edit": ("Editing", True), "MultiEdit": ("Editing", True),
    "NotebookEdit": ("Editing", True), "WebSearch": ("Searching the web for", True),
    "WebFetch": ("Reading a page", False), "Bash": ("Running a few commands", False),
    "PowerShell": ("Running a few commands", False), "BashOutput": ("Looking over the results", False),
    "TodoWrite": ("Planning the steps", False), "Task": ("Asking a helper", False), "Agent": ("Asking a helper", False),
    "AskUserQuestion": (WAITING, False), "ExitPlanMode": ("Writing up a plan", False),
}
# words in an MCP tool's name -> what it looks like from the outside (first match wins)
MCP_VERBS = [
    (("screenshot", "screen", "snapshot", "capture", "observe", "see", "look", "describe_ui", "tree"), "Looking around"),
    (("click", "tap", "hover", "drag", "press_button", "select"), "Clicking around"),
    (("type", "fill", "input", "keyboard", "key", "paste"), "Typing"),
    (("scroll",), "Scrolling"),
    (("wait", "sleep"), "Waiting for it to load"),
    (("navigate", "goto", "open", "launch", "tab"), "Opening a page"),
    (("search", "find", "query", "lookup"), "Searching"),
    (("send", "post", "create", "write", "update", "add", "reply", "edit", "delete", "remove", "set", "upload"),
     "Writing in"),
    (("read", "get", "list", "fetch", "view", "show", "download", "export"), "Reading"),
]
SCREEN_SERVERS = ("computer", "desktop", "playwright", "browser", "puppeteer", "chrome", "windows", "mac", "ui")


def app_name(server: str) -> str:
    """"google-calendar" -> "Google Calendar", "claude_ai_Gmail" -> "Gmail"."""
    s = re.sub(r"^(claude_ai_|mcp_)", "", str(server or ""), flags=re.I)
    s = re.sub(r"[-_.]+", " ", s).strip()
    return " ".join(w if w.isupper() else w[:1].upper() + w[1:] for w in s.split()) or "an app"


def _hint(inp: dict, path_only: bool = False) -> str:
    v = inp.get("file_path") or inp.get("notebook_path") or inp.get("path") or ""
    if v:
        return str(v).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1][:60]
    if path_only:
        return ""
    v = inp.get("query") or inp.get("pattern") or ""
    v = " ".join(str(v).split())
    return f"“{v[:50]}”" if v else ""


def tool_step(name: str, inp: dict | None = None) -> str:
    """A tool call -> a short human label (never a raw tool name)."""
    name, inp = str(name or ""), (inp if isinstance(inp, dict) else {})
    if name in ("Bash", "PowerShell") and str(inp.get("description") or "").strip():
        return str(inp["description"]).strip()[:90]   # Claude Code's own one-line summary of the command
    if name.startswith("mcp__"):
        parts = name.split("__")
        server, tool = (parts[1] if len(parts) > 1 else ""), parts[-1].lower()
        screen = any(k in server.lower() for k in SCREEN_SERVERS)
        for word in [w for w in re.split(r"[^a-z0-9]+", tool) if w]:   # the first verb in the name decides
            label = next((lab for keys, lab in MCP_VERBS if word in keys), None)
            if label is None:
                continue
            if label in ("Reading", "Writing in", "Searching") and not screen:
                return f"{label} {app_name(server)}"
            return "Typing" if label == "Writing in" else label
        return "Looking around" if screen else f"Working in {app_name(server)}"
    if name in CORE:
        label, hinted = CORE[name]
        h = _hint(inp, path_only=name not in ("Grep", "WebSearch")) if hinted else ""
        return f"{label} {h}".strip()
    return "Getting it done"


def action_step(action: str, a: dict | None = None) -> str:
    """A drive action (merope/drive.py) -> a short human label."""
    a = a if isinstance(a, dict) else {}
    return {"click": "Clicking around", "double_click": "Clicking around", "right_click": "Clicking around",
            "click_element": "Clicking around", "move": "Pointing", "drag": "Dragging",
            "fill": "Typing", "fill_element": "Typing", "type": "Typing", "key": f"Pressing {a.get('keys', '')}".strip(),
            "scroll": "Scrolling", "wait": "Waiting for it to load", "screenshot": "Looking around",
            "look": "Looking around", "launch": f"Opening {a.get('app', '')}".strip(),
            "open_url": "Opening the link", "open_path": "Opening the file",
            "ask": WAITING, "done": "Looking over the results"}.get(str(action or ""), "Getting it done")
