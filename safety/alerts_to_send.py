"""Keep an alert about a child until the mail server has taken its email.

Without this an email waits in memory only (utils/email_alerts.py), and is lost when the
server stops or the internet is away for longer than a few seconds. For the safety contact
nothing else shows that a child asked for help.

* **An alert is written down when its email is queued**, and removed once it was sent. The
  process that is stopped in between leaves it to the next one that looks.
* **What is kept says what happened, and not the finished email.** That is written again for
  each try, so that it goes to the address that is right by then, and is not sent at all when
  the child was deleted or the report was taken back.
* **It ends after a week.** An alert is no help by then, and the address may be wrong.
* **Nothing tells whom a row is for**, because the parent runs the server at home. All rows
  look the same, their content is encrypted, and no line in a log is about one of them.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from weakref import WeakSet

from storage.conversation_store import conversation_store
from utils import once
from utils.logger import get_logger
from utils.try_again import try_again

logger = get_logger(__name__)

# How often each process looks for alerts that are due.
LOOK_EVERY_S = 5.0
# The process that queued an email has it for this long. Then another one takes it, unless
# the row was removed or put off by then.
_TAKEN_FOR = timedelta(minutes=10)
# After each try that failed. The last one is repeated.
_WAITS = tuple(timedelta(seconds=s) for s in (5, 60, 600, 1800, 3600))
_KEPT_FOR = timedelta(days=7)
# How many emails may be waiting in this process before it takes no more. They are sent
# one after the other, and a mail server that hangs takes a minute for each.
_AT_ONCE = 4

_CLEAN_UP = "alerts-to-send:clean-up"
_ONCE_AN_HOUR = 3600

PARENT, CONTACT = "parent", "contact"

_in_this_process: "WeakSet[KeptAlert]" = WeakSet()


class KeptAlert:
    """One alert that has a row, held by this process. No method raises."""

    def __init__(
        self,
        alert_id: str,
        profile_id: str,
        written_at: datetime,
        due_at: str,
        tries: int,
        what: Dict[str, Any],
    ):
        self.id = alert_id
        self.profile_id = profile_id
        self.written_at = written_at
        self.tries = tries  # those before this one
        self.what = what
        self._due_at = due_at
        self._being_sent = False

    def may_be_sent(self) -> bool:
        """Asked right before the email is sent. False when it must not be any more.

        That is so when the row is gone, for example with the child's profile, or when
        this took so long that another process has the alert now.
        """
        self._being_sent = True
        try:
            return self._put_off(_TAKEN_FOR)
        except Exception as exc:  # noqa: BLE001 - twice is better than never
            logger.warning("could not look up an email (%s)", type(exc).__name__)
            return True

    def done(self) -> None:
        """The email was sent, or is not wanted any more."""

        def delete(_tried: int = 0) -> bool:
            conversation_store.db.execute_write(
                "DELETE FROM alerts_to_send WHERE alert_id = ?", (self.id,)
            )
            return True

        try:
            delete()
        except Exception as exc:  # noqa: BLE001 - or it would be sent again
            logger.warning("a sent email is still kept (%s)", type(exc).__name__)
            try_again(delete)

    def not_sent(self) -> None:
        """Try again later. ``what`` may have changed.

        When this can't be written, the row is due again after ``_TAKEN_FOR``.
        """
        self._being_sent = False
        try:
            self._put_off(_WAITS[min(self.tries, len(_WAITS) - 1)])
        except Exception as exc:  # noqa: BLE001 - never raise into the email thread
            logger.warning("could not put off an email (%s)", type(exc).__name__)

    def send_in(self, wait: timedelta) -> None:
        """Send it that much later, whichever process looks by then.

        When this can't be written, the row is due after ``_TAKEN_FOR``.
        """
        _in_this_process.discard(self)  # or a shutdown would hand it on at once
        try:
            self._put_off(wait)
        except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
            logger.warning("could not put off an email (%s)", type(exc).__name__)

    def leave(self) -> None:
        """Let the next process that looks take it now, unless it is just being sent."""
        if self._being_sent:
            return
        try:
            self._put_off(timedelta(0))
        except Exception as exc:  # noqa: BLE001 - another process waits a little longer
            logger.warning("could not hand on an email (%s)", type(exc).__name__)

    def _put_off(self, wait: timedelta) -> bool:
        """False when the row is gone, or belongs to another process by now."""
        due_at = (_now() + wait).isoformat()
        ours = conversation_store.db.execute_write(
            "UPDATE alerts_to_send SET due_at = ?, content = ? "
            "WHERE alert_id = ? AND due_at = ?",
            (due_at, _sealed(self.what), self.id, self._due_at),
        )
        if ours:
            self._due_at = due_at
        return bool(ours)


def new_id() -> str:
    return secrets.token_hex(16)


def keep(
    profile_id: str, what: Dict[str, Any], alert_id: Optional[str] = None
) -> Optional[KeptAlert]:
    """Write an alert down. None when that failed, or there is no such child."""
    now = _now()
    alert = KeptAlert(
        alert_id or new_id(),
        profile_id,
        now,
        (now + _TAKEN_FOR).isoformat(),
        0,
        what,
    )
    try:
        written = conversation_store.db.execute_write(
            "INSERT INTO alerts_to_send "
            "(alert_id, profile_id, written_at, due_at, content) "
            "SELECT ?, profile_id, ?, ?, ? FROM child_profiles WHERE profile_id = ?",
            (alert.id, now.isoformat(), alert._due_at, _sealed(what), profile_id),
        )
    except Exception as exc:  # noqa: BLE001 - the email is still sent from memory
        logger.warning("could not keep an email (%s)", type(exc).__name__)
        return None
    if not written:
        return None
    _in_this_process.add(alert)
    return alert


# --- afterwards --------------------------------------------------------------------------


async def keep_sending() -> None:
    """Background task: send what is due, until the server stops."""
    while True:
        await asyncio.sleep(LOOK_EVERY_S)
        try:
            await asyncio.to_thread(send_due)
        except Exception as exc:  # noqa: BLE001 - the next round tries again
            logger.warning("could not look for emails to send (%s)", type(exc).__name__)


def send_due() -> None:
    """Queue the emails of the alerts that are due."""
    from utils.email_alerts import email_alert_system

    if once.claim(_CLEAN_UP, _ONCE_AN_HOUR):
        conversation_store.db.execute_write(
            "DELETE FROM alerts_to_send WHERE written_at < ?",
            ((_now() - _KEPT_FOR).isoformat(),),
        )
    if not email_alert_system.config.ENABLE_EMAIL_ALERTS:
        return
    while email_alert_system.email_queue.unfinished_tasks < _AT_ONCE:
        alert = _take()
        if alert is None:
            return
        try:
            _send(alert)
        except Exception as exc:  # noqa: BLE001 - the others must not wait for this one
            logger.warning("could not send an email yet (%s)", type(exc).__name__)
            alert.not_sent()


def try_now() -> bool:
    """Make every alert due that was not sent yet, for the time before an install is removed.

    One that is being sent at this moment may go out twice, which is better than never.
    """
    from safety.safety_contact import safety_contact

    db = conversation_store.db
    for row in db.execute_query("SELECT profile_id, content FROM alerts_to_send"):
        what = json.loads(conversation_store.encryption.decrypt_string(row["content"]))
        if what["to"] == CONTACT:
            safety_contact.end_the_hour(row["profile_id"], what)
    now = _now().isoformat()
    db.execute_write(
        "UPDATE alerts_to_send SET due_at = ? WHERE due_at > ?", (now, now)
    )
    return True


def hand_on() -> None:
    """Leave what was not sent to the next process that looks. For the shutdown."""
    for alert in list(_in_this_process):
        alert.leave()


def _send(alert: KeptAlert) -> None:
    if alert.what["to"] == CONTACT:
        from safety.safety_contact import safety_contact

        safety_contact.send_again(alert)
        return
    from safety.incident_logger import incident_logger

    incident_logger.email_again(alert)


def _take() -> Optional[KeptAlert]:
    """The alert that has waited longest since it was due, for this process alone."""
    db = conversation_store.db
    while True:
        now = _now()
        rows = db.execute_query(
            "SELECT alert_id, profile_id, written_at, due_at, tries, content "
            "FROM alerts_to_send WHERE due_at <= ? ORDER BY due_at LIMIT 1",
            (now.isoformat(),),
        )
        if not rows:
            return None
        row = rows[0]
        due_at = (now + _TAKEN_FOR).isoformat()
        if db.execute_write(
            "UPDATE alerts_to_send SET due_at = ?, tries = tries + 1 "
            "WHERE alert_id = ? AND due_at = ?",
            (due_at, row["alert_id"], row["due_at"]),
        ):
            break
    alert = KeptAlert(
        row["alert_id"],
        row["profile_id"],
        datetime.fromisoformat(row["written_at"]),
        due_at,
        row["tries"] + 1,
        json.loads(conversation_store.encryption.decrypt_string(row["content"])),
    )
    _in_this_process.add(alert)
    return alert


def _sealed(what: Dict[str, Any]) -> str:
    return str(conversation_store.encryption.encrypt_dict(what))


def _now() -> datetime:
    return datetime.now(timezone.utc)
