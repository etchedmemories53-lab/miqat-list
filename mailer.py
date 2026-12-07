"""New-lead email notifications over SMTP (Gmail app password by default).

Configured by env vars - when SMTP_PASSWORD is unset, notifications are simply
off and leads are still saved (and visible in /admin/leads):

    SMTP_USER          sending account, e.g. etched.memories53@gmail.com
    SMTP_PASSWORD      Gmail app password (Secret Manager: mumineen-smtp-password)
    SMTP_HOST / PORT   default smtp.gmail.com / 587 (STARTTLS)
    MAIL_FROM_NAME     default "MumineenMiqats"
    LEAD_NOTIFY_EMAIL  fallback recipient when a sponsor has no email set,
                       and always BCC'd (optional)

Each lead goes to its own sponsor's email (the Email field in admin), so
Colorful Smiles' leads go to Colorful Smiles. Sent inline with a short
timeout: Cloud Run may pause CPU after the response, so no background thread.
"""

from __future__ import annotations

import logging
import os
import re
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

log = logging.getLogger(__name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def enabled() -> bool:
    return bool(os.environ.get("SMTP_USER") and os.environ.get("SMTP_PASSWORD"))


def _build(sponsor: dict, lead: dict, to: str, admin_url: str) -> EmailMessage:
    app = os.environ.get("MAIL_FROM_NAME", "MumineenMiqats")
    msg = EmailMessage()
    msg["Subject"] = f"New enquiry for {sponsor.get('name')}: {lead['name']}"
    msg["From"] = formataddr((app, os.environ["SMTP_USER"]))
    msg["To"] = to
    bcc = os.environ.get("LEAD_NOTIFY_EMAIL", "").strip()
    if bcc and bcc.lower() != to.lower():
        msg["Bcc"] = bcc
    if EMAIL_RE.match(lead["contact"]):
        msg["Reply-To"] = formataddr((lead["name"], lead["contact"]))  # just hit Reply

    lines = [
        f"Someone asked {sponsor.get('name')} to get in touch via {app}.",
        "",
        f"Name:     {lead['name']}",
        f"Contact:  {lead['contact']}",
    ]
    if lead.get("interest"):
        lines.append(f"Interest: {lead['interest']}")
    if lead.get("notes"):
        lines.append(f"Notes:    {lead['notes']}")
    lines.append(f"Source:   {'chat assistant' if lead.get('source') == 'chat' else 'contact form'}")
    transcript = lead.get("transcript") or []
    if transcript:
        lines += ["", "Chat transcript:"]
        for m in transcript:
            who = "Visitor" if m.get("role") == "user" else "Assistant"
            lines.append(f"  {who}: {m.get('text', '')}")
    if admin_url:
        lines += ["", f"All leads: {admin_url}"]
    if EMAIL_RE.match(lead["contact"]):
        lines += ["", "Reply to this email to answer them directly."]
    msg.set_content("\n".join(lines))
    return msg


def notify_lead(sponsor: dict, lead: dict, admin_url: str = "") -> dict:
    """Email the sponsor about a new lead. Never raises: returns what happened,
    which is stored on the lead so admin can see whether the email went out."""
    if not enabled():
        return {"notify": "off"}
    to = (sponsor.get("email") or "").strip() or os.environ.get("LEAD_NOTIFY_EMAIL", "").strip()
    if not to:
        return {"notify": "no recipient"}
    try:
        msg = _build(sponsor, lead, to, admin_url)
        host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
        port = int(os.environ.get("SMTP_PORT", "587"))
        with smtplib.SMTP(host, port, timeout=10) as s:
            s.starttls()
            s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
            s.send_message(msg)
        return {"notify": "sent", "notified_to": to}
    except Exception as e:  # SMTP/auth/network - the lead is saved regardless
        log.warning("lead email to %s failed: %s", to, e)
        return {"notify": "failed", "notify_error": str(e)[:300]}
