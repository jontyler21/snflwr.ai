"""
Background Tasks
Celery tasks for asynchronous processing of time-consuming operations
Improves API response times by offloading work to background workers
"""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from html import escape as html_escape
from typing import Any, Callable, Dict, List, Optional
import json

import smtplib

from kombu.exceptions import OperationalError as BrokerOperationalError

from utils.celery_config import celery_app
from utils import once
from utils.logger import get_logger, mask_email
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS
import core.profile_manager.field_crypto as field_crypto
from core import (
    chat_page_copy,
    child_age,
    child_deletion,
    policy_notice,
    release_notice,
    retention,
)
from core.chat_recorder import EXPORT_NOTE
from core.email_service import email_service
from core.email_crypto import get_email_crypto
from core.local_day import say_when
from core.study_vault import study_vault
from safety.alert_guidance import TOPIC_NOTE_PREFIX, title_for
from config import safety_config, system_config

try:
    from redis.exceptions import RedisError
except ImportError:
    RedisError = OSError  # type: ignore[misc,assignment]

logger = get_logger(__name__)

# What .delay()/.apply_async() raise when the broker cannot be reached. Kombu
# wraps the transport's error in its own OperationalError, which is neither an
# OSError nor a RedisError, so it has to be named explicitly.
BROKER_ERRORS = (ConnectionError, OSError, RedisError, BrokerOperationalError)


class EmailDeliveryError(smtplib.SMTPException):
    """An email was not accepted by the configured SMTP server."""


# ============================================================================
# SAFE DISPATCH UTILITY
# ============================================================================

def safe_dispatch(task, *args, fallback_sync=False, **kwargs):
    """
    Dispatch a Celery task with graceful degradation when the broker is unavailable.

    When Redis (the Celery broker) is down, .delay() raises a connection error.
    This wrapper catches that and:
      - If fallback_sync=True, runs the task function synchronously (for
        safety-critical emails like safety alerts and audit failure alerts).
      - Otherwise, logs a warning and silently drops the dispatch.

    Args:
        task: The Celery task object (e.g., send_email)
        *args: Positional arguments for the task
        fallback_sync: If True, execute the task synchronously on failure
        **kwargs: Keyword arguments for the task

    Returns:
        AsyncResult on success, result of synchronous call on fallback, or None on drop
    """
    try:
        return task.delay(*args, **kwargs)
    except BROKER_ERRORS as exc:
        task_name = getattr(task, 'name', str(task))
        if fallback_sync:
            logger.warning(
                "Celery broker unavailable — running %s synchronously: %s",
                task_name, exc,
            )
            try:
                # Call the underlying function (skip Celery machinery).
                # Bound tasks pass `self` automatically when called via .run();
                # call the original function directly.
                return task(*args, **kwargs)
            except Exception as sync_exc:
                logger.error("Synchronous fallback for %s failed: %s", task_name, sync_exc)
                return None
        else:
            logger.warning(
                "Celery broker unavailable — dropping dispatch of %s: %s",
                task_name, exc,
            )
            return None


# ============================================================================
# EMAIL TASKS
# ============================================================================

@celery_app.task(
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    name='tasks.background_tasks.send_email'
)
def send_email(
    self,
    to_email: str,
    subject: str,
    html_content: str,
    text_content: Optional[str] = None
) -> bool:
    """
    Send email asynchronously

    Args:
        to_email: Recipient email address
        subject: Email subject
        html_content: HTML email content
        text_content: Plain text content (optional)

    Returns:
        True if sent successfully, False if email is not configured

    Raises:
        EmailDeliveryError: once every retry has failed, so the task is recorded
            as failed instead of as a success that delivered nothing.
    """
    if not email_service.enabled:
        # Retrying cannot fix missing configuration.
        logger.warning(
            f"Email to {mask_email(to_email)} not sent: SMTP is not enabled"
        )
        return False

    success, error = email_service.send_email(
        to_email=to_email,
        subject=subject,
        html_content=html_content,
        text_content=text_content,
    )
    if success:
        logger.info(f"Email sent successfully to {mask_email(to_email)}")
        return True

    logger.warning(f"Email sending failed to {mask_email(to_email)}: {error}")
    raise self.retry(
        exc=EmailDeliveryError(error), countdown=2 ** self.request.retries
    )


@celery_app.task(
    bind=True,
    max_retries=3,
    default_retry_delay=30,
    name='tasks.background_tasks.send_safety_alert'
)
def send_safety_alert(
    self,
    parent_email: str,
    child_name: str,
    incident_type: str,
    severity: str,
    timestamp: str,
    details: str
) -> bool:
    """
    Send safety incident alert to parent

    Args:
        parent_email: Parent's email address
        child_name: Child's name
        incident_type: Type of safety incident
        severity: Incident severity (CRITICAL, MAJOR, MINOR)
        timestamp: When incident occurred
        details: Incident details

    Returns:
        True if sent successfully
    """
    try:
        subject = f"[ALERT] Safety Alert for {child_name}"

        # Escape user-controlled values to prevent stored XSS in email
        safe_child_name = html_escape(child_name)
        safe_severity = html_escape(severity)
        safe_incident_type = html_escape(incident_type)
        safe_timestamp = html_escape(timestamp)
        safe_details = html_escape(details)
        severity_color = '#d63031' if severity == 'CRITICAL' else '#b5400f' if severity == 'MAJOR' else '#7a5200'

        html_content = f"""
        <html>
        <body style="font-family: Arial, sans-serif; line-height: 1.6;">
            <div style="max-width: 600px; margin: 0 auto; padding: 20px; border: 2px solid #c92a2a; border-radius: 8px;">
                <h1 style="color: #c92a2a; font-size: 24px;">Safety Incident Alert</h1>

                <p><strong>Child:</strong> {safe_child_name}</p>
                <p><strong>Severity:</strong> <span style="color: {severity_color};">{safe_severity}</span></p>
                <p><strong>Type:</strong> {safe_incident_type}</p>
                <p><strong>Time:</strong> {safe_timestamp}</p>

                <div style="background: #f8f9fa; padding: 15px; border-radius: 5px; margin: 15px 0;">
                    <h2 style="font-size: 18px;">Details:</h2>
                    <p>{safe_details}</p>
                </div>

                <p style="margin-top: 20px;">
                    <a href="{system_config.BASE_URL}/dashboard#/safety"
                       style="background: #0062cc; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">
                        View in Dashboard
                    </a>
                </p>

                <hr style="margin: 20px 0; border: none; border-top: 1px solid #ddd;">

                <p style="font-size: 12px; color: #666;">
                    This is an automated safety alert from snflwr.ai. Our 4-layer safety monitoring system detected content that requires your attention.
                </p>
            </div>
        </body>
        </html>
        """

        return send_email(to_email=parent_email, subject=subject, html_content=html_content)

    except (smtplib.SMTPException, ConnectionError, OSError) as exc:
        logger.exception(f"Error sending safety alert: {exc}")
        raise self.retry(exc=exc, countdown=2 ** self.request.retries)


@celery_app.task(
    bind=True,
    max_retries=2,
    name='tasks.background_tasks.send_batch_emails'
)
def send_batch_emails(self, emails: List[Dict[str, str]]) -> Dict[str, int]:
    """
    Send multiple emails in batch

    Args:
        emails: List of email dicts with 'to', 'subject', 'html_content'

    Returns:
        dict: Success and failure counts
    """
    success_count = 0
    failure_count = 0

    for email_data in emails:
        try:
            send_email.apply_async(
                args=[
                    email_data['to'],
                    email_data['subject'],
                    email_data['html_content']
                ]
            )
            success_count += 1
        except BROKER_ERRORS as e:
            logger.error(f"Failed to queue email to {mask_email(email_data['to'])}: {e}")
            failure_count += 1

    logger.info(f"Batch email: {success_count} queued, {failure_count} failed")
    return {'success': success_count, 'failed': failure_count}


def _family_time(stored: Any) -> str:
    """A stored UTC time as the family reads it off their clock."""
    moment = stored if isinstance(stored, datetime) else datetime.fromisoformat(str(stored))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return say_when(moment)


def _send_parent_digest(parent: Any, since: str, queue: bool) -> bool:
    """
    Email one parent their children's unresolved minor incidents since ``since``.

    Args:
        parent: Row with ``parent_id`` and ``encrypted_email``
        since: ISO-8601 UTC lower bound on the incident timestamp
        queue: True to hand the email to the Celery email queue, False to send
            it now (the home deploy has no broker or worker)

    Returns:
        True if a digest was sent or queued, False if there was nothing to send
    """
    incidents = db_manager.execute_read(
        """
        SELECT si.incident_type, si.timestamp,
               cp.name AS child_name, cp.encrypted_name AS encrypted_name
        FROM safety_incidents si
        JOIN child_profiles cp ON si.profile_id = cp.profile_id
        WHERE cp.parent_id = ?
          AND si.resolved = FALSE
          AND si.timestamp >= ?
          AND si.severity = 'minor'
          AND si.incident_type NOT LIKE ?
        ORDER BY si.timestamp DESC
        """,
        # The notes about sex, dating and puberty are emailed at once, and are no incidents.
        (parent['parent_id'], since, f"{TOPIC_NOTE_PREFIX}%"),
    )
    if not incidents:
        return False

    parent_email = get_email_crypto().decrypt_email(parent['encrypted_email'])

    incidents_html = ""
    for incident in incidents:
        # The plaintext name column only holds a placeholder.
        child_name = field_crypto.decrypt_name(
            field_crypto.col(incident, 'encrypted_name'), incident['child_name']
        ) or "Your child"
        safe_child = html_escape(child_name)
        safe_type = html_escape(title_for(str(incident['incident_type'])))
        safe_time = html_escape(_family_time(incident['timestamp']))
        incidents_html += f"""
        <div style="background: #f8f9fa; padding: 10px; margin: 10px 0; border-left: 3px solid #fdcb6e;">
            <strong>{safe_child}</strong> - {safe_type}<br>
            <small>{safe_time}</small>
        </div>
        """

    count = f"{len(incidents)} minor alert{'' if len(incidents) == 1 else 's'}"
    subject = f"Daily Safety Digest: {count}"
    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif;">
        <h1 style="font-size: 24px;">Daily Safety Digest</h1>
        <p>{count} from the last 24 hours that nobody has marked as reviewed:</p>
        {incidents_html}
        <p><a href="{system_config.BASE_URL}/dashboard#/safety">Review them on the dashboard</a></p>
    </body>
    </html>
    """

    if queue:
        send_email.delay(parent_email, subject, html_content)
        return True

    success, error = email_service.send_email(
        to_email=parent_email, subject=subject, html_content=html_content
    )
    if not success:
        raise EmailDeliveryError(error)
    return True


@celery_app.task(name='tasks.background_tasks.send_daily_safety_digests', bind=True)
def send_daily_safety_digests(self) -> int:
    """
    Send daily safety digest emails to parents with pending incidents
    Runs daily via Celery Beat, or via scripts/run_maintenance.py on deployments
    without a broker, where each email is sent directly instead of being queued.

    One parent's failure does not stop the others. The task is deliberately not
    retried as a whole, because that would email the parents already reached again.

    Returns:
        Number of digests sent (or queued)

    Raises:
        RuntimeError: if any parent's digest could not be sent or queued
    """
    if not email_service.enabled:
        logger.warning("Daily safety digests not sent: SMTP is not enabled")
        return 0

    logger.info("Starting daily safety digest job")
    since = _utc_cutoff(days=1)

    parents = db_manager.execute_read(
        """
        SELECT DISTINCT u.parent_id, u.encrypted_email
        FROM accounts u
        JOIN child_profiles cp ON cp.parent_id = u.parent_id
        JOIN safety_incidents si ON si.profile_id = cp.profile_id
        WHERE si.resolved = FALSE
          AND si.timestamp >= ?
          AND si.severity = 'minor'
          AND u.encrypted_email IS NOT NULL
          AND COALESCE(u.email_notifications_enabled, TRUE) = TRUE
        """,
        (since,),
    )

    # Task.apply() runs without a broker, so there is no queue to hand off to.
    queue = not self.request.is_eager
    sent = 0
    failed = 0
    for parent in parents:
        try:
            if _send_parent_digest(parent, since, queue):
                sent += 1
        except Exception as e:  # one parent must not cost the others their digest
            failed += 1
            logger.error(
                f"Daily digest failed for parent {parent['parent_id']}: "
                f"{type(e).__name__}: {e}"
            )

    logger.info(f"Sent {sent} daily safety digests")
    if failed:
        raise RuntimeError(f"{failed} of {len(parents)} daily safety digests failed")
    return sent


# ============================================================================
# MAINTENANCE TASKS
# ============================================================================

def _utc_cutoff(days: int, hours: int = 0) -> str:
    """
    ISO-8601 UTC timestamp ``days`` and ``hours`` ago.

    Timestamps are stored as ISO-8601 UTC text on both databases, so comparing
    against a value in the same format, passed as a parameter, is correct on
    both. SQL date functions are not portable between SQLite and PostgreSQL.
    """
    if days < 0:
        # A negative period would put the cutoff in the future and delete everything.
        raise ValueError(f"Retention period must not be negative: {days}")
    return (datetime.now(timezone.utc) - timedelta(days=days, hours=hours)).isoformat()


def _purge(task, description: str, query: str, params: tuple) -> int:
    """
    Run one retention DELETE for a bound task.

    A database error retries the task and, once retries are exhausted, fails it.
    It is never reported as "0 records deleted": data kept past its retention
    period has to be visible.
    """
    try:
        count = max(db_manager.execute_write(query, params) or 0, 0)
    except Exception as e:
        logger.exception(f"Error cleaning up {description}: {e}")
        raise task.retry(exc=e, countdown=300)

    logger.info(f"Deleted {count} {description}")
    return count


def _clean_up(task, description: str, job: Callable[[Any], int]) -> int:
    """Run a cleanup from core/retention.py, with the same rules as ``_purge``."""
    try:
        count = job(db_manager)
    except Exception as e:
        logger.exception(f"Error cleaning up {description}: {e}")
        raise task.retry(exc=e, countdown=300)

    logger.info(f"Deleted {count} {description}")
    return count


@celery_app.task(
    name='tasks.background_tasks.cleanup_old_messages',
    bind=True,
    max_retries=2
)
def cleanup_old_messages(self) -> int:
    """
    Delete conversation messages older than retention period (default 180 days)
    Runs every 6 hours via Celery Beat

    Returns:
        Number of messages deleted
    """
    return _purge(
        self,
        "old messages",
        "DELETE FROM messages WHERE timestamp < ?",
        (_utc_cutoff(safety_config.CONVERSATION_RETENTION_DAYS),),
    )


@celery_app.task(
    name='tasks.background_tasks.cleanup_old_sessions',
    bind=True,
    max_retries=2
)
def cleanup_old_sessions(self) -> int:
    """
    Delete expired auth sessions
    Runs every 12 hours via Celery Beat

    Returns:
        Number of sessions deleted
    """
    return _purge(
        self,
        "expired auth sessions",
        "DELETE FROM auth_tokens WHERE expires_at < ? OR is_valid = FALSE",
        (_utc_cutoff(days=0),),
    )


@celery_app.task(
    name='tasks.background_tasks.cleanup_old_incidents',
    bind=True,
    max_retries=2
)
def cleanup_old_incidents(self) -> int:
    """
    Delete safety incidents and their alerts: resolved ones 90 days after that, open
    ones after a year and a warning (core/retention.py)
    Runs daily via Celery Beat

    Returns:
        Number of incidents deleted
    """
    return _clean_up(self, "old safety incidents", retention.delete_old_incidents)


@celery_app.task(
    name='tasks.background_tasks.cleanup_false_positives',
    bind=True,
    max_retries=2
)
def cleanup_false_positives(self) -> int:
    """
    Delete reports of wrongly blocked messages (default 180 days)
    Runs daily via Celery Beat

    Returns:
        Number of reports deleted
    """
    return _clean_up(
        self, "old reports of blocked messages", retention.delete_old_reports
    )


@celery_app.task(
    name='tasks.background_tasks.cleanup_errors',
    bind=True,
    max_retries=2
)
def cleanup_errors(self) -> int:
    """
    Delete recorded errors that did not happen again (default 90 days)
    Runs daily via Celery Beat

    Returns:
        Number of errors deleted
    """
    return _clean_up(self, "old recorded errors", retention.delete_old_errors)


@celery_app.task(
    name='tasks.background_tasks.cleanup_study_notes',
    bind=True,
    max_retries=2
)
def cleanup_study_notes(self) -> int:
    """
    Delete study notes unchanged for a year and a warning, and the folders of deleted
    children that are still on disk
    Runs daily via Celery Beat

    Returns:
        Number of notes deleted
    """
    count = _clean_up(self, "old study notes", retention.delete_old_notes)
    left = child_deletion.finish_folder_deletions(
        db_manager, stray_after=timedelta(days=retention.WARNING_DAYS)
    )
    if left and once.claim('study-notes-not-deleted', 86400 - 3600):
        sent, _ = email_service.send_operator_alert(
            subject="Study notes of deleted children are still on disk",
            description=(
                f"snflwr.ai could not remove {len(left)} folder(s) in {study_vault.root_dir}: "
                f"{', '.join(left)}. Check who owns the files. snflwr.ai tries again "
                "every day."
            ),
        )
        if not sent:
            once.release('study-notes-not-deleted')
    return count


@celery_app.task(
    name='tasks.background_tasks.cleanup_profiles_without_consent',
    bind=True,
    max_retries=2
)
def cleanup_profiles_without_consent(self) -> int:
    """
    Delete profiles of children under 13 whose parent did not consent (default 30 days
    after consent was asked for)
    Runs daily via Celery Beat

    Returns:
        Number of profiles deleted
    """
    return _clean_up(
        self,
        "profiles without parental consent",
        retention.delete_profiles_without_consent,
    )


@celery_app.task(
    name='tasks.background_tasks.raise_childrens_ages',
    bind=True,
    max_retries=2
)
def raise_childrens_ages(self) -> int:
    """
    Raise the age in a child's profile a year after it was entered
    Runs daily via Celery Beat

    Returns:
        Number of profiles whose age went up
    """
    try:
        count = child_age.raise_ages(db_manager, datetime.now(timezone.utc).date())
    except Exception as e:
        logger.exception(f"Error raising children's ages: {e}")
        raise self.retry(exc=e, countdown=300)

    logger.info(f"Raised the age in {count} profile(s)")
    return count


@celery_app.task(name='tasks.background_tasks.send_deletion_notices')
def send_deletion_notices() -> int:
    """
    Record what will be deleted soon, and warn the parents
    Runs daily via Celery Beat. Not retried as a whole: the next day's run finds whom
    it still has to tell.

    Returns:
        Number of emails sent
    """
    retention.record_notices(db_manager)
    return retention.send_notices(db_manager)


@celery_app.task(name='tasks.background_tasks.tell_about_the_privacy_policy')
def tell_about_the_privacy_policy() -> int:
    """
    Announce what a version changes in the privacy policy, and email who wasn't told yet
    Runs daily via Celery Beat. An administrator's own notice is emailed at once, and this
    finds whom that didn't reach.

    Returns:
        Number of emails sent
    """
    policy_notice.announce_shipped(db_manager)
    return policy_notice.send_emails(db_manager)


@celery_app.task(name='tasks.background_tasks.look_for_a_newer_version')
def look_for_a_newer_version() -> bool:
    """
    Tell whoever runs snflwr.ai when a newer version is out
    Runs daily via Celery Beat. Being offline is no failure.

    Returns:
        True when an email was sent
    """
    release_notice.look(db_manager)
    return release_notice.email_once(db_manager)


@celery_app.task(
    name='tasks.background_tasks.cleanup_audit_logs',
    bind=True,
    max_retries=2
)
def cleanup_audit_logs(self) -> int:
    """
    Delete audit log entries older than retention period (default 365 days)
    Runs daily via Celery Beat

    Returns:
        Number of audit log records deleted
    """
    return _purge(
        self,
        "old audit log records",
        "DELETE FROM audit_log WHERE timestamp < ?",
        (_utc_cutoff(safety_config.AUDIT_LOG_RETENTION_DAYS),),
    )


@celery_app.task(
    name='tasks.background_tasks.cleanup_ended_sessions',
    bind=True,
    max_retries=2
)
def cleanup_ended_sessions(self) -> int:
    """
    Delete sessions last used before the retention period (default 180 days).
    That includes ones never closed: a session only ends when the child comes back.
    Cleans the sessions table (not auth_tokens)
    Runs daily via Celery Beat

    Returns:
        Number of sessions deleted
    """
    return _purge(
        self,
        "old sessions",
        "DELETE FROM sessions WHERE COALESCE(ended_at, last_activity, started_at) < ?",
        (_utc_cutoff(safety_config.SESSION_RETENTION_DAYS),),
    )


@celery_app.task(
    name='tasks.background_tasks.cleanup_analytics',
    bind=True,
    max_retries=2
)
def cleanup_analytics(self) -> int:
    """
    Delete learning analytics older than retention period (default 730 days)
    Runs weekly via Celery Beat

    Returns:
        Number of analytics records deleted
    """
    # learning_analytics.date is a calendar date (YYYY-MM-DD), not a timestamp.
    cutoff_date = _utc_cutoff(safety_config.ANALYTICS_RETENTION_DAYS)[:10]
    return _purge(
        self,
        "old analytics records",
        "DELETE FROM learning_analytics WHERE date < ?",
        (cutoff_date,),
    )


# Each account takes a few requests to the chat page, and the first run looks at every
# child. Like the backup, both limits stay under the broker's visibility timeout.
@celery_app.task(
    name='tasks.background_tasks.cleanup_chat_page',
    bind=True,
    max_retries=2,
    soft_time_limit=3000,
    time_limit=3300,
)
def cleanup_chat_page(self) -> int:
    """
    Delete old chats from the chat page's own copy (default 180 days)
    Runs daily via Celery Beat

    Returns:
        Number of chats deleted
    """
    try:
        count = chat_page_copy.delete_expired(
            db_manager, safety_config.CONVERSATION_RETENTION_DAYS
        )
    except Exception as e:
        logger.exception(f"Error cleaning up old chats in the chat page: {e}")
        raise self.retry(exc=e, countdown=300)

    logger.info(f"Deleted {count} old chats from the chat page")
    return count


@celery_app.task(
    name='tasks.background_tasks.finish_chat_page_deletions',
    soft_time_limit=3000,
    time_limit=3300,
)
def finish_chat_page_deletions() -> int:
    """
    Delete the chat page accounts of deleted children that are still there
    Runs hourly via Celery Beat (daily on the home deploy)

    Returns:
        Number of accounts still not deleted. That is not a failed run, which would
        alert every hour: the operator is emailed once a day.
    """
    unfinished = chat_page_copy.finish_deletions(db_manager)
    hour_ago = _utc_cutoff(days=0, hours=1)
    late = [row for row in unfinished if row['requested_at'] < hour_ago]
    if late and once.claim('chat-page-deletions-unfinished', 86400 - 3600):
        sent, _ = email_service.send_operator_alert(
            subject="Deleted children's chats are still in the chat page",
            description=(
                "snflwr.ai deleted children's data, but the chat page (Open WebUI) still "
                f"has the chats of {len(late)}. The oldest of these deletions was asked "
                f"for at {late[0]['requested_at'][:16].replace('T', ' ')} UTC. The "
                f"reason: {late[0]['last_error']} snflwr.ai keeps trying. The admin page "
                "shows when this is finished, and can try again at once."
            ),
        )
        if not sent:
            once.release('chat-page-deletions-unfinished')
    return len(unfinished)


@celery_app.task(
    name='tasks.background_tasks.vacuum_database',
    bind=True,
    max_retries=2
)
def vacuum_database(self) -> bool:
    """
    Run VACUUM on SQLite to reclaim disk space after bulk deletions
    PostgreSQL handles autovacuum automatically
    Runs weekly via Celery Beat

    Returns:
        True if vacuum completed successfully or is not needed
    """
    if db_manager.db_type != 'sqlite':
        logger.info("Skipping VACUUM - PostgreSQL handles autovacuum automatically")
        return True

    try:
        logger.info("Running VACUUM on SQLite database")
        db_manager.execute_write("VACUUM")
    except Exception as e:
        logger.exception(f"Error running database VACUUM: {e}")
        raise self.retry(exc=e, countdown=300)

    logger.info("Database VACUUM completed successfully")
    return True


# The app-wide limits (4 min soft, 5 min hard) are shorter than a school-sized dump
# plus its off-host copy, and the hard limit kills the process before it can report
# the failure. Both stay under the broker's one-hour visibility timeout, after which
# Redis would hand the same backup to a second worker.
@celery_app.task(
    name='tasks.background_tasks.backup_database',
    soft_time_limit=3000,
    time_limit=3300,
)
def backup_database() -> bool:
    """
    Run a full database backup (local + opt-in off-host / Open WebUI volume).

    Wraps scripts.backup_database.DatabaseBackup.run_backup, which already
    handles rotation, the fail-closed off-host push, and the dead-man's-switch
    heartbeat. Registered in Celery Beat (daily) so backups actually run — the
    tooling previously existed but was never scheduled, so no shipped deployment
    backed up automatically.

    Raises:
        RuntimeError: if the backup did not fully succeed. Raising (rather than
        returning False) ensures a failed backup surfaces as a *failed* Celery
        task instead of a silent success — an unmonitored backup that stops
        running is a backup that didn't happen.

    Returns:
        True when the backup completed successfully.
    """
    from scripts.backup_database import DatabaseBackup

    backup = DatabaseBackup()

    # BACKUP_ENABLED=false is a deliberate operator choice (run_backup returns
    # False for it). Skip cleanly rather than raising — otherwise the daily task
    # would "fail" every run in deployments that intentionally disable backups.
    if not backup.backup_enabled:
        logger.info("Scheduled database backup skipped (BACKUP_ENABLED=false)")
        return True

    logger.info("Starting scheduled database backup")
    if backup.run_backup():
        logger.info("Scheduled database backup completed successfully")
        return True

    # run_backup already logged the cause and pinged the heartbeat /fail URL.
    raise RuntimeError("Scheduled database backup failed (see backup logs)")


# ============================================================================
# AI PROCESSING TASKS
# ============================================================================

@celery_app.task(
    bind=True,
    max_retries=2,
    name='tasks.background_tasks.generate_ai_batch'
)
def generate_ai_batch(self, requests: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Generate AI responses for multiple requests in batch
    Uses async Ollama client for better performance

    Args:
        requests: List of generation requests

    Returns:
        List of results with responses or errors
    """
    try:
        from utils.async_ollama_client import get_async_ollama_client

        async def process_batch():
            client = await get_async_ollama_client()
            return await client.generate_batch(requests)

        # Run async batch processing
        results = asyncio.run(process_batch())

        logger.info(f"Completed batch AI generation: {len(results)} requests")
        return results

    except (ConnectionError, OSError) as exc:
        logger.exception(f"Error in batch AI generation: {exc}")
        raise self.retry(exc=exc)


# ============================================================================
# DATA EXPORT/DELETE TASKS
# ============================================================================

# What an account is guarded with. An export is to be read and passed on.
_NOT_EXPORTED = ('password_hash', 'owui_token')


@celery_app.task(
    bind=True,
    max_retries=1,
    name='tasks.background_tasks.export_user_data'
)
def export_user_data(self, user_id: str, export_format: str = 'json') -> str:
    """
    Export all user data (COPPA/GDPR compliance)

    Args:
        user_id: User ID to export
        export_format: Export format (json, csv)

    Returns:
        Path to exported file
    """
    try:
        logger.info(f"Exporting data for user {user_id}")

        # Get user data
        user_query = "SELECT * FROM accounts WHERE parent_id = ?"
        user = db_manager.execute_read(user_query, (user_id,))

        # Get child profiles
        profiles_query = "SELECT * FROM child_profiles WHERE parent_id = ?"
        profiles = db_manager.execute_read(profiles_query, (user_id,))

        # Get all messages for each profile
        all_data: Dict[str, Any] = {
            'note': EXPORT_NOTE,
            'user': {
                column: value
                for column, value in dict(user[0]).items()
                if column not in _NOT_EXPORTED
            } if user else None,
            'profiles': []
        }

        for profile in profiles:
            profile_id = profile['profile_id']

            # Get conversations
            messages_query = """
                SELECT m.* FROM messages m
                JOIN conversations c ON m.conversation_id = c.conversation_id
                JOIN sessions s ON c.session_id = s.session_id
                WHERE s.profile_id = ?
                ORDER BY m.timestamp DESC
            """
            messages = db_manager.execute_read(messages_query, (profile_id,))

            # Get safety incidents
            incidents_query = "SELECT * FROM safety_incidents WHERE profile_id = ?"
            incidents = db_manager.execute_read(incidents_query, (profile_id,))

            # Child name/birthdate are encrypted at rest. For this data-subject
            # export, present the REAL values and drop the internal
            # ciphertext/hash/placeholder columns.
            profile_out = dict(profile)
            profile_out['name'] = field_crypto.decrypt_name(
                profile_out.get('encrypted_name'), profile_out.get('name')
            )
            profile_out['birthdate'] = field_crypto.decrypt_birthdate(
                profile_out.get('encrypted_birthdate'), profile_out.get('birthdate')
            )
            for _k in ('encrypted_name', 'name_hash', 'encrypted_birthdate'):
                profile_out.pop(_k, None)

            all_data['profiles'].append({
                'profile': profile_out,
                'messages': [dict(m) for m in messages],
                'incidents': [dict(i) for i in incidents]
            })

        # Export to file
        export_dir = system_config.APP_DATA_DIR / 'exports'
        export_dir.mkdir(exist_ok=True)

        timestamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
        export_file = export_dir / f"user_{user_id}_{timestamp}.json"

        # A family's chats in readable form: only for the account the app runs as.
        with open(
            export_file,
            'x',
            encoding="utf-8",
            opener=lambda path, flags: os.open(path, flags, 0o600),
        ) as f:
            json.dump(all_data, f, indent=2, default=str)

        logger.info(f"User data exported to {export_file}")
        return str(export_file)

    except (DB_ERRORS + (OSError,)) as exc:
        logger.exception(f"Error exporting user data: {exc}")
        raise self.retry(exc=exc)


@celery_app.task(
    bind=True,
    max_retries=0,
    name='tasks.background_tasks.delete_user_data'
)
def delete_user_data(self, user_id: str, grace_period_days: int = 30) -> bool:
    """
    Permanently delete user data (COPPA right to deletion)

    Args:
        user_id: User ID to delete
        grace_period_days: Grace period before permanent deletion

    Returns:
        True once the data is permanently deleted; False while it is not due
        (the request was only just recorded, the grace period is still running,
        or the user does not exist)

    Raises:
        The database error if deletion fails. Everything is deleted in one
        transaction, so a failure leaves the account intact and retryable.
    """
    logger.warning(f"Deleting data for user {user_id} (grace period: {grace_period_days} days)")

    rows = db_manager.execute_read(
        "SELECT deletion_requested_at FROM accounts WHERE parent_id = ?", (user_id,)
    )
    if not rows:
        logger.error(f"User {user_id} not found")
        return False

    deletion_requested = rows[0]['deletion_requested_at']
    if not deletion_requested:
        db_manager.execute_write(
            "UPDATE accounts SET deletion_requested_at = ? WHERE parent_id = ?",
            (datetime.now(timezone.utc).isoformat(), user_id),
        )
        logger.info(f"User {user_id} marked for deletion (grace period: {grace_period_days} days)")
        return False

    # Check if grace period passed
    deletion_date = datetime.fromisoformat(deletion_requested)
    if deletion_date.tzinfo is None:
        deletion_date = deletion_date.replace(tzinfo=timezone.utc)
    grace_end = deletion_date + timedelta(days=grace_period_days)

    if datetime.now(timezone.utc) < grace_end:
        logger.info(f"User {user_id} still in grace period (ends {grace_end})")
        return False

    # Grace period passed. The hourly job deletes the chat page's own copy.
    try:
        child_deletion.delete_families(db_manager, [user_id])
    except Exception as exc:
        logger.exception(f"Error deleting user data: {exc}")
        raise

    logger.warning(f"User {user_id} permanently deleted")
    return True


# Export public interface
__all__ = [
    'safe_dispatch',
    'send_email',
    'send_safety_alert',
    'send_batch_emails',
    'send_daily_safety_digests',
    'cleanup_old_messages',
    'cleanup_old_sessions',
    'cleanup_old_incidents',
    'cleanup_false_positives',
    'cleanup_errors',
    'cleanup_study_notes',
    'cleanup_profiles_without_consent',
    'raise_childrens_ages',
    'send_deletion_notices',
    'cleanup_audit_logs',
    'cleanup_ended_sessions',
    'cleanup_analytics',
    'cleanup_chat_page',
    'finish_chat_page_deletions',
    'vacuum_database',
    'backup_database',
    'generate_ai_batch',
    'export_user_data',
    'delete_user_data'
]
