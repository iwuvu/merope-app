"""Palette actions for the v1.6.0-v1.6.4 features (CLAUDE.md §3.1: a verb-first cmdk action with a shortcut hint and a
[Tier 1-4] badge for every feature).

orchestrator.palette_actions() lists FEATURES after the skills and the built-in actions; palette.run runs them:
  prompt   sent to Merope as if typed (the same path as the Ask bar: face bus `ask.send`, else the palette inbox),
           so the model picks the feature's own tool (start_meeting_notes, propose_team, memory_review ...) and every
           consent card, permit and never-list check still applies. Nothing here bypasses a gate.
  prefill  the action needs words from the user ("Make a team for..."): the shell opens the Ask bar with this text
           already typed and the cursor after it. palette.run with params.text sends prefill + text.
  local    the shell answers it itself (the permission check opens onboarding's permission step).
Every action carries `step`: the human words the halo pill shows while it runs (merope/step_words.py FEATURE_STEPS,
CLAUDE.md §3.2). Tiers follow the route the feature takes first (§0.3): 1 an app API / Merope's own code, 2 an MCP
server, 3 the accessibility tree / a page's DOM, 4 vision.
"""
from __future__ import annotations

import sys
from typing import Any

from .step_words import feature_step

GROUP = "Merope"


def _a(action_id: str, feature: str, since: str, verb: str, label: str, tier: int, *, prompt: str = "",
       prefill: str = "", local: bool = False, shortcut: str | None = None) -> dict[str, Any]:
    a: dict[str, Any] = {"action_id": action_id, "verb": verb, "label": label, "shortcut": shortcut,
                         "tier_badge": tier, "group": GROUP, "feature": feature, "since": since,
                         "step": feature_step(feature)}
    if prompt:
        a["prompt"] = prompt
    if prefill:
        a["prefill"] = prefill
        a["params"] = {"text": {"type": "string", "required": True}}
    if local:
        a["local"] = True
    return a


FEATURES: list[dict[str, Any]] = [
    # v1.6.0
    _a("merope.watch_me", "watch_me", "1.6.0", "Watch me do it",
       "Show her a task once and she learns it as a skill (say done or press Esc)", 3,
       prompt="Watch me, I'll show you how I do this."),
    _a("merope.learn_demo", "learn_demo", "1.6.0", "Learn from my last demo",
       "Turn the last time you showed her the way into a skill (she asks before saving)", 3,
       prompt="Learn a skill from the demo I just showed you."),
    _a("merope.live_approvals", "live_approvals", "1.6.0", "Review waiting approvals",
       "What a sister is waiting on: Allow once, Always or Deny", 1,
       prompt="What approvals are waiting for me?"),
    _a("merope.telegram_approvals", "telegram_approvals", "1.6.0", "Approve from my phone",
       "Send approval cards to Telegram while you're away (reply 1 to allow, 2 to deny)", 1,
       prompt="Turn on Telegram approvals for when I'm away."),
    # v1.6.1
    _a("merope.tap_to_talk", "tap_to_talk", "1.6.1", "Talk to Merope",
       "Tap the talk key, speak, and she sends when you stop (hold still works)", 1,
       prompt="How does tap to talk work?"),
    _a("merope.routine", "routines", "1.6.1", "Make a routine…",
       "On a schedule, or whenever a page, file, folder, inbox or command changes", 1,
       prefill="Every weekday at 8, "),
    _a("merope.morning_brief", "morning_brief", "1.6.1", "Show what needs me",
       "The morning brief: approvals, questions, routines and today's calendar", 1,
       prompt="What needs me today?"),
    _a("merope.never_list", "never_list", "1.6.1", "Show apps she never drives",
       "Terminals, password managers and system settings stay yours", 3,
       prompt="Which apps will you never drive for me?"),
    # v1.6.2
    _a("merope.team", "team_plan", "1.6.2", "Make a team for…",
       "The sisters split the job; you see the plan and can change, start or undo it", 1,
       prefill="Make me a team to "),
    _a("merope.team_undo", "team_undo", "1.6.2", "Undo the team",
       "Stop and remove the team you just started", 1,
       prompt="Undo the team you just made."),
    _a("merope.sister_diary", "sister_diary", "1.6.2", "Open a sister's diary…",
       "What she did lately, one dated line per finished job", 1,
       prefill="Open the diary of "),
    _a("merope.memory_review", "memory_review", "1.6.2", "Review memory suggestions",
       "She walks you through the nightly tidy's merges and fixes, one at a time", 1,
       prompt="Walk me through your memory suggestions."),
    _a("merope.memory_undo", "memory_undo", "1.6.2", "Undo the last memory change",
       "Every change to her memory can be taken back", 1,
       prompt="Undo your last memory change."),
    _a("merope.memory_import", "memory_import", "1.6.2", "Import memories from another assistant",
       "Copy her prompt into the other assistant, paste its answer back, approve each one", 1,
       prompt="Help me bring my memories over from another assistant."),
    _a("merope.photo", "photos", "1.6.2", "Show a photo of…",
       "A free Wikimedia photo with its credit, in her answer", 1,
       prefill="Show me a photo of "),
    _a("merope.replay", "replay", "1.6.2", "Replay the last drawing",
       "Play her last drawn answer again in her voice", 1,
       prompt="Replay your last drawn answer."),
    _a("merope.app_pages", "app_pages", "1.6.2", "Work inside apps' own pages",
       "Opt-in: WhatsApp, Teams and Discord through their own page instead of the screen", 3,
       prompt="How do I turn on working inside apps' own pages?"),
    # v1.6.3
    _a("merope.google_docs", "google_docs", "1.6.3", "Write in a Google Doc or Sheet…",
       "With your own Google sign-in; she shows exactly what she'll write first", 1,
       prefill="In my Google Doc "),
    _a("merope.help", "merope_help", "1.6.3", "Ask how Merope works…",
       "She answers questions about herself and opens the right settings page", 1,
       prefill="How do I "),
    _a("merope.meeting_start", "meeting_start", "1.6.3", "Take meeting notes",
       "Asks you first, then keeps rolling notes of your mic and the call", 1,
       prompt="Take notes of this meeting."),
    _a("merope.meeting_stop", "meeting_stop", "1.6.3", "Stop meeting notes",
       "Finish the notes and get the summary card (Esc leaves them running)", 1,
       prompt="Stop notes."),
    _a("merope.model_3d", "model_3d", "1.6.3", "Show a 3D model of…",
       "Turn, flick and zoom it; click a part and she explains it", 1,
       prefill="Show me a 3D model of "),
    _a("merope.paper_card", "paper_card", "1.6.3", "Pin her notes as a card",
       "A paper card you can drag, pin, copy or save; it stays with its window", 1,
       prompt="Put your notes on a paper card I can pin."),
    _a("merope.update_channel", "update_channel", "1.6.3", "Switch update channel",
       "Stable, or beta to get new versions first (a bad update rolls itself back)", 1,
       prompt="Open the update settings so I can switch my update channel."),
    _a("merope.feature_flags", "feature_flags", "1.6.3", "Switch off a risky feature",
       "Kill switches for talking over her, live approvals, app pages and her filler sounds", 1,
       prompt="Which features can I switch off, and how?"),
    # v1.6.4
    _a("merope.own_browser", "own_browser", "1.6.4", "Open Merope's browser",
       "Her own Chrome or Edge window and profile, with her pointer drawn in the page", 3,
       prompt="Open your own browser window."),
    _a("merope.pair_extension", "pair_extension", "1.6.4", "Pair the Chrome extension",
       "Let her work in your own tabs, inside a Merope tab group, with a one-time code", 3,
       prompt="Help me pair the Chrome extension."),
    _a("merope.mac_permissions", "mac_permissions", "1.6.4", "Check Mac screen access",
       "Screen Recording, Accessibility and Input Monitoring for Merope.app", 1, local=True),
]

BY_ID: dict[str, dict[str, Any]] = {a["action_id"]: a for a in FEATURES}

# the features of the v1.6.0-v1.6.4 completion checklist, each with at least one action above
CHECKLIST = ("watch_me", "learn_demo", "tap_to_talk", "live_approvals", "telegram_approvals", "routines",
             "morning_brief", "never_list", "team_plan", "team_undo", "sister_diary", "memory_review", "memory_undo",
             "memory_import", "photos", "replay", "app_pages", "google_docs", "merope_help", "meeting_start",
             "meeting_stop", "model_3d", "paper_card", "own_browser", "pair_extension", "update_channel",
             "feature_flags", "mac_permissions")


def pretty_key(key: str, mac: bool | None = None) -> str:
    """"right ctrl" -> "Right Ctrl" (Qt-free; ui/onboarding.pretty_key has the full rules)."""
    mac = sys.platform == "darwin" if mac is None else mac
    names = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Option" if mac else "Alt", "shift": "Shift",
             "cmd": "Command", "win": "Win", "windows": "Win", "esc": "Esc", "space": "Space"}
    parts = []
    for k in str(key or "").split("+"):
        words = [names.get(w, w[:1].upper() + w[1:]) for w in k.strip().lower().split()]
        parts.append(" ".join(words))
    return "+".join(p for p in parts if p)


def actions(cfg: dict | None = None) -> list[dict[str, Any]]:
    """FEATURES with the shortcut hints this install really uses (config hotkey for tap to talk)."""
    cfg = cfg or {}
    out = []
    for a in FEATURES:
        a = dict(a)
        if a["feature"] == "tap_to_talk":
            a["shortcut"] = pretty_key(str(cfg.get("hotkey") or "right ctrl"))
        out.append(a)
    return out


def run_text(action: dict[str, Any], params: dict | None) -> str:
    """What palette.run sends to Merope for this action ("" = nothing to send: the shell opens the Ask bar)."""
    text = str((params or {}).get("text") or "").strip()
    if action.get("prefill"):
        if not text:
            return ""
        pre = str(action["prefill"])
        return text if text.lower().startswith(pre.strip().lower()) else pre + text
    return str(action.get("prompt") or "")
