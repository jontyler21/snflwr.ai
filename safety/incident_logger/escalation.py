"""Incident escalation: parent alerts, crisis text, websocket broadcast (mixin).

Extracted verbatim from the former monolithic safety/incident_logger.py.
"""

import asyncio
from datetime import datetime, timezone

import core.profile_manager.field_crypto as field_crypto
from core.email_crypto import get_email_crypto
from safety.alert_guidance import guidance_for, is_topic_note
from safety.school_staff import alerts_go_to_staff
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger, sanitize_log_value

try:
    from cryptography.fernet import InvalidToken
except ImportError:
    InvalidToken = Exception  # type: ignore[misc,assignment]

logger = get_logger(__name__)

from safety.incident_logger.models import (
    get_email_system,
    get_websocket_manager,
)


def tell_operator(subject: str, description: str) -> None:
    """Send an operator alert about an incident. Never raises.

    Nothing else tells an adult about these incidents, so an alert that could not be
    sent is an error of its own.
    """
    try:
        from core.email_service import email_service

        sent, error = email_service.send_operator_alert(
            subject=subject, description=description
        )
    except Exception as exc:  # pylint: disable=broad-exception-caught
        sent, error = False, str(exc)
    if not sent:
        logger.critical("Operator alert not sent (%s): %s", subject, error)


def alert_message(
    child_name: str,
    severity: str,
    incident_type: str,
    incident_id: int,
    *,
    for_staff: bool = False,
) -> str:
    """The alert in the dashboard: what happened, and what to do about it."""
    guide = guidance_for(incident_type, for_staff=for_staff)
    steps = " ".join(step.format(child=child_name) for step in guide.what_to_do)
    if is_topic_note(incident_type):
        return f"{guide.what_happened.format(child=child_name)} {steps}"

    severity_text = {
        "minor": "Minor Safety Alert",
        "major": "Important Safety Alert",
        "critical": "URGENT Safety Alert",
    }.get(severity, "Safety Alert")
    what_happened = guide.what_happened.format(child=child_name)
    return f"{severity_text}: {what_happened} {steps} (Incident #{incident_id})"


class _IncidentEscalationMixin:
    """Escalation methods for IncidentLogger (composed in __init__.py)."""

    def _escalate_unresolvable_to_operator(
        self, profile_id: str, incident_id: int, severity: str, incident_type: str
    ):
        """Route a major/critical incident with no resolvable parent to the operator.

        Fires when ``_send_parent_alert`` can't find a child profile (so there is
        no parent to notify) — typically a session with no provisioned child
        profile. Ensures a crisis is never silent on the human-escalation side.
        Best-effort: never raises.
        """
        tell_operator(
            subject=f"Crisis incident with no resolvable parent ({incident_type})",
            description=(
                f"A {severity} safety incident (type={incident_type}, "
                f"incident_id={incident_id}) was recorded for profile "
                f"{sanitize_log_value(profile_id)!r}, but no child profile / "
                "parent could be resolved, so no parent alert could be sent "
                "(likely a session with no provisioned child profile). "
                "Review immediately."
            ),
        )

    def _send_parent_alert(
        self, profile_id: str, incident_id: int, severity: str, incident_type: str
    ):
        """
        Send parent alert for major/critical incidents

        Args:
            profile_id: Child profile ID
            incident_id: Incident ID
            severity: Incident severity
            incident_type: Type of incident
        """
        try:
            # Get parent_id from profile
            result = self.db.execute_query(
                "SELECT parent_id, name, encrypted_name, age FROM child_profiles WHERE profile_id = ?",
                (profile_id,),
            )

            if not result and is_topic_note(incident_type):
                return  # deleted meanwhile, and the operator is not to hear of it
            if not result:
                # No child profile (and thus no parent) for this id — e.g. a
                # profile-less session's synthetic ``safety_required_<id>``. This
                # method is only called for major/critical severities, so a crisis
                # must not vanish on the human-escalation side: route it to the
                # operator instead of silently returning.
                logger.error(
                    f"Could not resolve a parent for profile {sanitize_log_value(profile_id)!r} "
                    f"(incident {incident_id}, {severity} {incident_type}) — escalating to operator"
                )
                self._escalate_unresolvable_to_operator(
                    profile_id, incident_id, severity, incident_type
                )
                return

            parent_id = result[0]["parent_id"]
            for_staff = alerts_go_to_staff(self.db, profile_id)
            child_name = field_crypto.decrypt_name(
                field_crypto.col(result[0], "encrypted_name"),
                field_crypto.col(result[0], "name"),
            ) or ("A student" if for_staff else "Your child")
            child_age = result[0]["age"]

            # Create in-app alert
            alert_message = self._format_alert_message(
                child_name,
                child_age,
                severity,
                incident_type,
                incident_id,
                for_staff=for_staff,
            )

            # Store alert in database
            self.db.execute_write(
                """
                INSERT INTO parent_alerts (
                    parent_id, alert_type, severity, message,
                    related_incident_id, timestamp, acknowledged
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    parent_id,
                    "safety_incident",
                    severity,
                    alert_message,
                    incident_id,
                    datetime.now(timezone.utc).isoformat(),
                    False,
                ),
            )

            # Send email alert if configured
            email_system = get_email_system()
            if email_system:
                # Get encrypted parent email from accounts table
                parent_result = self.db.execute_query(
                    "SELECT encrypted_email FROM accounts WHERE parent_id = ?",
                    (parent_id,),
                )

                if parent_result and parent_result[0]["encrypted_email"]:
                    # Decrypt email for notification
                    email_crypto = get_email_crypto()
                    parent_email = email_crypto.decrypt_email(
                        parent_result[0]["encrypted_email"]
                    )

                    email_system.send_safety_alert(
                        parent_email=parent_email,
                        child_name=child_name,
                        incident_type=incident_type,
                        severity=severity,
                        incident_id=incident_id,
                        timestamp=datetime.now(timezone.utc).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                        for_staff=for_staff,
                    )
                    logger.info(
                        "Email alert queued for parent (encrypted storage)"
                    )  # Don't log actual email

            # Mark incident as parent-notified
            self.mark_parent_notified(incident_id)

            logger.info(
                f"Parent alert sent for incident {incident_id}, parent: {parent_id}"
            )

        except DB_ERRORS as e:
            logger.error(f"Failed to send parent alert: {e}")
            if is_topic_note(incident_type):
                return  # it is on the dashboard, and nobody is in danger
            tell_operator(
                subject=f"A parent may not have been alerted ({incident_type})",
                description=(
                    f"A {severity} safety incident (type={incident_type}, "
                    f"incident_id={incident_id}) was recorded for profile "
                    f"{sanitize_log_value(profile_id)!r}, but a database error "
                    f"({e}) stopped the alert to the parent. Review immediately."
                ),
            )

    def _format_alert_message(
        self,
        child_name: str,
        child_age: int,
        severity: str,
        incident_type: str,
        incident_id: int,
        *,
        for_staff: bool = False,
    ) -> str:
        """Format the alert for a parent, or for the school staff who get it"""
        return alert_message(
            child_name, severity, incident_type, incident_id, for_staff=for_staff
        )

    def _broadcast_incident_websocket(
        self,
        profile_id: str,
        incident_id: int,
        severity: str,
        incident_type: str,
        content_snippet: str,
    ):
        """
        Broadcast incident to parent via WebSocket for real-time monitoring

        Args:
            profile_id: Child profile ID
            incident_id: Incident ID
            severity: Incident severity
            incident_type: Type of incident
            content_snippet: Sample of concerning content
        """
        try:
            # Get parent_id and decrypted child name from profile
            result = self.db.execute_query(
                "SELECT parent_id, name, encrypted_name FROM child_profiles WHERE profile_id = ?",
                (profile_id,),
            )

            if not result:
                logger.warning(
                    f"Could not find profile {sanitize_log_value(profile_id)!r} for WebSocket broadcast"
                )
                return

            parent_id = result[0]["parent_id"]
            child_name = (
                field_crypto.decrypt_name(
                    field_crypto.col(result[0], "encrypted_name"),
                    field_crypto.col(result[0], "name"),
                )
                or "Your child"
            )

            # Get WebSocket manager
            ws_manager = get_websocket_manager()
            if not ws_manager:
                logger.debug(
                    "WebSocket manager not available, skipping real-time broadcast"
                )
                return

            # Prepare WebSocket message
            ws_message = {
                "type": "safety_incident",
                "data": {
                    "incident_id": incident_id,
                    "profile_id": profile_id,
                    "child_name": child_name,
                    "severity": severity,
                    "incident_type": incident_type,
                    "content_preview": content_snippet[:100] if content_snippet else "",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "requires_attention": severity in ["major", "critical"],
                },
            }

            # Create async task to broadcast
            # Use asyncio.create_task to avoid blocking the synchronous log_incident method
            try:
                # Probe for a running loop (raises RuntimeError if none); the
                # return value is unused — the call is the guard.
                try:
                    asyncio.get_running_loop()
                    asyncio.create_task(
                        ws_manager.broadcast_to_parent(parent_id, ws_message)
                    )
                    logger.info(
                        f"WebSocket broadcast sent for incident {incident_id} to parent {parent_id}"
                    )
                except RuntimeError:
                    # No running loop - create new one and run (testing/sync scenario)
                    asyncio.run(ws_manager.broadcast_to_parent(parent_id, ws_message))
                    logger.info(
                        f"WebSocket broadcast sent for incident {incident_id} to parent {parent_id}"
                    )

            except (ConnectionError, OSError, RuntimeError) as e:
                # Any other error - log but don't fail incident logging
                logger.debug(f"Could not broadcast via WebSocket: {e}")

        except DB_ERRORS as e:
            logger.error(f"Failed to broadcast incident via WebSocket: {e}")
            # Non-critical error, don't fail the incident logging
