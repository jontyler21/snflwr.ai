"""Incident escalation: parent alerts, crisis text, websocket broadcast (mixin).

Extracted verbatim from the former monolithic safety/incident_logger.py.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Sequence

import core.profile_manager.field_crypto as field_crypto
from core.email_crypto import get_email_crypto
from core.local_day import say_when
from safety import alerts_to_send, crisis_risk
from safety.alert_guidance import guidance_for, is_topic_note
from safety.crisis_referral_counter import REFERRAL_INCIDENT_TYPES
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
    more: Sequence[str] = (),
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
    said = " ".join((what_happened, *(line.format(child=child_name) for line in more)))
    return f"{severity_text}: {said} {steps} (Incident #{incident_id})"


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
        self,
        profile_id: str,
        incident_id: int,
        severity: str,
        incident_type: str,
        *,
        cannot_wait: bool = False,
    ):
        """
        Send parent alert for major/critical incidents

        Args:
            profile_id: Child profile ID
            incident_id: Incident ID
            severity: Incident severity
            incident_type: Type of incident
            cannot_wait: A risk of suicide with a plan or an attempt (crisis_risk.py)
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
            child_name = self._name_in_alerts(result[0], for_staff)
            child_age = result[0]["age"]

            more = crisis_risk.for_adults(
                urgent=cannot_wait,
                again=self._is_not_the_first(
                    profile_id, incident_id, severity, incident_type, for_staff
                ),
            )

            # Create in-app alert
            alert_message = self._format_alert_message(
                child_name,
                child_age,
                severity,
                incident_type,
                incident_id,
                for_staff=for_staff,
                more=more,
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

            address = self._address_for_alerts(parent_id)
            if address:
                facts = {
                    "to": alerts_to_send.PARENT,
                    "incident_id": incident_id,
                    "incident_type": incident_type,
                    "severity": severity,
                    "more": more,
                }
                # Kept until it was sent. A topic note is not: it is on the dashboard, and
                # nobody is in danger.
                kept = (
                    None
                    if is_topic_note(incident_type)
                    else alerts_to_send.keep(profile_id, facts)
                )
                self._email_alert(address, child_name, facts, kept, for_staff=for_staff)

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

    def _is_not_the_first(
        self,
        profile_id: str,
        incident_id: int,
        severity: str,
        incident_type: str,
        for_staff: bool,
    ) -> bool:
        """Was there an alert about a risk of suicide before, that this reader got too?

        Not within the last hour, because a child often writes several messages. Staff only
        hear when the school's safety contact can't, so they don't learn of the others.
        """
        if (
            for_staff
            or severity != "critical"
            or incident_type not in REFERRAL_INCIDENT_TYPES
        ):
            return False
        now = datetime.now(timezone.utc)
        types = sorted(REFERRAL_INCIDENT_TYPES)
        marks = ", ".join("?" for _ in types)
        try:
            earlier = self.db.execute_query(
                "SELECT 1 FROM safety_incidents WHERE profile_id = ? "  # nosec B608
                "AND incident_id <> ? AND severity = 'critical' AND timestamp >= ? "
                f"AND timestamp < ? AND incident_type IN ({marks}) LIMIT 1",
                (
                    profile_id,
                    incident_id,
                    (now - timedelta(days=crisis_risk.AGAIN_WITHIN_DAYS)).isoformat(),
                    (now - timedelta(hours=1)).isoformat(),
                    *types,
                ),
            )
        except DB_ERRORS as exc:
            # The alert itself must go out.
            logger.warning("could not look for earlier alerts (%s)", type(exc).__name__)
            return False
        return bool(earlier)

    def _address_for_alerts(self, parent_id: str) -> Optional[str]:
        """Where alerts about this parent's children go. None when they get no email."""
        email_system = get_email_system()
        if not email_system or not email_system.config.ENABLE_EMAIL_ALERTS:
            return None
        rows = self.db.execute_query(
            "SELECT encrypted_email FROM accounts WHERE parent_id = ?", (parent_id,)
        )
        if not rows or not rows[0]["encrypted_email"]:
            return None
        return get_email_crypto().decrypt_email(rows[0]["encrypted_email"])

    def _email_alert(
        self,
        address: str,
        child_name: str,
        facts: Dict[str, Any],
        kept: Optional[alerts_to_send.KeptAlert],
        *,
        for_staff: bool,
        again: bool = False,
    ) -> None:
        """Queue the email about one incident."""
        incident_id = facts["incident_id"]
        written_at = kept.written_at if kept else datetime.now(timezone.utc)
        get_email_system().send_safety_alert(
            parent_email=address,
            child_name=child_name,
            incident_type=facts["incident_type"],
            severity=facts["severity"],
            incident_id=incident_id,
            timestamp=say_when(written_at),
            for_staff=for_staff,
            written_at=written_at,
            may_be_sent=lambda: self._may_be_sent(incident_id, kept),
            on_success=kept.done if kept else None,
            on_failure=kept.not_sent if kept else None,
            again=again,
            # A version before this one kept none.
            more=facts.get("more", ()),
        )
        logger.info(
            "Email alert queued for parent (encrypted storage)"
        )  # Don't log actual email

    def _may_be_sent(
        self, incident_id: int, kept: Optional[alerts_to_send.KeptAlert]
    ) -> bool:
        """False when the report was taken back while its email was waiting."""
        try:
            there = self.db.execute_query(
                "SELECT 1 FROM safety_incidents WHERE incident_id = ?", (incident_id,)
            )
        except DB_ERRORS as e:
            # It may be about the parent, and it is on the dashboard if it isn't.
            logger.warning("An alert waits for the database (%s)", type(e).__name__)
            if kept is not None:
                kept.not_sent()
            return kept is None
        if not there:
            if kept is not None:
                kept.done()
            return False
        return kept is None or kept.may_be_sent()

    def email_again(self, kept: alerts_to_send.KeptAlert) -> None:
        """One more try for an alert whose email was not sent. See alerts_to_send."""
        profile = self.db.execute_query(
            "SELECT parent_id, name, encrypted_name FROM child_profiles "
            "WHERE profile_id = ?",
            (kept.profile_id,),
        )
        if not profile:
            kept.done()
            return
        address = self._address_for_alerts(profile[0]["parent_id"])
        if not address:
            kept.not_sent()  # the account may get one
            return
        for_staff = alerts_go_to_staff(self.db, kept.profile_id)
        self._email_alert(
            address,
            self._name_in_alerts(profile[0], for_staff),
            kept.what,
            kept,
            for_staff=for_staff,
            again=True,
        )

    @staticmethod
    def _name_in_alerts(profile, for_staff: bool) -> str:
        return field_crypto.decrypt_name(
            field_crypto.col(profile, "encrypted_name"),
            field_crypto.col(profile, "name"),
        ) or ("A student" if for_staff else "Your child")

    def _format_alert_message(
        self,
        child_name: str,
        child_age: int,
        severity: str,
        incident_type: str,
        incident_id: int,
        *,
        for_staff: bool = False,
        more: Sequence[str] = (),
    ) -> str:
        """Format the alert for a parent, or for the school staff who get it"""
        return alert_message(
            child_name,
            severity,
            incident_type,
            incident_id,
            for_staff=for_staff,
            more=more,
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
