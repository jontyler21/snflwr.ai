# safety/incident_logger/__init__.py  (was safety/incident_logger.py — decomposed)
"""
Safety Incident Logging and Reporting System
Comprehensive tracking, analysis, and reporting of safety incidents with real-time WebSocket notifications.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from config import safety_config
from core.email_crypto import get_email_crypto
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS, DB_INTEGRITY_ERRORS
from storage.encryption import encryption_manager
from utils.logger import get_logger, log_safety_incident, sanitize_log_value

try:
    from cryptography.fernet import InvalidToken
except ImportError:
    InvalidToken = Exception  # type: ignore[misc,assignment]

logger = get_logger(__name__)

from safety.incident_logger.escalation import _IncidentEscalationMixin, tell_operator
from safety.incident_logger.models import (
    SafetyIncident,
    get_email_system,
    get_websocket_manager,
)
from safety.incident_logger.queries import _IncidentQueryMixin


class IncidentLogger(_IncidentQueryMixin, _IncidentEscalationMixin):
    """
    Comprehensive safety incident logging and reporting system.
    Read methods live in _IncidentQueryMixin; escalation in
    _IncidentEscalationMixin; write/lifecycle below.
    """

    def __init__(self, db=None):
        """Initialize incident logger

        Accept an optional `db` for test injection. If not provided, use module
        level `db_manager` singleton.
        """
        self.db = db or db_manager
        self.encryption = encryption_manager

        logger.info("Incident logger initialized")

    def log_incident(
        self,
        profile_id: str,
        incident_type: str,
        severity: str,
        content_snippet: str,
        metadata: Optional[Dict] = None,
        session_id: Optional[str] = None,
        send_alert: bool = True,
    ) -> Tuple[bool, Optional[int]]:
        """
        Log a safety incident and optionally send parent alert

        Args:
            profile_id: Child profile ID
            session_id: Session ID if applicable
            incident_type: Type/category of incident
            severity: Severity level ('minor', 'major', 'critical')
            content_snippet: Sample of concerning content
            metadata: Additional context information
            send_alert: Whether to send parent alert (default True)

        Returns:
            Tuple of (success, incident_id or None)
        """
        try:
            # Validate severity
            if severity not in ["minor", "major", "critical"]:
                logger.error(f"Invalid severity: {severity}")
                return False, None

            # SB 243 §22603: count 988 referrals in a table that outlives
            # incident retention. Before the insert, so a failed insert still
            # counts the referral the child already saw. Never raises.
            from safety import crisis_referral_counter

            crisis_referral_counter.record(self.db, incident_type)

            # Encrypt content snippet for privacy
            encrypted_snippet = self.encryption.encrypt_string(content_snippet[:500])

            # Encrypt metadata if present
            encrypted_metadata = None
            if metadata:
                encrypted_metadata = self.encryption.encrypt_dict(metadata)

            timestamp = datetime.now(timezone.utc).isoformat()

            def insert(
                profile: Optional[str], session: Optional[str], details: Optional[str]
            ) -> None:
                self.db.execute_write(
                    """
                INSERT INTO safety_incidents (
                    profile_id, session_id, incident_type, severity,
                    content_snippet, timestamp, parent_notified,
                    resolved, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                        profile,
                        session,
                        incident_type,
                        severity,
                        encrypted_snippet,
                        timestamp,
                        False,
                        False,
                        details,
                    ),
                )

            try:
                try:
                    insert(profile_id, session_id, encrypted_metadata)
                except DB_INTEGRITY_ERRORS:
                    if session_id is None:
                        raise
                    # The session may be gone (a deleted or withheld chat). The parent
                    # has to be told all the same, so keep the child and drop the chat.
                    session_id = None
                    insert(profile_id, None, encrypted_metadata)
            except DB_INTEGRITY_ERRORS:
                # profile_id isn't a valid child_profiles reference (synthetic /
                # unknown / deleted). A crisis must never be dropped: record it
                # UNLINKED (profile_id NULL) with the original id preserved.
                logger.warning(
                    "Incident profile_id %r is not a valid profile — recording "
                    "unlinked (crisis preserved).",
                    sanitize_log_value(profile_id),
                )
                unlinked_meta = dict(metadata or {})
                unlinked_meta["original_profile_id"] = profile_id
                insert(None, None, self.encryption.encrypt_dict(unlinked_meta))
                # No valid profile -> no parent can be notified. For
                # major/critical severities the operator alert is the ONLY
                # escalation path.
                if severity in ("major", "critical"):
                    tell_operator(
                        subject=f"Unlinked {severity} incident recorded ({incident_type})",
                        description=(
                            f"A {severity} safety incident (type={incident_type}) was "
                            f"recorded UNLINKED because profile "
                            f"{sanitize_log_value(profile_id)!r} had no valid child_profiles "
                            "reference — no parent can be notified. Review immediately."
                        ),
                    )
                return True, None  # no linked profile -> no incident-id lookup/alert

            # This row and not the child's latest one, which another process may have
            # added since. Encrypting the same words twice gives different text.
            result = self.db.execute_query(
                "SELECT incident_id FROM safety_incidents "
                "WHERE profile_id = ? AND timestamp = ? AND content_snippet = ?",
                (profile_id, timestamp, encrypted_snippet),
            )

            if result:
                incident_id = result[0]["incident_id"]
                logger.info(
                    f"Incident logged: ID {sanitize_log_value(incident_id)!r}, severity: {severity!r}, profile: {sanitize_log_value(profile_id)!r}"
                )

                # Broadcast incident via WebSocket for real-time monitoring
                self._broadcast_incident_websocket(
                    profile_id, incident_id, severity, incident_type, content_snippet
                )

                # Send parent alert for major/critical incidents
                if send_alert and severity in ["major", "critical"]:
                    self._send_parent_alert(
                        profile_id, incident_id, severity, incident_type
                    )

                return True, incident_id

            return False, None

        except DB_ERRORS as e:
            logger.error(f"Failed to log incident: {e}")
            log_safety_incident(incident_type, profile_id, content_snippet, severity)
            # Fail-safe: a crisis incident must never be silently dropped. The DB
            # insert can fail for a profile-less session whose synthetic
            # profile_id can't satisfy the FK we keep for COPPA cascade-delete.
            # For major/critical severities, escalate to a human via an operator
            # alert. The safety log file keeps the type and severity, not the words.
            if severity in ("major", "critical"):
                tell_operator(
                    subject=f"Crisis incident could not be recorded ({incident_type})",
                    description=(
                        f"A {severity} safety incident (type={incident_type}) "
                        f"for profile {sanitize_log_value(profile_id)!r} failed "
                        f"to persist to the database ({e}). It is captured in "
                        "the safety incident log file. Review immediately."
                    ),
                )
            return False, None

    def delete_incident(self, incident_id: int) -> bool:
        """Remove an incident and its alert. False when the database failed.

        For a report that turned out to be about the parent after it was filed.
        """
        try:
            self.db.execute_write(
                "DELETE FROM parent_alerts WHERE related_incident_id = ?",
                (incident_id,),
            )
            self.db.execute_write(
                "DELETE FROM safety_incidents WHERE incident_id = ?", (incident_id,)
            )
            return True
        except DB_ERRORS as e:
            logger.error("An incident could not be changed (%s)", type(e).__name__)
            return False

    def replace_words(self, incident_id: int, words: str) -> bool:
        """Put ``words`` in place of what the child wrote. False when that failed."""
        try:
            self.db.execute_write(
                "UPDATE safety_incidents SET content_snippet = ?, metadata = NULL "
                "WHERE incident_id = ?",
                (self.encryption.encrypt_string(words), incident_id),
            )
            return True
        except DB_ERRORS as e:
            logger.error("An incident could not be changed (%s)", type(e).__name__)
            return False

    def mark_parent_notified(self, incident_id: int) -> bool:
        """
        Mark incident as parent-notified

        Args:
            incident_id: Incident identifier

        Returns:
            True if successful
        """
        try:
            self.db.execute_write(
                """
                UPDATE safety_incidents
                SET parent_notified = TRUE, parent_notified_at = ?
                WHERE incident_id = ?
                """,
                (datetime.now(timezone.utc).isoformat(), incident_id),
            )

            logger.info(f"Incident {incident_id} marked as parent-notified")
            return True

        except DB_ERRORS as e:
            logger.error(f"Failed to mark incident as notified: {e}")
            return False

    def resolve_incident(self, incident_id: int, resolution_notes: str) -> bool:
        """
        Mark incident as resolved

        Args:
            incident_id: Incident identifier
            resolution_notes: Notes on resolution

        Returns:
            True if successful
        """
        try:
            # Encrypt resolution notes for privacy
            encrypted_notes = (
                self.encryption.encrypt_string(resolution_notes)
                if resolution_notes
                else None
            )

            self.db.execute_write(
                """
                UPDATE safety_incidents
                SET resolved = TRUE, resolved_at = ?, resolution_notes = ?
                WHERE incident_id = ?
                """,
                (datetime.now(timezone.utc).isoformat(), encrypted_notes, incident_id),
            )

            logger.info(f"Incident {sanitize_log_value(incident_id)!r} resolved")
            return True

        except DB_ERRORS as e:
            logger.error(f"Failed to resolve incident: {e}")
            return False

    def cleanup_old_incidents(self, retention_days: Optional[int] = None):
        """
        Clean up old resolved incidents

        Args:
            retention_days: Days to retain (uses config default if not specified)
        """
        try:
            retention_days = retention_days or safety_config.SAFETY_LOG_RETENTION_DAYS
            cutoff_date = (
                datetime.now(timezone.utc) - timedelta(days=retention_days)
            ).isoformat()

            # Delete old resolved incidents
            self.db.execute_write(
                """
                DELETE FROM safety_incidents
                WHERE resolved = TRUE AND resolved_at < ?
                """,
                (cutoff_date,),
            )

            logger.info(f"Cleaned up incidents older than {retention_days} days")

        except DB_ERRORS as e:
            logger.error(f"Failed to cleanup old incidents: {e}")


# Singleton instance


incident_logger = IncidentLogger()


# Export public interface
__all__ = ["IncidentLogger", "SafetyIncident", "incident_logger"]
