# Portions copyright 2026 n8n GmbH (Nod, https://github.com/n8n-io/nod); Merope changes 2026 the Merope authors.
#
# Licensed under the Apache License, Version 2.0 (the "License"); you may not use this file except in compliance
# with the License. You may obtain a copy of the License at merope/third_party/nod/LICENSE or
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software distributed under the License is distributed
# on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the License for
# the specific language governing permissions and limitations under the License.
#
# Behaviour modified from Nod: the claim states of src/server/vault-use.ts (running -> submitted / uncertain, never
# replayed), the interrupted-call text of src/providers/pi/checkpoint.ts (closeInterruptedCalls, INTERRUPTED below,
# verbatim), and the owner-quote rule of src/server/trust-basis.ts (owner text cut to 300 characters, stored per
# action). Merope changes: a per-job JSON-lines file instead of PostgreSQL, Claude Code stream-json tool calls and
# Merope's own connectors as the source, permits.key as the idempotency key, and the quote check is LOG-ONLY.
"""Side-effect ledger: every send, post, payment, delete or upload a job makes, written before and after.

data/jobs/<id>/effects.jsonl, one JSON object per line:
    {"t", "phase": "before", "key", "tool", "kind", "what", "run", "via", "call"}     about to happen
    {"t", "phase": "after",  "key", "ok", "note"}                                    it went out (or failed)
    {"t", "phase": "unknown", "key", "why"}          the run ended between before and after: outcome unknown
    {"t", "phase": "resolved", "key", "status": "done" | "not_done", "by"}           the user said what happened
key = permits.key(<tool without its mcp__server__ prefix>, <exact arguments>): the same call always has the same
key, wherever it is seen (the job's stream in jobs.py, or Merope's own connector inside the job, mcp_stdio.py).

Status of a key (state()): running (before, no after yet, run still going), done (after ok, or the user said it
went out), failed (after not ok: nothing went out), not_done (the user said it didn't go out), unknown.
  - Retry / resume read it (retry_text): done steps are listed as "already done, do NOT repeat"; unknown ones say
    "outcome unknown; check before doing it again" and the job asks the user before it runs again (jobs.retry).
  - refusal() says why a call with an existing key must not run again: done -> refused; unknown -> ask the user.

consent.jsonl (LOG-ONLY, Nod's "because you said"): for each send, payment or delete, the best line of the user's
own words that asked for it (quote_for). Nothing is blocked on it yet; it is there to be judged later.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

KINDS = ("send", "post", "pay", "delete", "upload")
CONSENT_KINDS = ("send", "pay", "delete")
FILE = "effects.jsonl"
CONSENT_FILE = "consent.jsonl"
ENV_DIR = "MEROPE_JOB_DIR"
QUOTE_MAX = 300                     # Nod trust-basis.ts: owner text cut to 300 characters
# Nod checkpoint.ts closeInterruptedCalls (verbatim).
INTERRUPTED = "This action was interrupted. Its outcome is unknown; check before doing it again."
ALREADY = ("Already done in an earlier run of this job ({what}); do NOT repeat it. If you think it didn't work, say so "
           "in your final message and ask the user.")
UNSURE = ("{what}: " + INTERRUPTED + " Don't repeat it on your own: ask the user whether it went out.")

_lock = threading.Lock()

# ---------------------------------------------------------------------------------------------- what counts
_READ = re.compile(r"(?i)(^|_)(read|get|list|search|find|fetch|view|query|lookup|status|info|describe|count|"
                   r"preview|draft|create_draft|download|export|snapshot|screenshot|navigate|click|type|hover|"
                   r"wait|evaluate|scroll|press|select|mark_read)($|_)")
_VERBS = (
    ("pay", re.compile(r"(?i)(^|_)(pay|payment|purchase|buy|checkout|order|charge|transfer|book|invoice_pay)($|_)")),
    ("delete", re.compile(r"(?i)(^|_)(delete|remove|trash|destroy|purge|erase|unlink|drop|archive)($|_)")),
    ("upload", re.compile(r"(?i)(^|_)(upload|put_file|attach|share|publish_file|push)($|_)")),
    ("send", re.compile(r"(?i)(^|_)(send|send_draft|reply|forward|message|sms|email|mail|text|dm|chat_post|"
                        r"post_message|invite)($|_)")),
    ("post", re.compile(r"(?i)(^|_)(post|publish|tweet|comment|create|append|update|insert|write|edit|set|"
                        r"submit|schedule|calendar_create|docs_create|docs_append|sheets_append|sheets_update)($|_)")),
)
_SHELL = (
    ("delete", re.compile(r"(?i)(^|[\s;&|])(rm|del|erase|rmdir|rd|remove-item|ri)\s")),
    ("send", re.compile(r"(?i)\b(send-mailmessage|sendmail|mailx?\s|smtp)")),
    ("upload", re.compile(r"(?i)\b(scp|rsync|sftp|gh\s+release\s+upload|git\s+push|aws\s+s3\s+cp|gsutil\s+cp|"
                          r"rclone\s+(copy|sync))\b")),
    ("post", re.compile(r"(?i)(curl\b[^|;&]*\s(-X\s*(POST|PUT|PATCH|DELETE)|--data|-d\s|-F\s|--form)|"
                        r"invoke-(webrequest|restmethod)\b[^|;&]*-method\s+(post|put|patch|delete))")),
)
_SHELL_TOOLS = ("Bash", "PowerShell")
_LOCAL_TOOLS = ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep", "LS", "WebSearch", "WebFetch",
                "TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "Task", "Agent", "NotebookRead")


def short_tool(name: str) -> str:
    """mcp__<server>__<tool> -> <tool>; anything else as it is."""
    n = str(name or "")
    if n.startswith("mcp__"):
        parts = n.split("__", 2)
        return parts[2] if len(parts) == 3 and parts[2] else n
    return n


def classify(tool: str, inp: dict | None = None) -> str | None:
    """send | post | pay | delete | upload for a call that changes something outside the job, else None.
    Local file tools are not side effects (the job's own folder; Merope's proof checks them). A shell command counts
    only when it plainly deletes, mails, uploads or posts."""
    name = str(tool or "")
    inp = inp if isinstance(inp, dict) else {}
    if name in _LOCAL_TOOLS:
        return None
    if name in _SHELL_TOOLS:
        cmd = " " + str(inp.get("command") or "")
        for kind, rx in _SHELL:
            if rx.search(cmd):
                return kind
        return None
    t = short_tool(name).replace("-", "_").replace(".", "_")
    t = re.sub(r"([a-z])([A-Z])", r"\1_\2", t).lower()
    reads = bool(_READ.search(t)) and not _STRONG.search(t)
    for kind, rx in _VERBS:
        if rx.search(t) and not reads:
            return kind
    return None


_STRONG = re.compile(r"(?i)(^|_)(send|send_draft|reply|forward|delete|remove|trash|pay|purchase|checkout|upload)($|_)")


def key(tool: str, inp) -> str:
    from . import permits
    return permits.key(short_tool(tool), inp if inp is not None else {})


def describe(tool: str, inp: dict | None) -> str:
    """A short human line for the ledger: "send_email to x@example.com: Subject"."""
    inp = inp if isinstance(inp, dict) else {}
    t = short_tool(tool)
    if tool in _SHELL_TOOLS:
        return f"{tool}: {' '.join(str(inp.get('command') or '').split())[:120]}"
    bits = []
    for k in ("to", "chat", "recipient", "channel", "contact", "path", "file", "id", "draft_id", "title", "subject",
              "url", "amount", "text", "message", "body"):
        v = inp.get(k)
        if v not in (None, "", [], {}):
            bits.append(f"{k} {' '.join(str(v).split())[:60]}")
        if len(bits) >= 3:
            break
    return (t + (": " + ", ".join(bits) if bits else ""))[:200]


# ---------------------------------------------------------------------------------------------- the ledger
class Ledger:
    def __init__(self, folder, clock=time.time):
        self.folder = Path(folder)
        self.path = self.folder / FILE
        self.consent_path = self.folder / CONSENT_FILE
        self.clock = clock

    # ---- writing
    def _append(self, path: Path, row: dict):
        row = {"t": round(self.clock(), 3), **row}
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:                    # a torn last line (a crash mid-write) must not swallow this row
                with open(path, "rb") as f:
                    f.seek(0, 2)
                    if f.tell():
                        f.seek(-1, 2)
                        if f.read(1) != b"\n":
                            line = "\n" + line
            except OSError:
                pass
            with open(path, "a", encoding="utf-8", newline="\n") as f:
                f.write(line)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass

    def before(self, tool: str, inp, kind: str | None = None, *, run=None, via: str = "job", call: str = "") -> dict:
        k = key(tool, inp)
        row = {"phase": "before", "key": k, "tool": short_tool(tool), "kind": kind or classify(tool, inp) or "post",
               "what": describe(tool, inp), "run": run, "via": via, "call": call}
        self._append(self.path, row)
        return row

    def after(self, k: str, ok: bool, note: str = ""):
        self._append(self.path, {"phase": "after", "key": k, "ok": bool(ok), "note": str(note or "")[:300]})

    def after_call(self, call: str, ok: bool, note: str = "") -> str | None:
        """The result of the tool call with this id came back: its before-row gets an after-row. -> the key."""
        if not call:
            return None
        for row in reversed(self.rows()):
            if row.get("phase") == "before" and row.get("call") == call:
                self.after(row["key"], ok, note)
                return row["key"]
        return None

    def close_run(self, why: str = "the run ended before its result came back") -> list[dict]:
        """A run is over: anything still "running" becomes unknown (Nod: interrupted -> uncertain, never replayed)."""
        out = []
        for k, e in self.state().items():
            if e["status"] == "running":
                self._append(self.path, {"phase": "unknown", "key": k, "why": why[:200]})
                out.append({**e, "status": "unknown"})
        return out

    def resolve(self, k: str, went_out: bool, by: str = "user"):
        self._append(self.path, {"phase": "resolved", "key": k, "status": "done" if went_out else "not_done",
                                 "by": by})

    def resolve_unknown(self, went_out: bool, by: str = "user") -> int:
        n = 0
        for k, e in self.state().items():
            if e["status"] == "unknown":
                self.resolve(k, went_out, by)
                n += 1
        return n

    # ---- reading
    def rows(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                continue        # a torn last line (a crash mid-write) is skipped, never fatal
            if isinstance(r, dict) and r.get("key"):
                out.append(r)
        return out

    def state(self) -> dict:
        """key -> {tool, kind, what, status, t, note}, in first-seen order."""
        out: dict = {}
        for r in self.rows():
            k, ph = r["key"], r.get("phase")
            if ph == "before":
                e = out.get(k)
                if e is None or e["status"] in ("failed", "not_done"):
                    out[k] = {"key": k, "tool": r.get("tool"), "kind": r.get("kind"), "what": r.get("what", ""),
                              "status": "running", "t": r.get("t"), "note": "", "via": r.get("via", ""),
                              "run": r.get("run")}
                # a second "before" for a done / unknown key is a refused repeat: the status stays
            elif k in out:
                e = out[k]
                if ph == "after" and e["status"] == "running":
                    e["status"] = "done" if r.get("ok") else "failed"
                    e["note"] = r.get("note", "")
                elif ph == "unknown" and e["status"] == "running":
                    e["status"] = "unknown"
                elif ph == "resolved":
                    e["status"] = "done" if r.get("status") == "done" else "not_done"
        return out

    def status(self, tool: str, inp) -> str | None:
        e = self.state().get(key(tool, inp))
        return e["status"] if e else None

    def done(self) -> list[dict]:
        return [e for e in self.state().values() if e["status"] == "done"]

    def unknown(self) -> list[dict]:
        return [e for e in self.state().values() if e["status"] == "unknown"]

    def refusal(self, tool: str, inp) -> tuple[str, str] | None:
        """(status, text for the model) when this exact call must not run again, else None."""
        e = self.state().get(key(tool, inp))
        if not e:
            return None
        if e["status"] == "done":
            return "done", ALREADY.format(what=e["what"] or short_tool(tool))
        if e["status"] == "unknown":
            return "unknown", UNSURE.format(what=e["what"] or short_tool(tool))
        return None

    def retry_text(self) -> str:
        """The block a retry / resume prompt carries: what already went out, and what is unknown."""
        st = list(self.state().values())
        done = [e for e in st if e["status"] == "done"]
        unk = [e for e in st if e["status"] in ("unknown", "running")]
        gone = [e for e in st if e["status"] == "not_done"]
        if not (done or unk or gone):
            return ""
        out = ["Side effects so far in this job (Merope's ledger):"]
        out += [f"- ALREADY DONE, do NOT repeat: {e['kind']} {e['what']}" for e in done]
        out += [f"- OUTCOME UNKNOWN: {e['kind']} {e['what']}. {INTERRUPTED} Don't redo it; ask the user if it "
                "matters." for e in unk]
        out += [f"- The user said this did NOT go out, so it may be done now: {e['kind']} {e['what']}" for e in gone]
        out.append("Merope refuses a repeat of a call that already went out.")
        return "\n".join(out)

    # ---- LOG-ONLY quote gate (Nod's "because you said")
    def log_consent(self, tool: str, inp, kind: str, words, *, run=None) -> dict:
        q, src, score = quote_for(tool, inp, kind, words)
        row = {"key": key(tool, inp), "tool": short_tool(tool), "kind": kind, "what": describe(tool, inp),
               "quote": q, "source": src, "score": round(score, 3), "asked": bool(q), "run": run, "mode": "log-only"}
        self._append(self.consent_path, row)
        return row


def for_job(job: dict | None) -> Ledger | None:
    if not job or not job.get("folder"):
        return None
    return Ledger(job["folder"])


def from_env(env=None) -> Ledger | None:
    """Inside a job (Merope's own connectors run as the job's MCP servers): the job's ledger, else None."""
    d = (env if env is not None else os.environ).get(ENV_DIR)
    return Ledger(d) if d and Path(d).is_dir() else None


def guarded(tool: str, args: dict, fn, ledger: Ledger | None = None, *, via: str = "connector"):
    """Run fn() as a side effect of the current job: refuse a repeat (done / unknown), write before and after.
    Without a job (a voice turn) it just runs fn()."""
    led = ledger if ledger is not None else from_env()
    kind = classify(tool, args)
    if led is None or kind is None:
        return fn()
    ref = led.refusal(tool, args)
    if ref is not None:
        raise RepeatRefused(ref[1])
    led.before(tool, args, kind, via=via)
    k = key(tool, args)
    try:
        out = fn()
    except Exception as e:
        led.after(k, False, f"{type(e).__name__}: {e}")
        raise
    led.after(k, True, "returned")
    return out


class RepeatRefused(Exception):
    """A side effect with this exact key already went out (or may have): not run again."""


# ---------------------------------------------------------------------------------------------- voice turns
# Sends made from a voice turn (WhatsApp / email macros, use_api connectors such as Telegram or Gmail) are outside
# any job, so they go in one ledger of their own: data/voice_effects/effects.jsonl, same rows, run = the process id.
# A row still "running" whose process is gone is a send Merope crashed in the middle of: its outcome is unknown,
# and the same voice command (same tool, same chat, same exact text) asks the user first. A send that went out
# normally can be repeated on purpose later (voice commands repeat); the recent-duplicate question for that lives
# in permits.spent (macros/whatsapp.approve).
VOICE_DIR = "voice_effects"
VOICE_STALE_S = 6 * 3600            # a "running" row this old is unknown even if its process id was reused
VOICE_ASK = ("I may already have sent this ({what}): I stopped before I could tell whether it went out. "
             "Send it again?")
_voice_dir = None                   # tests: a temp folder


def voice_dir() -> Path:
    if _voice_dir is not None:
        return Path(_voice_dir)
    from . import permits
    if permits._override is not None:       # tests point permits at a temp folder: the ledger goes beside it
        return Path(permits._override).parent / VOICE_DIR
    from .config import ROOT
    return ROOT / "data" / VOICE_DIR


def _alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid == os.getpid():
        return True
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:  # noqa: BLE001 - no psutil: assume it is gone (asking is the safe side)
        return False


def voice_ledger() -> Ledger | None:
    """The voice-turn ledger, or None inside a job (the job's own ledger already covers its calls)."""
    if from_env() is not None:
        return None
    return Ledger(voice_dir())


def voice_pending(led: Ledger, tool: str, inp) -> dict | None:
    """The entry for this exact send when its outcome is unknown: marked unknown, or left "running" by a process
    that is gone (a crash between pressing Send and seeing it arrive)."""
    e = led.state().get(key(tool, inp))
    if not e:
        return None
    if e["status"] == "unknown":
        return e
    if e["status"] == "running":
        old = (led.clock() - float(e.get("t") or 0)) > VOICE_STALE_S
        if old or not _alive(e.get("run")):
            return e
    return None


def voice_question(e: dict, tool: str = "") -> str:
    return VOICE_ASK.format(what=e.get("what") or short_tool(tool))


def voice_begin(tool: str, inp, kind: str | None = None, *, ask=None, via: str = "voice",
                led: Ledger | None = None) -> tuple[str | None, str | None]:
    """Before a voice-turn send: (key to close with voice_end, None) to go ahead, or (None, why) when the user
    said not to send again. ask(question) -> bool is called only when an earlier identical send has an unknown
    outcome; without ask that case is refused. Outside a ledger (inside a job) -> (None, None): just go."""
    led = led if led is not None else voice_ledger()
    kind = kind or classify(tool, inp)
    if led is None or kind is None:
        return None, None
    e = voice_pending(led, tool, inp)
    k = key(tool, inp)
    if e is not None:
        if ask is None or not ask(voice_question(e, tool)):
            return None, "not sent: an earlier identical send may already have gone out (" + (e.get("what") or
                                                                                              short_tool(tool)) + ")"
        led.resolve(k, False, "user: send again")
    led.before(tool, inp, kind, run=os.getpid(), via=via)
    return k, None


def voice_end(k: str | None, ok: bool | None, note: str = "", led: Ledger | None = None):
    """After a voice-turn send: ok True (went out), False (nothing went out), None (pressed Send, unconfirmed)."""
    if not k:
        return
    led = led if led is not None else voice_ledger()
    if led is None:
        return
    if ok is None:
        led._append(led.path, {"phase": "unknown", "key": k, "why": str(note or "sent but not confirmed")[:200]})
    else:
        led.after(k, ok, note)


# ---------------------------------------------------------------------------------------------- quotes
_WORD = re.compile(r"[\w@.+-]{2,}", re.U)
_STOP = {"the", "and", "for", "to", "a", "an", "of", "in", "on", "it", "is", "be", "me", "my", "please", "with",
         "this", "that", "can", "you", "could", "would", "will", "from", "at", "as", "by", "or"}
_ASK_VERBS = {"send": r"send|text|message|email|mail|reply|tell|forward|whatsapp|dm|ارسل|أرسل|ابعث",
              "pay": r"pay|buy|order|book|purchase|checkout|ادفع|اشتر",
              "delete": r"delete|remove|trash|clear|erase|clean|احذف|امسح",
              "post": r"post|publish|create|add|update|write|put|fill",
              "upload": r"upload|share|attach|push|put"}


def _words(text) -> set:
    return {w.lower().strip(".") for w in _WORD.findall(str(text or ""))} - _STOP


def quote_for(tool: str, inp, kind: str, words) -> tuple[str, str, float]:
    """(quote <= 300 chars, source, score) of the user's own line that best asks for this action, or ("", "", 0).
    words: [(source, text)] in order (e.g. ("task", ...), ("note", ...)). Score = the action verb is there (0.5) +
    shared target words (to, chat, subject, text...) up to 0.5."""
    inp = inp if isinstance(inp, dict) else {}
    target = _words(" ".join(str(v) for k, v in inp.items() if k in ("to", "chat", "recipient", "contact", "channel",
                                                                     "subject", "title", "path", "file", "text",
                                                                     "message", "body", "amount", "command")))
    verb = re.compile(r"(?i)\b(" + _ASK_VERBS.get(kind, _ASK_VERBS["post"]) + r")")
    best = ("", "", 0.0)
    for src, text in words or []:
        for ln in re.split(r"(?<=[.!?\n])\s+", str(text or "")):
            ln = ln.strip()
            if not ln:
                continue
            s = 0.5 if verb.search(ln) else 0.0
            if target:
                s += 0.5 * min(1.0, len(_words(ln) & target) / max(1, min(3, len(target))))
            if s > best[2]:
                best = (ln[:QUOTE_MAX], src, s)
    return best if best[2] >= 0.5 else ("", "", best[2])
