"""Deletes a child, with everything snflwr.ai keeps about them.

A profile used to be deleted in seven places, each with a statement of its own, and
the database removed most of the rest by its foreign keys. What those keys do not
reach was left: the alerts to the parent, whose text names the child, the record of
when the child was online, exported files, and study notes that could not be removed
from the disk. Every deletion of a child goes through this module.

What stays, on purpose: entries in the audit log, which hold ids and no names, until
they expire (AUDIT_LOG_RETENTION_DAYS), and backups, until those expire
(BACKUP_RETENTION_DAYS).

The database part is one transaction. The chat page's copy and the study notes are
outside the database, so both are written down BEFORE it and tried again by a
scheduled job until they are gone (core/chat_page_copy.py and
``finish_folder_deletions`` below).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from config import system_config
from core import chat_page_copy
from core.study_vault import study_vault
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

# Who the consent gate stops (core/coppa_gate.py). Without this consent the profile may
# not be kept (16 CFR 312.5(c)(1)).
WAITS_FOR_CONSENT = (
    "(age < 13 AND COALESCE(coppa_verified, FALSE) = FALSE "
    "AND COALESCE(parental_consent_given, FALSE) = FALSE)"
)

_FOLDER = "deleted_folder"


class NotDeleted(Exception):
    """A profile changed while it was being deleted, so nothing was deleted."""


@dataclass
class AuditEntry:
    """The record of a deletion. It holds ids and fixed words, never a name."""

    event_type: str
    user_id: str
    user_type: str
    reason: str


@dataclass
class Deletion:
    """What happened to some children."""

    profile_ids: List[str] = field(default_factory=list)
    # Accounts in the chat page that still have to go (chat_page_copy).
    chat_accounts: List[str] = field(default_factory=list)
    # False when study notes are still on disk. A scheduled job tries again.
    notes_removed: bool = True


def delete_children(
    db: Any,
    profile_ids: Iterable[str],
    *,
    audit: Optional[AuditEntry] = None,
    only_without_consent: bool = False,
) -> Deletion:
    """Delete these children for good. Unknown ids are left out of the answer.

    Raises when the database refuses. Then nothing was deleted.
    """
    children = _children(db, "profile_id", profile_ids)
    return _delete(db, children, [], audit, only_without_consent)


def delete_families(
    db: Any, parent_ids: Iterable[str], *, audit: Optional[AuditEntry] = None
) -> Deletion:
    """Delete these parents' accounts, with their children.

    Raises when the database refuses. Then nothing was deleted.
    """
    parents = list(dict.fromkeys(parent_ids))
    return _delete(db, _children(db, "parent_id", parents), parents, audit, False)


def _children(db: Any, column: str, ids: Iterable[str]) -> List[Dict[str, Any]]:
    marks, values = _list(ids)
    rows = db.execute_query(
        "SELECT profile_id, parent_id, owui_user_id FROM child_profiles "
        f"WHERE {column} IN ({marks})",  # nosec B608
        values,
    )
    return [
        {name: row[name] for name in ("profile_id", "parent_id", "owui_user_id")}
        for row in rows
    ]


def _list(ids: Iterable[str]) -> Tuple[str, Tuple[str, ...]]:
    """The marks and values of an SQL list, which must not be empty."""
    values = tuple(dict.fromkeys(ids)) or ("",)
    return ", ".join("?" for _ in values), values


def _delete(
    db: Any,
    children: List[Dict[str, Any]],
    parent_ids: Sequence[str],
    audit: Optional[AuditEntry],
    only_without_consent: bool,
) -> Deletion:
    profile_ids = [child["profile_id"] for child in children]
    if not profile_ids and not parent_ids:
        return Deletion()
    now = datetime.now(timezone.utc).isoformat()

    chat_accounts = chat_page_copy.request_deletion(
        db, [child["owui_user_id"] for child in children]
    )
    folders = [f for f in map(study_vault.folder_of, profile_ids) if f]
    for folder in folders:
        db.execute_write(
            "INSERT INTO deletion_notices (kind, item, since) VALUES (?, ?, ?) "
            "ON CONFLICT (kind, item) DO NOTHING",
            (_FOLDER, folder, now),
        )
    try:
        with db.all_or_nothing():
            if audit is not None:
                for child in children:
                    _record(db, audit, now, child["parent_id"], child["profile_id"])
                for parent_id in parent_ids:
                    _record(db, audit, now, parent_id)
            if children:
                _delete_rows(db, profile_ids, only_without_consent)
            if parent_ids:
                _delete_accounts(db, parent_ids)
    except BaseException:
        # These children stay, and so do their notes.
        _forget_folders(db, folders)
        raise

    _forget_write_ahead_log(db)
    _delete_exports([child["parent_id"] for child in children] + list(parent_ids))
    _forget_cached(profile_ids)
    notes_removed = True
    for profile_id, folder in zip(profile_ids, map(study_vault.folder_of, profile_ids)):
        if folder and not _wipe(db, folder, _FOLDER):
            notes_removed = False
    logger.warning(
        "Deleted %d children for good: %s",
        len(profile_ids),
        sanitize_log_value(", ".join(profile_ids)),
    )
    return Deletion(profile_ids, chat_accounts, notes_removed)


def _record(
    db: Any,
    audit: AuditEntry,
    now: str,
    parent_id: str,
    profile_id: Optional[str] = None,
) -> None:
    """Without a profile, the entry is about the parent's account."""
    db.execute_write(
        "INSERT INTO audit_log (timestamp, event_type, user_id, user_type, action, "
        "details, success) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            now,
            audit.event_type,
            audit.user_id,
            audit.user_type,
            "cascade_delete",
            json.dumps(
                {
                    "profile_id": profile_id,
                    "parent_id": parent_id,
                    "reason": audit.reason,
                    "deleted_at": now,
                }
            ),
            True,
        ),
    )


def _delete_rows(
    db: Any, profile_ids: List[str], only_without_consent: bool = False
) -> None:
    """Every table that names a child in its own way comes first, then the profile.

    The rest goes with the profile (ON DELETE CASCADE).
    """
    marks, values = _list(profile_ids)
    for statement in (
        "DELETE FROM parent_alerts WHERE related_incident_id IN "
        f"(SELECT incident_id FROM safety_incidents WHERE profile_id IN ({marks}))",
        # These would stay, without the name of the child but with the parent's id.
        f"DELETE FROM sessions WHERE profile_id IN ({marks})",
        f"DELETE FROM deletion_notices WHERE profile_id IN ({marks})",
    ):
        db.execute_write(statement, values)  # nosec B608
    query = f"DELETE FROM child_profiles WHERE profile_id IN ({marks})"  # nosec B608
    if only_without_consent:
        query += f" AND {WAITS_FOR_CONSENT}"
    if db.execute_write(query, values) != len(values):
        raise NotDeleted("A profile was changed or deleted at the same time")


def _delete_accounts(db: Any, parent_ids: Sequence[str]) -> None:
    marks, values = _list(parent_ids)
    for statement in (
        f"DELETE FROM sessions WHERE parent_id IN ({marks})",
        # Consent links name the account in this column only.
        f"DELETE FROM auth_tokens WHERE user_id IN ({marks})",
        f"DELETE FROM accounts WHERE parent_id IN ({marks})",
    ):
        db.execute_write(statement, values)  # nosec B608


def _forget_write_ahead_log(db: Any) -> None:
    """SQLite keeps earlier versions of the rows in its -wal file for a while."""
    if db.db_type != "sqlite":
        return
    try:
        db.execute_query("PRAGMA wal_checkpoint(TRUNCATE)")
    except DB_ERRORS as exc:
        logger.warning("The database's log file was not emptied yet: %s", exc)


def _delete_exports(parent_ids: Iterable[str]) -> None:
    """Files with a copy of a whole family's data (tasks.export_user_data)."""
    folder = system_config.APP_DATA_DIR / "exports"
    if not folder.is_dir():
        return
    prefixes = tuple(f"user_{parent_id}_" for parent_id in set(parent_ids))
    for path in folder.iterdir():
        if path.name.startswith(prefixes):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.error(
                    "An exported file of a deleted child could not be deleted: %s (%s)",
                    path,
                    type(exc).__name__,
                )


def _forget_cached(profile_ids: Iterable[str]) -> None:
    from utils.cache import cache

    for profile_id in profile_ids:
        cache.delete(f"child_profile:{profile_id}", namespace="snflwr")


# -- study notes on disk -------------------------------------------------------


def _wipe(db: Any, folder: str, kind: str) -> bool:
    try:
        study_vault.wipe_profile_vault(folder)
    except OSError as exc:
        logger.error(
            "The study notes of a deleted child are still on disk, in %s: %s",
            study_vault.root_dir / folder,
            exc,
        )
        return False
    db.execute_write(
        "DELETE FROM deletion_notices WHERE kind = ? AND item = ?", (kind, folder)
    )
    return True


def _forget_folders(db: Any, folders: List[str]) -> None:
    marks, values = _list(folders)
    db.execute_write(
        "DELETE FROM deletion_notices WHERE kind = ? "
        f"AND item IN ({marks})",  # nosec B608
        (_FOLDER, *values),
    )


def folders_in_use(db: Any) -> Dict[str, str]:
    """The study note folder of every profile there is, with the profile's id."""
    rows = db.execute_query("SELECT profile_id FROM child_profiles")
    return {study_vault.folder_of(row["profile_id"]): row["profile_id"] for row in rows}


def finish_folder_deletions(db: Any, stray_after: timedelta) -> List[str]:
    """Delete the notes of deleted children that are still on disk.

    A folder that merely belongs to nobody waits for ``stray_after``. Returns the
    folders that could not be deleted.
    """
    now = datetime.now(timezone.utc)
    rows = db.execute_query(
        "SELECT kind, item FROM deletion_notices "
        "WHERE kind = ? OR (kind = 'stray_folder' AND since < ?)",
        (_FOLDER, (now - stray_after).isoformat()),
    )
    if not rows:
        return []
    in_use = folders_in_use(db)
    # A folder in use belongs to a profile whose deletion failed, or is under way.
    return [
        row["item"]
        for row in rows
        if row["item"] not in in_use and not _wipe(db, row["item"], row["kind"])
    ]
