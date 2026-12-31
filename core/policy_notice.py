"""Tell parents that the privacy policy changes, on their dashboard and by email.

Everybody with a parent account is told, whatever the age of their children. For children
under 13 this is not enough when the change matters: their parents are asked for consent
again (core/consent_notice.py). Parents of older students are never asked, so without this
they would not hear of a change at all.

A change is announced in one of two ways:

* **by an administrator**, on the page "Privacy Policy" of the admin dashboard,
* **by a version of snflwr.ai**, when the policy of the software itself changes. Add it to
  ``SHIPPED``. Parents have to know before it takes effect, and the notice names a day
  ``DAYS_AHEAD`` after the update. So ship the notice in the version before the one that does
  something new, or let the new thing start on that day.

The email goes to every parent account with an address, also to those who want no alerts by
email: it is no alert, and it may be the only way that they hear of it. Without email, the
dashboard shows it until the parent has read it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

from config import system_config
from core.email_crypto import get_email_crypto
from core.email_service import email_service
from utils import once
from utils.logger import get_logger

logger = get_logger(__name__)

DAYS_AHEAD = 30
LONGEST = 2000

# No second process sends the same email while the first one tries.
_TRYING_S = 15 * 60


@dataclass(frozen=True)
class Shipped:
    """A change that comes with a version. ``what`` is plain text for a parent."""

    change_id: str  # never used again, such as "2027-03-01"
    published: date  # whoever made an account later has read the new policy
    what: str


# Oldest first. A line stays for good: somebody may skip several versions.
SHIPPED: Tuple[Shipped, ...] = ()


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- announcing ----------------------------------------------------------------------------


def announce(db: Any, what: str, takes_effect: date) -> str:
    """Tell everybody who has a parent account now. Returns the id of the change."""
    change_id = uuid.uuid4().hex
    _add(db, change_id, what, takes_effect, _now().isoformat())
    return change_id


def announce_shipped(db: Any) -> int:
    """Announce what came with this version. Returns how many changes were new."""
    known = {
        row["change_id"] for row in db.execute_query("SELECT * FROM policy_changes")
    }
    new = [change for change in SHIPPED if change.change_id not in known]
    for change in new:
        takes_effect = _now().date() + timedelta(days=DAYS_AHEAD)
        _add(
            db,
            change.change_id,
            change.what,
            takes_effect,
            change.published.isoformat(),
        )
    return len(new)


def _add(
    db: Any, change_id: str, what: str, takes_effect: date, account_before: str
) -> None:
    with db.all_or_nothing():
        db.execute_write(
            "INSERT INTO policy_changes (change_id, what, takes_effect, announced_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (change_id) DO NOTHING",
            (change_id, what, takes_effect.isoformat(), _now().isoformat()),
        )
        # An administrator is a parent too when a child belongs to their account.
        db.execute_write(
            "INSERT INTO policy_notices (change_id, parent_id) "
            "SELECT ?, a.parent_id FROM accounts a "
            "WHERE a.created_at < ? AND (a.role = 'parent' OR EXISTS "
            "(SELECT 1 FROM child_profiles c WHERE c.parent_id = a.parent_id)) "
            "ON CONFLICT (change_id, parent_id) DO NOTHING",
            (change_id, account_before),
        )


def take_back(db: Any, change_id: str) -> bool:
    """Off the dashboards again. What was emailed stays emailed."""
    with db.all_or_nothing():
        db.execute_write("DELETE FROM policy_notices WHERE change_id = ?", (change_id,))
        gone = db.execute_write(
            "DELETE FROM policy_changes WHERE change_id = ?", (change_id,)
        )
    return bool(gone)


def announced(db: Any) -> List[Dict[str, Any]]:
    """Each change with how many were told, newest first. For administrators."""
    return [
        {**dict(row), "from_a_version": row["change_id"] in _shipped_ids()}
        for row in db.execute_query(
            "SELECT c.change_id, c.what, c.takes_effect, c.announced_at, "
            "COUNT(n.parent_id) AS parents, COUNT(n.emailed_at) AS emailed, "
            "COUNT(n.read_at) AS confirmed "
            "FROM policy_changes c LEFT JOIN policy_notices n "
            "ON n.change_id = c.change_id "
            "GROUP BY c.change_id, c.what, c.takes_effect, c.announced_at "
            "ORDER BY c.announced_at DESC"
        )
    ]


def _shipped_ids() -> List[str]:
    return [change.change_id for change in SHIPPED]


# --- the parent's side -----------------------------------------------------------------------


def unread(db: Any, parent_id: str) -> List[Dict[str, str]]:
    """What this parent has not yet confirmed to have read, oldest first."""
    return [
        dict(row)
        for row in db.execute_query(
            "SELECT c.change_id, c.what, c.takes_effect "
            "FROM policy_notices n JOIN policy_changes c ON c.change_id = n.change_id "
            "WHERE n.parent_id = ? AND n.read_at IS NULL ORDER BY c.announced_at",
            (parent_id,),
        )
    ]


def confirm(db: Any, parent_id: str, change_id: str) -> bool:
    """The parent has read it. False when there was nothing to read."""
    return bool(
        db.execute_write(
            "UPDATE policy_notices SET read_at = ? "
            "WHERE parent_id = ? AND change_id = ? AND read_at IS NULL",
            (_now().isoformat(), parent_id, change_id),
        )
    )


# --- emails ----------------------------------------------------------------------------------


def send_emails(db: Any) -> int:
    """Email everybody who has not been emailed yet. Returns the number of emails.

    Raises when an email could not be sent, after trying the others. The next run finds
    whom it still has to tell. Somebody who read it on the dashboard gets the email too.
    """
    if not email_service.enabled:
        return 0
    waiting = db.execute_query(
        "SELECT n.change_id, n.parent_id, c.what, c.takes_effect, a.encrypted_email "
        "FROM policy_notices n JOIN policy_changes c ON c.change_id = n.change_id "
        "JOIN accounts a ON a.parent_id = n.parent_id "
        "WHERE n.emailed_at IS NULL AND a.encrypted_email IS NOT NULL "
        "ORDER BY c.announced_at"
    )
    sent = failed = 0
    for row in waiting:
        key = f"policy:{row['change_id']}:{row['parent_id']}"
        if not once.claim(key, _TRYING_S):
            continue
        try:
            ok, error = email_service.send_policy_notice(
                to_email=get_email_crypto().decrypt_email(row["encrypted_email"]),
                what=row["what"],
                takes_effect=date.fromisoformat(row["takes_effect"]),
            )
            if not ok:
                raise ConnectionError(error)
        except Exception as exc:  # one parent must not cost the others their notice
            failed += 1
            once.release(key)
            logger.error(
                "A notice about the privacy policy was not sent (%s)",
                type(exc).__name__,
            )
            continue
        db.execute_write(
            "UPDATE policy_notices SET emailed_at = ? "
            "WHERE change_id = ? AND parent_id = ?",
            (_now().isoformat(), row["change_id"], row["parent_id"]),
        )
        sent += 1
    if failed:
        raise RuntimeError(f"{failed} notices about the privacy policy were not sent")
    return sent


def reach(db: Any) -> Dict[str, int]:
    """Who would be told, and for whose families the school has to do it itself."""
    (row,) = db.execute_query(
        "SELECT COUNT(*) AS n FROM accounts a WHERE a.role = 'parent' OR EXISTS "
        "(SELECT 1 FROM child_profiles c WHERE c.parent_id = a.parent_id)"
    )
    students = 0
    # At home the owner is an administrator too, and the parent.
    if system_config.is_school():
        (staff,) = db.execute_query(
            "SELECT COUNT(*) AS n FROM child_profiles c "
            "JOIN accounts a ON a.parent_id = c.parent_id WHERE a.role = 'admin'"
        )
        students = int(staff["n"])
    return {"parents": int(row["n"]), "students_of_the_school": students}
