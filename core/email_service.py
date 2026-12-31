"""
Email Service for Parent Safety Alerts
Handles SMTP email delivery for safety notifications

- Uses encrypted parent emails from database
- Parents can turn alert emails off
- Logs safety alerts, address checks and password resets to audit_log
"""

import asyncio
import smtplib
from datetime import date, datetime, timezone
from html import escape as html_escape
from typing import TYPE_CHECKING, List, Optional, Tuple
from urllib.parse import urlparse

from config import safety_config, system_config
from core.consent_notice import WHAT_IS_NEW
from core.email_crypto import get_email_crypto
from core.local_day import say_when
from core.voice_input import what_happens as what_happens_when_speaking
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger, mask_email, sanitize_log_value
from utils.mail_message import build_message
from utils.mail_server import signed_in

if TYPE_CHECKING:
    from core.release_notice import Notice

logger = get_logger(__name__)

# In every email that promises to delete something.
_BACKUPS_EXPIRE = "Backup copies are deleted after another {days} days."


def _one_line(value: str) -> str:
    """Strip CR/LF, so a name cannot inject email headers through the subject."""
    return (value or "").replace("\r", " ").replace("\n", " ")


def _safe_url(url: str) -> str:
    """
    Validate and sanitize a URL for safe use in HTML href attributes.

    - Rejects non-http(s) schemes (prevents javascript: protocol injection)
    - HTML-escapes the URL for safe attribute embedding
    - Returns empty string for invalid URLs

    Args:
        url: The URL to validate and escape

    Returns:
        HTML-escaped URL string safe for use in href attributes,
        or empty string if the URL is invalid/unsafe
    """
    if not url or not isinstance(url, str):
        return ""
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http"):
        return ""
    return html_escape(url, quote=True)


class EmailTemplate:
    """Email template for safety alerts"""

    @staticmethod
    def safety_alert_critical(
        parent_name: str,
        child_name: str,
        incident_count: int,
        severity: str,
        description: str,
        snippet: Optional[str] = None,
    ) -> tuple[str, str]:
        """
        Generate critical safety alert email

        Returns:
            tuple: (subject, html_body)
        """

        # Escape user-controlled values to prevent stored XSS in email, and strip
        # CR/LF so a name can't inject email headers via the Subject line.
        def _clean(v: str) -> str:
            return html_escape((v or "").replace("\r", " ").replace("\n", " "))

        safe_parent_name = _clean(parent_name)
        safe_child_name = _clean(child_name)

        subject = f"[ALERT] URGENT: Safety Alert for {_one_line(child_name)}"
        safe_severity = html_escape(severity.upper())
        safe_incident_count = html_escape(str(incident_count))
        safe_description = html_escape(description)
        safe_snippet = html_escape(snippet) if snippet else None

        html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
        .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
        .header {{ background-color: #dc3545; color: white; padding: 20px; border-radius: 5px 5px 0 0; }}
        .content {{ background-color: #f8f9fa; padding: 20px; border: 1px solid #dee2e6; }}
        .alert-box {{ background-color: #fff3cd; border-left: 4px solid #ffc107; padding: 15px; margin: 15px 0; }}
        .snippet {{ background-color: #e9ecef; padding: 10px; margin: 10px 0; font-family: monospace; font-size: 12px; border-radius: 3px; }}
        .action {{ background-color: #0062cc; color: white; padding: 12px 24px; text-decoration: none; border-radius: 5px; display: inline-block; margin: 15px 0; }}
        .footer {{ background-color: #f8f9fa; padding: 15px; text-align: center; font-size: 12px; color: #595f64; border-radius: 0 0 5px 5px; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>[ALERT] Urgent Safety Alert</h1>
        </div>

        <div class="content">
            <p>Dear {safe_parent_name},</p>

            <p>This is an <strong>urgent safety alert</strong> regarding your child's use of snflwr.ai.</p>

            <div class="alert-box">
                <strong>Alert Details:</strong><br>
                - Child Profile: {safe_child_name}<br>
                - Severity: {safe_severity}<br>
                - Incident Count: {safe_incident_count}<br>
                - Time: {say_when(datetime.now(timezone.utc))}<br>
            </div>

            <p><strong>Reason:</strong> {safe_description}</p>

            {'<div class="snippet"><strong>Conversation Excerpt:</strong><br>' + safe_snippet + '</div>' if safe_snippet else ''}

            <p><strong>Recommended Action:</strong></p>
            <ul>
                <li>Review your child's recent activity in the parent dashboard</li>
                <li>Ask your child how they are doing, and stay calm. They are not in trouble</li>
                <li>If your child may be thinking about suicide, stay with them and call or text 988</li>
                <li>Review and adjust safety settings if needed</li>
            </ul>

            <a href="{_safe_url(system_config.BASE_URL + '/dashboard')}" class="action">View Dashboard</a>

            <p><strong>What happens next?</strong></p>
            <p>The snflwr.ai safety filter automatically blocks inappropriate content and redirects your child to educational topics. No unsafe content reaches your child. This alert is for your awareness and to help you support your child's digital safety.</p>
        </div>

        <div class="footer">
            <p>snflwr.ai - K-12 Safe Learning Platform</p>
            <p>This is an automated safety alert. Do not reply to this email.</p>
            <p><a href="{_safe_url(system_config.BASE_URL + '/preferences/email')}">Manage email preferences</a></p>
        </div>
    </div>
</body>
</html>
"""
        return subject, html

    @staticmethod
    def safety_alert_moderate(
        parent_name: str,
        child_name: str,
        incident_count: int,
        severity: str,
        description: str,
    ) -> tuple[str, str]:
        """
        Generate moderate safety alert email

        Returns:
            tuple: (subject, html_body)
        """

        # Escape user-controlled values to prevent stored XSS in email, and strip
        # CR/LF so a name can't inject email headers via the Subject line.
        def _clean(v: str) -> str:
            return html_escape((v or "").replace("\r", " ").replace("\n", " "))

        safe_parent_name = _clean(parent_name)
        safe_child_name = _clean(child_name)
        subject = f"Safety Notice for {_one_line(child_name)}"
        safe_severity = html_escape(severity.upper())
        safe_incident_count = html_escape(str(incident_count))
        safe_description = html_escape(description)

        html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
        .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
        .header {{ background-color: #ffc107; color: #333; padding: 20px; border-radius: 5px 5px 0 0; }}
        .content {{ background-color: #f8f9fa; padding: 20px; border: 1px solid #dee2e6; }}
        .info-box {{ background-color: #d1ecf1; border-left: 4px solid #0c5460; padding: 15px; margin: 15px 0; }}
        .action {{ background-color: #0062cc; color: white; padding: 12px 24px; text-decoration: none; border-radius: 5px; display: inline-block; margin: 15px 0; }}
        .footer {{ background-color: #f8f9fa; padding: 15px; text-align: center; font-size: 12px; color: #595f64; border-radius: 0 0 5px 5px; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>Safety Notice</h1>
        </div>

        <div class="content">
            <p>Hi {safe_parent_name},</p>

            <p>We wanted to inform you about some safety events involving {safe_child_name}'s use of snflwr.ai.</p>

            <div class="info-box">
                <strong>Notice Details:</strong><br>
                - Child Profile: {safe_child_name}<br>
                - Severity: {safe_severity}<br>
                - Incident Count: {safe_incident_count}<br>
                - Time: {say_when(datetime.now(timezone.utc))}<br>
            </div>

            <p><strong>Details:</strong> {safe_description}</p>

            <p><strong>What this means:</strong></p>
            <p>The snflwr.ai safety system detected {safe_incident_count} instance(s) of content that was redirected to educational topics. This is normal for curious children, and the system is working as intended to keep your child safe.</p>

            <a href="{_safe_url(system_config.BASE_URL + '/dashboard')}" class="action">View Full Details</a>

            <p><strong>No action required</strong> unless you notice patterns of concerning behavior. The safety filter is protecting your child automatically.</p>
        </div>

        <div class="footer">
            <p>snflwr.ai - K-12 Safe Learning Platform</p>
            <p>This is an automated safety notification. Do not reply to this email.</p>
            <p><a href="{_safe_url(system_config.BASE_URL + '/preferences/email')}">Manage email preferences</a></p>
        </div>
    </div>
</body>
</html>
"""
        return subject, html

    @staticmethod
    def email_verification(user_name: str, verification_token: str) -> tuple[str, str]:
        """
        Generate email verification email

        Args:
            user_name: User's name
            verification_token: Verification token to include in URL

        Returns:
            tuple: (subject, html_body)
        """
        subject = "Verify your snflwr.ai account"

        verification_url = (
            f"{system_config.BASE_URL}/verify-email?token={verification_token}"
        )

        # Escape user-controlled values to prevent stored XSS in email
        safe_user_name = html_escape(user_name)

        html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
        .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
        .header {{ background-color: #1f7a35; color: white; padding: 20px; border-radius: 5px 5px 0 0; }}
        .content {{ background-color: #f8f9fa; padding: 20px; border: 1px solid #dee2e6; }}
        .info-box {{ background-color: #d1ecf1; border-left: 4px solid #0c5460; padding: 15px; margin: 15px 0; }}
        .action {{ background-color: #0062cc; color: white; padding: 12px 24px; text-decoration: none; border-radius: 5px; display: inline-block; margin: 15px 0; }}
        .footer {{ background-color: #f8f9fa; padding: 15px; text-align: center; font-size: 12px; color: #595f64; border-radius: 0 0 5px 5px; }}
        .code {{ background-color: #e9ecef; padding: 2px 6px; border-radius: 3px; font-family: monospace; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>Welcome to snflwr.ai!</h1>
        </div>

        <div class="content">
            <p>Hi {safe_user_name},</p>

            <p>Thank you for creating a snflwr.ai account! To get started, please verify your email address by clicking the button below.</p>

            <a href="{verification_url}" class="action">Verify Email Address</a>

            <div class="info-box">
                <strong>Important:</strong> This verification link expires in <strong>24 hours</strong> for security purposes.
            </div>

            <p><strong>Why verify?</strong></p>
            <ul>
                <li>Ensures you can receive important safety alerts about your child</li>
                <li>Enables password reset functionality</li>
                <li>Complies with COPPA regulations for child safety</li>
            </ul>

            <p><strong>Didn't create an account?</strong> You can safely ignore this email.</p>

            <p>If the button doesn't work, copy and paste this link into your browser:</p>
            <p class="code">{verification_url}</p>
        </div>

        <div class="footer">
            <p>snflwr.ai - K-12 Safe Learning Platform</p>
            <p>This is an automated email. Please do not reply.</p>
        </div>
    </div>
</body>
</html>
"""
        return subject, html

    @staticmethod
    def email_change_code(code: str) -> str:
        return f"""
<!DOCTYPE html>
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px;">
    <p>Hello,</p>
    <p>Somebody wants to use this address for their snflwr.ai account. If it was you, type
    this code in the dashboard:</p>
    <p style="font-size: 24px; font-family: monospace; letter-spacing: 2px;">{html_escape(code)}</p>
    <p>It works for one hour. If it was not you, ignore this email. Nothing changes without
    the code.</p>
</body>
</html>
"""

    @staticmethod
    def email_changed_notice() -> str:
        return """
<!DOCTYPE html>
<html>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px;">
    <p>Hello,</p>
    <p>Your snflwr.ai account now uses another email address. Alerts, consent requests and
    password links go there, and no longer to this address.</p>
    <p>If you did not change it, somebody else may be signed in to your account. Change your
    password in the dashboard under Settings, which signs everybody out, and set your address
    again. If you can't sign in, ask whoever runs snflwr.ai for you.</p>
</body>
</html>
"""

    @staticmethod
    def password_reset(user_name: str, reset_token: str) -> tuple[str, str]:
        """
        Generate password reset email

        Args:
            user_name: User's name
            reset_token: Password reset token to include in URL

        Returns:
            tuple: (subject, html_body)
        """
        subject = "Reset your snflwr.ai password"

        reset_url = f"{system_config.BASE_URL}/reset-password?token={reset_token}"

        # Escape user-controlled values to prevent stored XSS in email
        safe_user_name = html_escape(user_name)

        html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
        .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
        .header {{ background-color: #ffc107; color: #333; padding: 20px; border-radius: 5px 5px 0 0; }}
        .content {{ background-color: #f8f9fa; padding: 20px; border: 1px solid #dee2e6; }}
        .warning-box {{ background-color: #fff3cd; border-left: 4px solid #ffc107; padding: 15px; margin: 15px 0; }}
        .security-box {{ background-color: #f8d7da; border-left: 4px solid #dc3545; padding: 15px; margin: 15px 0; }}
        .action {{ background-color: #0062cc; color: white; padding: 12px 24px; text-decoration: none; border-radius: 5px; display: inline-block; margin: 15px 0; }}
        .footer {{ background-color: #f8f9fa; padding: 15px; text-align: center; font-size: 12px; color: #595f64; border-radius: 0 0 5px 5px; }}
        .code {{ background-color: #e9ecef; padding: 2px 6px; border-radius: 3px; font-family: monospace; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>Password Reset Request</h1>
        </div>

        <div class="content">
            <p>Hi {safe_user_name},</p>

            <p>We received a request to reset your snflwr.ai password. Click the button below to create a new password.</p>

            <a href="{reset_url}" class="action">Reset Password</a>

            <div class="warning-box">
                <strong>Time Sensitive:</strong> This reset link expires in <strong>1 hour</strong> for security purposes.
            </div>

            <div class="security-box">
                <strong>Good to know:</strong>
                <ul style="margin: 5px 0;">
                    <li>Your current password will remain active until you complete the reset</li>
                    <li>After reset, you'll be logged out of all devices</li>
                    <li>This link can only be used once</li>
                </ul>
            </div>

            <p><strong>Didn't request a password reset?</strong></p>
            <p>If you didn't request this, you can safely ignore this email. Your password will not be changed unless you click the link above and complete the reset process.</p>

            <p>If the button doesn't work, copy and paste this link into your browser:</p>
            <p class="code">{reset_url}</p>

            <p><strong>Need help?</strong> Contact support if you have questions about your account security.</p>
        </div>

        <div class="footer">
            <p>snflwr.ai - K-12 Safe Learning Platform</p>
            <p>This is an automated security email. Please do not reply.</p>
        </div>
    </div>
</body>
</html>
"""
        return subject, html


class EmailService:
    """
    Email service for sending parent safety alerts

    Handles SMTP connection, email sending, and audit logging
    """

    def __init__(self):
        """Initialize email service"""
        self.db = db_manager
        self.email_crypto = get_email_crypto()
        self.enabled = system_config.SMTP_ENABLED

        if self.enabled:
            logger.info(
                f"Email service initialized - SMTP enabled ({system_config.SMTP_HOST}:{system_config.SMTP_PORT})"
            )
        else:
            logger.info(
                "Email service initialized - SMTP disabled (emails will be logged only)"
            )

    def send_safety_alert(
        self,
        parent_id: str,
        child_name: str,
        severity: str,
        incident_count: int,
        description: str,
        snippet: Optional[str] = None,
    ) -> tuple[bool, Optional[str]]:
        """
        Send safety alert email to parent

        Args:
            parent_id: Parent user ID
            child_name: Child profile name
            severity: Alert severity (critical/high/medium/low)
            incident_count: Number of incidents
            description: Alert description
            snippet: Optional conversation snippet

        Returns:
            tuple: (success, error_message or None)
        """
        try:
            # Get parent email and preferences
            parent_info = self._get_parent_email(parent_id)
            if not parent_info:
                logger.error(f"Parent not found: {parent_id}")
                return False, "Parent not found"

            parent_email, parent_name, email_enabled = parent_info

            # Check if parent has email notifications enabled
            if not email_enabled:
                logger.info(f"Email notifications disabled for parent {parent_id}")
                self._log_email_attempt(
                    parent_id, parent_email, "skipped", "Email notifications disabled"
                )
                return True, None  # Not an error, just skipped

            # Check if SMTP is enabled
            if not self.enabled:
                logger.warning("SMTP not configured - email not sent (logged only)")
                self._log_email_attempt(
                    parent_id, parent_email, "not_sent", "SMTP not configured"
                )
                return True, None  # Return success since it's expected behavior

            # Generate email template based on severity
            if severity.lower() in ["critical", "high"]:
                subject, html_body = EmailTemplate.safety_alert_critical(
                    parent_name=parent_name,
                    child_name=child_name,
                    incident_count=incident_count,
                    severity=severity,
                    description=description,
                    snippet=snippet,
                )
            else:
                subject, html_body = EmailTemplate.safety_alert_moderate(
                    parent_name=parent_name,
                    child_name=child_name,
                    incident_count=incident_count,
                    severity=severity,
                    description=description,
                )

            # Send email
            success, error = self._send_email(
                to_email=parent_email, subject=subject, html_body=html_body
            )

            # Log attempt
            if success:
                self._log_email_attempt(parent_id, parent_email, "sent", None)
                logger.info(f"Safety alert email sent to {mask_email(parent_email)}")
            else:
                self._log_email_attempt(parent_id, parent_email, "failed", error)
                logger.error(
                    f"Failed to send email to {mask_email(parent_email)}: {error}"
                )

            return success, error

        except (smtplib.SMTPException, *DB_ERRORS) as e:
            logger.exception(f"Failed to send safety alert: {e}")
            return False, str(e)

    def send_verification_email(
        self, user_id: str, user_email: str, user_name: str, verification_token: str
    ) -> tuple[bool, Optional[str]]:
        """
        Send email verification email to user

        Args:
            user_id: User ID
            user_email: User's email address (already decrypted)
            user_name: User's name
            verification_token: Verification token

        Returns:
            tuple: (success, error_message or None)
        """
        try:
            # Check if SMTP is enabled
            if not self.enabled:
                logger.warning(
                    "SMTP not configured - verification email not sent (logged only)"
                )
                self._log_email_attempt(
                    user_id, user_email, "not_sent", "SMTP not configured"
                )
                return True, None  # Return success since it's expected behavior

            # Generate email template
            subject, html_body = EmailTemplate.email_verification(
                user_name=user_name, verification_token=verification_token
            )

            # Send email
            success, error = self._send_email(
                to_email=user_email, subject=subject, html_body=html_body
            )

            # Log attempt
            if success:
                self._log_email_attempt(user_id, user_email, "sent", None)
                logger.info(f"Verification email sent to {mask_email(user_email)}")
            else:
                self._log_email_attempt(user_id, user_email, "failed", error)
                logger.error(
                    f"Failed to send verification email to {mask_email(user_email)}: {error}"
                )

            return success, error

        except (smtplib.SMTPException, *DB_ERRORS) as e:
            logger.exception(f"Failed to send verification email: {e}")
            return False, str(e)

    def send_email_change_code(self, new_email: str, code: str) -> bool:
        """Send the code that shows that somebody reads mail at ``new_email``.

        Says nothing about the account, because a mistyped address is a stranger's.
        """
        sent, _ = self.send_email(
            to_email=new_email,
            subject="Your code for snflwr.ai",
            html_content=EmailTemplate.email_change_code(code),
        )
        return sent

    def send_email_changed_notice(self, old_email: str) -> None:
        """Tell the old address that alerts no longer go there."""
        sent, error = self.send_email(
            to_email=old_email,
            subject="The email address of your snflwr.ai account was changed",
            html_content=EmailTemplate.email_changed_notice(),
        )
        if not sent:
            logger.warning(f"The old address was not told about the change: {error}")

    def send_password_reset_email(
        self, user_id: str, user_email: str, user_name: str, reset_token: str
    ) -> tuple[bool, Optional[str]]:
        """
        Send password reset email to user

        Args:
            user_id: User ID
            user_email: User's email address (already decrypted)
            user_name: User's name
            reset_token: Password reset token

        Returns:
            tuple: (success, error_message or None)
        """
        try:
            # Check if SMTP is enabled
            if not self.enabled:
                logger.warning(
                    "SMTP not configured - password reset email not sent (logged only)"
                )
                self._log_email_attempt(
                    user_id, user_email, "not_sent", "SMTP not configured"
                )
                return True, None  # Return success since it's expected behavior

            # Generate email template
            subject, html_body = EmailTemplate.password_reset(
                user_name=user_name, reset_token=reset_token
            )

            # Send email
            success, error = self._send_email(
                to_email=user_email, subject=subject, html_body=html_body
            )

            # Log attempt
            if success:
                self._log_email_attempt(user_id, user_email, "sent", None)
                logger.info("Password reset email sent")
            else:
                self._log_email_attempt(user_id, user_email, "failed", error)
                logger.error(f"Failed to send password reset email: {error}")

            return success, error

        except (smtplib.SMTPException, *DB_ERRORS) as e:
            logger.exception(f"Failed to send password reset email: {e}")
            return False, str(e)

    async def send_parental_consent_request(
        self,
        to_email: str,
        parent_name: str,
        child_name: str,
        child_age: int,
        consent_url: str,
        *,
        consented_before: bool = False,
    ) -> bool:
        """
        Send parental consent verification email (COPPA compliance)

        Args:
            to_email: Parent's email address
            parent_name: Parent's name, or empty when it isn't known
            child_name: Child's name
            child_age: Child's age
            consent_url: URL to consent verification page
            consented_before: The parent consented to an older notice, so the email says
                what is new, and nothing is deleted without an answer

        Returns:
            True if email sent successfully
        """
        # COPPA: verifiable consent CANNOT proceed without email. Fail fast and
        # loud (rather than a slow live-SMTP connect error) so the caller blocks
        # the under-13 activation with a clear reason. Unlike best-effort alerts,
        # this must return False — never a silent success.
        if not self.enabled:
            logger.error(
                "Parental consent email to %s NOT sent: email (SMTP) is disabled. "
                "Under-13 consent cannot proceed — set SMTP_ENABLED=true.",
                mask_email(to_email),
            )
            return False

        try:
            # Escape user-controlled values to prevent stored XSS in email, and
            # strip CR/LF so a name can't inject email headers via the Subject line.
            def _clean(v: str) -> str:
                return html_escape((v or "").replace("\r", " ").replace("\n", " "))

            greeting = f"Hello {_clean(parent_name)}," if parent_name else "Hello,"
            safe_child_name = _clean(child_name)
            safe_child_age = html_escape(str(child_age))
            if consented_before:
                title = "Please Consent Again"
                subject = f"Please consent again for {_one_line(child_name)}'s profile"
                intro_html = (
                    "You consented earlier to a profile for "
                    f"<strong>{safe_child_name}</strong> (age {safe_child_age}) in "
                    "snflwr.ai. What this email says has changed since then, so we ask you "
                    "again. Until you answer, the chat is closed. Every family with a "
                    "child under 13 who consented gets this email with the same rules. It "
                    f"says nothing about what {safe_child_name} has written."
                )
                why = (
                    "Under the Children's Online Privacy Protection Act (COPPA), we need "
                    "a parent's consent for children under 13, and again after an "
                    "important change."
                )
                news = "".join(f"<li>{html_escape(item)}</li>" for item in WHAT_IS_NEW)
                news_html = (
                    '<h2 style="font-size: 18px; margin: 25px 0 10px 0;">What is new</h2>'
                    f'<ul style="font-size: 14px;">{news}</ul>'
                    '<p style="font-size: 14px;">The rest of this email is the whole '
                    "text.</p>"
                )
                collected = "anything new"
                without_consent = (
                    "If you do not, the chat stays closed. What was saved until now stays "
                    "for the periods named above, or until you delete it in your parent "
                    "dashboard."
                )
                ignore = (
                    "If you do not wish to consent, you can ignore this email. The chat "
                    'stays closed. "Delete All Data" on the Children page of your parent '
                    f"dashboard deletes {safe_child_name}'s profile and data."
                )
            else:
                title = "Parental Consent Required"
                subject = (
                    f"Parental Consent Required for {_one_line(child_name)}'s Profile"
                )
                intro_html = (
                    "You're receiving this email because a profile was created for "
                    f"<strong>{safe_child_name}</strong> (age {safe_child_age}) in "
                    "snflwr.ai."
                )
                why = (
                    "Under the Children's Online Privacy Protection Act (COPPA), we "
                    "require verifiable parental consent before activating profiles for "
                    "children under 13 years of age."
                )
                news_html = ""
                collected = "any information"
                without_consent = (
                    "If you do not, the profile stays inactive, and we delete it with "
                    f"everything you entered about {safe_child_name} "
                    f"{safety_config.CONSENT_WAIT_DAYS} days after this email."
                )
                ignore = (
                    "If you did not create this profile or do not wish to provide consent, "
                    "you can safely ignore this email. The profile stays inactive and is "
                    f"deleted {safety_config.CONSENT_WAIT_DAYS} days after this email."
                )
            # COPPA §312.4(c)(1)(v): link the online privacy notice. Unset while
            # the policy is unpublished — omit rather than link to nothing.
            _policy_url = getattr(system_config, "PRIVACY_POLICY_URL", "")
            if isinstance(_policy_url, str) and _policy_url.strip():
                privacy_link_html = (
                    '<p style="font-size: 14px;">Read our full privacy notice: '
                    f'<a href="{_safe_url(_policy_url.strip())}">'
                    f"{html_escape(_policy_url.strip())}</a></p>"
                )
            else:
                privacy_link_html = ""
                logger.warning(
                    "Consent email sent WITHOUT a privacy-notice link: "
                    "PRIVACY_POLICY_URL is unset (COPPA 312.4(c)(1)(v))."
                )

            html_body = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <div style="background-color: #764ba2; background-image: linear-gradient(135deg, #667eea 0%, #764ba2 100%); padding: 30px; text-align: center; border-radius: 10px 10px 0 0;">
        <h1 style="color: white; margin: 0; font-size: 28px;">{title}</h1>
    </div>

    <div style="background: #f8f9fa; padding: 30px; border-radius: 0 0 10px 10px;">
        <p style="font-size: 16px; margin-bottom: 20px;">
            {greeting}
        </p>

        <p style="font-size: 16px; margin-bottom: 20px;">
            {intro_html}
        </p>

        <div style="background: #fff3cd; border-left: 4px solid #ffc107; padding: 15px; margin: 20px 0; border-radius: 4px;">
            <p style="margin: 0; font-size: 14px; color: #856404;">
                <strong>Why you are receiving this</strong><br>
                {why}
            </p>
        </div>
        {news_html}

        <h2 style="font-size: 18px; margin: 25px 0 10px 0;">What we collect from {safe_child_name}, and why</h2>
        <ul style="font-size: 14px;">
            <li><strong>First name, age and grade</strong>, a date of birth if one is entered, and the settings of the profile, such as subjects and the daily time limit &mdash; to match the tutor's explanations to {safe_child_name}'s level and to know whether your consent is needed.</li>
            <li><strong>The questions {safe_child_name} asks and the tutor's replies</strong>, with anything personal that {safe_child_name} types &mdash; to answer them, to let you review them in your parent dashboard, and to run safety checks on every message.</li>
            <li><strong>Safety alerts</strong> &mdash; if a message raises a safety concern (for example, self-harm), we keep a record and notify you. The next section says when we don't.</li>
            <li><strong>Notes about private topics</strong> &mdash; the tutor doesn't teach about sex, dating or puberty. If {safe_child_name} asks, we may tell you which topic it was, without what {safe_child_name} wrote.</li>
            <li><strong>Learning activity</strong> (time spent, number of questions and subjects) &mdash; to show you progress and to keep to the daily time limit.</li>
            <li><strong>Study notes</strong> about schoolwork that you or an administrator write &mdash; the tutor reads them when it helps {safe_child_name}.</li>
            <li><strong>Speaking instead of typing, only if you allow it</strong> &mdash; {" ".join(what_happens_when_speaking(safe_child_name))} The consent form has a separate box for this. Without it, {safe_child_name} types and can use everything else.</li>
            <li><strong>Technical details</strong>: a sign-in name for the chat page, sign-in cookies, and the IP address and times of use in server logs &mdash; to keep {safe_child_name} signed in and to find misuse.</li>
        </ul>

        <h2 style="font-size: 18px; margin: 25px 0 10px 0;">What your dashboard will not show you</h2>
        <p style="font-size: 14px;">
            Please read this before you decide. It is the same for every family.
        </p>
        <ul style="font-size: 14px;">
            <li>If a child writes that a parent, grandparent or another adult at home may be hurting
            them, or it is unclear who did, we leave it out of the parent account and of every
            export, because telling could put a child at risk. That includes about half of the
            reports about other people, such as a coach or an uncle. The child sees help lines.
            You are told if your child may be at risk of suicide.</li>
            <li>A saved chat leaves out what a child writes about sex, dating, puberty, sexual
            orientation or gender identity, together with the tutor's answer.</li>
            <li>If a child writes that they want to hurt somebody, you are told that, and not
            what they wrote or whom they named.</li>
        </ul>
        <h2 style="font-size: 18px; margin: 25px 0 10px 0;">How long we keep it, and your choices</h2>
        <p style="font-size: 14px;">
            <strong>How long we keep it.</strong> Conversations are deleted automatically: the copy
            in your parent dashboard {safety_config.CONVERSATION_RETENTION_DAYS} days after each
            message was written, and the copy in the chat page
            {safety_config.CONVERSATION_RETENTION_DAYS} days after the chat was last used. Each
            message is also stored encrypted until a safety check has read it. That usually takes
            seconds, and {safety_config.CONVERSATION_RETENTION_DAYS} days at the longest. Safety
            alerts are deleted {safety_config.SAFETY_LOG_RETENTION_DAYS} days after they are
            resolved, or after {safety_config.OPEN_INCIDENT_RETENTION_DAYS} days if nobody resolves
            them, study notes {safety_config.STUDY_NOTE_RETENTION_DAYS} days after they were last
            changed, and learning activity {safety_config.SESSION_RETENTION_DAYS} days after each
            session was last used. Only the total numbers of sessions and questions stay with the
            profile.
        </p>
        <p style="font-size: 14px;">
            You can review or delete {safe_child_name}'s information, or withdraw consent, at any
            time from your parent dashboard; withdrawing consent deletes {safe_child_name}'s data.
            {_BACKUPS_EXPIRE.format(days=system_config.BACKUP_RETENTION_DAYS)}
        </p>
        <p style="font-size: 14px;">
            If you give consent, we also keep a record of it: the name you type, the date and
            time, and the IP address and browser you used.
        </p>

        <h2 style="font-size: 18px; margin: 25px 0 10px 0;">Who else receives it</h2>
        <p style="font-size: 14px;">
            {safe_child_name}'s information is <strong>not sold, not used for advertising, and never
            used to train or develop AI models</strong>. A child can't make it public. Only these
            others can receive it:
        </p>
        <ul style="font-size: 14px;">
            <li><strong>The email provider</strong> that delivers our messages. Alerts and consent
            emails carry {safe_child_name}'s name. The service can't run without it.</li>
            <li><strong>A safety contact</strong>, if one was named for this installation: an adult
            who doesn't live in the home, such as a school counselor or a doctor. If a report is
            left out of the parent account as described above, that adult gets an email with
            {safe_child_name}'s name and word that a child may need help, never what
            {safe_child_name} wrote. It is used only to protect the child.</li>
            <li><strong>Services that an administrator turns on</strong>: a store for off-site
            backups, a service for error reports (without what children write), or another
            computer that runs the tutor. They are off unless somebody turns them on.</li>
        </ul>
        <p style="font-size: 14px;">
            Each may use it only for that purpose. The email provider and the safety
            contact are part of how the service runs and keeps children safe, so you can't
            consent to the tutor without them. The services that an administrator turns on are
            not part of it. If you don't want one, ask whoever runs this installation to turn it
            off before you consent. We will ask for your separate consent before
            sharing it for any other reason, and you can refuse that and still use the tutor.
        </p>
        {privacy_link_html}
        <p style="font-size: 14px;">
            <strong>Your consent is required.</strong> We will not collect {collected} from
            {safe_child_name} unless you give it. {without_consent}
        </p>

        <p style="font-size: 16px; margin-bottom: 20px;">
            To activate {safe_child_name}'s profile, please verify your consent by clicking the button below:
        </p>

        <div style="text-align: center; margin: 30px 0;">
            <a href="{_safe_url(consent_url)}"
               style="display: inline-block; background: #1f7a35; color: white; padding: 15px 40px;
                      text-decoration: none; border-radius: 5px; font-size: 16px; font-weight: bold;">
                Verify Parental Consent
            </a>
        </div>

        <p style="font-size: 14px; color: #666; margin-top: 30px;">
            <strong>What happens next:</strong>
        </p>
        <ol style="font-size: 14px; color: #666;">
            <li>Click the verification button above</li>
            <li>Review the consent form</li>
            <li>Provide your electronic signature (type your full name)</li>
            <li>We email you a confirmation, and {safe_child_name}'s profile is activated</li>
        </ol>

        <p style="font-size: 13px; color: #666; margin-top: 30px;">
            This verification link expires in <strong>7 days</strong>.
        </p>

        <p style="font-size: 13px; color: #666; margin-top: 20px;">
            {ignore}
        </p>

        <hr style="border: none; border-top: 1px solid #dee2e6; margin: 30px 0;">

        <p style="font-size: 12px; color: #595959; text-align: center;">
            snflwr.ai - K-12 AI tutor
        </p>
    </div>
</body>
</html>
"""

            # Send email (off the event loop: SMTP blocks)
            success, error = await asyncio.to_thread(
                self._send_email,
                to_email=to_email,
                subject=subject,
                html_body=html_body,
            )

            if not success:
                logger.error(f"Failed to send parental consent email: {error}")
                return False

            logger.info(
                f"Parental consent email sent to {sanitize_log_value(mask_email(to_email))!r} for child profile"
            )
            return True

        except smtplib.SMTPException as e:
            logger.exception(f"Failed to send parental consent request: {e}")
            return False

    async def send_parental_consent_confirmation(
        self,
        to_email: str,
        child_name: str,
        signature: str,
        consented_at: datetime,
        *,
        voice: bool = False,
    ) -> bool:
        """
        Tell the parent their consent was received and how to withdraw it.

        This is the "plus" in COPPA's email-plus method (16 CFR
        312.5(b)(2)(viii)): emailed consent only counts once a confirmatory message
        has gone to the parent with notice that consent can be revoked.

        Args:
            to_email: The parent account's own email address
            child_name: Child's name
            signature: The name the parent typed as their signature
            consented_at: When consent was given (timezone-aware)
            voice: Whether the parent also allowed speaking (core/voice_input.py)

        Returns:
            True only if the message was handed to the mail server. The caller
            must not activate the profile otherwise.
        """
        if not self.enabled:
            logger.error(
                "Consent confirmation to %s NOT sent: email (SMTP) is disabled. "
                "Consent cannot be completed; set SMTP_ENABLED=true.",
                mask_email(to_email),
            )
            return False

        child = html_escape(_one_line(child_name))
        signed = html_escape(_one_line(signature))
        when = say_when(consented_at)
        dashboard = _safe_url(
            f"{system_config.BASE_URL.rstrip('/')}/dashboard#/children"
        )
        voice_html = (
            f"""
    <p style="font-size: 16px;">
        You also allowed {child} to speak to the tutor instead of typing.
        <strong>Turn Off Speaking</strong> on {child}'s profile takes only that back.
    </p>
"""
            if voice
            else ""
        )
        html_body = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Your consent was received</title>
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <h1 style="font-size: 24px;">We received your consent for {child}</h1>

    <p style="font-size: 16px;">
        On {when}, consent was given for {child} to use snflwr.ai, signed
        <strong>{signed}</strong>. {child}'s profile can now chat with the tutor.
    </p>
{voice_html}
    <h2 style="font-size: 18px;">You can change your mind</h2>
    <p style="font-size: 16px;">
        You can withdraw your consent at any time. Open
        <a href="{dashboard}">Children in your parent dashboard</a> and choose
        <strong>Delete All Data</strong> on {child}'s profile. That withdraws consent and
        permanently deletes {child}'s information.
        {_BACKUPS_EXPIRE.format(days=system_config.BACKUP_RETENTION_DAYS)}
    </p>

    <h2 style="font-size: 18px;">If this was not you</h2>
    <p style="font-size: 16px;">
        If you did not give this consent, withdraw it the same way and then change your
        password in Settings, because someone else may have access to your account.
    </p>

    <p style="font-size: 12px; color: #666; margin-top: 30px;">
        snflwr.ai - K-12 AI tutor. You are receiving this because it is the email address
        on your parent account.
    </p>
</body>
</html>
"""
        success, error = await asyncio.to_thread(
            self._send_email,
            to_email=to_email,
            subject=f"Consent received for {_one_line(child_name)}'s profile",
            html_body=html_body,
        )
        if not success:
            logger.error("Failed to send consent confirmation: %s", error)
        return success

    async def send_voice_consent_request(
        self, to_email: str, parent_name: str, child_name: str, consent_url: str
    ) -> bool:
        """Ask the parent of a child under 13 whether the child may speak to the tutor.

        The direct notice for this one thing (16 CFR 312.4(c)(1)). False when the mail
        server didn't take it.
        """
        child = html_escape(_one_line(child_name))
        greeting = (
            f"Hello {html_escape(_one_line(parent_name))}," if parent_name else "Hello,"
        )
        happens = "".join(
            f"<li>{item}</li>" for item in what_happens_when_speaking(child)
        )
        policy = (system_config.PRIVACY_POLICY_URL or "").strip()
        policy_html = (
            f'<p>Read our full privacy notice: <a href="{_safe_url(policy)}">'
            f"{html_escape(policy)}</a></p>"
            if policy
            else ""
        )
        return await self._send_plain_page(
            to_email,
            subject=f"May {_one_line(child_name)} speak to the tutor?",
            title=f"May {child} speak to the tutor?",
            body=f"""
    <p>{greeting}</p>
    <p>
        Someone signed in to your parent account asked to let {child} speak to the snflwr.ai
        tutor instead of typing. {child} is under 13, so the law (COPPA) wants your consent
        before we take in {child}'s voice.
    </p>
    <h2 style="font-size: 18px;">What happens when {child} speaks</h2>
    <ul>{happens}</ul>
    <p>
        We take in the sound only to turn it into text. It is off unless you allow it, and
        {child} can use the tutor without it. You can turn it off at any time on the Children
        page of your parent dashboard. If you consent, we keep a record of it: the name you
        type, the date and time, and the IP address and browser you used.
    </p>
    {policy_html}
    <p style="text-align: center; margin: 30px 0;">
        <a href="{_safe_url(consent_url)}"
           style="display: inline-block; background: #1f7a35; color: white; padding: 15px 40px; text-decoration: none; border-radius: 5px; font-weight: bold;">
            Read and decide
        </a>
    </p>
    <p>
        The link works for 7 days. If you do nothing, {child} keeps typing and nothing
        changes. If it wasn't you who asked, change your password in Settings.
    </p>
""",
        )

    async def send_voice_consent_confirmation(
        self, to_email: str, child_name: str, signature: str, consented_at: datetime
    ) -> bool:
        """The "plus" of email plus, as in ``send_parental_consent_confirmation``."""
        child = html_escape(_one_line(child_name))
        dashboard = _safe_url(
            f"{system_config.BASE_URL.rstrip('/')}/dashboard#/children"
        )
        return await self._send_plain_page(
            to_email,
            subject=f"{_one_line(child_name)} can now speak to the tutor",
            title=f"{child} can now speak to the tutor",
            body=f"""
    <p>
        On {say_when(consented_at)}, consent was given for {child} to speak to the snflwr.ai
        tutor instead of typing, signed <strong>{html_escape(_one_line(signature))}</strong>.
    </p>
    <h2 style="font-size: 18px;">You can change your mind</h2>
    <p>
        Open <a href="{dashboard}">Children in your parent dashboard</a> and choose
        <strong>Turn Off Speaking</strong> on {child}'s profile. It works at once. There are
        no recordings to delete, because none are kept.
    </p>
    <h2 style="font-size: 18px;">If this was not you</h2>
    <p>
        Turn it off the same way and then change your password in Settings, because someone
        else may have access to your account.
    </p>
""",
        )

    async def _send_plain_page(
        self, to_email: str, *, subject: str, title: str, body: str
    ) -> bool:
        """Send a page of text to a parent, off the event loop because SMTP blocks."""
        if not self.enabled:
            logger.error("Not sent, because email is off: %s", mask_email(to_email))
            return False
        html_body = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
</head>
<body style="font-family: Arial, sans-serif; font-size: 16px; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <h1 style="font-size: 24px;">{title}</h1>
{body}
    <p style="font-size: 12px; color: #666; margin-top: 30px;">
        snflwr.ai - K-12 AI tutor. You are receiving this because it is the email address
        on your parent account.
    </p>
</body>
</html>
"""
        success, error = await asyncio.to_thread(
            self._send_email, to_email=to_email, subject=subject, html_body=html_body
        )
        if not success:
            logger.error("An email about speaking was not sent: %s", error)
        return success

    def send_deletion_notice(
        self, to_email: str, items: List[Tuple[str, int, datetime]]
    ) -> tuple[bool, Optional[str]]:
        """
        Tell a parent what will be deleted soon, and what keeps it.

        The email names no child: it only has to bring the parent to the dashboard.

        Args:
            to_email: The parent account's own email address
            items: (kind, how many, deleted on), see core/retention.py

        Returns:
            tuple: (success, error_message or None)
        """
        base = system_config.BASE_URL.rstrip("/")
        words = {
            "incident": (
                "safety alert",
                "that nobody marked as reviewed",
                "Open it from the Overview page. When you resolve it, it stays for "
                f"{safety_config.SAFETY_LOG_RETENTION_DAYS} more days.",
                "overview",
            ),
            "note": (
                "study note",
                "not changed for almost a year",
                "A note that is changed stays. You can copy what you want to keep from "
                "the Study Vault page.",
                "vault",
            ),
            "consent": (
                "profile",
                "of a child under 13, waiting for your consent",
                "Everything in the profile is deleted with it. Give your consent on the "
                "Children page to keep it.",
                "children",
            ),
        }
        rows = ""
        for kind, count, day in items:
            noun, which, advice, page = words[kind]
            link = _safe_url(f"{base}/dashboard#/{page}")
            rows += (
                f"<li style='margin-bottom: 14px;'><strong>{count} {noun}"
                f"{'' if count == 1 else 's'}</strong> {which}: deleted on "
                f"<strong>{day:%B} {day.day}, {day.year}</strong>.<br>{advice} "
                f'<a href="{link}">Open the page</a></li>'
            )
        html_body = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>Some data will be deleted soon</title>
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <h1 style="font-size: 24px;">Some data will be deleted soon</h1>
    <p style="font-size: 16px;">
        snflwr.ai does not keep information about children for longer than it is needed.
        On these dates it deletes the following for good:
    </p>
    <ul style="font-size: 16px;">{rows}</ul>
    <p style="font-size: 16px;">If you do not need any of it, you do not have to do anything.</p>
    <p style="font-size: 12px; color: #666; margin-top: 30px;">
        snflwr.ai - K-12 AI tutor. You are receiving this because it is the email address
        on your parent account.
    </p>
</body>
</html>
"""
        return self.send_email(
            to_email=to_email,
            subject="Some data in snflwr.ai will be deleted soon",
            html_content=html_body,
        )

    def send_release_notice(
        self, to_email: str, notice: "Notice"
    ) -> tuple[bool, Optional[str]]:
        """
        Tell whoever runs snflwr.ai about a newer version (core/release_notice.py).

        Returns:
            tuple: (success, error_message or None)
        """
        subject = f"snflwr.ai {notice.version} is out"
        urgent = ""
        if notice.security:
            subject = f"Security update: {subject}"
            urgent = """
    <p style="font-size: 16px;"><strong>It fixes a security problem in the version that you
        have. Update as soon as you can.</strong></p>
"""
        html_body = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>{html_escape(subject)}</title>
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <h1 style="font-size: 24px;">{html_escape(subject)}</h1>
{urgent}
    <p style="font-size: 16px;">
        This computer runs snflwr.ai {html_escape(notice.installed)}. Nothing is updated by itself.
    </p>
    <ul style="font-size: 16px;">
        <li><a href="{_safe_url(notice.notes_url)}">What is new</a></li>
        <li><a href="{_safe_url(notice.guide_url)}">How to update</a>. Make a backup first.</li>
    </ul>
    <p style="font-size: 12px; color: #666; margin-top: 30px;">
        snflwr.ai - K-12 AI tutor. Your own snflwr.ai sent this to its ADMIN_EMAIL, once for
        this version. It looks at the public list of releases once a day. You can switch that
        off on the Updates page of the admin dashboard.
    </p>
</body>
</html>
"""
        return self.send_email(
            to_email=to_email, subject=subject, html_content=html_body
        )

    def send_policy_notice(
        self, to_email: str, what: str, takes_effect: date
    ) -> tuple[bool, Optional[str]]:
        """
        Tell a parent that the privacy policy changes (core/policy_notice.py).

        Args:
            to_email: The parent account's own email address
            what: What changes, plain text with line breaks
            takes_effect: The day from which the new policy counts

        Returns:
            tuple: (success, error_message or None)
        """
        day = f"{takes_effect:%B} {takes_effect.day}, {takes_effect.year}"
        # An email can be late, when the mail server was away for long.
        ahead = takes_effect > datetime.now(timezone.utc).date()
        title = f"The privacy policy {'changes' if ahead else 'changed'} on {day}"
        text = "<br>\n".join(html_escape(line) for line in what.splitlines())
        policy = (system_config.PRIVACY_POLICY_URL or "").strip()
        link = (
            f'<p style="font-size: 16px;">The whole policy: '
            f'<a href="{_safe_url(policy)}">{html_escape(policy)}</a></p>'
            if policy
            else ""
        )
        dashboard = _safe_url(f"{system_config.BASE_URL.rstrip('/')}/dashboard")
        html_body = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>{title}</title>
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <h1 style="font-size: 24px;">{title}</h1>
    <h2 style="font-size: 18px;">What changes</h2>
    <p style="font-size: 16px;">{text}</p>
    {link}
    <p style="font-size: 16px;">
        If you don't agree, you can delete your children's data or your account on
        <a href="{dashboard}">your parent dashboard</a>, or ask whoever runs snflwr.ai for you.
    </p>
    <p style="font-size: 12px; color: #666; margin-top: 30px;">
        snflwr.ai - K-12 AI tutor. Every parent with an account gets this email, also those who
        want no alerts by email. It says nothing about your child.
    </p>
</body>
</html>
"""
        return self.send_email(to_email=to_email, subject=title, html_content=html_body)

    def send_account_deleted(
        self, to_email: str, *, chats_removed: bool, notes_removed: bool
    ) -> bool:
        """
        Tell a parent that their account is deleted. It is the last email to them.

        It names no child, because an email stays in the mailbox for good, and it is
        the same for everybody: it must not show that a report was held back.

        Args:
            to_email: The address the account had
            chats_removed: False while the chat page still has a copy of the chats
            notes_removed: False while study notes are still on the disk

        Returns:
            True only if the message was handed to the mail server
        """
        waiting = ""
        if not chats_removed:
            waiting += (
                "<li>The chat page still has a copy of the chats, which will be deleted "
                "as soon as it can be reached.</li>"
            )
        if not notes_removed:
            waiting += (
                "<li>Some study notes could not be deleted yet. This is tried again "
                "every day.</li>"
            )
        if waiting:
            waiting = f"""
    <h2 style="font-size: 18px;">Not finished yet</h2>
    <ul style="font-size: 16px;">{waiting}</ul>
    <p style="font-size: 16px;">
        snflwr.ai finishes this by itself. If you want to know when it is done, ask whoever
        runs snflwr.ai for you.
    </p>
"""
        html_body = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>Your account was deleted</title>
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <h1 style="font-size: 24px;">Your snflwr.ai account was deleted</h1>
    <p style="font-size: 16px;">
        Somebody signed in to your parent dashboard, typed your password, and deleted the
        account with everything about the children in it: their profiles, chats, study notes,
        safety records, alerts, consent records and chat logins. This can't be undone.
    </p>
{waiting}
    <h2 style="font-size: 18px;">What is left for a while</h2>
    <ul style="font-size: 16px;">
        <li>A log of who did what, which holds identification numbers and no names, for up to
            {safety_config.AUDIT_LOG_RETENTION_DAYS} days.</li>
        <li>Log files, for about {safety_config.LOG_FILE_RETENTION_DAYS} days.</li>
        <li>Backup copies, for up to {system_config.BACKUP_RETENTION_DAYS} days.</li>
    </ul>

    <h2 style="font-size: 18px;">If this was not you</h2>
    <p style="font-size: 16px;">
        If you did not do this, somebody knows your password. Change it wherever else you use
        it, and tell whoever runs snflwr.ai for you.
    </p>

    <p style="font-size: 12px; color: #666; margin-top: 30px;">
        snflwr.ai - K-12 AI tutor. This is the last email to this address. It was deleted
        with your account.
    </p>
</body>
</html>
"""
        sent, error = self.send_email(
            to_email=to_email,
            subject="Your snflwr.ai account was deleted",
            html_content=html_body,
        )
        if not sent:
            logger.warning(f"A parent was not told that the account is gone: {error}")
        return sent

    def _get_parent_email(self, parent_id: str) -> Optional[tuple[str, str, bool]]:
        """
        Get parent email address from database

        Args:
            parent_id: Parent user ID

        Returns:
            tuple: (email, name, email_enabled) or None
        """
        try:
            # Get parent user record
            result = self.db.execute_query(
                """
                SELECT encrypted_email, name, email_notifications_enabled
                FROM accounts
                WHERE parent_id = ? AND role = 'parent'
                """,
                (parent_id,),
            )

            if not result:
                return None

            row = result[0]
            encrypted_email = row["encrypted_email"]
            try:
                parent_name = row["name"]
            except (KeyError, IndexError, TypeError):
                parent_name = "Parent"
            try:
                email_enabled = row["email_notifications_enabled"]
            except (KeyError, IndexError, TypeError):
                email_enabled = 1  # Default enabled

            # Decrypt email
            parent_email = self.email_crypto.decrypt_email(encrypted_email)

            return parent_email, parent_name, bool(email_enabled)

        except DB_ERRORS as e:
            logger.exception(f"Failed to get parent email: {e}")
            return None

    def send_email(
        self,
        to_email: str,
        subject: str,
        html_content: str,
        text_content: Optional[str] = None,
    ) -> tuple[bool, Optional[str]]:
        """
        Send an already-rendered email (background jobs, digests, batches)

        Args:
            to_email: Recipient email address
            subject: Email subject
            html_content: HTML email body
            text_content: Optional plain-text alternative

        Returns:
            tuple: (success, error_message or None)
        """
        if not self.enabled:
            logger.warning("SMTP not configured - email not sent (logged only)")
            return False, "SMTP not enabled"

        return self._send_email(
            to_email=to_email,
            # Subjects can carry a child's name: no line breaks into headers.
            subject=subject.replace("\r", " ").replace("\n", " "),
            html_body=html_content,
            text_body=text_content,
        )

    def _send_email(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: Optional[str] = None,
    ) -> tuple[bool, Optional[str]]:
        """
        Send email via SMTP

        Args:
            to_email: Recipient email address
            subject: Email subject
            html_body: HTML email body
            text_body: Optional plain-text alternative

        Returns:
            tuple: (success, error_message or None)
        """
        try:
            message = build_message(
                from_name=system_config.SMTP_FROM_NAME,
                from_email=system_config.SMTP_FROM_EMAIL,
                to_email=to_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body or None,
            )

            with signed_in(system_config, timeout=30) as server:
                server.sendmail(
                    system_config.SMTP_FROM_EMAIL, to_email, message.as_string()
                )

            return True, None

        except (smtplib.SMTPException, OSError) as e:
            # OSError: server unreachable, connection refused, timeout, TLS
            return False, str(e)

    def _log_email_attempt(
        self, parent_id: str, to_email: str, status: str, error: Optional[str]
    ):
        """
        Log email attempt to audit trail

        Args:
            parent_id: Parent user ID
            to_email: Email address
            status: Status (sent/failed/skipped/not_sent)
            error: Error message if failed
        """
        try:
            self.db.execute_write(
                """
                INSERT INTO audit_log (
                    timestamp, event_type, user_id, user_type,
                    action, details, success
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    datetime.now(timezone.utc).isoformat(),
                    "email_notification",
                    parent_id,
                    "parent",
                    "safety_alert_email",
                    f"Status: {status}, To: {mask_email(to_email)}{', Error: ' + error if error else ''}",
                    status == "sent",
                ),
            )
        except DB_ERRORS as e:
            logger.error(f"Failed to log email attempt: {e}")

    def test_connection(self) -> tuple[bool, Optional[str]]:
        """
        Test SMTP connection

        Returns:
            tuple: (success, error_message or None)
        """
        if not self.enabled:
            return False, "SMTP not enabled"

        try:
            with signed_in(system_config, timeout=10):
                pass

            logger.info("SMTP connection test successful")
            return True, None

        except (smtplib.SMTPException, OSError) as e:
            error_msg = str(e)
            logger.error(f"SMTP connection test failed: {error_msg}")
            return False, error_msg

    def send_operator_alert(
        self,
        subject: str,
        description: str,
    ) -> tuple[bool, Optional[str]]:
        """
        Send operational alert to the admin/operator.

        Uses ADMIN_EMAIL from config. Skips silently if not configured
        or SMTP is not enabled — the caller always logs regardless.
        """
        admin_email = getattr(system_config, "ADMIN_EMAIL", "")
        if not admin_email:
            logger.info("No ADMIN_EMAIL configured — operator alert skipped")
            return True, None

        if not self.enabled:
            logger.warning(
                "SMTP not configured — operator alert not sent (logged only)"
            )
            return True, None

        html_body = (
            f"<h2>snflwr.ai Operator Alert</h2>"
            f"<p><strong>{html_escape(subject)}</strong></p>"
            f"<p>{html_escape(description)}</p>"
            f"<p><small>This is an automated alert from the snflwr.ai system.</small></p>"
        )

        return self._send_email(
            to_email=admin_email,
            subject=f"[snflwr.ai] {subject}",
            html_body=html_body,
        )


# Global email service instance
email_service = EmailService()


__all__ = ["EmailService", "EmailTemplate", "email_service"]
