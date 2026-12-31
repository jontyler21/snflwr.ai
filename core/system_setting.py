"""One value of the whole install, kept in the database: a row of ``system_settings``.

For what is switched in a dashboard, or remembered between two runs of a job. Settings that
belong to the computer, such as an address, stay in the settings file (config.py).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional


def read(db: Any, key: str) -> Optional[str]:
    rows = db.execute_query(
        "SELECT setting_value FROM system_settings WHERE setting_key = ?", (key,)
    )
    return str(rows[0]["setting_value"]) if rows else None


def write(db: Any, key: str, value: str) -> None:
    db.execute_write(
        "INSERT INTO system_settings "
        "(setting_key, setting_value, setting_type, updated_at) "
        "VALUES (?, ?, 'string', ?) ON CONFLICT (setting_key) DO UPDATE SET "
        "setting_value = excluded.setting_value, updated_at = excluded.updated_at",
        (key, value, datetime.now(timezone.utc).isoformat()),
    )


def delete(db: Any, key: str) -> None:
    db.execute_write("DELETE FROM system_settings WHERE setting_key = ?", (key,))
