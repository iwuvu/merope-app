"""Merope's own Google connector: Gmail, Google Calendar and Google Drive as MCP tools (stdio).

    python -m merope.mcp_google [--services gmail,calendar,drive]

The sign-in is the user's own: Merope ran the Google OAuth sign-in with the user's own Google Cloud client
(Integrations > Google) and keeps the refresh token in its encrypted store (secrets.bin, DPAPI). This server reads
it from there, renews the access token itself, and calls Google's REST APIs directly. Nothing here depends on which
Claude account runs the job.

Sending is a separate step (gmail_send_draft) so jobs draft first, like every Merope job.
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
SCOPES = ["openid", "email", "https://www.googleapis.com/auth/gmail.modify",
          "https://www.googleapis.com/auth/gmail.compose", "https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/drive.readonly"]
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CAL = "https://www.googleapis.com/calendar/v3"
DRIVE = "https://www.googleapis.com/drive/v3"
MAX_TEXT = 12000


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
        if j.get("refresh_token"):
            meta["refresh_token"] = j["refresh_token"]
        self.store.set(token_key(IID), j["access_token"])
        self.store.set(meta_key(IID), json.dumps(meta))
        return j["access_token"]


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
            raise ToolError(f"Google said {status}: {msg}")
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
def build(services=("gmail", "calendar", "drive"), g: Google | None = None) -> Server:
    g = g or Google()
    s = Server("merope-google", "0.1", instructions=(
        "The user's own Google account (Gmail, Calendar, Drive). Draft emails with gmail_create_draft and only send "
        "with gmail_send_draft when the user clearly asked to send."))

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
    return s


def _rfc3339(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--services", default="gmail,calendar,drive")
    a = ap.parse_args()
    build(tuple(x.strip() for x in a.services.split(",") if x.strip())).run()


if __name__ == "__main__":
    main()
