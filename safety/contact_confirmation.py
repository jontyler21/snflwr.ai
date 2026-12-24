"""Find out whether the adult named in SAFETY_CONTACT_EMAIL can be reached there.

A mail server accepts an email to a mistyped address, so a report would be lost without
anybody noticing. When an address is new, snflwr.ai emails it a code. That person passes
the code to whoever set snflwr.ai up, who types it on the admin page or on the server.

The email is the same for every installation and says nothing about any child.

Until the code is typed:

* Reports are still sent to the address. It was typed twice and is most likely right, and
  nobody else hears of them.
* A school's tutor stays closed (``tutor_may_open`` in safety/safety_contact.py).
* The dashboard, the admin page, startup and ``deploy.sh --status`` say so.

What is known is one row of ``system_settings``. It belongs to one mailbox, so naming
somebody else starts again.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Callable, Optional

from core.contact_address import contact_address, same_mailbox
from core.mailed_code import new_code, same_code
from storage.database import db_manager
from storage.encryption import encryption_manager
from utils import once
from utils.logger import get_logger
from utils.try_again import try_again

logger = get_logger(__name__)

_SETTING = "safety_contact_confirmation"

# Eight workers start at once, and only one of them writes the email. The others look
# again later (utils/try_again.py), in case that one was stopped before it was sent.
_ASKING_S = 300.0
# How often somebody can have the email sent again.
_SEND_AGAIN_AFTER_S = 60.0
# How soon the other workers notice that the code was typed.
_LOOK_AGAIN_S = 10.0


@dataclass(frozen=True)
class _Known:
    mailbox: str
    code: str  # encrypted
    sent_at: Optional[str] = None
    confirmed_at: Optional[str] = None


def _mailbox(address: str) -> str:
    return hashlib.sha256(same_mailbox(address).encode()).hexdigest()


def _asking(mailbox: str) -> str:
    """The claim of the one worker that is sending the first email."""
    return f"contact-confirmation:ask:{mailbox}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ContactConfirmation:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._answer = ("", 0.0, False)  # mailbox, valid until, still waiting

    # --- what is known --------------------------------------------------------

    def waiting(self) -> bool:
        """True when the named adult has not confirmed the address yet.

        Asked for every message at a school, so the answer is remembered: for good once
        it is confirmed. A database fault gives False, because it must neither close a
        school's tutor nor accuse a right address.
        """
        address = contact_address()
        if address is None:
            return False
        mailbox = _mailbox(address)
        with self._lock:
            known, until, waiting = self._answer
            if known == mailbox and time.monotonic() < until:
                return waiting
        try:
            state = self._read(mailbox)
        except Exception as exc:  # noqa: BLE001 - must not break a child's turn
            logger.warning("a setting could not be read (%s)", type(exc).__name__)
            return False
        waiting = state is None or state.confirmed_at is None
        self._remember(mailbox, waiting)
        return waiting

    def sent_at(self) -> Optional[str]:
        """When the mail server took the email with the code, or None."""
        address = contact_address()
        state = self._read(_mailbox(address)) if address else None
        return state.sent_at if state else None

    # --- the email ------------------------------------------------------------

    def ask(self) -> None:
        """Send the code to an address that is new here. Called at every start.

        Never raises. A failure is tried again in the background, and at the next start.
        """
        if not self._ask():
            try_again(self._ask)

    def _ask(self, tried: int = 0) -> bool:
        """True when there is nothing more to do for now."""
        address = contact_address()
        if address is None:
            return True
        mailbox = _mailbox(address)
        claim = _asking(mailbox)
        try:
            state = self._read(mailbox)
            if state and (state.sent_at or state.confirmed_at):
                return True
            if not once.claim(claim, _ASKING_S):
                return False  # another worker is at it: see later whether it worked
        except Exception as exc:  # noqa: BLE001 - never stop the server
            logger.warning("an email could not be prepared (%s)", type(exc).__name__)
            return False

        def failed() -> None:
            once.release(claim)
            try_again(self._ask, tried=tried)

        try:
            if not self._send(address, failed):
                once.release(claim)  # email is off
        except Exception as exc:  # noqa: BLE001 - never stop the server
            logger.warning("an email could not be prepared (%s)", type(exc).__name__)
            once.release(claim)
            return False
        return True

    def send_again(self) -> bool:
        """Send the same code once more. False when that was done a moment ago.

        Raises when the database can't be used.
        """
        address = contact_address()
        if address is None:
            return False
        claim = f"contact-confirmation:again:{_mailbox(address)}"
        if not once.claim(claim, _SEND_AGAIN_AFTER_S):
            return False
        queued = False
        try:
            queued = self._send(address, lambda: once.release(claim))
        finally:
            if not queued:
                once.release(claim)
        return queued

    def _send(self, address: str, on_failure: Callable[[], None]) -> bool:
        from utils.email_alerts import email_alert_system

        mailbox = _mailbox(address)
        state = self._change(mailbox, lambda known: known)
        return email_alert_system.send_contact_confirmation(
            address,
            encryption_manager.decrypt_string(state.code),
            on_success=lambda: self._sent(mailbox),
            on_failure=on_failure,
        )

    def _sent(self, mailbox: str) -> None:
        try:
            self._change(mailbox, lambda known: replace(known, sent_at=_now()))
        except Exception as exc:  # noqa: BLE001 - runs in the thread of all emails
            logger.warning("a setting could not be saved (%s)", type(exc).__name__)
            return  # the claim ends by itself, and then the email is sent once more
        once.release(_asking(mailbox))

    # --- the code -------------------------------------------------------------

    def confirm(self, typed: str) -> bool:
        """True when this is the code that was sent to the address named now.

        Raises when the database can't be used.
        """
        address = contact_address()
        if address is None:
            return False
        mailbox = _mailbox(address)
        state = self._read(mailbox)
        if state is None:
            return False
        if not same_code(typed, encryption_manager.decrypt_string(state.code) or ""):
            return False
        self._change(
            mailbox,
            lambda known: replace(known, confirmed_at=known.confirmed_at or _now()),
        )
        self._remember(mailbox, False)
        logger.info("The adult in SAFETY_CONTACT_EMAIL has confirmed the address")
        return True

    # --- storage --------------------------------------------------------------

    def _remember(self, mailbox: str, waiting: bool) -> None:
        until = time.monotonic() + _LOOK_AGAIN_S if waiting else float("inf")
        with self._lock:
            self._answer = (mailbox, until, waiting)

    @staticmethod
    def _stored() -> Optional[str]:
        rows = db_manager.execute_query(
            "SELECT setting_value FROM system_settings WHERE setting_key = ?",
            (_SETTING,),
        )
        return rows[0]["setting_value"] if rows else None

    def _read(self, mailbox: str) -> Optional[_Known]:
        """What is known about this mailbox, or None when it is new here."""
        return self._parse(self._stored(), mailbox)

    @staticmethod
    def _parse(stored: Optional[str], mailbox: str) -> Optional[_Known]:
        if not stored:
            return None
        known = _Known(**json.loads(stored))
        # A code that a changed encryption key can't open is as good as none, unless it
        # has done its work already.
        if known.mailbox != mailbox or not (
            known.confirmed_at or encryption_manager.decrypt_string(known.code)
        ):
            return None
        return known

    def _change(self, mailbox: str, change: Callable[[_Known], _Known]) -> _Known:
        """Save ``change`` of what is known, unless another worker was faster.

        Then its work is read and changed instead, so that no code that was already
        sent is lost.
        """
        for _attempt in range(10):
            stored = self._stored()
            known = self._parse(stored, mailbox) or _Known(
                mailbox, encryption_manager.encrypt_string(new_code())
            )
            wanted = change(known)
            value = json.dumps(asdict(wanted))
            if value == stored or self._swap(stored, value):
                return wanted
        raise RuntimeError("the setting is being changed by somebody else")

    @staticmethod
    def _swap(old: Optional[str], new: str) -> bool:
        if old is None:
            return bool(
                db_manager.execute_write(
                    "INSERT INTO system_settings "
                    "(setting_key, setting_value, setting_type, description, updated_at) "
                    "VALUES (?, ?, 'json', ?, ?) ON CONFLICT (setting_key) DO NOTHING",
                    (
                        _SETTING,
                        new,
                        "Whether the adult in SAFETY_CONTACT_EMAIL confirmed the address",
                        _now(),
                    ),
                )
            )
        return bool(
            db_manager.execute_write(
                "UPDATE system_settings SET setting_value = ?, updated_at = ? "
                "WHERE setting_key = ? AND setting_value = ?",
                (new, _now(), _SETTING, old),
            )
        )


contact_confirmation = ContactConfirmation()
