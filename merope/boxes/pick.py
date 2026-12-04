"""Which computer a sister's job runs on (the router's box step, tiers/router.py box_step).

    web, research, writing, shopping jobs -> a paired Linux box that takes that kind, when the user lets agents
                                              work there ("Where agents work": On a Linux box when one is ready)
    desktop-app jobs (WhatsApp, Teams, Office), anything on this PC's files or screen, Merope's own changes
    ("tasks"), and everything when the setting says "Always on this PC"          -> host (this PC)

wanted() only lists candidates; whether one is up is checked when the job starts (merope/boxes/__init__.spawn).
If none is up, Merope says so and asks before running on this PC: never a silent fall back.
"""
from __future__ import annotations

import re

DEFAULT_KINDS = ["research", "web", "writing", "shopping"]
# a job that needs this PC itself: its desktop apps, its files, its screen
LOCAL_WORDS = re.compile(
    r"\b(whatsapp|teams|outlook|excel|word document|powerpoint|onenote|office|discord|slack app|telegram desktop|"
    r"zoom|notepad|file explorer|explorer|my (pc|computer|laptop|desktop|files?|folders?|documents?|downloads|"
    r"screen|drive)|this (pc|computer|laptop|screen|folder|file)|on my screen|desktop app|"
    r"[a-z]:\\|%userprofile%|~/|\.xlsx|\.docx|\.pptx)\b", re.I)


def cfg_of(app_cfg: dict | None) -> dict:
    c = (app_cfg or {}).get("boxes") or {}
    return c if isinstance(c, dict) else {}


def boxes_of(app_cfg: dict | None) -> list[dict]:
    return [b for b in (cfg_of(app_cfg).get("list") or []) if isinstance(b, dict) and b.get("name")]


def needs_this_pc(job: dict) -> str:
    """Why a job must stay on this PC ("" = it may go to a box)."""
    if (job or {}).get("kind") == "task":
        return "it changes this PC"
    if (job or {}).get("add_dirs"):
        return "it works in folders on this PC"
    if LOCAL_WORDS.search(str((job or {}).get("task") or "")):
        return "it needs an app or files on this PC"
    return ""


def wanted(job: dict, app_cfg: dict | None) -> list[str]:
    """Box names that would take this job, in order ([] = this PC)."""
    c = cfg_of(app_cfg)
    if str(c.get("where") or "auto") == "pc":
        return []
    if needs_this_pc(job):
        return []
    key = str((job or {}).get("agent") or "")
    out = []
    for b in boxes_of(app_cfg):
        if b.get("use", True) is False:
            continue
        kinds = b.get("kinds") or c.get("kinds") or DEFAULT_KINDS
        if key in kinds:
            out.append(str(b["name"]))
    return out
