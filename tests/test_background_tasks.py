"""
Tests for Celery background tasks.

Covers data retention cleanup (COPPA compliance), email sending with
retry logic, user data export/deletion with grace period, and database
maintenance. All external services (DB, SMTP, Redis) are mocked.
"""

import json
import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, MagicMock, call

# Celery is optional in dev — skip if not installed
pytest.importorskip("celery")

from celery.schedules import crontab

from core.chat_recorder import EXPORT_NOTE


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_db():
    """Mock db_manager with default returns."""
    db = MagicMock()
    db.execute_write.return_value = 0
    db.execute_read.return_value = []
    return db


@pytest.fixture
def mock_email():
    """Mock email_service."""
    svc = MagicMock()
    svc.send_email.return_value = (True, None)
    return svc


def _days_ago(iso_timestamp: str) -> int:
    age = datetime.now(timezone.utc) - datetime.fromisoformat(
        iso_timestamp if "T" in iso_timestamp else f"{iso_timestamp}T00:00:00+00:00"
    )
    return age.days


# ---------------------------------------------------------------------------
# CLEANUP TASKS — COPPA Data Retention
# ---------------------------------------------------------------------------

class TestCleanupOldMessages:

    @patch("tasks.background_tasks.db_manager")
    def test_deletes_messages_older_than_180_days(self, mock_db):
        from tasks.background_tasks import cleanup_old_messages
        mock_db.execute_write.return_value = 42

        result = cleanup_old_messages()

        assert result == 42
        sql = mock_db.execute_write.call_args[0][0]
        assert "DELETE FROM messages" in sql
        (cutoff,) = mock_db.execute_write.call_args[0][1]
        assert _days_ago(cutoff) == 180

    @patch("tasks.background_tasks.db_manager")
    def test_db_error_fails_the_task(self, mock_db):
        import sqlite3
        from tasks.background_tasks import cleanup_old_messages
        mock_db.execute_write.side_effect = sqlite3.OperationalError("disk I/O")

        with pytest.raises(sqlite3.OperationalError):
            cleanup_old_messages()


class TestCleanupOldSessions:

    @patch("tasks.background_tasks.db_manager")
    def test_deletes_expired_and_invalid_tokens(self, mock_db):
        from tasks.background_tasks import cleanup_old_sessions
        mock_db.execute_write.return_value = 15

        result = cleanup_old_sessions()

        assert result == 15
        sql = mock_db.execute_write.call_args[0][0]
        assert "DELETE FROM auth_tokens" in sql
        assert "expires_at" in sql
        assert "is_valid = FALSE" in sql
        (cutoff,) = mock_db.execute_write.call_args[0][1]
        assert _days_ago(cutoff) == 0

    @patch("tasks.background_tasks.db_manager")
    def test_db_error_fails_the_task(self, mock_db):
        import sqlite3
        from tasks.background_tasks import cleanup_old_sessions
        mock_db.execute_write.side_effect = sqlite3.OperationalError("locked")

        with pytest.raises(sqlite3.OperationalError):
            cleanup_old_sessions()


class TestCleanupOldIncidents:

    @patch("tasks.background_tasks.db_manager")
    def test_only_deletes_resolved_incidents(self, mock_db):
        """COPPA: only resolved incidents should be purged."""
        from tasks.background_tasks import cleanup_old_incidents
        mock_db.execute_write.return_value = 7

        result = cleanup_old_incidents()

        assert result == 7
        sql = mock_db.execute_write.call_args[0][0]
        assert "DELETE FROM safety_incidents" in sql
        assert "resolved = TRUE" in sql
        (cutoff,) = mock_db.execute_write.call_args[0][1]
        assert _days_ago(cutoff) == 90

    @patch("tasks.background_tasks.db_manager")
    def test_db_error_fails_the_task(self, mock_db):
        import sqlite3
        from tasks.background_tasks import cleanup_old_incidents
        mock_db.execute_write.side_effect = sqlite3.OperationalError("err")

        with pytest.raises(sqlite3.OperationalError):
            cleanup_old_incidents()


class TestCleanupAuditLogs:

    @patch("tasks.background_tasks.db_manager")
    def test_uses_configured_retention_days(self, mock_db):
        from tasks.background_tasks import cleanup_audit_logs
        mock_db.execute_write.return_value = 100

        result = cleanup_audit_logs()

        sql = mock_db.execute_write.call_args[0][0]
        assert "DELETE FROM audit_log" in sql
        (cutoff,) = mock_db.execute_write.call_args[0][1]
        assert _days_ago(cutoff) == 365


class TestCleanupEndedSessions:

    @patch("tasks.background_tasks.db_manager")
    def test_deletes_by_when_a_session_was_last_used(self, mock_db):
        from tasks.background_tasks import cleanup_ended_sessions
        mock_db.execute_write.return_value = 20

        result = cleanup_ended_sessions()

        sql = mock_db.execute_write.call_args[0][0]
        assert "DELETE FROM sessions" in sql
        assert "COALESCE(ended_at, last_activity, started_at)" in sql
        (cutoff,) = mock_db.execute_write.call_args[0][1]
        assert _days_ago(cutoff) == 180


class TestCleanupAnalytics:

    @patch("tasks.background_tasks.db_manager")
    def test_uses_730_day_retention(self, mock_db):
        from tasks.background_tasks import cleanup_analytics
        mock_db.execute_write.return_value = 5

        result = cleanup_analytics()

        sql = mock_db.execute_write.call_args[0][0]
        assert "DELETE FROM learning_analytics" in sql
        (cutoff,) = mock_db.execute_write.call_args[0][1]
        assert _days_ago(cutoff) == 730


class TestVacuumDatabase:

    @patch("tasks.background_tasks.db_manager")
    def test_sqlite_runs_vacuum(self, mock_db):
        from tasks.background_tasks import vacuum_database
        mock_db.db_type = "sqlite"
        mock_db.execute_write.return_value = None

        result = vacuum_database()

        assert result is True
        mock_db.execute_write.assert_called_once_with("VACUUM")

    def test_postgresql_skips_vacuum(self):
        """PostgreSQL uses autovacuum — VACUUM should be skipped."""
        from tasks.background_tasks import vacuum_database
        with patch("tasks.background_tasks.db_manager") as mock_db:
            mock_db.db_type = "postgresql"
            result = vacuum_database()

        assert result is True
        mock_db.execute_write.assert_not_called()


class TestBackupDatabase:
    """The scheduled backup task — closes the gap where backups never ran."""

    def test_success_runs_backup_and_returns_true(self):
        from tasks.background_tasks import backup_database
        with patch("scripts.backup_database.DatabaseBackup") as MockBackup:
            MockBackup.return_value.backup_enabled = True
            MockBackup.return_value.run_backup.return_value = True

            result = backup_database()

        assert result is True
        MockBackup.return_value.run_backup.assert_called_once_with()

    def test_failure_raises_so_celery_records_a_failed_task(self):
        """A failed backup must surface as a Celery failure, never a silent success."""
        from tasks.background_tasks import backup_database
        with patch("scripts.backup_database.DatabaseBackup") as MockBackup:
            MockBackup.return_value.backup_enabled = True
            MockBackup.return_value.run_backup.return_value = False

            with pytest.raises(RuntimeError):
                backup_database()

    def test_disabled_backup_skips_without_raising(self):
        """BACKUP_ENABLED=false is a deliberate config choice, not a failure —
        the daily task must skip cleanly, never raise (else it fails every day)."""
        from tasks.background_tasks import backup_database
        with patch("scripts.backup_database.DatabaseBackup") as MockBackup:
            MockBackup.return_value.backup_enabled = False

            result = backup_database()

        assert result is True
        MockBackup.return_value.run_backup.assert_not_called()


class TestBackupScheduled:
    """Regression for the HIGH finding: backup tooling existed but was never
    registered in Celery Beat, so it never auto-ran in any shipped deployment."""

    def test_backup_is_in_beat_schedule_daily(self):
        from utils.celery_config import celery_app

        schedule = celery_app.conf.beat_schedule
        entries = [
            e for e in schedule.values()
            if e.get("task") == "tasks.background_tasks.backup_database"
        ]
        assert entries, "backup_database must be registered in beat_schedule"
        entry = entries[0]
        # A fixed time of day, not timedelta(days=1): beat counts an interval from
        # its own start and its state file does not survive a redeploy, so frequent
        # redeploys would postpone the backup for ever.
        assert entry["schedule"] == crontab(hour=3, minute=0)
        assert entry.get("options", {}).get("queue") == "maintenance"

    def test_backup_has_time_to_finish_but_not_to_be_run_twice(self):
        """The app-wide 5-minute limit kills a school-sized dump unreported; past
        the broker's one-hour visibility timeout a second worker gets the task."""
        from tasks.background_tasks import backup_database

        assert 600 < backup_database.soft_time_limit < backup_database.time_limit < 3600


# ---------------------------------------------------------------------------
# EMAIL TASKS
# ---------------------------------------------------------------------------

class TestSendEmail:

    @patch("tasks.background_tasks.email_service")
    def test_successful_send(self, mock_svc):
        from tasks.background_tasks import send_email
        mock_svc.send_email.return_value = (True, None)

        result = send_email("parent@test.com", "Subject", "<p>Hello</p>")

        assert result is True
        mock_svc.send_email.assert_called_once_with(
            to_email="parent@test.com",
            subject="Subject",
            html_content="<p>Hello</p>",
            text_content=None,
        )

    @patch("tasks.background_tasks.email_service")
    def test_failure_triggers_retry(self, mock_svc):
        from tasks.background_tasks import EmailDeliveryError, send_email
        mock_svc.send_email.return_value = (False, "mailbox unavailable")

        # Outside a worker, self.retry() re-raises the cause
        with pytest.raises(EmailDeliveryError, match="mailbox unavailable"):
            send_email("parent@test.com", "Subject", "<p>Hi</p>")

    @patch("tasks.background_tasks.email_service")
    def test_every_attempt_failing_fails_the_task(self, mock_svc):
        from tasks.background_tasks import send_email
        mock_svc.send_email.return_value = (False, "mailbox unavailable")

        result = send_email.apply(args=("parent@test.com", "Subject", "<p>Hi</p>"))

        assert result.failed()
        assert mock_svc.send_email.call_count == 4  # first attempt + 3 retries

    @patch("tasks.background_tasks.email_service")
    def test_smtp_disabled_is_not_retried(self, mock_svc):
        from tasks.background_tasks import send_email
        mock_svc.enabled = False

        assert send_email("parent@test.com", "Subject", "<p>Hi</p>") is False
        mock_svc.send_email.assert_not_called()


class TestSendSafetyAlert:

    @patch("tasks.background_tasks.send_email")
    def test_html_escapes_user_input(self, mock_send):
        """XSS prevention: user-controlled values must be HTML-escaped."""
        from tasks.background_tasks import send_safety_alert
        mock_send.return_value = True

        # Inject XSS in child_name
        send_safety_alert(
            parent_email="p@test.com",
            child_name='<script>alert("xss")</script>',
            incident_type="test",
            severity="CRITICAL",
            timestamp="2024-01-01",
            details="some details",
        )

        # The html_content passed to send_email should have escaped the script tag
        call_args = mock_send.call_args
        html = call_args[1].get("html_content") or call_args[0][2]
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    @patch("tasks.background_tasks.send_email")
    def test_severity_colors(self, mock_send):
        """Alert email uses different colors for different severities."""
        from tasks.background_tasks import send_safety_alert
        mock_send.return_value = True

        send_safety_alert("p@test.com", "Child", "test", "CRITICAL", "2024-01-01", "d")
        html = mock_send.call_args[0][2] if len(mock_send.call_args[0]) > 2 else mock_send.call_args[1]["html_content"]
        assert "#d63031" in html  # critical red


class TestSendDailyDigests:

    @patch("tasks.background_tasks.email_service", MagicMock(enabled=True))
    @patch("tasks.background_tasks.send_email")
    @patch("tasks.background_tasks.get_email_crypto")
    @patch("tasks.background_tasks.db_manager")
    def test_sends_digest_to_parents_with_incidents(self, mock_db, mock_crypto_fn, mock_send):
        from tasks.background_tasks import send_daily_safety_digests

        crypto = MagicMock()
        crypto.decrypt_email.return_value = "parent@test.com"
        mock_crypto_fn.return_value = crypto

        mock_db.execute_read.side_effect = [
            # First call: parents with unresolved incidents
            [{"encrypted_email": "enc_email", "parent_id": "p1"}],
            # Second call: incidents for parent p1
            [{"child_name": "Tommy", "incident_type": "prohibited", "timestamp": "2024-01-01"}],
        ]

        result = send_daily_safety_digests()

        assert result == 1
        mock_send.delay.assert_called_once()
        # Subject should mention incident count
        subject = mock_send.delay.call_args[0][1]
        assert "1 incidents" in subject or "1 incident" in subject

    @patch("tasks.background_tasks.get_email_crypto")
    @patch("tasks.background_tasks.db_manager")
    def test_no_incidents_sends_zero_digests(self, mock_db, mock_crypto_fn):
        from tasks.background_tasks import send_daily_safety_digests

        mock_db.execute_read.return_value = []  # No parents with incidents

        result = send_daily_safety_digests()

        assert result == 0


# ---------------------------------------------------------------------------
# DATA EXPORT / DELETE — COPPA Right to Deletion
# ---------------------------------------------------------------------------

class TestExportUserData:

    @patch("tasks.background_tasks.db_manager")
    def test_exports_all_user_data_to_json(self, mock_db, tmp_path):
        from tasks.background_tasks import export_user_data

        mock_db.execute_read.side_effect = [
            # User account
            [{"parent_id": "u1", "username": "parent1"}],
            # Child profiles
            [{"profile_id": "p1", "name": "Child1"}],
            # Messages for profile p1
            [{"message_id": "m1", "content": "hello"}],
            # Incidents for profile p1
            [{"incident_id": 1, "incident_type": "test"}],
        ]

        with patch("tasks.background_tasks.system_config") as mock_cfg:
            mock_cfg.APP_DATA_DIR = tmp_path
            result = export_user_data("u1")

        assert result is not None
        assert result.endswith(".json")
        # Verify file was written with correct structure
        with open(result) as f:
            data = json.load(f)
        assert data["user"]["parent_id"] == "u1"
        assert data["note"] == EXPORT_NOTE
        assert len(data["profiles"]) == 1
        assert data["profiles"][0]["profile"]["name"] == "Child1"

    @patch("tasks.background_tasks.db_manager")
    def test_db_error_fails_the_task(self, mock_db):
        import sqlite3
        from tasks.background_tasks import export_user_data
        mock_db.execute_read.side_effect = sqlite3.OperationalError("err")

        with pytest.raises(sqlite3.OperationalError):
            export_user_data("u1")


class TestDeleteUserData:

    @patch("tasks.background_tasks.db_manager")
    def test_first_call_marks_for_deletion(self, mock_db):
        """First call should mark the account, not delete yet."""
        from tasks.background_tasks import delete_user_data

        mock_db.execute_read.side_effect = [
            # User exists, no deletion_requested_at
            [{"deletion_requested_at": None}],
        ]

        result = delete_user_data("u1", grace_period_days=30)

        assert result is False  # Not deleted yet, just marked
        # Should have set deletion_requested_at
        write_sql = mock_db.execute_write.call_args[0][0]
        assert "deletion_requested_at" in write_sql

    @patch("tasks.background_tasks.db_manager")
    def test_within_grace_period_not_deleted(self, mock_db):
        """During grace period, data should NOT be deleted."""
        from tasks.background_tasks import delete_user_data

        # Requested 5 days ago, grace period is 30 days
        requested_at = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
        mock_db.execute_read.side_effect = [
            [{"deletion_requested_at": requested_at}],
        ]

        result = delete_user_data("u1", grace_period_days=30)

        assert result is False
        mock_db.execute_write.assert_not_called()

    # Deletion after the grace period runs in one transaction and is covered on
    # real databases in tests/test_scheduled_jobs_databases.py.

    @patch("tasks.background_tasks.db_manager")
    def test_nonexistent_user_returns_false(self, mock_db):
        from tasks.background_tasks import delete_user_data
        mock_db.execute_read.return_value = []

        result = delete_user_data("nonexistent")

        assert result is False

    @patch("tasks.background_tasks.db_manager")
    def test_db_error_fails_the_task(self, mock_db):
        import sqlite3
        from tasks.background_tasks import delete_user_data
        mock_db.execute_read.side_effect = sqlite3.OperationalError("err")

        with pytest.raises(sqlite3.OperationalError):
            delete_user_data("u1")


# ---------------------------------------------------------------------------
# BATCH EMAIL
# ---------------------------------------------------------------------------

class TestSendBatchEmails:

    @patch("tasks.background_tasks.send_email")
    def test_queues_all_emails(self, mock_send):
        from tasks.background_tasks import send_batch_emails
        mock_send.apply_async.return_value = MagicMock()

        emails = [
            {"to": "a@test.com", "subject": "S1", "html_content": "<p>1</p>"},
            {"to": "b@test.com", "subject": "S2", "html_content": "<p>2</p>"},
        ]

        result = send_batch_emails(emails)

        assert result["success"] == 2
        assert result["failed"] == 0
        assert mock_send.apply_async.call_count == 2


# ---------------------------------------------------------------------------
# BROKER OUTAGE AND FAILURE ALERTS
# ---------------------------------------------------------------------------

class TestSafeDispatch:

    def test_falls_back_when_the_broker_is_unreachable(self):
        """Kombu wraps connection errors in its own class, not an OSError."""
        from kombu.exceptions import OperationalError
        from tasks.background_tasks import safe_dispatch

        task = MagicMock(return_value="ran here")
        task.delay.side_effect = OperationalError("no broker")

        assert safe_dispatch(task, "a", fallback_sync=True) == "ran here"
        assert safe_dispatch(task, "a") is None
        task.assert_called_once_with("a")


class TestFailureAlert:

    SCHEDULED = "tasks.background_tasks.cleanup_old_messages"

    @staticmethod
    def _fail(task_name, eager=False):
        from utils import celery_config

        sender = MagicMock()
        sender.name = task_name
        sender.request.is_eager = eager
        with patch.object(celery_config, "store_failed_task") as dead_letter, \
             patch.object(celery_config.celery_app, "send_task") as send_task, \
             patch.object(celery_config.system_config, "ADMIN_EMAIL", "op@test.com"), \
             patch.dict(celery_config._failed_task_counts, clear=True):
            celery_config.handle_task_failure(
                sender=sender, task_id="t1",
                exception=RuntimeError("Key (email)=(secret@test.com)"),
                args=(), kwargs={},
            )
        return dead_letter, send_task

    def test_scheduled_job_alerts_the_operator_on_first_failure(self):
        import inspect
        from tasks.background_tasks import send_email

        _, send_task = self._fail(self.SCHEDULED)

        send_task.assert_called_once()
        assert send_task.call_args.args == (send_email.name,)
        kwargs = send_task.call_args.kwargs["kwargs"]
        inspect.signature(send_email.run).bind(**kwargs)  # the task accepts them
        assert kwargs["to_email"] == "op@test.com"
        assert self.SCHEDULED in kwargs["html_content"]
        assert "secret@test.com" not in kwargs["html_content"]

    def test_other_tasks_wait_for_the_threshold(self):
        _, send_task = self._fail("tasks.background_tasks.generate_ai_batch")
        send_task.assert_not_called()

    def test_no_alert_email_about_failing_to_send_email(self):
        from utils import celery_config

        with patch.object(celery_config, "_ALERT_THRESHOLD", 1):
            _, send_task = self._fail("tasks.background_tasks.send_email")
        send_task.assert_not_called()

    def test_broker_is_not_used_for_a_brokerless_run(self):
        dead_letter, send_task = self._fail(self.SCHEDULED, eager=True)
        dead_letter.delay.assert_not_called()
        send_task.assert_not_called()
