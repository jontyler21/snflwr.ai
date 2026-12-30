"""Pause the tutor for all students at once, and open it again.

For whoever runs snflwr.ai, when something looks wrong and there is no time to find out what:
the button on the administrator's Overview (api/routes/admin/pause.py). It holds for every
process and after a restart, because it is kept in the database.

**Only the tutor stops.** Each message is still checked for harm, a child in trouble is
answered, and every alert goes out (the routes ask here after the safety checks). A pause must
never become a way to not hear a child.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from core import system_setting
from storage.db_adapters import DB_ERRORS
from utils.logger import get_logger

logger = get_logger(__name__)

_KEY = "tutor_paused_since"

# What the database said last, for the moments when it can't be asked. A pause that ends by
# itself because the database is busy would be the worst of both.
_last_known: Optional[str] = None


def since(db: Any) -> Optional[str]:
    """When the tutor was paused (ISO, UTC), or None while it is open."""
    global _last_known  # pylint: disable=global-statement
    _last_known = system_setting.read(db, _KEY)
    return _last_known


def is_on(db: Any) -> bool:
    """For the routes that answer a child. Never raises."""
    try:
        return since(db) is not None
    except DB_ERRORS as exc:
        logger.warning("Could not read the pause (%s)", type(exc).__name__)
        return _last_known is not None


def start(db: Any) -> None:
    """Pause. A pause that already holds keeps its time."""
    if since(db) is None:
        system_setting.write(db, _KEY, datetime.now(timezone.utc).isoformat())
        since(db)


def end(db: Any) -> None:
    system_setting.delete(db, _KEY)
    since(db)
