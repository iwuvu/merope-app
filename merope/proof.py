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
# Modified from Nod: the task's required doneWhen (src/server/tasks.ts start/finish) and the prompt rules in
# src/runtime/prompt.ts (NOD_RULES below quotes three of its sentences verbatim: "Assistant claims are not proof.",
# "Claiming work is done needs a successful tool result and something they can open; never invent a link.",
# "Never repeat an uncertain or interrupted action; check its result first."). Merope changes: Nod trusts the
# model's own done-check; here a LOCAL verifier checks the claimed evidence (files exist, with size and hash; the
# side-effect ledger; the summary contradicting itself) and the job is Done only when the proof matches.
""""Done when" + proof: a job is Done only with evidence that matches its success criterion.

criterion(task, kind) -> {"text", "kind"}: written at the start from the brief, shown on the job card; the sister
writes her own DONE_WHEN line first and it replaces this one (jobs.py).
proof kinds: file (a file in output/), send / post / pay / delete / upload (an outside action with a receipt),
change (Merope's own task: a file changed, a command's exit code, or the screen), answer (the answer itself,
quoted, ideally with links).

verify(...) -> Verdict(ok, reason, evidence): the sister's "done" is not trusted.
  1. Her own words contradict it ("not sent", "couldn't", "failed", EVIDENCE: none)    -> Needs a look
  2. An outside action whose outcome is unknown (the ledger)                            -> Needs a look
  3. A claimed file that doesn't exist, a non-zero exit code                            -> Needs a look
  4. No evidence of the criterion's kind                                               -> Needs a look
  5. Otherwise Done, with the evidence kept on the job (files: path, size, sha256).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

# Nod src/runtime/prompt.ts (three sentences verbatim, Apache-2.0).
NOD_RULES = ("Assistant claims are not proof. Claiming work is done needs a successful tool result and something "
             "they can open; never invent a link. Never repeat an uncertain or interrupted action; check its result "
             "first.")

DONE_WHEN_RULE = ("- First, before any tool, write one line: DONE_WHEN: <what will prove this is finished: a file in "
                  "output/, a sent message with its receipt, a link, a command's exit code, or the answer itself>.")
EVIDENCE_RULE = ("EVIDENCE: the proof that DONE_WHEN is met, one line each: file: <path> | sent: <to whom, and the "
                 "receipt or what the screen showed> | url: <link> | exit: <command> -> <code> | quote: \"<output "
                 "line>\". Write EVIDENCE: none if you couldn't prove it, and say why in SUMMARY. Merope checks it: "
                 "your word is not proof.")

LABEL = "Needs a look"
MAX_FILES = 20
HASH_MAX = 64 * 1024 * 1024          # bigger files get size only

ACTION_KINDS = ("send", "post", "pay", "delete", "upload")
_KIND_RX = (
    ("pay", r"\b(pay|buy|order|book|purchase|checkout|subscribe)\b"),
    ("delete", r"\b(delete|remove|trash|erase|clean ?up|uninstall)\b"),
    ("upload", r"\b(upload|share (?:it|the file)|attach|push to)\b"),
    ("send", r"\b(send|email|e-mail|message|text (?:him|her|them|my|to)|reply|whatsapp|telegram|dm|forward)\b"),
    ("post", r"\b(post|publish|tweet|fill (?:in|out)|update the (?:sheet|doc|calendar)|add (?:it )?to (?:my )?"
             r"(?:calendar|sheet)|schedule (?:a|the) (?:meeting|event))\b"),
    ("file", r"\b(save|write|create|make|draft|export|convert|download|generate|produce|turn)\b.{0,40}\b(file|doc|"
             r"docx|pdf|csv|xlsx|spreadsheet|report|summary|page|image|png|jpg|markdown|md|txt|folder|presentation|"
             r"slides|deck)\b"),
)
TEXT = {"file": "a file in output/ that exists (name, size and hash checked)",
        "send": "the message went out, with a receipt (a sent id, or what the screen showed)",
        "post": "it was posted or changed in the app, with a receipt or a link",
        "pay": "the payment went through, with a confirmation number",
        "delete": "the thing is gone, checked afterwards",
        "upload": "the file is uploaded, with a link or receipt",
        "change": "the change is made and checked: the file changed, a command's exit code, or the screen",
        "answer": "the answer is given, with its sources (links or quoted lines)"}

# what a sister says when it did NOT work (her own summary contradicting a "done")
_FAIL = re.compile(
    r"(?i)\b(?:(?:was|were|is|has|have|had|did|does|could|can|would)\s*n[o']?t\s+(?:been\s+|be\s+)?(?:able\s+to\s+)?"
    r"(?:send|sent|post|posted|save|saved|deliver|delivered|upload|uploaded|create|created|finish|finished|complete|"
    r"completed|done|do|find|found|open|opened|access|reach|load|loaded|log ?in|sign ?in|click|press|submit|submitted|"
    r"pay|paid|book|booked|delete|deleted|update|updated|write|written|work|worked|go through|went through|"
    r"verify|verified|confirm|confirmed|see|seen)"
    r"|(?:couldn'?t|could not|cannot|can'?t|unable to|failed to|wasn'?t able to|weren'?t able to|not able to|"
    r"did not manage|didn'?t manage)\b"
    r"|\bnot (?:sent|posted|saved|delivered|uploaded|created|finished|completed|done|paid|booked|deleted|updated|"
    r"submitted|verified|confirmed)\b"
    r"|\b(?:(?<!0 )failed|errored|timed out|gave up|was blocked|got blocked|permission denied|access denied)\b"
    r"|\bno (?:luck|access|permission)\b)")
# an action the summary claims happened (needs proof beyond words)
_CLAIM = re.compile(r"(?i)\b(updated|sent|saved|created|posted|published|deleted|removed|wrote|written|changed|fixed|"
                    r"installed|booked|paid|uploaded|filled|added|moved|renamed|emailed|messaged|replied|submitted|"
                    r"ordered|scheduled|edited|configured|restarted|downloaded|exported|converted)\b")
_EXIT = re.compile(r"(?i)\b(?:exit(?:\s*code)?|returned|rc)\s*[:=]?\s*(-?\d+)\b|->\s*(-?\d+)\s*$")
_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|~[\\/]|/|\.{0,2}[\\/])?(?:[\w .()\-]+[\\/])*[\w.()\-]+\.[A-Za-z0-9]{1,6}\b")


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    evidence: list = field(default_factory=list)     # [{type, ...}]
    kind: str = "answer"

    def lines(self) -> str:
        return "\n".join(item_line(e) for e in self.evidence)


def item_line(e: dict) -> str:
    t = e.get("type")
    if t == "file":
        return (f"file: {e['path']} ({e.get('size', '?')} bytes"
                + (f", sha256 {e['sha256'][:12]}" if e.get("sha256") else "") + ")")
    if t == "effect":
        return f"{e.get('kind', 'action')}: {e.get('what', '')} (Merope's ledger: went out)"
    if t == "exit":
        return f"exit: {e.get('text', '')}"
    return f"{t}: {e.get('text', '')}"[:300]


# ---------------------------------------------------------------------------------------------- the criterion
def criterion(task: str, kind: str = "job") -> dict:
    """The success criterion from the brief (before the sister writes her own)."""
    t = " ".join(str(task or "").split())
    pk = None
    for k, rx in _KIND_RX:
        if re.search(rx, t, re.I):
            pk = k
            break
    if pk is None:
        pk = "change" if kind == "task" else "answer"
    elif kind == "task" and pk == "file":
        pk = "change"
    return {"text": TEXT[pk], "kind": pk}


def kind_of(text: str, default: str = "answer") -> str:
    """The proof kind a sister's own DONE_WHEN line asks for."""
    t = str(text or "").lower()
    if re.search(r"\b(exit code|exit|command|test|passes|passed|restarted|reload)", t):
        return "change"
    for k, rx in _KIND_RX:
        if re.search(rx, t, re.I):
            return k
    if re.search(r"\b(file|output[\\/]|\.docx|\.pdf|\.csv|\.md|\.txt|saved)\b", t):
        return "file"
    if re.search(r"\b(answer|summary|list|links?|found|report back)\b", t):
        return "answer"
    return default


# ---------------------------------------------------------------------------------------------- evidence
def file_item(p: Path, shown: str | None = None) -> dict:
    st = p.stat()
    e = {"type": "file", "path": shown or str(p), "size": st.st_size}
    if st.st_size <= HASH_MAX:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        e["sha256"] = h.hexdigest()
    return e


def output_files(folder) -> list[dict]:
    out = []
    root = Path(folder) / "output"
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.name.startswith("."):
            try:
                out.append(file_item(p, str(p.relative_to(folder)).replace("\\", "/")))
            except OSError:
                continue
            if len(out) >= MAX_FILES:
                break
    return out


def _resolve(raw: str, folder: Path, roots=()) -> Path | None:
    s = raw.strip().strip("`'\"<>").rstrip(".,;")
    if not s:
        return None
    s = s.replace("~", str(Path.home()), 1) if s.startswith("~") else s
    p = Path(s)
    cands = [p] if p.is_absolute() else [folder / p, folder / "output" / p, *(Path(r) / p for r in roots)]
    for c in cands:
        try:
            if c.is_file():
                return c
        except OSError:
            continue
    return None


def parse_evidence(text: str, folder, roots=()) -> tuple[list[dict], list[str]]:
    """EVIDENCE lines -> (items, problems). A file line is checked on disk; an exit code must be 0."""
    items, problems = [], []
    folder = Path(folder)
    for ln in str(text or "").splitlines():
        ln = ln.strip().lstrip("-*• ").strip()
        if not ln or ln.lower().strip(".") in ("none", "n/a", "-"):
            continue
        head, _, rest = ln.partition(":")
        h = head.strip().lower()
        val = rest.strip() if rest else ln
        if h in ("file", "files", "saved", "path", "changed", "file changed", "files changed"):
            for raw in re.split(r"[,;]\s*", val):
                m = _PATH.search(raw)
                if not m:
                    continue
                p = _resolve(m.group(0), folder, roots)
                if p is None:
                    problems.append(f"the file she named isn't there: {m.group(0).strip()[:80]}")
                else:
                    try:
                        items.append(file_item(p, m.group(0).strip()))
                    except OSError:
                        problems.append(f"couldn't read {m.group(0).strip()[:80]}")
            continue
        m = _EXIT.search(ln)
        if h in ("exit", "command", "commands", "test", "tests", "ran") or m:
            code = next((g for g in (m.groups() if m else ()) if g is not None), None)
            if code is not None and int(code) != 0:
                problems.append(f"a command ended with exit code {code}: {ln[:100]}")
            elif code is not None or re.search(r"(?i)\b(passed|ok|success)\b", ln):
                items.append({"type": "exit", "text": ln[:200]})
            else:
                items.append({"type": "quote", "text": ln[:200]})
            continue
        if h in ("url", "link", "links"):
            for u in _URL.findall(val):
                items.append({"type": "url", "text": u[:300]})
            continue
        if h in ("sent", "receipt", "posted", "paid", "uploaded", "deleted", "confirmation", "message id", "id"):
            items.append({"type": "receipt", "text": ln[:200]})
            continue
        if h in ("screen", "seen", "saw", "screenshot", "on screen"):
            items.append({"type": "screen", "text": ln[:200]})
            continue
        if h in ("quote", "output", "result", "answer"):
            items.append({"type": "quote", "text": val[:200]})
            continue
        for u in _URL.findall(ln):
            items.append({"type": "url", "text": u[:300]})
        if not _URL.search(ln):
            items.append({"type": "quote", "text": ln[:200]})
    return items, problems


def contradiction(*texts) -> str:
    """The first phrase in her own words that says it didn't work, or ""."""
    for t in texts:
        m = _FAIL.search(str(t or ""))
        if m:
            s = str(t)
            a = max(0, s.rfind(".", 0, m.start()) + 1)
            b = s.find(".", m.end())
            return " ".join(s[a:b if b > 0 else len(s)].split())[:160]
    return ""


# the verbs of each proof kind: a failure phrase counts only when its sentence is about the job's own goal
GOAL_WORDS = {
    "send": r"send|sent|message|deliver|email|e-mail|mail|text|reply|replied|forward|dm",
    "post": r"post|posted|publish|update|updated|create|created|add|added|fill|filled|schedule|save|saved|write|"
            r"wrote|written|submit",
    "pay": r"pay|paid|payment|buy|bought|order|ordered|book|booked|purchase|checkout|charge",
    "delete": r"delete|deleted|remove|removed|trash|erase|uninstall|clean",
    "upload": r"upload|uploaded|share|shared|attach|attached|push|pushed",
    "file": r"save|saved|write|wrote|written|create|created|file|export|exported|convert|converted|download|"
            r"generate|generated|output",
    "change": r"change|changed|apply|applied|edit|edited|restart|restarted|reload|reloaded|install|installed|fix|"
              r"fixed|update|updated|set|config|save|saved|test|tests|build|run",
}
_STATUS = re.compile(r"(?im)^\s*(?:[*_#>\-]+\s*)?(?:\*\*)?(?:status|result|outcome|final status)(?:\*\*)?\s*:\s*(.+)$")
_STOPW = {"the", "a", "an", "to", "of", "in", "on", "and", "or", "is", "are", "be", "with", "for", "it", "its",
          "that", "this", "file", "output", "exists", "done", "when", "has", "have", "was", "been", "user", "out",
          "went", "what", "showed", "checked", "afterwards", "thing", "gone", "made", "them", "name", "size", "hash",
          "there", "one", "all", "any", "new", "from", "his", "her", "their"}


def _sentences(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?;])\s+|\n+", str(text or "")) if x.strip()]


def goal_failed(summary: str, answer: str = "", *, kind: str = "answer", done_when: str = "",
                status: str = "") -> str:
    """The phrase saying the JOB'S GOAL failed, or "". A negative sentence about something else ("I couldn't find
    a cheaper flight" in a research answer) is a result, not a failure. Counts only:
      - a failure phrase in a final status line (STATUS: / RESULT: / OUTCOME:), or
      - a failure phrase in a sentence about the done-when action: one of the proof kind's verbs, or a word of
        the done-when text itself (an answer job has no action, so only its status line can fail it)."""
    for ln in _STATUS.findall(str(status or "")):
        if _FAIL.search(ln):
            return " ".join(ln.split())[:160]
    if kind == "answer":         # an answer job does no action: only its status line can say it failed
        return ""
    verbs = GOAL_WORDS.get(kind)
    words = {w for w in re.findall(r"[a-z][a-z0-9'-]{2,}", str(done_when or "").lower()) if w not in _STOPW}
    if not verbs and not words:
        return ""
    goal = re.compile(r"(?i)\b(" + "|".join(filter(None, [verbs] + [re.escape(w) for w in sorted(words)])) + r")")
    texts = [summary, answer]
    for t in texts:
        for sent in _sentences(t):
            m = _FAIL.search(sent)
            if not m:
                continue
            if goal.search(sent):
                return " ".join(sent.split())[:160]
    return ""


# ---------------------------------------------------------------------------------------------- the verdict
def verify(fin: dict, folder, *, done_when: dict | None = None, ledger=None, roots=(), task: str = "",
           job_kind: str = "job") -> Verdict:
    """fin: jobs_core.parse_final's dict. ledger: effects.Ledger of the job (or None)."""
    dw = done_when or criterion(task, job_kind)
    pk = dw.get("kind") or "answer"
    summary, answer, body = fin.get("summary") or "", fin.get("answer") or "", fin.get("body") or ""
    raw_ev = fin.get("evidence") or ""
    said_none = bool(fin.get("evidence_none"))
    items, problems = parse_evidence(raw_ev, folder, roots)
    effects_done, effects_unknown = [], []
    if ledger is not None:
        try:
            st = list(ledger.state().values())
        except Exception:  # noqa: BLE001
            st = []
        effects_done = [e for e in st if e["status"] == "done"]
        effects_unknown = [e for e in st if e["status"] in ("unknown", "running")]
    items += [{"type": "effect", "kind": e.get("kind"), "what": e.get("what", "")} for e in effects_done]
    shown = {e.get("path", "").replace("\\", "/") for e in items if e["type"] == "file"}
    for f in output_files(folder):
        if f["path"] not in shown:
            items.append(f)
    v = Verdict(ok=False, evidence=items, kind=pk)
    bad = goal_failed(summary, answer, kind=pk, done_when=dw.get("text") or "", status=body)
    if bad:
        v.reason = f"Her own summary says it didn't work: \"{bad}\""
        return v
    if effects_unknown:
        v.reason = (f"An outside action may or may not have happened ({effects_unknown[0]['what']}): "
                    "check before anything is done again")
        return v
    if problems:
        v.reason = problems[0][0].upper() + problems[0][1:]
        return v
    if said_none and not effects_done:
        v.reason = "She said she couldn't prove it (EVIDENCE: none)"
        return v
    types = {e["type"] for e in items}
    files = [e for e in items if e["type"] == "file"]
    if pk == "file":
        ok = bool(files)
        why = "no file was saved in output/"
    elif pk in ACTION_KINDS:
        ok = any(e["type"] == "effect" and (e.get("kind") == pk or pk in ("post", "upload")) for e in items) or \
            bool(types & {"receipt", "screen", "url"}) or any(e["type"] == "effect" for e in items)
        why = f"there's no receipt that it {'went out' if pk == 'send' else 'happened'}"
    elif pk == "change":
        ok = bool(types & {"file", "exit", "screen", "quote", "receipt", "url", "effect"})
        why = "nothing shows the change was made and checked"
    else:      # answer
        claims = _CLAIM.search(summary)
        if claims and not (types - {"quote"}):
            ok = False
            why = f"she says she {claims.group(1)} something, but there's no proof of it"
        else:
            text = answer or body or summary
            ok = bool(items) or len(text.strip()) >= 12
            if ok and not items:
                v.evidence.append({"type": "quote", "text": " ".join(text.split())[:200]})
            why = "there's no answer"
    if not ok:
        v.reason = f"Done when: {dw.get('text') or TEXT.get(pk, '')}; but {why}"
        return v
    v.ok = True
    return v
