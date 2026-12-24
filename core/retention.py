"""Deletes what is kept about children when its time is over, with a warning first.

Messages, sessions, statistics and the audit log go by age alone, and
tasks/background_tasks.py does that with one statement each. This module does the rest:

* Safety records. Those marked as reviewed go SAFETY_LOG_RETENTION_DAYS after that.
  Nobody looked at the others, so they stay until OPEN_INCIDENT_RETENTION_DAYS, and
  then go only after a warning. The parent's alert goes with its record.
* Study notes, STUDY_NOTE_RETENTION_DAYS after they last changed, after a warning.
* Profiles of children under 13 whose parent does not consent, CONSENT_WAIT_DAYS after
  consent was asked for (16 CFR 312.5(c)(1)).
* Reports of wrongly blocked messages, and recorded errors, by age.

HOW A WARNING WORKS. ``record_notices`` writes down once a day what is due soon. From
then on the parent dashboard shows the date (``upcoming``), and ``send_notices`` emails
it. The cleanup deletes nothing that was not written down WARNING_DAYS before, so if the
job that warns stands still, nothing is deleted.

Reports held back from parents (withheld_chats) are not touched here.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

import core.child_deletion as child_deletion
from config import safety_config
from core.email_crypto import get_email_crypto
from core.email_service import email_service
from core.study_vault import study_vault
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

WARNING_DAYS = 30

INCIDENT = "incident"
NOTE = "note"
CONSENT = "consent"
STRAY_FOLDER = "stray_folder"
_FOR_PARENTS = (INCIDENT, NOTE, CONSENT)

_OPEN = "COALESCE(resolved, FALSE) = FALSE"
# What snflwr.ai names a child's folder after. Families add folders of their own in
# SilverBullet, and those must stay.
_PROFILE_ID = re.compile(r"[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class _Due(NamedTuple):
    """Something that will be deleted soon."""

    profile_id: Optional[str]
    # A warning given before this moment does not count: the item was used since.
    last_used: str


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _before(days: int) -> str:
    """The moment ``days`` ago, in the format that every table uses."""
    if days < 0:
        raise ValueError(f"Retention period must not be negative: {days}")
    return (_now() - timedelta(days=days)).isoformat()


# -- by age alone --------------------------------------------------------------


def delete_old_reports(db: Any) -> int:
    """Reports of wrongly blocked messages. They quote what the child wrote."""
    return _count(
        db.execute_write(
            "DELETE FROM safety_false_positives WHERE created_at < ?",
            (_before(safety_config.FALSE_POSITIVE_RETENTION_DAYS),),
        )
    )


def delete_old_errors(db: Any) -> int:
    """Recorded errors, resolved or not, by when they last happened."""
    return _count(
        db.execute_write(
            "DELETE FROM error_tracking WHERE last_seen < ?",
            (_before(safety_config.ERROR_RETENTION_DAYS),),
        )
    )


def _count(rows: Optional[int]) -> int:
    return max(rows or 0, 0)


# -- safety records ------------------------------------------------------------


def delete_old_incidents(db: Any) -> int:
    """Delete safety records whose time is over, with their alerts."""
    due = (
        "((resolved = TRUE AND COALESCE(resolved_at, timestamp) < ?) "
        f"OR ({_OPEN} AND timestamp < ? AND EXISTS ("
        "SELECT 1 FROM deletion_notices WHERE kind = 'incident' "
        "AND item = CAST(safety_incidents.incident_id AS TEXT) "
        "AND since < ? AND since >= safety_incidents.timestamp)))"
    )
    values = (
        _before(safety_config.SAFETY_LOG_RETENTION_DAYS),
        _before(safety_config.OPEN_INCIDENT_RETENTION_DAYS),
        _before(WARNING_DAYS),
    )
    with db.all_or_nothing():
        # An alert names the child and says what happened. Without its record it has
        # no date to go by: earlier versions left such alerts for good.
        db.execute_write(
            "DELETE FROM parent_alerts WHERE related_incident_id IS NULL "
            "OR related_incident_id IN "
            f"(SELECT incident_id FROM safety_incidents WHERE {due})",  # nosec B608
            values,
        )
        return _count(
            db.execute_write(
                f"DELETE FROM safety_incidents WHERE {due}", values  # nosec B608
            )
        )


# -- study notes ---------------------------------------------------------------


def delete_old_notes(db: Any) -> int:
    """Delete study notes that did not change for a year and a warning after that.

    Raises OSError when a file cannot be deleted, after trying the others.
    """
    noticed: Dict[str, Dict[str, str]] = defaultdict(dict)
    for row in db.execute_query(
        "SELECT item, profile_id, since FROM deletion_notices "
        "WHERE kind = 'note' AND since < ?",
        (_before(WARNING_DAYS),),
    ):
        noticed[row["profile_id"]][row["item"]] = row["since"]
    cutoff = _before(safety_config.STUDY_NOTE_RETENTION_DAYS)
    deleted = failed = 0
    for profile_id, since in noticed.items():
        for item, path, changed in _notes(profile_id):
            if changed >= cutoff or since.get(item, "") < changed:
                continue
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                failed += 1
                logger.error("An old study note could not be deleted: %s", exc)
                continue
            deleted += 1
            _remove_empty_folders(path.parent, profile_id)
    if failed:
        raise OSError(f"{failed} old study notes could not be deleted")
    return deleted


def _notes(profile_id: str) -> Iterator[Tuple[str, Path, str]]:
    """The files of a child: a name that says nothing, the path, the last change."""
    folder = study_vault.folder_of(profile_id)
    for path, changed in study_vault.files(profile_id):
        name = f"{folder}/{path.relative_to(study_vault.root_dir / folder).as_posix()}"
        # A file is named after its title, which can say what a child struggles with.
        yield hashlib.sha256(name.encode()).hexdigest(), path, changed.isoformat()


def _remove_empty_folders(folder: Path, profile_id: str) -> None:
    top = study_vault.root_dir / study_vault.folder_of(profile_id)
    while folder != top and top in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return  # not empty
        folder = folder.parent


# -- children without consent ----------------------------------------------------


def consent_requested(db: Any, profile_id: str) -> None:
    """The parent is about to get the consent email, which says when the profile goes."""
    now = _now().isoformat()
    db.execute_write(
        "INSERT INTO deletion_notices (kind, item, profile_id, since, emailed_at) "
        "VALUES ('consent', ?, ?, ?, ?) ON CONFLICT (kind, item) DO UPDATE "
        "SET since = excluded.since, emailed_at = excluded.emailed_at",
        (profile_id, profile_id, now, now),
    )


def consent_email_failed(db: Any, profile_id: str) -> None:
    """It did not arrive, so the parent still has to be told."""
    db.execute_write(
        "UPDATE deletion_notices SET emailed_at = NULL "
        "WHERE kind = 'consent' AND item = ?",
        (profile_id,),
    )


def delete_profiles_without_consent(db: Any) -> int:
    """Delete children under 13 whose parent was asked and did not consent.

    The parent's account stays. Raises when a profile could not be deleted, after
    trying the others.
    """
    rows = db.execute_query(
        "SELECT profile_id FROM child_profiles WHERE profile_id IN (SELECT item FROM "
        "deletion_notices WHERE kind = 'consent' AND since < ?) "
        f"AND {child_deletion.WAITS_FOR_CONSENT}",  # nosec B608
        (_before(safety_config.CONSENT_WAIT_DAYS),),
    )
    deleted = failed = 0
    for row in rows:
        profile_id = row["profile_id"]
        try:
            child_deletion.delete_children(
                db,
                [profile_id],
                audit=child_deletion.AuditEntry(
                    event_type="profile_deleted_without_consent",
                    user_id="system",
                    user_type="system",
                    reason="No parental consent within "
                    f"{safety_config.CONSENT_WAIT_DAYS} days",
                ),
                only_without_consent=True,
            )
        except child_deletion.NotDeleted:
            continue  # the parent consented a moment ago
        except Exception as exc:  # one profile must not keep the others
            failed += 1
            logger.exception(
                "Profile %r without consent was not deleted: %s",
                sanitize_log_value(profile_id),
                type(exc).__name__,
            )
            continue
        deleted += 1
    if failed:
        raise RuntimeError(f"{failed} profiles without consent were not deleted")
    return deleted


# -- warnings ------------------------------------------------------------------


def record_notices(db: Any) -> None:
    """Write down what will be deleted soon, and forget what no longer will."""
    due = _due(db)
    now = _now().isoformat()
    known: Set[Tuple[str, str]] = set()
    with db.all_or_nothing():
        for row in db.execute_query("SELECT kind, item, since FROM deletion_notices"):
            key = (row["kind"], row["item"])
            if key[0] not in (*_FOR_PARENTS, STRAY_FOLDER):
                continue
            if key not in due or row["since"] < due[key].last_used:
                db.execute_write(
                    "DELETE FROM deletion_notices WHERE kind = ? AND item = ?", key
                )
            else:
                known.add(key)
        for key, item in due.items():
            if key not in known:
                db.execute_write(
                    "INSERT INTO deletion_notices (kind, item, profile_id, since) "
                    "VALUES (?, ?, ?, ?) ON CONFLICT (kind, item) DO NOTHING",
                    (*key, item.profile_id, now),
                )


def _due(db: Any) -> Dict[Tuple[str, str], _Due]:
    due: Dict[Tuple[str, str], _Due] = {}
    for row in db.execute_query(
        "SELECT incident_id, profile_id, timestamp FROM safety_incidents "
        f"WHERE {_OPEN} AND timestamp < ?",  # nosec B608
        (_before(safety_config.OPEN_INCIDENT_RETENTION_DAYS - WARNING_DAYS),),
    ):
        due[INCIDENT, str(row["incident_id"])] = _Due(
            row["profile_id"], row["timestamp"]
        )
    for row in db.execute_query(
        "SELECT profile_id FROM child_profiles "
        f"WHERE {child_deletion.WAITS_FOR_CONSENT}"  # nosec B608
    ):
        due[CONSENT, row["profile_id"]] = _Due(row["profile_id"], "")

    old = _before(safety_config.STUDY_NOTE_RETENTION_DAYS - WARNING_DAYS)
    folders = set(study_vault.folders())
    in_use = child_deletion.folders_in_use(db)
    for folder, profile_id in in_use.items():
        if folder in folders:
            for item, _, changed in _notes(profile_id):
                if changed < old:
                    due[NOTE, item] = _Due(profile_id, changed)
    for folder in folders - set(in_use):
        if _PROFILE_ID.fullmatch(folder):
            due[STRAY_FOLDER, folder] = _Due(None, "")
    return due


def upcoming(db: Any, parent_id: str) -> List[Dict[str, Any]]:
    """What will be deleted soon about this parent's children, for the dashboard."""
    found: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for row in _still_due(db, parent_id):
        found[row["kind"], row["profile_id"]].append(row["since"])
    return [
        {
            "kind": kind,
            "profile_id": profile_id,
            "count": len(since),
            "delete_on": _delete_on(kind, min(since)).date().isoformat(),
        }
        for (kind, profile_id), since in sorted(found.items())
    ]


def _still_due(db: Any, parent_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """The notices about children, without what was dealt with since the last cleanup."""
    query = (
        "SELECT n.kind, n.item, n.profile_id, n.since, n.emailed_at, p.parent_id "
        "FROM deletion_notices n JOIN child_profiles p ON p.profile_id = n.profile_id "
        "WHERE (n.kind = 'note' "
        "OR (n.kind = 'incident' AND n.item IN (SELECT CAST(incident_id AS TEXT) "
        f"FROM safety_incidents WHERE {_OPEN})) "
        "OR (n.kind = 'consent' AND n.item IN (SELECT profile_id FROM child_profiles "
        f"WHERE {child_deletion.WAITS_FOR_CONSENT})))"  # nosec B608
    )
    values: Tuple[str, ...] = ()
    if parent_id is not None:
        query += " AND p.parent_id = ?"
        values = (parent_id,)
    rows = [dict(row) for row in db.execute_query(query, values)]
    changed = {
        profile_id: {item: when for item, _, when in _notes(profile_id)}
        for profile_id in {r["profile_id"] for r in rows if r["kind"] == NOTE}
    }
    return [
        row
        for row in rows
        if row["kind"] != NOTE
        # A note that is gone sorts after every date.
        or changed[row["profile_id"]].get(row["item"], "~") <= row["since"]
    ]


def _delete_on(kind: str, since: str) -> datetime:
    days = safety_config.CONSENT_WAIT_DAYS if kind == CONSENT else WARNING_DAYS
    return datetime.fromisoformat(since) + timedelta(days=days)


def send_notices(db: Any) -> int:
    """Email everybody who has not been told yet. Returns the number of emails.

    A parent without an address, or who wants no email, finds the dates on the
    dashboard. Raises when an email could not be sent, after trying the others.
    """
    if not email_service.enabled:
        logger.info("Deletion notices are only on the dashboard: email is off")
        return 0
    by_parent: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in _still_due(db):
        if row["emailed_at"] is None:
            by_parent[row["parent_id"]].append(row)
    sent = failed = 0
    for parent_id, rows in by_parent.items():
        try:
            told = _tell_parent(db, parent_id, rows)
        except Exception as exc:  # one parent must not cost the others their warning
            failed += 1
            logger.error(
                "The deletion notice for parent %r was not sent: %s",
                sanitize_log_value(parent_id),
                type(exc).__name__,
            )
            continue
        sent += told
    sent += _tell_operator(db)
    if failed:
        raise RuntimeError(f"{failed} of {len(by_parent)} deletion notices failed")
    return sent


def _tell_parent(db: Any, parent_id: str, rows: List[Dict[str, Any]]) -> bool:
    (account,) = db.execute_query(
        "SELECT encrypted_email, email_notifications_enabled FROM accounts "
        "WHERE parent_id = ?",
        (parent_id,),
    )
    wants_email = account["email_notifications_enabled"]
    if not account["encrypted_email"] or (wants_email is not None and not wants_email):
        return False
    now = _now().isoformat()
    counts: Dict[str, int] = defaultdict(int)
    for row in rows:
        counts[row["kind"]] += 1
    ok, error = email_service.send_deletion_notice(
        to_email=get_email_crypto().decrypt_email(account["encrypted_email"]),
        items=[
            (kind, counts[kind], _delete_on(kind, now))
            for kind in _FOR_PARENTS
            if counts[kind]
        ],
    )
    if not ok:
        raise ConnectionError(error)
    _told(db, rows, now)
    return True


def _tell_operator(db: Any) -> bool:
    """Safety records that belong to no profile have no parent who could be told."""
    rows = db.execute_query(
        "SELECT kind, item FROM deletion_notices WHERE kind = 'incident' "
        "AND profile_id IS NULL AND emailed_at IS NULL"
    )
    if not rows:
        return False
    now = _now().isoformat()
    ok, error = email_service.send_operator_alert(
        subject="Old safety records will be deleted",
        description=(
            f"{len(rows)} safety record(s) without a child's profile were never marked "
            f"as reviewed. They will be deleted on {_delete_on(INCIDENT, now):%Y-%m-%d}."
        ),
    )
    if not ok:
        raise ConnectionError(error)
    _told(db, rows, now)
    return True


def _told(db: Any, rows: List[Any], now: str) -> None:
    """The time to react starts when the email went out, not when it was due."""
    with db.all_or_nothing():
        for row in rows:
            db.execute_write(
                "UPDATE deletion_notices SET since = ?, emailed_at = ? "
                "WHERE kind = ? AND item = ?",
                (now, now, row["kind"], row["item"]),
            )
