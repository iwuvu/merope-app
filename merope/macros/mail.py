"""mail: send_with_attachment through Merope's own email connector (merope/mcp_mail.py, IMAP/SMTP).

Draft first, always: the message with the file attached is saved to the Drafts folder. It is sent only when
args.send is true, and then only after a consent card (unless the user's own words named the recipient and asked
to send). Gmail through the Google connector (mcp_google) has no attachment call, so this recipe uses mcp_mail;
without it set up the result routes the model to the connected tools (mail_draft) or the browser.
"""
from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from .. import effects as E
from . import failed, finished, macro_consent, unsure_consent
from .files import resolve_file

NAME = "mail"
TOOL = "mail.send_with_attachment"
MAX_BYTES = 20 * 1024 * 1024
_mail_factory = None  # tests: lambda: FakeMail()


def _mail():
    if _mail_factory:
        return _mail_factory()
    from ..mcp_mail import Mail
    return Mail()


def a_send_with_attachment(ctx, args):
    to = str(args.get("to") or "").strip()
    if not re.match(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$", to):
        return failed("give one recipient email address in 'to'")
    path, err = resolve_file(args.get("path") or args.get("name") or args.get("file"))
    if err:
        return err
    size = Path(path).stat().st_size
    if size > MAX_BYTES:
        return failed(f"{Path(path).name} is {size // 1048576} MB; most mail servers refuse attachments over 20 MB",
                      route="share a link instead (Drive/OneDrive), or send it with do_app whatsapp.send_file")
    subject = str(args.get("subject") or Path(path).stem)
    body = str(args.get("body") or "")
    try:
        m = _mail()
        msg = m.compose(to, subject, body, cc=str(args.get("cc") or ""))
        ctype, _ = mimetypes.guess_type(path)
        main, sub = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(Path(path).read_bytes(), maintype=main, subtype=sub, filename=Path(path).name)
        m.draft(msg)
    except Exception as e:  # noqa: BLE001 - not set up, wrong password, offline
        return failed(f"Merope's email connector couldn't save the draft: {e}",
                      route="set up Integrations > Email, or use the connected mail tools (mail_draft) / the browser")
    ev = [f"draft saved with {Path(path).name} ({size // 1024} KB) attached, to {to}, subject '{subject}'"]
    if not args.get("send") or ctx.dry_run:
        return finished(ev, "draft saved (not sent)")
    said = ctx.user_text.lower()
    asked = "send" in said and to.split("@")[0].lower() in said
    # the effects ledger: Merope stopped in the middle of this exact email before -> ask, never resend on its own
    pargs = {"to": to.lower(), "subject": subject, "file": str(path), "body": body, "cc": str(args.get("cc") or "")}
    led = E.voice_ledger()
    unsure = E.voice_pending(led, TOOL, pargs) if led is not None else None
    question = E.voice_question(unsure, TOOL) if unsure else f"Send this email to {to}?"
    consent = (lambda c, _cat, t, d, **_k: unsure_consent(c, t, d)) if unsure else macro_consent
    ok, how = consent(ctx, "send", question,
                            f"Subject: {subject}\nAttachment: {path}\n\n{body[:600]}", allow_label="Send",
                            preapproved="your request is the approval" if asked and not unsure else "")
    if not ok:
        return failed(f"not sent: {how}. The draft is in your Drafts folder.", evidence=ev, ending="SafetyStop")
    k, why = E.voice_begin(TOOL, pargs, "send", ask=lambda _q: True, via="mail")    # asked just above
    if why:
        return failed(f"{why}. The draft is in your Drafts folder.", evidence=ev, ending="SafetyStop")
    try:
        m.send(msg)
    except Exception as e:  # noqa: BLE001
        E.voice_end(k, False, f"the server refused it: {e}")
        return failed(f"the server refused to send it: {e}. The draft is still in Drafts.", evidence=ev)
    except BaseException:
        E.voice_end(k, None, "stopped while sending")
        raise
    E.voice_end(k, True, f"SMTP server accepted it for {to}")
    ev.append(f"SMTP server accepted the message for {to} ({how})")
    return finished(ev, f"sent to {to}")


ACTIONS = {"send_with_attachment": a_send_with_attachment, "send_file": a_send_with_attachment}


def guard(action, args, ctx, g):
    from .. import guard as G
    return G.allow("send" if args.get("send") else "write", "", f"mail.{action} to {args.get('to')}")
