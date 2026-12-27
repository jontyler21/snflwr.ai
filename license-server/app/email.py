import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

logger = logging.getLogger(__name__)

# Somebody waits for the code in front of the screen.
_TIMEOUT_SECONDS = 15


def _mask(addr: str) -> str:
    """Keep the domain, hide the mailbox: log lines are not a place for PII."""
    local, _, domain = (addr or "").partition("@")
    masked = f"{local[:1]}***@{domain}" if domain else "***"
    # Both halves are still caller-supplied: strip CR/LF so they cannot forge log lines.
    return masked.replace("\r", "").replace("\n", "")


def send_code(to_email: str, code: str) -> None:
    host = os.getenv("LS_SMTP_HOST", "")
    if not host:
        logger.warning(
            "LS_SMTP_HOST unset — not sending code to %s (dev mode)", _mask(to_email)
        )
        return
    msg = EmailMessage()
    msg["Subject"] = "Your snflwr.ai sign-in code"
    msg["From"] = os.getenv("LS_SMTP_FROM", "noreply@snflwr.ai")
    msg["To"] = to_email
    msg["Date"] = formatdate(usegmt=True)
    msg["Message-ID"] = make_msgid(domain=msg["From"].partition("@")[2].strip("> ") or None)
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(f"Your sign-in code is {code}. It expires in 10 minutes.")
    port = int(os.getenv("LS_SMTP_PORT", "587"))
    context = ssl.create_default_context()
    # 465 is encrypted from the first byte on, the other ports after STARTTLS.
    server = (
        smtplib.SMTP_SSL(host, port, timeout=_TIMEOUT_SECONDS, context=context)
        if port == 465
        else smtplib.SMTP(host, port, timeout=_TIMEOUT_SECONDS)
    )
    with server as srv:
        if port != 465:
            srv.starttls(context=context)
        user = os.getenv("LS_SMTP_USER", "")
        if user:
            srv.login(user, os.getenv("LS_SMTP_PASSWORD", ""))
        srv.send_message(msg)
