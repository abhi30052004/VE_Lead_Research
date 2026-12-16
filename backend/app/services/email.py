from __future__ import annotations

import smtplib
import ssl
import urllib.parse
from dataclasses import dataclass
from email.message import EmailMessage

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class EmailDeliveryResult:
    configured: bool
    sent: bool
    detail: str


def build_frontend_link(path: str, token: str) -> str:
    """Build a safe verification/recovery link using the configured FRONTEND_BASE_URL."""
    base = (get_settings().frontend_base_url or "http://localhost:5173").strip().rstrip("/")
    clean_path = "/" + path.lstrip("/")
    query = urllib.parse.urlencode({"token": token})
    return f"{base}{clean_path}?{query}"


def send_email(
    *,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
) -> EmailDeliveryResult:
    """Send an email over configured SMTP, or honestly report when email delivery is unconfigured."""
    settings = get_settings()
    if not settings.email_delivery_configured:
        return EmailDeliveryResult(
            configured=False,
            sent=False,
            detail="Email delivery is not configured on the server (set SMTP_HOST and SMTP_FROM_EMAIL).",
        )

    msg = EmailMessage()
    from_name = settings.smtp_from_name.strip()
    from_addr = settings.smtp_from_email.strip()
    msg["From"] = f"{from_name} <{from_addr}>" if from_name else from_addr
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    try:
        ctx = ssl.create_default_context()
        if settings.smtp_use_ssl:
            with smtplib.SMTP_SSL(settings.smtp_host.strip(), settings.smtp_port, timeout=10, context=ctx) as client:
                if settings.smtp_username.strip() and settings.smtp_password:
                    client.login(settings.smtp_username.strip(), settings.smtp_password)
                client.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host.strip(), settings.smtp_port, timeout=10) as client:
                client.ehlo()
                if settings.smtp_use_tls:
                    client.starttls(context=ctx)
                    client.ehlo()
                if settings.smtp_username.strip() and settings.smtp_password:
                    client.login(settings.smtp_username.strip(), settings.smtp_password)
                client.send_message(msg)
        return EmailDeliveryResult(configured=True, sent=True, detail="Email sent.")
    except Exception as exc:
        logger.warning("SMTP email delivery failed for %s: %s", to_email, type(exc).__name__)
        return EmailDeliveryResult(
            configured=True,
            sent=False,
            detail=f"Email delivery failed ({type(exc).__name__}). Please verify SMTP settings.",
        )


def send_verification_email(*, to_email: str, full_name: str, token: str, is_email_change: bool = False) -> EmailDeliveryResult:
    link = build_frontend_link("/verify-email", token)
    ttl_hours = get_settings().email_verification_ttl_hours
    action_text = "confirm your new email address" if is_email_change else "verify your email address"
    subject = "Verify your email — VE AI Lead Research"
    text_body = (
        f"Hello {full_name},\n\n"
        f"Please {action_text} for your VE AI Lead Research account by opening the link below:\n\n"
        f"{link}\n\n"
        f"This single-use link expires in {ttl_hours} hour(s). If you did not request this, you can safely ignore this message.\n"
    )
    return send_email(to_email=to_email, subject=subject, text_body=text_body)


def send_password_reset_email(*, to_email: str, full_name: str, token: str) -> EmailDeliveryResult:
    link = build_frontend_link("/reset-password", token)
    ttl_minutes = get_settings().password_reset_ttl_minutes
    subject = "Reset your password — VE AI Lead Research"
    text_body = (
        f"Hello {full_name},\n\n"
        f"We received a request to reset your VE AI Lead Research password. Open the link below to set a new password:\n\n"
        f"{link}\n\n"
        f"This single-use link expires in {ttl_minutes} minute(s). If you did not request a password reset, no changes were made.\n"
    )
    return send_email(to_email=to_email, subject=subject, text_body=text_body)
