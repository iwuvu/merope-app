"""Merope's own email connector over IMAP/SMTP (any provider: Gmail, Outlook, iCloud, Yahoo, Proton Bridge, ...).

    python -m merope.mcp_mail

Setup (Integrations > Email): the address and an app password, kept in Merope's encrypted store under
"setup:mail" ({"email", "password", "imap", "smtp"}). Hosts are guessed from the address when left empty.
Drafts go to the Drafts folder; mail_send only when the user clearly asked to send.
"""
import email
import email.header
import email.utils
import imaplib
import json
import re
import smtplib
import sys
import time
from email.message import EmailMessage
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.mcp_stdio import Server, ToolError  # noqa: E402

KEY = "setup:mail"
MAX_TEXT = 12000
PROVIDERS = {   # domain -> (imap host, smtp host, drafts folder)
    "gmail.com": ("imap.gmail.com", "smtp.gmail.com", "[Gmail]/Drafts"),
    "googlemail.com": ("imap.gmail.com", "smtp.gmail.com", "[Gmail]/Drafts"),
    "outlook.com": ("outlook.office365.com", "smtp.office365.com", "Drafts"),
    "hotmail.com": ("outlook.office365.com", "smtp.office365.com", "Drafts"),
    "live.com": ("outlook.office365.com", "smtp.office365.com", "Drafts"),
    "icloud.com": ("imap.mail.me.com", "smtp.mail.me.com", "Drafts"),
    "me.com": ("imap.mail.me.com", "smtp.mail.me.com", "Drafts"),
    "yahoo.com": ("imap.mail.yahoo.com", "smtp.mail.yahoo.com", "Draft"),
}


def guess(addr: str):
    dom = addr.rsplit("@", 1)[-1].lower()
    return PROVIDERS.get(dom, (f"imap.{dom}", f"smtp.{dom}", "Drafts"))


def load_config(store=None) -> dict:
    if store is None:
        from merope.integrations import SecretsStore
        store = SecretsStore()
    raw = store.get(KEY)
    if not raw:
        raise ToolError("Email isn't connected. Set it up in Merope > Settings > Integrations > Email.")
    c = json.loads(raw)
    imap, smtp, drafts = guess(c["email"])
    c.setdefault("imap", imap)
    c["imap"] = c.get("imap") or imap
    c["smtp"] = c.get("smtp") or smtp
    c["drafts"] = c.get("drafts") or drafts
    return c


def _dec(s):
    if not s:
        return ""
    return str(email.header.make_header(email.header.decode_header(s)))


def _text_of(msg) -> str:
    plain, rich = [], []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ct = part.get_content_type()
        if part.get_content_maintype() == "multipart" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", "replace")
        except Exception:  # noqa: BLE001
            continue
        if ct == "text/plain":
            plain.append(text)
        elif ct == "text/html":
            from merope.mcp_google import html_to_text
            rich.append(html_to_text(text))
    return ("\n".join(plain) or "\n".join(rich)).strip()


class Mail:
    def __init__(self, cfg=None, imap_cls=imaplib.IMAP4_SSL, smtp_cls=smtplib.SMTP):
        self._cfg = cfg
        self.imap_cls, self.smtp_cls = imap_cls, smtp_cls

    @property
    def cfg(self):
        if self._cfg is None:
            self._cfg = load_config()
        return self._cfg

    def imap(self):
        try:
            m = self.imap_cls(self.cfg["imap"])
            m.login(self.cfg["email"], self.cfg["password"])
            return m
        except imaplib.IMAP4.error as e:
            raise ToolError(f"The mail server refused the sign-in ({e}). For Gmail, use an app password.")

    def search(self, query="", folder="INBOX", unread=False, max=10):  # noqa: A002
        m = self.imap()
        try:
            m.select(f'"{folder}"', readonly=True)
            crit = ["UNSEEN"] if unread else []
            if query:
                if "gmail" in self.cfg["imap"]:
                    crit += ["X-GM-RAW", '"' + query.replace('"', "") + '"']
                else:
                    crit += ["TEXT", '"' + query.replace('"', "") + '"']
            typ, data = m.uid("search", None, *(crit or ["ALL"]))
            uids = (data[0] or b"").split()[-min(int(max or 10), 50):][::-1]
            out = []
            for uid in uids:
                typ, d = m.uid("fetch", uid, "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])")
                if not d or not isinstance(d[0], tuple):
                    continue
                h = email.message_from_bytes(d[0][1])
                flags = d[0][0].decode(errors="replace")
                out.append({"uid": uid.decode(), "from": _dec(h["From"]), "subject": _dec(h["Subject"]),
                            "date": h["Date"] or "", "unread": "\\Seen" not in flags})
            return out
        finally:
            try:
                m.logout()
            except Exception:  # noqa: BLE001
                pass

    def read(self, uid, folder="INBOX"):
        m = self.imap()
        try:
            m.select(f'"{folder}"', readonly=True)
            typ, d = m.uid("fetch", str(uid), "(BODY.PEEK[])")
            if not d or not isinstance(d[0], tuple):
                raise ToolError(f"No message {uid} in {folder}.")
            msg = email.message_from_bytes(d[0][1])
            return {"uid": str(uid), "from": _dec(msg["From"]), "to": _dec(msg["To"]), "subject": _dec(msg["Subject"]),
                    "date": msg["Date"] or "", "message_id": msg["Message-ID"] or "", "body": _text_of(msg)[:MAX_TEXT]}
        finally:
            try:
                m.logout()
            except Exception:  # noqa: BLE001
                pass

    def compose(self, to, subject, body, cc="", in_reply_to=""):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.cfg["email"], to, subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid()
        if cc:
            msg["Cc"] = cc
        if in_reply_to:
            msg["In-Reply-To"] = msg["References"] = in_reply_to
        msg.set_content(body)
        return msg

    def draft(self, msg):
        m = self.imap()
        try:
            typ, _ = m.append(f'"{self.cfg["drafts"]}"', "(\\Draft)", imaplib.Time2Internaldate(time.time()),
                              msg.as_bytes())
            if typ != "OK":
                raise ToolError(f"Couldn't save the draft to {self.cfg['drafts']}.")
        finally:
            try:
                m.logout()
            except Exception:  # noqa: BLE001
                pass

    def send(self, msg):
        try:
            s = self.smtp_cls(self.cfg["smtp"], 587, timeout=30)
            s.starttls()
            s.login(self.cfg["email"], self.cfg["password"])
            s.send_message(msg)
            s.quit()
        except smtplib.SMTPException as e:
            raise ToolError(f"Sending failed ({e}).")


def build(mail: Mail | None = None) -> Server:
    mail = mail or Mail()
    s = Server("merope-mail", "0.1", instructions="The user's own mailbox over IMAP/SMTP. Draft first; only use "
               "mail_send when the user clearly asked to send.")

    @s.tool("mail_search", "Search the user's mailbox (newest first). query: words to find; unread: only unread.",
            {"query": {"type": "string"}, "folder": {"type": "string", "default": "INBOX"},
             "unread": {"type": "boolean"}, "max": {"type": "integer", "default": 10}})
    def mail_search(query="", folder="INBOX", unread=False, max=10):  # noqa: A002
        return mail.search(query, folder, unread, max) or "No messages match."

    @s.tool("mail_read", "Read one email by uid (from mail_search).",
            {"uid": {"type": "string"}, "folder": {"type": "string", "default": "INBOX"}}, required=["uid"])
    def mail_read(uid, folder="INBOX"):
        return mail.read(uid, folder)

    @s.tool("mail_draft", "Save a draft in the Drafts folder (not sent). reply_to_uid: reply to that message.",
            {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"},
             "cc": {"type": "string"}, "reply_to_uid": {"type": "string"}}, required=["body"], read_only=False)
    def mail_draft(body, to="", subject="", cc="", reply_to_uid=""):
        irt = ""
        if reply_to_uid:
            o = mail.read(reply_to_uid)
            to = to or email.utils.parseaddr(o["from"])[1]
            subject = subject or (o["subject"] if o["subject"].lower().startswith("re:") else "Re: " + o["subject"])
            irt = o["message_id"]
        if not to:
            raise ToolError("Who is it to? Give 'to' or 'reply_to_uid'.")
        mail.draft(mail.compose(to, subject, body, cc, irt))
        return {"saved": True, "to": to, "subject": subject, "folder": mail.cfg["drafts"]}

    @s.tool("mail_send", "Send an email now. Only when the user clearly asked to send it.",
            {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"},
             "cc": {"type": "string"}}, required=["to", "subject", "body"], read_only=False)
    def mail_send(to, subject, body, cc=""):
        if not re.search(r"@", to or ""):
            raise ToolError("'to' must be an email address.")
        mail.send(mail.compose(to, subject, body, cc))
        return {"sent": True, "to": to}
    return s


def main():
    build().run()


if __name__ == "__main__":
    main()
