"""Sign-in, captcha and two-factor walls: steps Merope never does for the user (Grok Bot behaviour, rea-grokbot
findings/2 §6: "A sign-in page is open there. Finish signing in and the Bot picks up where it left off.").

detect(words, fields) reads what the drive already has (the accessibility names of the window's controls, its
title, and OCR words when the tree is thin) and returns a Wall or None. The rules lean towards NOT firing: a page
with a "Sign in" link in its header is not a wall; a password field, a captcha phrase or a code prompt is.

The drive (merope/drive.py Driver._wall_handover) then hands the screen over with a "Your turn" card and resumes
when the user says done, or by itself once the wall is gone from the screen for two looks in a row.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

CAPTCHA = re.compile(r"\b(captcha|recaptcha|hcaptcha|i'?m not a robot|i am not a robot|are you a robot|verify (?:that )?"
                     r"you(?:'re| are) (?:a )?human|confirm you(?:'re| are) human|press and hold|select all (?:images|"
                     r"squares)|security check|cloudflare turnstile|unusual traffic)\b", re.I)
TWO_FACTOR = re.compile(r"\b(verification code|enter (?:the|your|a) (?:\d-digit )?code|one[- ]time (?:code|password|"
                        r"passcode)|2-step verification|two[- ](?:step|factor)|2fa|authenticator app|security code|"
                        r"we (?:sent|texted|emailed) (?:you )?a code|approve (?:the )?sign[- ]in request|"
                        r"check your phone|passkey)\b", re.I)
SIGN_IN = re.compile(r"\b(sign[- ]?in|log[- ]?in|signin|login|enter (?:your )?password|forgot (?:your )?password|"
                     r"use your password)\b", re.I)
PASSWORD_FIELD = re.compile(r"\b(password|passwort|mot de passe|contraseña|passcode|كلمة (?:المرور|السر))\b", re.I)
FIELD_ROLES = ("edit", "axtextfield", "axsecuretextfield", "text field", "textbox", "combobox")

WHAT = {"captcha": ("a \"prove you're human\" check", "Please solve the check"),
        "2fa": ("a verification code step", "Please enter the code (or approve it on your phone)"),
        "login": ("a sign-in page", "Please sign in")}


@dataclass
class Wall:
    kind: str          # "login" | "captcha" | "2fa"
    why: str           # the words that gave it away

    def card(self, app: str = "") -> str:
        what, do = WHAT[self.kind]
        where = f" in {app}" if app else ""
        return (f"Your turn: this is {what}{where}, and I never type passwords or codes or solve those checks. "
                f"{do}, then tell me you're done. I'll also carry on by myself once it's gone.")


def fields_of(controls) -> list[tuple[str, str]]:
    """(role, name) of each control: plat Elements, (n, Element) pairs or dicts."""
    out = []
    for c in controls or ():
        if isinstance(c, tuple) and len(c) == 2:
            if isinstance(c[1], str):
                out.append((str(c[0] or ""), c[1]))
                continue
            c = c[1]
        role = c.get("role", "") if isinstance(c, dict) else getattr(c, "role", "")
        name = c.get("name", "") if isinstance(c, dict) else getattr(c, "name", "")
        out.append((str(role or ""), str(name or "")))
    return out


def detect(words: str = "", fields=()) -> Wall | None:
    """words: everything readable on screen (title, control names, OCR). fields: (role, name) pairs."""
    text = " ".join(str(words or "").split())
    pairs = fields_of(fields)
    text_all = " ".join([text] + [n for _, n in pairs])
    m = CAPTCHA.search(text_all)
    if m:
        return Wall("captcha", m.group(0))
    secure = [n for r, n in pairs if "secure" in r.lower()]
    pw_fields = secure + [n for r, n in pairs if r.lower() in FIELD_ROLES and PASSWORD_FIELD.search(n)]
    m = TWO_FACTOR.search(text_all)
    if m:
        code_field = any(r.lower() in FIELD_ROLES for r, _ in pairs) or not pairs
        if code_field:
            return Wall("2fa", m.group(0))
    if pw_fields:
        return Wall("login", f"a password field ({pw_fields[0][:30] or 'secure'})")
    if not pairs:   # OCR only: a sign-in phrase AND the word password on the same screen
        if SIGN_IN.search(text) and PASSWORD_FIELD.search(text):
            return Wall("login", SIGN_IN.search(text).group(0))
    return None
