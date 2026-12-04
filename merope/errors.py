"""Merope's error codes (MER-E####): one table, so logs are searchable and a crash line on the phone says what broke.

Each code: (name, area, retryable, one-line summary). docs/errors.md is the same table for people; tests check that
every code here is in that file.

    errors.log("MER-E0201", "large-v3-turbo on cuda failed: ...")   ->  "[MER-E0201] large-v3-turbo on cuda ..."
    errors.tag("MER-E0103", "the download was damaged")             ->  "the download was damaged (MER-E0103)"

Areas: 01 updates, 02 speech-to-text, 03 text-to-speech, 04 jobs (sisters), 05 drive (screen control), 09 crashes.
"""
import threading
import time

CODES = {
    # 01 updates (merope/updater.py, merope/update_guard.py)
    "MER-E0101": ("update_feed_unreachable", "updates", True,
                  "The update feed could not be read (offline, timeout or an HTTP error)."),
    "MER-E0102": ("update_feed_malformed", "updates", False,
                  "The update feed was read but a field is missing or has the wrong type."),
    "MER-E0103": ("update_download_damaged", "updates", True,
                  "The update download's sha256 did not match the feed; nothing was unpacked."),
    "MER-E0104": ("update_apply_failed", "updates", True,
                  "Unpacking or writing the new files failed part-way (the old version is in versions/)."),
    "MER-E0105": ("update_packages_failed", "updates", True,
                  "Installing new Python packages after an update failed."),
    "MER-E0106": ("update_rolled_back", "updates", False,
                  "A new build crashed or quit twice in its first 2 minutes; Merope went back by herself."),
    "MER-E0107": ("update_not_running", "updates", True,
                  "After the update restart, the build running is not the one that was installed."),
    "MER-E0108": ("update_withdrawn", "updates", False,
                  "The build this copy runs was withdrawn in the feed; the newest good build is offered."),
    "MER-E0109": ("update_required", "updates", False,
                  "This copy is below the feed's min_version or older than max_age_days: the update is forced."),
    # 02 speech-to-text (merope/stt.py, merope/stt_cloud.py)
    "MER-E0201": ("stt_backend_failed", "speech-to-text", True,
                  "A speech-to-text model or device failed to load; the next one is tried."),
    "MER-E0202": ("stt_unavailable", "speech-to-text", False,
                  "No speech-to-text backend worked at all; she can't hear until it is fixed."),
    # 03 text-to-speech (merope/tts.py, merope/eleven.py)
    "MER-E0301": ("tts_eleven_failed", "text-to-speech", True,
                  "ElevenLabs could not say a line (no key, quota, offline); the free voice says it."),
    "MER-E0302": ("tts_edge_failed", "text-to-speech", True,
                  "The online Edge voice could not say a line; the offline voice says it."),
    "MER-E0303": ("tts_silent", "text-to-speech", True,
                  "Every voice engine failed for a line: it was shown but not spoken."),
    # 04 jobs (merope/jobs.py)
    "MER-E0401": ("job_start_failed", "jobs", True,
                  "A sister's job could not start (the helper program did not run)."),
    "MER-E0402": ("job_failed", "jobs", True,
                  "A sister's job stopped with an error, went idle too long or hit its limit."),
    # 05 drive (merope/drive.py)
    "MER-E0501": ("drive_action_failed", "drive", True,
                  "A click, key or typing step raised an error."),
    "MER-E0502": ("drive_check_failed", "drive", True,
                  "A step ran but its check (screen diff / fact check) failed; it is retried."),
    # 09 crashes (merope/crash_report.py)
    "MER-E0901": ("native_crash", "crash", False,
                  "A hard crash in native code (access violation, segmentation fault, stack overflow...)."),
    "MER-E0902": ("python_fatal", "crash", False,
                  "A fatal Python error ended the process."),
}

_lock = threading.Lock()
last: dict = {}            # the latest code logged in this process: {"code", "detail", "at"}


def describe(code: str) -> str:
    row = CODES.get(code)
    return row[3] if row else "unknown error code"


def tag(code: str, text: str) -> str:
    """A user/status sentence with its code at the end."""
    return f"{text} ({code})"


def log(code: str, detail: str = "", prefix: str = "") -> str:
    """Print one searchable line to Merope's log and remember it; returns the line."""
    line = f"{prefix + ' ' if prefix else ''}[{code}] {detail or describe(code)}"
    with _lock:
        last.clear()
        last.update({"code": code, "detail": str(detail)[:300], "at": time.time()})
    print(line, flush=True)
    return line
