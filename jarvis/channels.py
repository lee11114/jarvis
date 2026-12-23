"""Outbound channels. Email is live in Milestone 1; SMS and voice come in Milestone 2."""
import re
import smtplib
import ssl
from xml.sax.saxutils import escape
from email.message import EmailMessage

import httpx

from .config import _env, settings


def _disclosure() -> str:
    return f"\n\n--\nSent by Jarvis, the personal AI assistant of {settings.owner_name}."


def send_email(to_addr: str, subject: str, body: str) -> str:
    if not settings.smtp_configured:
        return "DRY RUN: SMTP is not configured, so nothing was actually sent."
    msg = EmailMessage()
    msg["From"] = _env("SMTP_FROM") or _env("SMTP_USER")
    msg["To"] = to_addr
    msg["Subject"] = subject or "(no subject)"
    msg.set_content(body + _disclosure())
    port = int(_env("SMTP_PORT", "587"))
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(_env("SMTP_HOST"), port, context=ctx, timeout=30) as s:
            s.login(_env("SMTP_USER"), _env("SMTP_PASSWORD"))
            s.send_message(msg)
    else:
        with smtplib.SMTP(_env("SMTP_HOST"), port, timeout=30) as s:
            s.starttls(context=ctx)
            s.login(_env("SMTP_USER"), _env("SMTP_PASSWORD"))
            s.send_message(msg)
    return "Email delivered to the mail server."


def normalize_phone(raw: str) -> str:
    """Return E.164 (+233201234567) or raise ValueError with a fix the user can act on."""
    p = re.sub(r"[\s\-().]", "", raw or "")
    if p.startswith("00"):
        p = "+" + p[2:]
    if not re.fullmatch(r"\+\d{8,15}", p):
        raise ValueError("Phone numbers need the country code, e.g. +231771234567.")
    return p


def _twilio_post(path: str, data: dict) -> dict:
    sid, token = _env("TWILIO_ACCOUNT_SID"), _env("TWILIO_AUTH_TOKEN")
    r = httpx.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/{path}.json",
                   data=data, auth=(sid, token), timeout=30)
    if r.status_code >= 300:
        try:
            msg = r.json().get("message", r.text)
        except ValueError:
            msg = r.text
        raise RuntimeError(f"Twilio error {r.status_code}: {str(msg)[:200]}")
    return r.json()


def send_sms(to_phone: str, body: str) -> str:
    if not settings.twilio_configured:
        return "DRY RUN: Twilio is not configured, so no text was actually sent."
    text = f"{body}\n- Jarvis, assistant to {settings.owner_name}"
    j = _twilio_post("Messages", {"To": to_phone, "From": _env("TWILIO_FROM"), "Body": text})
    return f"Text handed to Twilio (id {j.get('sid', '?')})."


def call_parts(message: str) -> list[str]:
    """Exactly what the AI voice says, in order. Shared by the phone call and the live call view."""
    intro = f"Hello, this is Jarvis, an automated A I assistant calling on behalf of {settings.owner_name}."
    return [intro, message, "I will repeat that. " + message, "Goodbye."]


def build_call_twiml(message: str) -> str:
    intro, msg, again, bye = call_parts(message)
    say = lambda t: f'<Say voice="Polly.Joanna">{escape(t)}</Say>'
    return ("<Response>" + say(intro) + '<Pause length="1"/>' + say(msg) +
            '<Pause length="2"/>' + say(again) + say(bye) + "</Response>")


def _twilio_get(path: str) -> dict:
    sid, token = _env("TWILIO_ACCOUNT_SID"), _env("TWILIO_AUTH_TOKEN")
    r = httpx.get(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/{path}.json", auth=(sid, token), timeout=20)
    if r.status_code >= 300:
        raise RuntimeError(f"Twilio error {r.status_code}")
    return r.json()


def call_status(call_sid: str) -> tuple[str, int | None]:
    j = _twilio_get(f"Calls/{call_sid}")
    dur = j.get("duration")
    return j.get("status", "queued"), int(dur) if str(dur or "").isdigit() else None


def hang_up(call_sid: str) -> None:
    _twilio_post(f"Calls/{call_sid}", {"Status": "completed"})


def place_call(to_phone: str, message: str, aid: int | None = None, meta: dict | None = None) -> tuple[str, str | None]:
    from . import tele
    b = tele.backend(wait=True)
    if b == "phone" and aid is not None:
        return tele.start_call(aid, to_phone, message, meta or {})
    if b == "dryrun" or not settings.twilio_configured:
        return "DRY RUN: Twilio is not configured, so no call was actually placed.", None
    j = _twilio_post("Calls", {"To": to_phone, "From": _env("TWILIO_FROM"), "Twiml": build_call_twiml(message)})
    return f"Call placed through Twilio (id {j.get('sid', '?')}).", j.get("sid")


def deliver(kind: str, to_addr: str, subject: str, body: str, aid: int | None = None, meta: dict | None = None) -> tuple[str, str | None]:
    """Returns (result text, external id)."""
    if kind == "email":
        return send_email(to_addr, subject, body), None
    if kind == "sms":
        return send_sms(to_addr, body), None
    if kind == "call":
        return place_call(to_addr, body, aid, meta)
    raise NotImplementedError(f"Channel '{kind}' is not available yet.")
