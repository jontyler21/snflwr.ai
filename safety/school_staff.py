"""Tells whether the adult who gets a child's alerts is school staff or a parent.

Students that a school adds from its class list belong to the administrator's account, so
their alerts go to that administrator. "Go to your child now" is wrong for somebody who
isn't the parent, and may not be in the same building.
"""

from __future__ import annotations

from typing import Any, Optional

from config import system_config
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger

logger = get_logger(__name__)


def alerts_go_to_staff(db: Any, profile_id: Optional[str]) -> bool:
    """True in a school, for a student who belongs to an administrator's account.

    At home the owner is an administrator too, and the parent. When the database can't
    say, the words for a parent are used: the alert matters more than its wording.
    """
    if not profile_id or not system_config.is_school():
        return False
    try:
        rows = db.execute_query(
            "SELECT a.role FROM child_profiles cp "
            "JOIN accounts a ON a.parent_id = cp.parent_id WHERE cp.profile_id = ?",
            (profile_id,),
        )
    except DB_ERRORS as exc:
        logger.warning("an account could not be read (%s)", type(exc).__name__)
        return False
    return bool(rows) and rows[0]["role"] == "admin"
