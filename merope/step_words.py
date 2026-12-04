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


# The v1.6.0-v1.6.4 features (merope/palette_features.py): feature -> (while it runs, once it is done). The first is
# the halo pill's step line when the palette starts it; the second is the chat's activity line when the model uses
# the feature's tool (ui/chat.py tool_label). Short, plain, no tool names.
FEATURE_STEPS = {
    "watch_me": ("Watching and learning", "Watched you and learned"),
    "learn_demo": ("Learning your demo", "Learned from your demo"),
    "tap_to_talk": ("Listening", "Listened"),
    "live_approvals": ("Checking what's waiting for you", "Checked your approvals"),
    "telegram_approvals": ("Setting up phone approvals", "Set up phone approvals"),
    "routines": ("Setting up a routine", "Set up a routine"),
    "morning_brief": ("Putting your brief together", "Checked what needs you"),
    "never_list": ("Checking the never-list", "Checked the never-list"),
    "team_plan": ("Planning the team", "Planned a team"),
    "team_undo": ("Undoing the team", "Undid the team"),
    "sister_diary": ("Opening the diary", "Opened a diary"),
    "memory_review": ("Going through memory suggestions", "Went through memory suggestions"),
    "memory_undo": ("Undoing the memory change", "Undid a memory change"),
    "memory_import": ("Getting the import ready", "Brought memories over"),
    "photos": ("Finding a free photo", "Found a photo"),
    "replay": ("Replaying it", "Replayed it"),
    "app_pages": ("Opening the app's own page", "Worked in the app's page"),
    "google_docs": ("Working in Google Docs", "Worked in Google Docs"),
    "merope_help": ("Looking it up", "Looked it up"),
    "meeting_start": ("Taking meeting notes", "Started meeting notes"),
    "meeting_stop": ("Wrapping up the notes", "Wrapped up the notes"),
    "meeting_ask": ("Checking the notes", "Checked the meeting notes"),
    "model_3d": ("Bringing up the model", "Showed a 3D model"),
    "paper_card": ("Laying out the card", "Made a paper card"),
    "update_channel": ("Opening update settings", "Opened update settings"),
    "feature_flags": ("Checking the feature switches", "Checked the feature switches"),
    "own_browser": ("Opening her browser", "Used her browser"),
    "pair_extension": ("Getting a pairing code", "Paired the extension"),
    "mac_permissions": ("Checking Mac permissions", "Checked Mac permissions"),
}
# Merope's own tool names -> feature (the model calls these; the user never sees the names)
FEATURE_TOOLS = {
    "watch_me": "watch_me", "learn_demo": "learn_demo", "what_needs_me": "morning_brief",
    "manage_routine": "routines", "propose_team": "team_plan", "undo_team": "team_undo",
    "sister_diary": "sister_diary", "family_diary": "sister_diary", "memory_review": "memory_review",
    "memory_undo": "memory_undo", "memory_import": "memory_import", "memory_export_prompt": "memory_import",
    "merope_help": "merope_help", "start_meeting_notes": "meeting_start", "stop_meeting_notes": "meeting_stop",
    "meeting_ask": "meeting_ask", "meeting_notes_auto": "meeting_start",
}


def feature_step(feature: str, done: bool = False) -> str:
    """A feature -> its halo step line ("Taking meeting notes"), or its done line with done=True."""
    words = FEATURE_STEPS.get(str(feature or ""))
    if not words:
        return "Looking over the results" if done else "Getting it done"
    return words[1] if done else words[0]


def feature_tool_label(tool: str) -> str:
    """Merope's own feature tool -> the chat's activity line ("" when it isn't one)."""
    f = FEATURE_TOOLS.get(str(tool or ""))
    return feature_step(f, done=True) if f else ""
