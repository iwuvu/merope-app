"""Merope's own Google connector: Gmail, Google Calendar, Drive, Docs and Sheets as MCP tools (stdio).

    python -m merope.mcp_google [--services gmail,calendar,drive,docs,sheets]

The sign-in is the user's own: Merope ran the Google OAuth sign-in with the user's own Google Cloud client
(Integrations > Google) and keeps the refresh token in its encrypted store (secrets.bin, DPAPI). This server reads
it from there, renews the access token itself, and calls Google's REST APIs directly. Nothing here depends on which
Claude account runs the job.

Sending is a separate step (gmail_send_draft) so jobs draft first, like every Merope job.

Docs and Sheets (Google Docs API v1, Sheets API v4): docs_create / docs_read / docs_append / docs_replace_text and
sheets_read / sheets_append / sheets_update / sheets_create. Markdown becomes real Docs formatting (md_requests:
# headings, - and 1. lists with nesting, **bold**, *italic*). Every Docs/Sheets WRITE needs a one-use permit
(merope/permits.py) for exactly that tool and those arguments: Merope issues it when the user approves the call
(the live approval card for sister jobs, live_approval.Broker.decide; the use_api card for spoken turns,
capabilities.Capabilities.use). No permit, a changed text, or a second use of the same approval = nothing written.

Older sign-ins lack the documents/spreadsheets scopes: the tools say "sign in again" instead of failing on a 403,
and Integrations shows the Google row as "Sign in again for Docs & Sheets" (integrations.IntegrationManager.status).

Discovery (CLAUDE.md §1, Dec 2026): the free servers in the local registry index (xing5/mcp-google-sheets,
henilcalagiya/google-sheets-mcp, the Docs ones) each need their own OAuth client file and token store and a uvx/npx
runtime. Two plain REST APIs on the sign-in Merope already holds are the smaller, deterministic route (Tier 1).
"""
import argparse
import base64
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.mcp_stdio import Server, ToolError  # noqa: E402

IID = "google"
DOCS_SCOPE = "https://www.googleapis.com/auth/documents"
SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
SCOPES = ["openid", "email", "https://www.googleapis.com/auth/gmail.modify",
          "https://www.googleapis.com/auth/gmail.compose", "https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/drive.readonly", DOCS_SCOPE, SHEETS_SCOPE]
SERVICES = ("gmail", "calendar", "drive", "docs", "sheets")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CAL = "https://www.googleapis.com/calendar/v3"
DRIVE = "https://www.googleapis.com/drive/v3"
DOCS = "https://docs.googleapis.com/v1/documents"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
MAX_TEXT = 12000
MAX_ROWS_READ = 500
MAX_CELLS_WRITE = 20000
# Docs/Sheets tools that change something: each call needs a one-use permit (merope/permits.py) for exactly its
# arguments, under the permit name "google.<tool>" (permit_name).
WRITE_TOOLS = ("docs_create", "docs_append", "docs_replace_text", "sheets_append", "sheets_update", "sheets_create")
RECONSENT = ("Google Docs and Sheets need one more permission from your Google account. Open Merope > Settings > "
             "Connections > Integrations, press \"Sign in again\" on Google and allow Docs and Sheets. (If Google "
             "says the API is off: enable the Google Docs API and Google Sheets API in your Google Cloud project.)")
NO_PERMIT = ("Nothing was written: changing a Google doc or sheet needs the user's OK for exactly this content, and "
             "there is none (or it was used already). Ask for it again; the user sees the exact content and approves "
             "it once.")
ALREADY = "Nothing was written: exactly this change was made a few minutes ago. Ask the user before doing it again."


def permit_name(tool: str) -> str:
    return f"{IID}.{tool}"


def gated(tool_name: str) -> str | None:
    """A tool name ("mcp__google__docs_append", "google.docs_append" or "docs_append") -> the short name when that
    call needs a permit, else None."""
    t = str(tool_name or "")
    for pre in (f"mcp__{IID}__", f"{IID}."):
        if t.startswith(pre):
            t = t[len(pre):]
            break
    else:
        if "__" in t or "." in t:
            return None
    return t if t in WRITE_TOOLS else None


def issue_permit(tool_name: str, arguments: dict) -> bool:
    """The user approved exactly this call: one permit for it. False when the tool needs none."""
    t = gated(tool_name)
    if not t:
        return False
    from merope import permits
    permits.issue(permit_name(t), dict(arguments or {}))
    return True


def ask_rules() -> list[str]:
    """Claude Code "ask" rules for the gated tools: a sister job always asks (live approval), whatever its mode, so
    the approval can issue the permit."""
    return [f"mcp__{IID}__{t}" for t in WRITE_TOOLS]


# ---------------------------------------------------------------------------------------------- auth
class Creds:
    """Access token from Merope's store, renewed with the refresh token when it is about to expire."""

    def __init__(self, store=None, http=None):
        if store is None:
            from merope.integrations import SecretsStore
            store = SecretsStore()
        self.store = store
        self.http = http or _http

    def token(self) -> str:
        from merope.integrations import meta_key, token_key
        raw = self.store.get(meta_key(IID))
        if not raw:
            raise ToolError("Google isn't connected. Connect it in Merope > Settings > Integrations > Google.")
        meta = json.loads(raw)
        tok = self.store.get(token_key(IID))
        if tok and meta.get("expires_at", 0) - time.time() > 120:
            return tok
        if not meta.get("refresh_token"):
            raise ToolError("The Google sign-in expired. Sign in again in Merope > Integrations > Google.")
        form = {"grant_type": "refresh_token", "refresh_token": meta["refresh_token"],
                "client_id": meta.get("client_id", ""), "client_secret": meta.get("client_secret", "")}
        status, body = self.http("POST", meta.get("token_endpoint") or TOKEN_URL,
                                 urllib.parse.urlencode(form).encode(),
                                 {"Content-Type": "application/x-www-form-urlencoded"})
        j = json.loads(body or b"{}")
        if status != 200 or not j.get("access_token"):
            raise ToolError("Google refused to renew the sign-in (" + str(j.get("error_description") or j.get("error")
                            or status) + "). Sign in again in Merope > Integrations > Google.")
        meta["expires_at"] = time.time() + float(j.get("expires_in") or 3600)
        if j.get("scope"):
            meta["scope"] = j["scope"]
        if j.get("refresh_token"):
            meta["refresh_token"] = j["refresh_token"]
        self.store.set(token_key(IID), j["access_token"])
        self.store.set(meta_key(IID), json.dumps(meta))
        return j["access_token"]

    def granted(self) -> set | None:
        """The scopes the sign-in granted, or None when the record doesn't say (then Google's answer decides)."""
        from merope.integrations import meta_key
        try:
            meta = json.loads(self.store.get(meta_key(IID)) or "{}")
        except ValueError:
            return None
        sc = str(meta.get("scope") or "").split()
        return set(sc) if sc else None


def _http(method, url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class Google:
    def __init__(self, creds: Creds | None = None, http=None):
        self.creds = creds or Creds()
        self.http = http or _http
        self.writes = 0          # successful non-GET calls (a write that failed before any gets its permit back)

    def need(self, scope: str):
        """Fail early, with the way out, when the sign-in predates the Docs/Sheets scopes."""
        granted = self.creds.granted() if hasattr(self.creds, "granted") else None
        if granted is not None and scope not in granted:
            raise ToolError(RECONSENT)

    def call(self, method, url, params=None, body=None, raw=False):
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        headers = {"Authorization": "Bearer " + self.creds.token()}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        status, out = self.http(method, url, data, headers)
        if status >= 400:
            try:
                msg = json.loads(out).get("error", {}).get("message")
            except Exception:  # noqa: BLE001
                msg = out[:200].decode("utf-8", "replace") if isinstance(out, bytes) else str(out)[:200]
            low = str(msg or "").lower()
            if status in (401, 403) and ("scope" in low or "insufficient" in low):
                raise ToolError(RECONSENT)
            if status == 403 and ("docs.googleapis" in low or "sheets.googleapis" in low) and \
                    ("has not been used" in low or "is disabled" in low):
                raise ToolError(RECONSENT)
            raise ToolError(f"Google said {status}: {msg}")
        if method != "GET":
            self.writes += 1
        if raw:
            return out
        return json.loads(out or b"{}")


# ---------------------------------------------------------------------------------------------- helpers
def _b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _headers(msg):
    return {h["name"].lower(): h["value"] for h in (msg.get("payload") or {}).get("headers", [])}


def html_to_text(h):
    h = re.sub(r"(?is)<(script|style).*?</\1>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", h)
    h = re.sub(r"<[^>]+>", " ", h)
    h = html.unescape(h)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", h)).strip()


def body_text(payload) -> str:
    """The plain text of a Gmail message payload (text/plain preferred, else the html stripped)."""
    plain, rich = [], []

    def walk(p):
        mt = p.get("mimeType", "")
        data = (p.get("body") or {}).get("data")
        if data and mt == "text/plain":
            plain.append(_b64d(data).decode("utf-8", "replace"))
        elif data and mt == "text/html":
            rich.append(html_to_text(_b64d(data).decode("utf-8", "replace")))
        for c in p.get("parts") or []:
            walk(c)
    walk(payload or {})
    return ("\n".join(plain) or "\n".join(rich)).strip()


def _short(msg):
    h = _headers(msg)
    return {"id": msg["id"], "thread": msg.get("threadId"), "from": h.get("from", ""), "to": h.get("to", ""),
            "subject": h.get("subject", ""), "date": h.get("date", ""), "snippet": html.unescape(msg.get("snippet", "")),
            "unread": "UNREAD" in (msg.get("labelIds") or [])}


# ---------------------------------------------------------------------------------------------- server
def build(services=SERVICES, g: Google | None = None) -> Server:
    g = g or Google()
    s = Server("merope-google", "0.1", instructions=(
        "The user's own Google account (Gmail, Calendar, Drive, Docs, Sheets). Draft emails with gmail_create_draft "
        "and only send with gmail_send_draft when the user clearly asked to send. Docs and Sheets writes show the "
        "user the exact content first and run once per OK; write the final content in one call."))

    if "gmail" in services:
        @s.tool("gmail_search", "Search the user's Gmail with Gmail search syntax (e.g. 'is:unread newer_than:2d', "
                "'from:alice subject:invoice'). Returns newest first: id, from, subject, date, snippet, unread.",
                {"query": {"type": "string"}, "max": {"type": "integer", "default": 10}})
        def gmail_search(query="", max=10):  # noqa: A002
            r = g.call("GET", f"{GMAIL}/messages", {"q": query, "maxResults": min(int(max or 10), 50)})
            out = []
            for m in r.get("messages", []):
                full = g.call("GET", f"{GMAIL}/messages/{m['id']}",
                              {"format": "metadata", "metadataHeaders": ["From", "To", "Subject", "Date"]})
                out.append(_short(full))
            return out or "No messages match."

        @s.tool("gmail_read", "Read one email (by id from gmail_search): headers and plain text body.",
                {"id": {"type": "string"}}, required=["id"])
        def gmail_read(id):  # noqa: A002
            m = g.call("GET", f"{GMAIL}/messages/{id}", {"format": "full"})
            out = _short(m)
            out["body"] = body_text(m.get("payload"))[:MAX_TEXT]
            return out

        @s.tool("gmail_create_draft", "Write a draft email (not sent). reply_to: a message id to reply in its thread.",
                {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"},
                 "cc": {"type": "string"}, "reply_to": {"type": "string"}}, required=["body"], read_only=False)
        def gmail_create_draft(body, to="", subject="", cc="", reply_to=""):
            msg = EmailMessage()
            thread = None
            if reply_to:
                orig = g.call("GET", f"{GMAIL}/messages/{reply_to}",
                              {"format": "metadata", "metadataHeaders": ["From", "Subject", "Message-ID", "References"]})
                h = _headers(orig)
                thread = orig.get("threadId")
                to = to or h.get("from", "")
                subject = subject or ("Re: " + h.get("subject", "") if not h.get("subject", "").lower().startswith("re:")
                                      else h.get("subject", ""))
                if h.get("message-id"):
                    msg["In-Reply-To"] = h["message-id"]
                    msg["References"] = (h.get("references", "") + " " + h["message-id"]).strip()
            if not to:
                raise ToolError("Who is it to? Give 'to' or 'reply_to'.")
            msg["To"], msg["Subject"] = to, subject
            if cc:
                msg["Cc"] = cc
            msg.set_content(body)
            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
            d = g.call("POST", f"{GMAIL}/drafts", body={"message": {"raw": raw, **({"threadId": thread} if thread else {})}})
            return {"draft_id": d.get("id"), "to": to, "subject": subject,
                    "note": "Saved as a draft in Gmail. Send it with gmail_send_draft only if the user asked to send."}

        @s.tool("gmail_send_draft", "Send a draft made with gmail_create_draft. Only when the user clearly asked to send.",
                {"draft_id": {"type": "string"}}, required=["draft_id"], read_only=False)
        def gmail_send_draft(draft_id):
            r = g.call("POST", f"{GMAIL}/drafts/send", body={"id": draft_id})
            return {"sent": True, "id": r.get("id")}

        @s.tool("gmail_mark_read", "Mark emails read (or unread with unread=true).",
                {"ids": {"type": "array", "items": {"type": "string"}}, "unread": {"type": "boolean"}},
                required=["ids"], read_only=False)
        def gmail_mark_read(ids, unread=False):
            body = {"ids": list(ids)[:100], ("addLabelIds" if unread else "removeLabelIds"): ["UNREAD"]}
            g.call("POST", f"{GMAIL}/messages/batchModify", body=body)
            return {"ok": True, "count": len(body["ids"])}

    if "calendar" in services:
        @s.tool("calendar_events", "The user's upcoming Google Calendar events (primary calendar).",
                {"days": {"type": "integer", "default": 7}, "query": {"type": "string"}})
        def calendar_events(days=7, query=""):
            now = time.time()
            p = {"timeMin": _rfc3339(now), "timeMax": _rfc3339(now + 86400 * max(1, min(int(days or 7), 90))),
                 "singleEvents": "true", "orderBy": "startTime", "maxResults": 50}
            if query:
                p["q"] = query
            r = g.call("GET", f"{CAL}/calendars/primary/events", p)
            return [{"id": e.get("id"), "title": e.get("summary", ""),
                     "start": (e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date"),
                     "end": (e.get("end") or {}).get("dateTime") or (e.get("end") or {}).get("date"),
                     "where": e.get("location", ""), "meet": e.get("hangoutLink", ""),
                     "attendees": [a.get("email") for a in e.get("attendees", [])][:10]}
                    for e in r.get("items", [])] or "Nothing on the calendar in that time."

        @s.tool("calendar_create", "Add an event to the user's Google Calendar. start/end: ISO 8601 with time zone "
                "(e.g. 2026-12-01T15:00:00+04:00), or a date (2026-12-01) for an all-day event.",
                {"title": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"},
                 "description": {"type": "string"}, "location": {"type": "string"},
                 "attendees": {"type": "array", "items": {"type": "string"}}},
                required=["title", "start", "end"], read_only=False)
        def calendar_create(title, start, end, description="", location="", attendees=()):
            def when(v):
                return {"date": v} if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else {"dateTime": v}
            body = {"summary": title, "start": when(start), "end": when(end), "description": description,
                    "location": location, "attendees": [{"email": a} for a in attendees or []]}
            e = g.call("POST", f"{CAL}/calendars/primary/events", body=body)
            return {"created": True, "id": e.get("id"), "link": e.get("htmlLink")}

    if "drive" in services:
        @s.tool("drive_search", "Find files in the user's Google Drive by words in their name or content.",
                {"query": {"type": "string"}, "max": {"type": "integer", "default": 10}}, required=["query"])
        def drive_search(query, max=10):  # noqa: A002
            q = query.replace("\\", "\\\\").replace("'", "\\'")
            r = g.call("GET", f"{DRIVE}/files", {"q": f"(name contains '{q}' or fullText contains '{q}') and trashed=false",
                                                 "pageSize": min(int(max or 10), 30), "orderBy": "modifiedTime desc",
                                                 "fields": "files(id,name,mimeType,modifiedTime,webViewLink)"})
            return r.get("files") or "No files match."

        @s.tool("drive_read", "Read a Drive file's text (Google Docs as text, Sheets as CSV, text files as is).",
                {"id": {"type": "string"}}, required=["id"])
        def drive_read(id):  # noqa: A002
            meta = g.call("GET", f"{DRIVE}/files/{id}", {"fields": "id,name,mimeType,size"})
            mt = meta.get("mimeType", "")
            if mt == "application/vnd.google-apps.document":
                raw = g.call("GET", f"{DRIVE}/files/{id}/export", {"mimeType": "text/plain"}, raw=True)
            elif mt == "application/vnd.google-apps.spreadsheet":
                raw = g.call("GET", f"{DRIVE}/files/{id}/export", {"mimeType": "text/csv"}, raw=True)
            elif mt == "application/vnd.google-apps.presentation":
                raw = g.call("GET", f"{DRIVE}/files/{id}/export", {"mimeType": "text/plain"}, raw=True)
            elif mt.startswith("text/") or mt in ("application/json", "application/xml"):
                raw = g.call("GET", f"{DRIVE}/files/{id}", {"alt": "media"}, raw=True)
            else:
                raise ToolError(f"{meta.get('name')} is a {mt} file; only Docs, Sheets, Slides and text can be read.")
            return {"name": meta.get("name"), "text": raw.decode("utf-8", "replace")[:MAX_TEXT]}

    if "docs" in services:
        def doc_url(did):
            return f"https://docs.google.com/document/d/{did}/edit"

        def docs_create(title, markdown=""):
            g.need(DOCS_SCOPE)
            title = str(title or "").strip() or "Untitled document"
            d = g.call("POST", DOCS, body={"title": title})
            did = d.get("documentId")
            if not did:
                raise ToolError("Google made no document (no id came back).")
            if str(markdown or "").strip():
                reqs, _ = md_requests(markdown, 1)
                g.call("POST", f"{DOCS}/{did}:batchUpdate", body={"requests": reqs})
            return {"created": True, "id": did, "title": title, "url": doc_url(did)}

        def docs_append(id, markdown):  # noqa: A002
            g.need(DOCS_SCOPE)
            did = doc_id(id)
            if not str(markdown or "").strip():
                raise ToolError("Nothing to add: markdown is empty.")
            d = g.call("GET", f"{DOCS}/{did}", {"fields": "body.content(endIndex)"})
            content = (d.get("body") or {}).get("content") or []
            end = int((content[-1] if content else {}).get("endIndex") or 2)
            reqs, _ = md_requests(markdown, max(1, end - 1), lead_newline=end > 2)
            g.call("POST", f"{DOCS}/{did}:batchUpdate", body={"requests": reqs})
            return {"appended": True, "id": did, "url": doc_url(did)}

        def docs_replace_text(id, find, replace):  # noqa: A002
            g.need(DOCS_SCOPE)
            did = doc_id(id)
            if not str(find or ""):
                raise ToolError("Say what to find.")
            r = g.call("POST", f"{DOCS}/{did}:batchUpdate", body={"requests": [{"replaceAllText": {
                "containsText": {"text": str(find), "matchCase": True}, "replaceText": str(replace or "")}}]})
            n = sum(int(((x or {}).get("replaceAllText") or {}).get("occurrencesChanged") or 0)
                    for x in r.get("replies") or [])
            return {"replaced": n, "id": did, "url": doc_url(did),
                    **({"note": f"'{find}' isn't in the document; nothing changed."} if not n else {})}

        s.tool("docs_create", "Create a Google Doc. markdown (optional) becomes formatted text: # headings, - or 1. "
               "lists (indent 2 spaces to nest), **bold**, *italic*. Returns id and link. Needs the user's OK.",
               {"title": {"type": "string"}, "markdown": {"type": "string"}}, required=["title"],
               read_only=False)(_permitted("docs_create", docs_create, g))

        @s.tool("docs_read", "Read a Google Doc as text (headings as #, lists as -). id: the doc's id or its link.",
                {"id": {"type": "string"}}, required=["id"])
        def docs_read(id):  # noqa: A002
            g.need(DOCS_SCOPE)
            did = doc_id(id)
            d = g.call("GET", f"{DOCS}/{did}")
            text = doc_text(d)
            out = {"id": did, "title": d.get("title", ""), "url": doc_url(did), "text": text[:MAX_TEXT]}
            if len(text) > MAX_TEXT:
                out["truncated"] = f"{len(text) - MAX_TEXT} more characters not shown"
            return out

        s.tool("docs_append", "Add markdown to the end of a Google Doc (same formatting as docs_create). id: the doc's "
               "id or link. Needs the user's OK.",
               {"id": {"type": "string"}, "markdown": {"type": "string"}}, required=["id", "markdown"],
               read_only=False)(_permitted("docs_append", docs_append, g))
        s.tool("docs_replace_text", "Replace every exact (case-sensitive) occurrence of find with replace in a Google "
               "Doc. Needs the user's OK.",
               {"id": {"type": "string"}, "find": {"type": "string"}, "replace": {"type": "string"}},
               required=["id", "find", "replace"], read_only=False)(_permitted("docs_replace_text", docs_replace_text, g))

    if "sheets" in services:
        def sheet_url(sid):
            return f"https://docs.google.com/spreadsheets/d/{sid}/edit"

        @s.tool("sheets_read", "Read cells from a Google Sheet. id: its id or link. range: A1 notation like "
                "'Sheet1!A1:D20' (empty: the whole first tab).",
                {"id": {"type": "string"}, "range": {"type": "string"}}, required=["id"])
        def sheets_read(id, range=""):  # noqa: A002
            g.need(SHEETS_SCOPE)
            sid = sheet_id(id)
            tabs = []
            rng = str(range or "").strip()
            if not rng:
                meta = g.call("GET", f"{SHEETS}/{sid}", {"fields": "properties.title,sheets.properties.title"})
                tabs = [(x.get("properties") or {}).get("title", "") for x in meta.get("sheets") or []]
                if not tabs:
                    raise ToolError("That spreadsheet has no tabs.")
                rng = "'" + tabs[0].replace("'", "''") + "'"
            r = g.call("GET", f"{SHEETS}/{sid}/values/{urllib.parse.quote(rng, safe='')}")
            rows = r.get("values") or []
            out = {"id": sid, "url": sheet_url(sid), "range": r.get("range", rng), "rows": rows[:MAX_ROWS_READ]}
            if tabs:
                out["tabs"] = tabs
            if len(rows) > MAX_ROWS_READ:
                out["truncated"] = f"{len(rows) - MAX_ROWS_READ} more rows; read a smaller range"
            return out

        def sheets_append(id, range, rows):  # noqa: A002
            g.need(SHEETS_SCOPE)
            sid, vals = sheet_id(id), clean_rows(rows)
            rng = str(range or "").strip() or "A1"
            r = g.call("POST", f"{SHEETS}/{sid}/values/{urllib.parse.quote(rng, safe='')}:append",
                       {"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"}, body={"values": vals})
            u = r.get("updates") or {}
            return {"appended_rows": u.get("updatedRows", len(vals)), "range": u.get("updatedRange", ""),
                    "url": sheet_url(sid)}

        def sheets_update(id, range, rows):  # noqa: A002
            g.need(SHEETS_SCOPE)
            sid, vals = sheet_id(id), clean_rows(rows)
            rng = str(range or "").strip()
            if not rng:
                raise ToolError("Say which cells: range like 'Sheet1!A1:C3'.")
            r = g.call("PUT", f"{SHEETS}/{sid}/values/{urllib.parse.quote(rng, safe='')}",
                       {"valueInputOption": "USER_ENTERED"}, body={"range": rng, "values": vals})
            return {"updated_cells": r.get("updatedCells", 0), "range": r.get("updatedRange", rng),
                    "url": sheet_url(sid)}

        def sheets_create(title):
            g.need(SHEETS_SCOPE)
            title = str(title or "").strip() or "Untitled spreadsheet"
            r = g.call("POST", SHEETS, body={"properties": {"title": title}})
            sid = r.get("spreadsheetId")
            if not sid:
                raise ToolError("Google made no spreadsheet (no id came back).")
            return {"created": True, "id": sid, "title": title, "url": r.get("spreadsheetUrl") or sheet_url(sid)}

        rows_schema = {"type": "array", "items": {"type": "array", "items": {}},
                       "description": "rows of cells, e.g. [[\"Date\", \"Amount\"], [\"2026-12-01\", 12.5]]"}
        s.tool("sheets_append", "Add rows after the last filled row of a table in a Google Sheet. range: the table, "
               "e.g. 'Sheet1!A1' or 'Expenses!A:D'. Values are entered as if typed (numbers, dates, =formulas). "
               "Needs the user's OK.",
               {"id": {"type": "string"}, "range": {"type": "string"}, "rows": rows_schema},
               required=["id", "range", "rows"], read_only=False)(_permitted("sheets_append", sheets_append, g))
        s.tool("sheets_update", "Overwrite cells in a Google Sheet starting at range (e.g. 'Sheet1!B2:C3'). Needs the "
               "user's OK.",
               {"id": {"type": "string"}, "range": {"type": "string"}, "rows": rows_schema},
               required=["id", "range", "rows"], read_only=False)(_permitted("sheets_update", sheets_update, g))
        s.tool("sheets_create", "Create an empty Google Sheet. Returns id and link. Needs the user's OK.",
               {"title": {"type": "string"}}, required=["title"],
               read_only=False)(_permitted("sheets_create", sheets_create, g))
    return s


# ---------------------------------------------------------------------------------------------- docs & sheets
def _permitted(name, fn, g):
    """Wrap a write: it runs only with a one-use permit for exactly these arguments (merope/permits.py). A call that
    failed before Google wrote anything gets its permit back, so the same approved call can be retried."""
    def run(**args):
        from merope import permits
        pname = permit_name(name)
        if not permits.consume(pname, args):
            raise ToolError(ALREADY if permits.spent(pname, args) else NO_PERMIT)
        before = g.writes
        try:
            return fn(**args)
        except Exception:
            if g.writes == before:
                permits.refund(pname, args)
            raise
    run.__name__ = name
    return run


_DOC_RE = re.compile(r"/document/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})")
_SHEET_RE = re.compile(r"/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})")
_ID_RE = re.compile(r"[A-Za-z0-9_-]{10,}")


def _file_id(v, pattern, what) -> str:
    v = str(v or "").strip()
    m = pattern.search(v)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([A-Za-z0-9_-]{10,})", v)
    if m:
        return m.group(1)
    if _ID_RE.fullmatch(v):
        return v
    raise ToolError(f"That isn't a Google {what} id or link: {v[:80]!r}")


def doc_id(v) -> str:
    """A Google Doc id from its id or any docs.google.com/document/d/<id>/... link."""
    return _file_id(v, _DOC_RE, "Docs")


def sheet_id(v) -> str:
    """A Google Sheet id from its id or any docs.google.com/spreadsheets/d/<id>/... link."""
    return _file_id(v, _SHEET_RE, "Sheets")


def clean_rows(rows) -> list:
    """The model's rows -> a list of lists of plain cell values (one flat list = one row)."""
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except ValueError:
            raise ToolError("rows must be a list of rows, e.g. [[\"a\", 1], [\"b\", 2]].") from None
    if not isinstance(rows, (list, tuple)) or not rows:
        raise ToolError("rows must be a non-empty list of rows, e.g. [[\"a\", 1], [\"b\", 2]].")
    if not any(isinstance(r, (list, tuple)) for r in rows):
        rows = [rows]

    def cell(c):
        if c is None:
            return ""
        if isinstance(c, (bool, int, float)):
            return c
        return c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
    out = [[cell(c) for c in (r if isinstance(r, (list, tuple)) else [r])] for r in rows]
    if sum(len(r) for r in out) > MAX_CELLS_WRITE:
        raise ToolError(f"That's more than {MAX_CELLS_WRITE} cells in one go; split it.")
    return out


def u16(s: str) -> int:
    """Length in UTF-16 code units: the Docs API counts indexes that way (an emoji is 2)."""
    return len(s.encode("utf-16-le")) // 2


_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_NUMBER = re.compile(r"^(\s*)\d{1,3}[.)]\s+(.*)$")
_INLINE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__|(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])")


def _inline(text: str):
    """'a **b** *c*' -> ('a b c', [(start, end, "bold"|"italic")]) with UTF-16 offsets in the plain text."""
    out, spans, pos = [], [], 0
    for m in _INLINE.finditer(text):
        out.append(text[pos:m.start()])
        inner = m.group(1) or m.group(2) or m.group(3)
        start = u16("".join(out))
        out.append(inner)
        spans.append((start, start + u16(inner), "italic" if m.group(3) else "bold"))
        pos = m.end()
    out.append(text[pos:])
    return "".join(out), spans


def md_paragraphs(md: str) -> list[dict]:
    """Markdown -> paragraphs [{text, style, list: None|"bullet"|"number", level, spans}]. Blank lines only separate
    paragraphs; fenced code is kept as plain lines."""
    paras, fence = [], False
    for raw in str(md or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        if fence:
            paras.append({"text": line, "style": "NORMAL_TEXT", "list": None, "level": 0, "spans": []})
            continue
        if not line.strip():
            continue
        style, kind, level, body = "NORMAL_TEXT", None, 0, line.strip()
        m = _HEAD.match(line)
        if m:
            style, body = f"HEADING_{len(m.group(1))}", m.group(2)
        else:
            m = _BULLET.match(line) or _NUMBER.match(line)
            if m:
                kind = "bullet" if _BULLET.match(line) else "number"
                level = min(len(m.group(1).replace("\t", "  ")) // 2, 8)
                body = m.group(2).strip()
        text, spans = _inline(body)
        paras.append({"text": text, "style": style, "list": kind, "level": level, "spans": spans})
    return paras


def md_requests(md: str, at: int, lead_newline: bool = False) -> tuple[list, str]:
    """Docs batchUpdate requests that insert markdown at index `at` as formatted text. lead_newline: the insert goes
    after existing text, so it starts a new paragraph. -> (requests, the inserted text).

    One insertText, then styles over the inserted range (styles don't move indexes), then lists last and from the
    bottom up: createParagraphBullets removes the leading tabs that set nesting, which shifts only what follows."""
    paras = md_paragraphs(md)
    if not paras:
        raise ToolError("Nothing to write: the markdown is empty.")
    pieces, pos = [], at + (1 if lead_newline else 0)
    for p in paras:
        tabs = "\t" * p["level"] if p["list"] else ""
        p["start"], p["tabs"] = pos, u16(tabs)
        line = tabs + p["text"]
        p["end"] = pos + u16(line)            # the paragraph's newline sits at end
        pieces.append(line)
        pos = p["end"] + 1
    text = ("\n" if lead_newline else "") + "\n".join(pieces)
    total = (at, at + u16(text))
    reqs = [{"insertText": {"location": {"index": at}, "text": text}},
            {"updateTextStyle": {"range": {"startIndex": total[0], "endIndex": total[1]},
                                 "textStyle": {"bold": False, "italic": False}, "fields": "bold,italic"}}]
    for p in paras:
        reqs.append({"updateParagraphStyle": {"range": {"startIndex": p["start"], "endIndex": p["end"] + 1},
                                              "paragraphStyle": {"namedStyleType": p["style"]},
                                              "fields": "namedStyleType"}})
        for a, b, kind in p["spans"]:
            off = p["start"] + p["tabs"]
            reqs.append({"updateTextStyle": {"range": {"startIndex": off + a, "endIndex": off + b},
                                             "textStyle": {kind: True}, "fields": kind}})
    first = paras[0]["start"]
    reqs.append({"deleteParagraphBullets": {"range": {"startIndex": first, "endIndex": paras[-1]["end"] + 1}}})
    runs, cur = [], None
    for p in paras:
        if p["list"] and cur and cur["list"] == p["list"]:
            cur["end"] = p["end"]
        elif p["list"]:
            cur = {"list": p["list"], "start": p["start"], "end": p["end"]}
            runs.append(cur)
        else:
            cur = None
    for r in reversed(runs):
        reqs.append({"createParagraphBullets": {
            "range": {"startIndex": r["start"], "endIndex": r["end"] + 1},
            "bulletPreset": "BULLET_DISC_CIRCLE_SQUARE" if r["list"] == "bullet" else "NUMBERED_DECIMAL_ALPHA_ROMAN"}})
    return reqs, text


def doc_text(doc: dict) -> str:
    """A Docs API document -> readable text: headings as #, list items as - (indented by level), tables as rows."""
    lists = doc.get("lists") or {}

    def para(p):
        txt = "".join(((e.get("textRun") or {}).get("content") or "") for e in p.get("elements") or []).rstrip("\n")
        style = (p.get("paragraphStyle") or {}).get("namedStyleType", "")
        if p.get("bullet"):
            b = p["bullet"]
            lvl = int(b.get("nestingLevel") or 0)
            glyph = ((((lists.get(b.get("listId")) or {}).get("listProperties") or {}).get("nestingLevels") or
                      [{}])[0]).get("glyphType", "")
            mark = "1." if glyph and glyph not in ("GLYPH_TYPE_UNSPECIFIED", "NONE") else "-"
            return "  " * lvl + mark + " " + txt
        if style.startswith("HEADING_"):
            return "#" * int(style[-1]) + " " + txt
        if style == "TITLE":
            return "# " + txt
        return txt

    def walk(content):
        out = []
        for el in content or []:
            if "paragraph" in el:
                out.append(para(el["paragraph"]))
            elif "table" in el:
                for row in el["table"].get("tableRows") or []:
                    cells = [" ".join(walk(c.get("content"))).strip() for c in row.get("tableCells") or []]
                    out.append(" | ".join(cells))
        return out
    return "\n".join(walk((doc.get("body") or {}).get("content"))).strip()


def _rfc3339(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--services", default=",".join(SERVICES))
    a = ap.parse_args()
    build(tuple(x.strip() for x in a.services.split(",") if x.strip())).run()


if __name__ == "__main__":
    main()
