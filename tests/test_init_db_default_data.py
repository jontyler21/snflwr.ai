"""Setting up a new database saves the default settings, on every kind of database."""

import pytest

import storage.database
from database.init_db import add_default_data

DEFAULTS = {
    "safety_monitoring_enabled": "true",
    "parent_alerts_enabled": "true",
    "max_daily_messages_default": "100",
    "session_timeout_minutes": "60",
}


@pytest.fixture
def db(each_database, monkeypatch):
    """The throwaway database, as the one the setup script writes to."""
    monkeypatch.setattr(storage.database, "db_manager", each_database)
    return each_database


def _settings(db):
    rows = db.execute_query("SELECT setting_key, setting_value FROM system_settings")
    return {row["setting_key"]: row["setting_value"] for row in rows}


def test_a_new_database_gets_the_default_settings(db):
    assert add_default_data() is True

    saved = _settings(db)
    assert {key: saved.get(key) for key in DEFAULTS} == DEFAULTS


def test_setting_up_again_keeps_a_changed_setting(db):
    assert add_default_data() is True
    db.execute_write(
        "UPDATE system_settings SET setting_value = ? WHERE setting_key = ?",
        ("250", "max_daily_messages_default"),
    )

    assert add_default_data() is True

    assert _settings(db)["max_daily_messages_default"] == "250"
