"""Tell one adult outside the home when a child reports harm by somebody at home.

Such a report is held back from the parent account (safety/turn_report.py), so
without this nobody would hear about it. The family names the adult at setup, with
``SAFETY_CONTACT_EMAIL``: a school counselor or a doctor, for example. Not a relative,
because a report can be about one.

The email says that the child may need help and what to do. It never repeats the
child's words, because it can be forwarded, and because on a home server it is sent
through the family's own mail account.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Callable, Dict, Optional

import core.profile_manager.field_crypto as field_crypto
from config import system_config
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger

logger = get_logger(__name__)

# A child who tells us keeps talking. One message an hour is enough to act on.
REPEAT_AFTER_S = 3600.0

_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class SafetyContact:
    """Sends the notice, at most once an hour for each child."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._last: Dict[str, float] = {}

    @staticmethod
    def address() -> Optional[str]:
        """The configured address, or None when it is unset or unusable."""
        value = (system_config.SAFETY_CONTACT_EMAIL or "").strip()
        return value if _ADDRESS.fullmatch(value) else None

    def notify(self, profile_id: Optional[str]) -> bool:
        """Tell the contact about this child. True when an email was queued.

        Never raises, and logs nothing that says a child told us something: on a
        home server the parent can read the logs.
        """
        address = self.address()
        if address is None or not profile_id:
            return False
        now = self._clock()
        with self._lock:
            last = self._last.get(profile_id)
            if last is not None and now - last < REPEAT_AFTER_S:
                return False
        try:
            from utils.email_alerts import email_alert_system

            sent = email_alert_system.send_safety_contact_alert(
                address, _child_name(profile_id)
            )
        except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
            logger.error("a message could not be queued (%s)", type(exc).__name__)
            return False
        if sent:
            with self._lock:
                self._last[profile_id] = now
        return sent


def _child_name(profile_id: str) -> str:
    try:
        rows = db_manager.execute_query(
            "SELECT name, encrypted_name FROM child_profiles WHERE profile_id = ?",
            (profile_id,),
        )
        if rows:
            name = field_crypto.decrypt_name(
                field_crypto.col(rows[0], "encrypted_name"),
                field_crypto.col(rows[0], "name"),
            )
            if name:
                return str(name)
    except DB_ERRORS:
        logger.warning("a profile could not be read")
    return "A child you know"


def warn_if_nobody_is_told() -> None:
    """Say at startup when a report about a caregiver would reach no adult."""
    configured = (system_config.SAFETY_CONTACT_EMAIL or "").strip()
    if configured and SafetyContact.address() is None:
        logger.error("SAFETY_CONTACT_EMAIL is not an email address, so it is not used.")
    elif not configured:
        logger.warning(
            "SAFETY_CONTACT_EMAIL is not set. If a child says that someone in the family "
            "or at home is hurting them, the child gets help lines but no adult is told."
        )
    elif not system_config.SMTP_ENABLED:
        logger.warning(
            "SAFETY_CONTACT_EMAIL is set but email is off (SMTP_ENABLED), so that "
            "person can't be told anything."
        )


safety_contact = SafetyContact()
