"""Tell one adult outside the home when a child reports harm by somebody at home.

Such a report is held back from the parent account (safety/turn_report.py), so
without this nobody would hear about it. The family names the adult at setup, with
``SAFETY_CONTACT_EMAIL``: a school counselor or a doctor, for example. Not a relative,
because a report can be about one.

That adult must not have an account here. A dashboard parent who is named would be told
that a report exists, which is what holding it back prevents. A parent can sign up, or
change their address, after setup, so the address is checked again for each email. A
refused email leaves no trace: startup, the dashboard and ``deploy.sh --status`` warn
about the address itself, whether or not a child ever reported anything.

The email says that the child may need help and what to do. It never repeats the
child's words, because it can be forwarded, and because on a home server it is sent
through the family's own mail account.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Iterator, Optional, Tuple

import core.profile_manager.field_crypto as field_crypto
from config import system_config
from core.email_crypto import get_email_crypto
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS
from utils import once
from utils.logger import get_logger

logger = get_logger(__name__)

# A child who tells us keeps talking. One message an hour is enough to act on.
REPEAT_AFTER_S = 3600.0

# Waits before trying again when the database or the mail queue fails. Nobody else hears
# of the report.
_RETRY_AFTER_S = (5.0, 60.0, 600.0)

_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def same_mailbox(address: str) -> str:
    """The address in a form that is equal for everything that reaches one mailbox."""
    local, _, domain = (address or "").strip().lower().rpartition("@")
    domain = domain.rstrip(".")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def _account_addresses() -> Iterator[str]:
    """Every address that a parent or an administrator here signs in or is mailed with."""
    yield from (
        system_config.ADMIN_EMAIL or "",
        system_config.SMTP_USERNAME or "",
        system_config.SMTP_FROM_EMAIL or "",
    )
    crypto = get_email_crypto()
    for row in db_manager.execute_query(
        "SELECT username, email, encrypted_email FROM accounts"
    ):
        yield row["username"] or ""
        yield row["email"] or ""
        if row["encrypted_email"]:
            yield crypto.decrypt_email(row["encrypted_email"]) or ""


def belongs_to_an_account(address: str) -> bool:
    """True when somebody who has an account here would read mail to ``address``.

    Raises when the accounts can't be read, so that the caller has to decide.
    """
    wanted = same_mailbox(address)
    return any(same_mailbox(known) == wanted for known in _account_addresses() if known)


class SafetyContact:
    """Sends the notice, at most once an hour for each child, whichever process asks."""

    # How long the dashboard may show an old answer. Emails never use it.
    _REMEMBER_S = 60.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._checked: Tuple[str, float, bool] = ("", 0.0, False)

    @staticmethod
    def address() -> Optional[str]:
        """The configured address, or None when it is unset or unusable."""
        value = (system_config.SAFETY_CONTACT_EMAIL or "").strip()
        return value if _ADDRESS.fullmatch(value) else None

    def problem(self) -> Optional[str]:
        """Why nobody outside the family would be told: "unset", "has_account" or None."""
        address = self.address()
        if address is None:
            return "unset"
        with self._lock:
            known, until, has_account = self._checked
            if known == address and time.monotonic() < until:
                return "has_account" if has_account else None
        try:
            has_account = belongs_to_an_account(address)
        except Exception as exc:  # noqa: BLE001 - a notice must not break the page
            logger.warning("accounts could not be read (%s)", type(exc).__name__)
            return None
        with self._lock:
            self._checked = (
                address,
                time.monotonic() + self._REMEMBER_S,
                has_account,
            )
        return "has_account" if has_account else None

    def notify(
        self,
        profile_id: Optional[str],
        *,
        suicide_risk: bool = False,
        parent_alerted: bool = False,
        _failures: int = 0,
    ) -> bool:
        """Tell the contact about this child. True when an email was queued.

        A failure is tried again in the background.

        Never raises, and logs nothing that says a child told us something: on a
        home server the parent can read the logs. That includes a refused address.
        """
        address = self.address()
        if address is None or not profile_id:
            return False
        # A risk of suicide is news, also in the hour after another report.
        key = f"safety-contact:{'crisis' if suicide_risk else 'harm'}:{profile_id}"
        claimed = sent = failed = False
        try:
            if belongs_to_an_account(address):
                return False
            claimed = once.claim(key, REPEAT_AFTER_S)
            if not claimed:
                return False
            from utils.email_alerts import email_alert_system

            sent = email_alert_system.send_safety_contact_alert(
                address,
                _child_name(profile_id),
                suicide_risk=suicide_risk,
                parent_alerted=parent_alerted,
            )
        except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
            logger.error("a message could not be queued (%s)", type(exc).__name__)
            failed = True
        if claimed and not sent:
            once.release(key)
        if failed:
            self._after_failure(profile_id, suicide_risk, parent_alerted, _failures)
        return sent

    def _after_failure(
        self, profile_id: str, suicide_risk: bool, parent_alerted: bool, failures: int
    ) -> None:
        """Try again later, and say so to a school when that is no use."""
        if failures < len(_RETRY_AFTER_S):
            again = threading.Timer(
                _RETRY_AFTER_S[failures],
                self.notify,
                args=(profile_id,),
                kwargs={
                    "suicide_risk": suicide_risk,
                    "parent_alerted": parent_alerted,
                    "_failures": failures + 1,
                },
            )
            again.daemon = True  # must not keep the server from stopping
            again.start()
        elif system_config.is_school():
            # At home the operator is the parent, who may be the one it is about. With
            # one child in the family, even "a report exists" would give the child away.
            from safety.incident_logger.escalation import tell_operator

            tell_operator(
                subject="A safety report could not be delivered",
                description=(
                    "A child's report could not be sent to the adult named in "
                    "SAFETY_CONTACT_EMAIL, because of a database or email failure. "
                    "Check the database and the email settings, and ask that adult to "
                    "look out for the students."
                ),
            )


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


def tutor_may_open() -> bool:
    """False in a school that has not named the adult (required by the project owner).

    The routes then answer schoolwork with ``NOT_OPEN_MESSAGE``, after the safety checks,
    so that a child who reports harm still gets help lines. A home is asked to name
    somebody and never made to. An address that belongs to an account only gives a
    warning: otherwise any parent could close the school's tutor by taking it.
    """
    return not system_config.is_school() or SafetyContact.address() is not None


def warn_if_nobody_is_told() -> None:
    """Say at startup when a report about a caregiver would reach no adult."""
    configured = (system_config.SAFETY_CONTACT_EMAIL or "").strip()
    if not tutor_may_open():
        logger.critical(
            "STUDENTS CANNOT USE THE TUTOR YET: SAFETY_CONTACT_EMAIL is %s. Set it to the "
            "email address of the adult who is told when a child reports harm by a parent, "
            "such as a school counselor, and start snflwr.ai again. Until then students "
            "only get help lines.",
            "not an email address" if configured else "not set",
        )
    elif configured and SafetyContact.address() is None:
        logger.error("SAFETY_CONTACT_EMAIL is not an email address, so it is not used.")
    elif not configured:
        logger.warning(
            "SAFETY_CONTACT_EMAIL is not set. If a child says that a parent or another "
            "adult at home is hurting them, the child gets help lines but no adult is told."
        )
    elif not system_config.SMTP_ENABLED:
        logger.warning(
            "SAFETY_CONTACT_EMAIL is set but email is off (SMTP_ENABLED), so that "
            "person can't be told anything."
        )
    elif safety_contact.problem() == "has_account":
        logger.error(
            "SAFETY_CONTACT_EMAIL belongs to somebody who has an account here, so it is "
            "not used. Name an adult outside the family who has no account."
        )


safety_contact = SafetyContact()
