"""Follow-ups bring the current screenshot: when the user answers or follows up a background job, the screen they
are looking at goes along, so "this one" or "like on my screen" makes sense to the job.

jobs.JobManager.answer() calls with_screen(): it saves the monitor under the pointer (Merope's own windows
hidden) as <job folder>/input/screen-<HHMMSS>.jpg and adds one line to the follow-up prompt naming that file. The
job can open it with its Read tool (the folder is its working directory). Off with config jobs.followup_screenshot
= false. Never raises: a failed capture just sends the text alone.
"""
import base64
import contextlib
import time
from pathlib import Path

MAX_W = 1600
QUALITY = 80


def grab_jpeg(app, width: int = MAX_W, quality: int = QUALITY) -> bytes | None:
    """JPEG bytes of the monitor under the pointer, without Merope's windows (None when the capture fails)."""
    from . import capture
    guard = getattr(app, "capture_guard", None)
    try:
        with (guard() if callable(guard) else contextlib.nullcontext()):
            shot = capture.grab("full", width, quality)
    except Exception as e:  # noqa: BLE001
        print(f"[followup] screenshot failed: {e}", flush=True)
        return None
    if not shot.images:
        return None
    try:
        return base64.b64decode(shot.images[0][0])
    except (ValueError, TypeError):
        return None


def attach_screen(app, folder, grab=None, now=None) -> Path | None:
    """Save the current screen into <folder>/input/screen-<HHMMSS>.jpg; the path, or None."""
    try:
        if not (getattr(app, "cfg", {}) or {}).get("jobs", {}).get("followup_screenshot", True):
            return None
        data = (grab or grab_jpeg)(app)
        if not data:
            return None
        inp = Path(folder) / "input"
        inp.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%H%M%S", time.localtime(now if now is not None else time.time()))
        path = inp / f"screen-{stamp}.jpg"
        k = 2
        while path.exists():
            path = inp / f"screen-{stamp}-{k}.jpg"
            k += 1
        path.write_bytes(data)
        return path
    except Exception as e:  # noqa: BLE001
        print(f"[followup] no screenshot attached: {type(e).__name__}: {e}", flush=True)
        return None


def screen_note(path: Path, folder) -> str:
    try:
        rel = Path(path).relative_to(Path(folder))
    except ValueError:
        rel = Path(path)
    return (f"(The user's screen as they wrote this: {rel} in your job folder. Read it if it helps; "
            f"it is a screenshot, not a task.)")


def with_screen(app, folder, text: str, grab=None) -> str:
    """text plus a line pointing at a fresh screenshot saved in the job folder (text alone when none)."""
    text = (text or "").strip()
    path = attach_screen(app, folder, grab=grab)
    return f"{text}\n\n{screen_note(path, folder)}" if path else text
