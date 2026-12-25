"""Phase 3: Configurable SMTP email delivery for account invitations and password resets.

Supports Gmail SMTP (STARTTLS on port 587 with an App Password) or any standard SMTP server.
Credentials are read strictly from backend environment variables and NEVER logged or exposed.
When SMTP_HOST is unset, delivery is skipped cleanly and the API continues to return the manual
code fallback so existing workflows never break.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from html import escape
import logging
import os
import smtplib
import ssl
from typing import Optional

logger = logging.getLogger("codeclan.mailer")


@dataclass(frozen=True)
class EmailDeliveryResult:
    configured: bool
    sent: bool
    status: str  # "sent" | "not_configured" | "failed"
    message: str


def _smtp_config() -> dict:
    host = os.getenv("SMTP_HOST", "").strip()
    use_ssl = os.getenv("SMTP_USE_SSL", "false").lower() == "true"
    default_port = "465" if use_ssl else "587"
    port = int(os.getenv("SMTP_PORT", default_port))
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    from_addr = os.getenv("SMTP_FROM", "").strip() or user or "CodeClan <no-reply@codeclan.local>"
    use_tls = os.getenv("SMTP_USE_TLS", "true").lower() == "true" and not use_ssl
    timeout = float(os.getenv("SMTP_TIMEOUT_SECONDS", "10"))
    app_url = os.getenv("APP_PUBLIC_URL", "http://localhost:5173").strip().rstrip("/")
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "from_addr": from_addr,
        "use_tls": use_tls,
        "use_ssl": use_ssl,
        "timeout": timeout,
        "app_url": app_url,
    }


def is_smtp_configured() -> bool:
    return bool(_smtp_config()["host"])


def get_smtp_health() -> dict:
    """Return safe, secret-free SMTP configuration status for admin health checks."""
    cfg = _smtp_config()
    host = cfg["host"]
    auth_mode = "none"
    if cfg["user"] and cfg["password"]:
        auth_mode = "username_password"
    elif cfg["user"]:
        auth_mode = "username_only_missing_password"
    transport = "ssl" if cfg["use_ssl"] else ("starttls" if cfg["use_tls"] else "plain")
    warnings = []
    if not host:
        warnings.append("SMTP_HOST is not set; email delivery is disabled (manual code fallback active).")
    if cfg["user"] and not cfg["password"]:
        warnings.append("SMTP_USER is set but SMTP_PASSWORD is empty.")
    if host and transport == "plain":
        warnings.append("Neither SMTP_USE_TLS nor SMTP_USE_SSL is enabled; credentials may be sent unencrypted.")
    return {
        "configured": bool(host),
        "host": host or None,
        "port": cfg["port"],
        "from_address": cfg["from_addr"],
        "username_configured": bool(cfg["user"]),
        "password_configured": bool(cfg["password"]),
        "auth_mode": auth_mode,
        "transport": transport,
        "app_public_url": cfg["app_url"],
        "warnings": warnings,
    }


def test_smtp_connection(send_test_to: Optional[str] = None) -> dict:
    """
    Validate SMTP connectivity, TLS/SSL handshake, and authentication.
    Optionally sends a non-sensitive configuration verification email to `send_test_to`.
    Never returns or logs SMTP_PASSWORD.
    """
    cfg = _smtp_config()
    if not cfg["host"]:
        return {
            "ok": False,
            "status": "not_configured",
            "message": "SMTP_HOST is not configured. Set SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, and SMTP_FROM in .env.",
        }

    try:
        context = ssl.create_default_context()
        if cfg["use_ssl"]:
            with smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=cfg["timeout"], context=context) as server:
                server.ehlo()
                if cfg["user"]:
                    server.login(cfg["user"], cfg["password"])
                if send_test_to:
                    msg = EmailMessage()
                    msg["Subject"] = "CodeClan SMTP Configuration Test"
                    msg["From"] = cfg["from_addr"]
                    msg["To"] = send_test_to
                    msg.set_content(
                        "This is a verification email from CodeClan confirming that department SMTP delivery is working.\n"
                        f"Configured App URL: {cfg['app_public_url']}\n"
                    )
                    server.send_message(msg)
        else:
            with smtplib.SMTP(cfg["host"], cfg["port"], timeout=cfg["timeout"]) as server:
                server.ehlo()
                if cfg["use_tls"]:
                    server.starttls(context=context)
                    server.ehlo()
                if cfg["user"]:
                    server.login(cfg["user"], cfg["password"])
                if send_test_to:
                    msg = EmailMessage()
                    msg["Subject"] = "CodeClan SMTP Configuration Test"
                    msg["From"] = cfg["from_addr"]
                    msg["To"] = send_test_to
                    msg.set_content(
                        "This is a verification email from CodeClan confirming that department SMTP delivery is working.\n"
                        f"Configured App URL: {cfg['app_public_url']}\n"
                    )
                    server.send_message(msg)
        logger.info("smtp_test_ok host=%s port=%s sent_test=%s", cfg["host"], cfg["port"], bool(send_test_to))
        return {
            "ok": True,
            "status": "ok",
            "test_email_sent": bool(send_test_to),
            "message": (
                f"SMTP connection and test email delivery to {send_test_to} succeeded."
                if send_test_to
                else f"SMTP connection and authentication to {cfg['host']}:{cfg['port']} succeeded."
            ),
        }
    except smtplib.SMTPAuthenticationError:
        logger.warning("smtp_test_failed reason=auth_error host=%s", cfg["host"])
        return {
            "ok": False,
            "status": "auth_failed",
            "message": "SMTP authentication failed. Verify SMTP_USER and SMTP_PASSWORD (use an App Password if required).",
        }
    except Exception as exc:
        logger.warning("smtp_test_failed error_type=%s host=%s", type(exc).__name__, cfg["host"])
        return {
            "ok": False,
            "status": "connection_failed",
            "message": f"SMTP connection failed ({type(exc).__name__}). Verify SMTP_HOST, SMTP_PORT, TLS/SSL settings, and outbound firewall rules.",
        }


def _send_email(to_email: str, subject: str, text_body: str, html_body: str, kind: str) -> EmailDeliveryResult:
    cfg = _smtp_config()
    if not cfg["host"]:
        logger.info("email_skipped kind=%s reason=smtp_not_configured", kind)
        return EmailDeliveryResult(
            configured=False,
            sent=False,
            status="not_configured",
            message="SMTP is not configured. Share the one-time code manually.",
        )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["from_addr"]
    msg["To"] = to_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    try:
        context = ssl.create_default_context()
        if cfg["use_ssl"]:
            with smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=cfg["timeout"], context=context) as server:
                if cfg["user"]:
                    server.login(cfg["user"], cfg["password"])
                server.send_message(msg)
        else:
            with smtplib.SMTP(cfg["host"], cfg["port"], timeout=cfg["timeout"]) as server:
                server.ehlo()
                if cfg["use_tls"]:
                    server.starttls(context=context)
                    server.ehlo()
                if cfg["user"]:
                    server.login(cfg["user"], cfg["password"])
                server.send_message(msg)
        # Never log secrets, codes, or passwords — only the event kind and delivery outcome.
        logger.info("email_sent kind=%s host=%s port=%s", kind, cfg["host"], cfg["port"])
        return EmailDeliveryResult(
            configured=True,
            sent=True,
            status="sent",
            message="Email delivered successfully.",
        )
    except Exception as exc:
        logger.warning("email_failed kind=%s error_type=%s", kind, type(exc).__name__)
        return EmailDeliveryResult(
            configured=True,
            sent=False,
            status="failed",
            message="Email delivery failed. Share the one-time code manually as fallback.",
        )


def _format_expiry(expires_at: Optional[datetime]) -> str:
    if not expires_at:
        return "72 hours"
    return expires_at.strftime("%Y-%m-%d %H:%M UTC")


def _wrap_html(title: str, intro: str, code_label: str, code: str, expiry: str, steps_html: str, app_url: str) -> str:
    return f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:24px;background:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0f172a;">
  <div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;overflow:hidden;">
    <div style="background:#0f172a;color:#ffffff;padding:20px 24px;">
      <div style="font-size:18px;font-weight:700;letter-spacing:0.3px;">CodeClan</div>
      <div style="font-size:12px;color:#94a3b8;margin-top:2px;">AIDS Department Collaborative Coding Workspace</div>
    </div>
    <div style="padding:24px;">
      <h2 style="margin:0 0 12px;font-size:20px;color:#0f172a;">{escape(title)}</h2>
      <p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#334155;">{intro}</p>
      <div style="background:#f1f5f9;border:1px dashed #94a3b8;border-radius:8px;padding:16px;text-align:center;margin:20px 0;">
        <div style="font-size:12px;text-transform:uppercase;letter-spacing:0.6px;color:#64748b;margin-bottom:6px;">{escape(code_label)}</div>
        <div style="font-family:Consolas,monospace;font-size:18px;font-weight:700;color:#0f172a;word-break:break-all;">{escape(code)}</div>
        <div style="font-size:12px;color:#64748b;margin-top:8px;">Valid until: {escape(expiry)} (one-time use)</div>
      </div>
      <div style="font-size:14px;line-height:1.6;color:#334155;">{steps_html}</div>
      <p style="margin:20px 0 0;font-size:13px;color:#64748b;">Workspace URL: <a href="{escape(app_url)}" style="color:#2563eb;">{escape(app_url)}</a></p>
    </div>
    <div style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:14px 24px;font-size:12px;color:#64748b;">
      If you did not expect this email, you can safely ignore it. Never share this code with anyone.
    </div>
  </div>
</body>
</html>"""


def send_invite_email(
    to_email: str,
    name: str,
    role: str,
    invite_code: str,
    expires_at: Optional[datetime],
) -> EmailDeliveryResult:
    cfg = _smtp_config()
    expiry = _format_expiry(expires_at)
    role_label = role.capitalize()
    subject = f"You're invited to CodeClan ({role_label} account)"
    text_body = (
        f"Hello {name},\n\n"
        f"An administrator has provisioned a CodeClan {role_label} account for {to_email}.\n\n"
        f"One-time activation code: {invite_code}\n"
        f"Expires: {expiry}\n\n"
        f"How to activate:\n"
        f"1. Open {cfg['app_url']}\n"
        f"2. Switch to 'Create Account' / 'Activate Invite'\n"
        f"3. Enter your email ({to_email}), this invite code, and choose a strong password.\n\n"
        f"-- CodeClan (AIDS Department Workspace)\n"
    )
    html_body = _wrap_html(
        title=f"Welcome to CodeClan, {name}!",
        intro=f"A <strong>{escape(role_label)}</strong> account has been provisioned for <strong>{escape(to_email)}</strong>.",
        code_label="One-Time Activation Code",
        code=invite_code,
        expiry=expiry,
        steps_html=(
            "<ol style='padding-left:20px;margin:0;'>"
            f"<li>Open <a href='{escape(cfg['app_url'])}'>{escape(cfg['app_url'])}</a>.</li>"
            "<li>Select <strong>Create Account</strong> and enter your email and the activation code above.</li>"
            "<li>Choose a strong password to activate your account.</li>"
            "</ol>"
        ),
        app_url=cfg["app_url"],
    )
    return _send_email(to_email, subject, text_body, html_body, kind="invite")


def send_password_reset_email(
    to_email: str,
    name: str,
    reset_code: str,
    expires_at: Optional[datetime],
) -> EmailDeliveryResult:
    cfg = _smtp_config()
    expiry = _format_expiry(expires_at)
    subject = "CodeClan Password Reset Code"
    text_body = (
        f"Hello {name},\n\n"
        f"A password reset code has been issued for your CodeClan account ({to_email}).\n\n"
        f"One-time reset code: {reset_code}\n"
        f"Expires: {expiry}\n\n"
        f"How to reset your password:\n"
        f"1. Open {cfg['app_url']}\n"
        f"2. Click 'Reset Password'\n"
        f"3. Enter your email, the reset code above, and your new password.\n\n"
        f"Completing the reset will sign out all existing sessions.\n\n"
        f"-- CodeClan (AIDS Department Workspace)\n"
    )
    html_body = _wrap_html(
        title="Password Reset Requested",
        intro=f"Hello {escape(name)}, a one-time password reset code was issued for <strong>{escape(to_email)}</strong>.",
        code_label="One-Time Reset Code",
        code=reset_code,
        expiry=expiry,
        steps_html=(
            "<ol style='padding-left:20px;margin:0;'>"
            f"<li>Open <a href='{escape(cfg['app_url'])}'>{escape(cfg['app_url'])}</a> and choose <strong>Reset Password</strong>.</li>"
            "<li>Enter your email, the reset code above, and your new password.</li>"
            "<li>All previous sessions will be signed out automatically once reset.</li>"
            "</ol>"
        ),
        app_url=cfg["app_url"],
    )
    return _send_email(to_email, subject, text_body, html_body, kind="password_reset")
