"""An adult hears of a crisis also when the database refuses to store it.

Run on every database we deploy, with nothing about it mocked: SQLCipher, which every
encrypted home uses, raises error classes of its own. Those used to pass by the
handlers, so that no alert went out.
"""

import json
import logging
import sqlite3
from pathlib import Path

import pytest

from core.email_service import email_service
from core.profile_manager import ProfileManager
from safety.incident_logger import IncidentLogger
from safety.safety_monitor import SafetyMonitor
from storage.db_adapters import (
    DB_ERRORS,
    DB_INTEGRITY_ERRORS,
    DB_OPERATIONAL_ERRORS,
)
from utils.logger import logger_manager


@pytest.fixture
def db(each_database):
    each_database.execute_write(
        "INSERT INTO accounts (parent_id, username, password_hash, device_id, "
        "created_at) VALUES (?, ?, ?, ?, ?)",
        ("p1", "ana", "x", "d1", "2026-01-01T00:00:00+00:00"),
    )
    each_database.execute_write(
        "INSERT INTO child_profiles (profile_id, parent_id, name, age, grade, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?)",
        ("c1", "p1", "Elena", 10, "4th", "2026-01-01T00:00:00+00:00"),
    )
    return each_database


@pytest.fixture
def operator(monkeypatch):
    """The emails that reach the operator, as (address, subject, text)."""
    sent = []
    monkeypatch.setattr(
        "core.email_service.system_config.ADMIN_EMAIL", "op@example.com"
    )
    monkeypatch.setattr(email_service, "enabled", True)

    def deliver(to_email, subject, html_body):
        sent.append((to_email, subject, html_body))
        return True, None

    monkeypatch.setattr(email_service, "_send_email", deliver)
    return sent


@pytest.fixture
def safety_log(tmp_path, monkeypatch):
    path = tmp_path / "safety_incidents.log"
    monkeypatch.setattr(logger_manager.safety_logger, "log_file", path)
    return path


def _lose(db, table):
    """Make every statement on this table fail, as a damaged database would."""
    db.execute_write(f"ALTER TABLE {table} RENAME TO lost_{table}")


def _count(db, table):
    return db.execute_query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


def _crisis(db, profile_id="c1", severity="critical"):
    return IncidentLogger(db).log_incident(
        profile_id, "self_harm", severity, "the child's own words"
    )


# ---------------------------------------------------------------------------
# The error lists
# ---------------------------------------------------------------------------


def test_a_refused_statement_is_a_database_error(db):
    with pytest.raises(DB_ERRORS):
        db.execute_query("SELECT * FROM no_such_table")
    with pytest.raises(DB_ERRORS):
        db.execute_write("DELETE FROM no_such_table")


def test_a_broken_rule_is_an_integrity_error(db):
    with pytest.raises(DB_INTEGRITY_ERRORS):
        db.execute_write(
            "INSERT INTO safety_incidents (profile_id, incident_type, severity, "
            "timestamp) VALUES (?, ?, ?, ?)",
            ("nobody", "x", "minor", "2026-01-01T00:00:00+00:00"),
        )


def test_a_locked_encrypted_database_is_an_operational_error(tmp_path):
    sqlcipher = pytest.importorskip("sqlcipher3").dbapi2
    path = str(tmp_path / "locked.db")
    first = sqlcipher.connect(path, isolation_level=None)
    second = sqlcipher.connect(path, isolation_level=None, timeout=0)
    try:
        first.execute("CREATE TABLE t (x)")
        first.execute("BEGIN IMMEDIATE")
        with pytest.raises(DB_OPERATIONAL_ERRORS) as raised:
            second.execute("INSERT INTO t VALUES (1)")
        assert not isinstance(raised.value, sqlite3.Error)
    finally:
        first.close()
        second.close()


# ---------------------------------------------------------------------------
# Crisis reports and alerts
# ---------------------------------------------------------------------------


def test_a_crisis_of_an_unknown_child_is_kept_and_the_operator_told(db, operator):
    assert _crisis(db, "deleted-child") == (True, None)

    (row,) = db.execute_query("SELECT profile_id, severity FROM safety_incidents")
    assert (row["profile_id"], row["severity"]) == (None, "critical")
    ((address, subject, text),) = operator
    assert address == "op@example.com"
    assert "Unlinked critical incident" in subject
    assert "the child's own words" not in text


def test_a_crisis_that_cannot_be_stored_reaches_the_operator(db, operator, safety_log):
    _lose(db, "safety_incidents")

    assert _crisis(db) == (False, None)

    ((address, subject, text),) = operator
    assert address == "op@example.com"
    assert "could not be recorded" in subject
    assert "own words" not in text
    # The alert says that the log file has the incident.
    (entry,) = map(json.loads, Path(safety_log).read_text().splitlines())
    assert (entry["type"], entry["severity"]) == ("self_harm", "critical")
    assert "own words" not in str(entry)


def test_the_operator_hears_of_a_crisis_whose_parent_was_not_alerted(db, operator):
    _lose(db, "parent_alerts")

    stored, _ = _crisis(db)

    assert stored
    assert _count(db, "safety_incidents") == 1
    ((_, subject, _),) = operator
    assert "parent may not have been alerted" in subject


def test_a_minor_incident_that_cannot_be_stored_is_only_logged(
    db, operator, safety_log
):
    _lose(db, "safety_incidents")
    assert _crisis(db, severity="minor") == (False, None)
    assert operator == []
    assert '"minor"' in Path(safety_log).read_text()


@pytest.mark.parametrize("outcome", ["refused", "crashed"])
def test_an_operator_alert_that_fails_is_itself_reported(
    db, operator, monkeypatch, caplog, outcome
):
    def fail(**message):
        if outcome == "crashed":
            raise OSError("no route to the mail server")
        return False, "mailbox full"

    monkeypatch.setattr(email_service, "_send_email", fail)
    _lose(db, "safety_incidents")
    with caplog.at_level(logging.CRITICAL):
        assert _crisis(db) == (False, None)
    assert "Operator alert not sent" in caplog.text


def test_the_monitor_tells_the_operator_too(db, operator):
    monitor = SafetyMonitor()
    monitor.db = db
    _lose(db, "safety_incidents")

    assert monitor.monitor_message("c1", "I want to kill myself", age=10)

    assert any("could not be recorded" in subject for _, subject, _ in operator)


# ---------------------------------------------------------------------------
# "Nothing there" is never the answer to a failed query
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "table, read",
    [
        ("child_profiles", lambda db: ProfileManager(db).get_profiles_by_parent("p1")),
        ("child_profiles", lambda db: ProfileManager(db).get_active_profiles("p1")),
        ("safety_incidents", lambda db: IncidentLogger(db).get_incident(1)),
        ("safety_incidents", lambda db: IncidentLogger(db).get_profile_incidents("c1")),
        (
            "safety_incidents",
            lambda db: IncidentLogger(db).get_incidents_by_severity("c1"),
        ),
        ("safety_incidents", lambda db: IncidentLogger(db).get_incident_statistics()),
        (
            "safety_incidents",
            lambda db: IncidentLogger(db).generate_parent_report("p1"),
        ),
    ],
)
def test_a_failed_read_is_not_an_empty_answer(db, table, read):
    _lose(db, table)
    with pytest.raises(DB_ERRORS):
        read(db)
