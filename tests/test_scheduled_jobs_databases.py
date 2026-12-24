"""Scheduled deletion and parent notifications, run for real on every database.

The jobs used to be tested only against mocks, which hid that they could not work:
the SQL used SQLite's datetime('now') and compared booleans with 1, so on PostgreSQL
each statement was rejected (and several jobs then reported success with 0 rows);
the digest called an EmailService method that did not exist; and delete_user_data
used a row method sqlite3.Row does not have.

Each test here runs on a throwaway database:
  * sqlite     plain SQLite
  * sqlcipher  encrypted SQLite, what the home deploy runs
  * postgres   PostgreSQL, what the school deploy runs. Needs POSTGRES_HOST (set in
               CI); creates its own database and drops it, touching no other.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("celery")

import tasks.background_tasks as jobs
from config import system_config
from core.email_crypto import get_email_crypto
from core.email_service import email_service
from core.profile_manager import field_crypto
from safety.alert_guidance import title_for
from storage.database import DatabaseManager
from utils.celery_config import celery_app

BACKUP = "backup-database"  # covered by tests/test_dr_restore_*.py
SCHEDULED = {
    name: entry["task"]
    for name, entry in celery_app.conf.beat_schedule.items()
    if name != BACKUP
}


def _ago(**delta) -> str:
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


# ---------------------------------------------------------------------------
# Databases
# ---------------------------------------------------------------------------


@pytest.fixture
def postgres_database(monkeypatch):
    """A new, empty PostgreSQL database, dropped afterwards."""
    if not os.getenv("POSTGRES_HOST"):
        pytest.skip("POSTGRES_HOST not set - postgres-tier test")
    psycopg2 = pytest.importorskip("psycopg2")

    server = {
        "host": os.getenv("POSTGRES_HOST"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "user": os.getenv("POSTGRES_USER", "snflwr"),
        "password": os.getenv("POSTGRES_PASSWORD", ""),
    }
    admin = psycopg2.connect(
        dbname=os.getenv("POSTGRES_DATABASE", os.getenv("POSTGRES_DB", "snflwr_test")),
        **server,
    )
    admin.autocommit = True
    name = f"scheduled_jobs_{uuid.uuid4().hex}"
    with admin.cursor() as cur:
        cur.execute(f"CREATE DATABASE {name}")

    monkeypatch.setattr(system_config, "POSTGRES_HOST", server["host"])
    monkeypatch.setattr(system_config, "POSTGRES_PORT", server["port"])
    monkeypatch.setattr(system_config, "POSTGRES_USER", server["user"])
    monkeypatch.setattr(system_config, "POSTGRES_PASSWORD", server["password"])
    monkeypatch.setattr(system_config, "POSTGRES_DB", name)
    monkeypatch.setattr(
        system_config, "POSTGRES_SSLMODE", os.getenv("POSTGRES_SSLMODE", "prefer")
    )
    try:
        yield name
    finally:
        with admin.cursor() as cur:
            cur.execute(f"DROP DATABASE {name} WITH (FORCE)")
        admin.close()


@pytest.fixture(params=["sqlite", "sqlcipher", "postgres"])
def db(request, tmp_path, monkeypatch):
    """A migrated, throwaway database that the jobs are pointed at."""
    from database.migrations import runner

    if request.param == "postgres":
        path = Path(request.getfixturevalue("postgres_database"))
        manager = DatabaseManager(db_path=path, db_type="postgresql")
    else:
        if request.param == "sqlcipher":
            pytest.importorskip("sqlcipher3")
            monkeypatch.setattr(system_config, "DB_ENCRYPTION_ENABLED", True)
            monkeypatch.setattr(system_config, "DB_ENCRYPTION_KEY", "ab" * 32)
        path = tmp_path / "jobs.db"
        manager = DatabaseManager(db_path=path, db_type="sqlite")

    runner.upgrade("head", manager=manager)
    monkeypatch.setattr(jobs, "db_manager", manager)
    monkeypatch.setattr(email_service, "db", manager)
    try:
        yield manager
    finally:
        if manager.db_type == "postgresql":
            manager.adapter.shutdown_pool()
        else:
            manager.adapter.close()
        DatabaseManager._instances.pop(f"{manager.db_type}:{path}", None)


@pytest.fixture
def mailbox(monkeypatch):
    """SMTP switched on, with a server that records what it is given."""
    delivered = []
    rejected = set()

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, **kwargs):
            pass

        def login(self, *args):
            pass

        def sendmail(self, sender, to, message):
            import email as email_lib

            if to in rejected:
                raise ConnectionRefusedError("mail server refused the connection")
            parsed = email_lib.message_from_string(message)
            body = "".join(
                part.get_payload(decode=True).decode()
                for part in parsed.walk()
                if not part.is_multipart()
            )
            delivered.append(
                SimpleNamespace(to=to, subject=parsed["Subject"], body=body)
            )

    monkeypatch.setattr("core.email_service.smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr(email_service, "enabled", True)
    monkeypatch.setattr(system_config, "ADMIN_EMAIL", "operator@example.test")
    return SimpleNamespace(delivered=delivered, rejected=rejected)


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------


def _insert(db, table, **row):
    columns = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    db.execute_write(
        f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(row.values())
    )


def _family(db, key, child="Elena", **account):
    """One parent (parent id ``key``) with one child (profile id ``key``-child)."""
    _insert(
        db,
        "accounts",
        **{
            "parent_id": key,
            "username": key,
            "password_hash": "x",
            "device_id": key,
            "created_at": _ago(days=900),
            "role": "parent",
            "name": key.title(),
            "encrypted_email": get_email_crypto().encrypt_email(f"{key}@example.test"),
            **account,
        },
    )
    _insert(
        db,
        "child_profiles",
        profile_id=f"{key}-child",
        parent_id=key,
        name=field_crypto.NAME_PLACEHOLDER,
        encrypted_name=field_crypto.encrypt_name(child),
        age=10,
        grade="5th",
        created_at=_ago(days=900),
    )
    return f"{key}-child"


def _chat(db, profile, key, message_at, ended_at=None):
    """A session holding one conversation holding one message."""
    _insert(
        db,
        "sessions",
        session_id=key,
        profile_id=profile,
        started_at=message_at,
        ended_at=ended_at,
    )
    _insert(
        db,
        "conversations",
        conversation_id=key,
        session_id=key,
        profile_id=profile,
        created_at=message_at,
        updated_at=message_at,
    )
    _insert(
        db,
        "messages",
        message_id=key,
        conversation_id=key,
        role="user",
        content="hi",
        timestamp=message_at,
    )


def _incident(db, profile, kind, at, severity="minor", resolved=False):
    _insert(
        db,
        "safety_incidents",
        profile_id=profile,
        incident_type=kind,
        severity=severity,
        timestamp=at,
        resolved=resolved,
        resolved_at=at if resolved else None,
    )


def _token(db, key, expires_at, is_valid=True):
    _insert(
        db,
        "auth_tokens",
        token_id=key,
        user_id="ana",
        parent_id="ana",
        created_at=_ago(days=30),
        expires_at=expires_at,
        is_valid=is_valid,
    )


def _ids(db, table, column):
    return {row[column] for row in db.execute_query(f"SELECT {column} FROM {table}")}


def _run(name):
    return celery_app.tasks[SCHEDULED[name]].apply()


# ---------------------------------------------------------------------------
# Scheduled deletion
# ---------------------------------------------------------------------------


def test_messages(db):
    child = _family(db, "ana")
    _chat(db, child, "old", _ago(days=181))
    _chat(db, child, "recent", _ago(days=179))
    result = _run("cleanup-old-messages")
    assert (result.state, result.result) == ("SUCCESS", 1)
    assert _ids(db, "messages", "message_id") == {"recent"}


def test_auth_tokens(db):
    _family(db, "ana")
    # Expired within the same day: datetime('now') has a space where the stored
    # value has a "T", so SQLite used to keep these until the next day.
    _token(db, "expired", _ago(minutes=5))
    _token(db, "revoked", _ago(days=-1), is_valid=False)
    _token(db, "live", _ago(days=-1))
    result = _run("cleanup-old-sessions")
    assert (result.state, result.result) == ("SUCCESS", 2)
    assert _ids(db, "auth_tokens", "token_id") == {"live"}


def test_incidents(db):
    child = _family(db, "ana")
    _incident(db, child, "old_resolved", _ago(days=91), resolved=True)
    _incident(db, child, "old_open", _ago(days=91))
    _incident(db, child, "new_resolved", _ago(days=89), resolved=True)
    result = _run("cleanup-old-incidents")
    assert (result.state, result.result) == ("SUCCESS", 1)
    left = _ids(db, "safety_incidents", "incident_type")
    assert left == {"old_open", "new_resolved"}


def test_audit_log(db):
    for event, days in (("old", 366), ("recent", 364)):
        _insert(
            db, "audit_log", timestamp=_ago(days=days), event_type=event, action="x"
        )
    result = _run("cleanup-audit-logs")
    assert (result.state, result.result) == ("SUCCESS", 1)
    assert _ids(db, "audit_log", "event_type") == {"recent"}


def test_ended_sessions(db):
    child = _family(db, "ana")
    _chat(db, child, "old", _ago(days=200), ended_at=_ago(days=181))
    _chat(db, child, "recent", _ago(days=200), ended_at=_ago(days=179))
    _chat(db, child, "open", _ago(days=1))
    # Never closed, because the child did not come back.
    _chat(db, child, "abandoned", _ago(days=181))
    result = _run("cleanup-ended-sessions")
    assert (result.state, result.result) == ("SUCCESS", 2)
    assert _ids(db, "sessions", "session_id") == {"recent", "open"}


def test_analytics(db):
    child = _family(db, "ana")
    for subject, days in (("old", 731), ("edge", 730), ("recent", 729)):
        _insert(
            db,
            "learning_analytics",
            profile_id=child,
            date=_ago(days=days)[:10],
            subject_area=subject,
        )
    result = _run("cleanup-analytics")
    assert (result.state, result.result) == ("SUCCESS", 1)
    left = _ids(db, "learning_analytics", "subject_area")
    assert left == {"edge", "recent"}


def test_vacuum(db):
    result = _run("vacuum-database")
    assert (result.state, result.result) == ("SUCCESS", True)


def test_negative_retention_deletes_nothing(db, monkeypatch):
    child = _family(db, "ana")
    _chat(db, child, "today", _ago(minutes=1))
    monkeypatch.setattr(jobs.safety_config, "CONVERSATION_RETENTION_DAYS", -1)
    assert _run("cleanup-old-messages").failed()
    assert _ids(db, "messages", "message_id") == {"today"}


# ---------------------------------------------------------------------------
# Failures are reported as failures
# ---------------------------------------------------------------------------

TABLE_USED_BY = {
    "cleanup-old-messages": "messages",
    "cleanup-old-sessions": "auth_tokens",
    "cleanup-old-incidents": "safety_incidents",
    "send-daily-safety-digests": "safety_incidents",
    "cleanup-audit-logs": "audit_log",
    "cleanup-ended-sessions": "sessions",
    "cleanup-analytics": "learning_analytics",
}


def test_every_scheduled_job_is_covered():
    assert set(TABLE_USED_BY) | {"vacuum-database"} == set(SCHEDULED)


@pytest.mark.parametrize("name", sorted(TABLE_USED_BY))
def test_job_fails_when_its_statement_fails(db, mailbox, name):
    table = TABLE_USED_BY[name]
    db.execute_write(f"ALTER TABLE {table} RENAME TO {table}_gone")
    assert _run(name).failed()


def test_vacuum_failure_is_reported(monkeypatch):
    class Broken:
        db_type = "sqlite"

        def execute_write(self, query):
            raise OSError("disk full")

    monkeypatch.setattr(jobs, "db_manager", Broken())
    assert _run("vacuum-database").failed()


def test_maintenance_run_reports_a_failed_job(db, mailbox, tmp_path):
    """The home deploy's entry point: exit status, retry state, operator email."""
    import json

    from scripts import run_maintenance

    state = tmp_path / "state.json"
    child = _family(db, "ana")
    _chat(db, child, "old", _ago(days=200))
    db.execute_write("ALTER TABLE auth_tokens RENAME TO auth_tokens_gone")

    assert run_maintenance.run(state_path=state) == 1

    assert set(json.loads(state.read_text())) == set(SCHEDULED) - {
        "cleanup-old-sessions"
    }
    assert _ids(db, "messages", "message_id") == set()  # the other jobs still ran
    alert = [m for m in mailbox.delivered if m.to == "operator@example.test"]
    assert len(alert) == 1
    assert "cleanup-old-sessions" in alert[0].body

    db.execute_write("ALTER TABLE auth_tokens_gone RENAME TO auth_tokens")
    mailbox.delivered.clear()
    assert run_maintenance.run(state_path=state) == 0
    assert mailbox.delivered == []


# ---------------------------------------------------------------------------
# Parent notifications
# ---------------------------------------------------------------------------


def test_digest_reaches_the_right_parents(db, mailbox):
    ana = _family(db, "ana", child="Elena <3")
    _incident(db, ana, "profanity", _ago(hours=2))
    _incident(db, ana, "drugs", _ago(hours=25))
    _incident(db, ana, "bullying", _ago(hours=2), resolved=True)
    _incident(db, ana, "weapons", _ago(hours=2), severity="major")
    _incident(
        db, _family(db, "ben", email_notifications_enabled=False), "x", _ago(hours=2)
    )
    _incident(db, _family(db, "cat", encrypted_email=None), "x", _ago(hours=2))
    _family(db, "dan")

    result = _run("send-daily-safety-digests")

    assert (result.state, result.result) == ("SUCCESS", 1)
    (digest,) = mailbox.delivered
    assert digest.to == "ana@example.test"
    assert "Elena &lt;3" in digest.body
    assert field_crypto.NAME_PLACEHOLDER not in digest.body
    assert title_for("profanity") in digest.body
    for other in ("drugs", "bullying", "weapons"):
        assert title_for(other) not in digest.body


def test_one_undeliverable_digest_fails_the_job_but_not_the_others(db, mailbox):
    for key in ("ana", "ben", "cat"):
        _incident(db, _family(db, key), "language", _ago(hours=2))
    mailbox.rejected.add("ben@example.test")

    result = _run("send-daily-safety-digests")

    assert result.failed()
    assert "1 of 3" in str(result.result)
    # each reachable parent exactly once: the job must not retry as a whole
    assert sorted(m.to for m in mailbox.delivered) == [
        "ana@example.test",
        "cat@example.test",
    ]


def test_digest_is_skipped_while_email_is_not_configured(db, monkeypatch):
    monkeypatch.setattr(email_service, "enabled", False)
    _incident(db, _family(db, "ana"), "language", _ago(hours=2))
    result = _run("send-daily-safety-digests")
    assert (result.state, result.result) == ("SUCCESS", 0)


def test_safety_monitor_alert_is_recorded_and_emailed(db, mailbox):
    """On PostgreSQL the update was rejected, and the email after it never sent."""
    from safety.safety_monitor import MonitoringProfile, SafetyMonitor

    child = _family(db, "ana", child="Elena")
    _incident(db, child, "self_harm", _ago(minutes=1), severity="critical")
    profile = MonitoringProfile(profile_id=child, parent_id="ana")
    profile.critical_incidents = 1

    SafetyMonitor(db=db)._create_parent_alert(profile, "session")

    (row,) = db.execute_query("SELECT parent_notified FROM safety_incidents")
    assert bool(row["parent_notified"]) is True
    assert [m.to for m in mailbox.delivered] == ["ana@example.test"]
    assert "Elena" in mailbox.delivered[0].body


def test_incident_logger_marks_the_parent_notified(db, monkeypatch):
    from safety.incident_logger import incident_logger

    monkeypatch.setattr(incident_logger, "db", db)
    _incident(db, _family(db, "ana"), "bullying", _ago(minutes=1), severity="major")
    (row,) = db.execute_query("SELECT incident_id FROM safety_incidents")
    assert incident_logger.mark_parent_notified(row["incident_id"]) is True
    (row,) = db.execute_query("SELECT parent_notified FROM safety_incidents")
    assert bool(row["parent_notified"]) is True


# ---------------------------------------------------------------------------
# Deleting a family's data on request
# ---------------------------------------------------------------------------


def _delete(parent_id):
    return jobs.delete_user_data.apply(args=(parent_id,))


def _due_for_deletion(db):
    for key in ("ana", "ben"):
        child = _family(db, key, deletion_requested_at=_ago(days=31))
        _chat(db, child, key, _ago(days=2))
        _incident(db, child, key, _ago(days=2))
        _insert(
            db, "sessions", session_id=f"{key}-own", parent_id=key, started_at=_ago()
        )
    _token(db, "ana", _ago(days=-1))


def _family_rows(db):
    return {
        "accounts": _ids(db, "accounts", "parent_id"),
        "child_profiles": _ids(db, "child_profiles", "parent_id"),
        "messages": _ids(db, "messages", "message_id"),
        "conversations": _ids(db, "conversations", "conversation_id"),
        "sessions": _ids(db, "sessions", "session_id"),
        "safety_incidents": _ids(db, "safety_incidents", "incident_type"),
        "auth_tokens": _ids(db, "auth_tokens", "token_id"),
    }


def test_deletion_request_is_recorded_then_waits(db):
    _family(db, "ana")
    for _ in range(2):  # first call records the request, second finds it pending
        result = _delete("ana")
        assert (result.state, result.result) == ("SUCCESS", False)
    (row,) = db.execute_query("SELECT deletion_requested_at FROM accounts")
    requested = datetime.fromisoformat(row["deletion_requested_at"])
    assert datetime.now(timezone.utc) - requested < timedelta(minutes=1)


def test_deletion_removes_that_family_only(db):
    _due_for_deletion(db)
    result = _delete("ana")
    assert (result.state, result.result) == ("SUCCESS", True)
    assert _family_rows(db) == {
        "accounts": {"ben"},
        "child_profiles": {"ben"},
        "messages": {"ben"},
        "conversations": {"ben"},
        "sessions": {"ben", "ben-own"},
        "safety_incidents": {"ben"},
        "auth_tokens": set(),
    }


def test_failed_deletion_is_reported_and_leaves_nothing_half_deleted(db):
    _due_for_deletion(db)
    before = _family_rows(db)
    db.execute_write("ALTER TABLE auth_tokens RENAME TO auth_tokens_gone")

    assert _delete("ana").failed()

    db.execute_write("ALTER TABLE auth_tokens_gone RENAME TO auth_tokens")
    assert _family_rows(db) == before


# ---------------------------------------------------------------------------
# The retention command line tool (utils/data_retention_cli.py)
# ---------------------------------------------------------------------------


def test_retention_manager_deletes_and_records_it(db, monkeypatch):
    from utils.data_retention import data_retention_manager

    monkeypatch.setattr(data_retention_manager, "db", db)
    child = _family(db, "ana")
    _chat(db, child, "old", _ago(days=200), ended_at=_ago(days=200))
    _incident(db, child, "old", _ago(days=100), resolved=True)
    _token(db, "revoked", _ago(days=-1), is_valid=False)

    results = data_retention_manager.run_all_cleanup_tasks()

    assert {t["status"] for t in results["tasks"].values()} == {"success"}, results
    assert _ids(db, "safety_incidents", "incident_type") == set()
    assert _ids(db, "auth_tokens", "token_id") == set()
    assert _ids(db, "sessions", "session_id") == set()
    events = _ids(db, "audit_log", "event_type")
    assert events == {"data_retention"}


# ---------------------------------------------------------------------------
# Same SQL defects outside the jobs
# ---------------------------------------------------------------------------


def test_other_boolean_and_date_statements(db, monkeypatch):
    from api.routes import metrics
    from storage.conversation_store import ConversationStore
    from utils.error_tracking import ErrorTracker

    child = _family(db, "ana")
    _chat(db, child, "today", _ago(hours=1))
    _chat(db, child, "earlier", _ago(hours=25))

    store = ConversationStore(db)
    assert store.flag_conversation("today", "review") is True
    (flagged,) = db.execute_query(
        "SELECT conversation_id FROM conversations WHERE is_flagged = TRUE"
    )
    assert flagged["conversation_id"] == "today"

    tracker = ErrorTracker()
    monkeypatch.setattr(tracker, "db", db)
    tracker._create_error_record(
        "h", "ValueError", "m", "mod", "fn", 1, "", "error", None, None, None
    )
    assert tracker.get_error_summary()["unresolved_errors"] == 1

    monkeypatch.setattr(metrics, "db_manager", db)
    exported = "\n".join(metrics.PrometheusMetrics().get_application_metrics())
    assert "snflwr_messages_24h 1" in exported
