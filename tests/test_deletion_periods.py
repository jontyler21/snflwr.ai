"""What is kept about a child has an end date, on every database.

Found on 1.2.0: unresolved safety records, their alerts, reports of wrongly blocked
messages, study notes, recorded errors and the profiles of children under 13 whose
parent never consented were kept for good.

Nothing about safety and nothing a child wrote down goes without a warning: the
parent sees a date on the dashboard, and gets an email, 30 days before.
"""

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("celery")

import tasks.background_tasks as jobs
from config import safety_config, system_config
from core import retention
from core.child_deletion import delete_children
from core.email_service import email_service
from core.study_vault import study_vault
from safety.incident_logger import incident_logger
from scripts import run_maintenance
from tests.test_scheduled_jobs_databases import _family as _family_without_consent
from tests.test_scheduled_jobs_databases import (
    _ago,
    _ids,
    _insert,
    mailbox,  # noqa: F401 - a fixture
)
from utils import once
from utils.celery_config import celery_app


@pytest.fixture
def db(each_database, monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "db_manager", each_database)
    monkeypatch.setattr(email_service, "db", each_database)
    monkeypatch.setattr(incident_logger, "db", each_database)
    monkeypatch.setenv("VAULT_PATH", str(tmp_path / "vault"))
    monkeypatch.setattr(system_config, "APP_DATA_DIR", tmp_path)
    each_database.nights = 0
    return each_database


@pytest.fixture
def night(db, tmp_path):
    """The nightly cleanup, as an install without a broker runs it."""

    def run():
        db.nights += 1
        state = tmp_path / f"night{db.nights}.json"
        return run_maintenance.run(state_path=state)

    return run


def _family(db, key, **options):
    """A parent with a child of ten, for whom the parent consented."""
    child = _family_without_consent(db, key, **options)
    _asks(db, child, age=10, verified=True)
    return child


def _incident(db, profile, days, resolved_days=None, kind="bullying"):
    """A safety record made ``days`` ago, with the alert its parent got."""
    incident_logger.log_incident(profile, kind, "major", "what the child wrote", {})
    (row,) = db.execute_query("SELECT MAX(incident_id) AS id FROM safety_incidents")
    db.execute_write(
        "UPDATE safety_incidents SET timestamp = ?, resolved = ?, resolved_at = ? "
        "WHERE incident_id = ?",
        (
            _ago(days=days),
            resolved_days is not None,
            None if resolved_days is None else _ago(days=resolved_days),
            row["id"],
        ),
    )
    db.execute_write(
        "UPDATE parent_alerts SET timestamp = ? WHERE related_incident_id = ?",
        (_ago(days=days), row["id"]),
    )
    return row["id"]


def _note(profile, title, days):
    """A study note last changed ``days`` ago."""
    note, _ = study_vault.save_note(
        profile, title=title, content="Cells are the basic unit of life."
    )
    path = study_vault.root_dir / profile / note.filename
    _age(path, days)
    return path


def _age(path, days):
    text = path.read_text()
    if "updated_at: " in text:
        head, _, rest = text.partition("updated_at: ")
        text = f'{head}updated_at: "{_ago(days=days)}"\n{rest.partition(chr(10))[2]}'
        path.write_text(text)
    when = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()
    os.utime(path, (when, when))


def _days_pass(db, days):
    """Move every notice back in time, as if it had been given earlier."""
    for row in db.execute_query("SELECT kind, item, since FROM deletion_notices"):
        since = datetime.fromisoformat(row["since"]) - timedelta(days=days)
        db.execute_write(
            "UPDATE deletion_notices SET since = ? WHERE kind = ? AND item = ?",
            (since.isoformat(), row["kind"], row["item"]),
        )


def _asks(db, profile, age=9, verified=False):
    db.execute_write(
        "UPDATE child_profiles SET age = ?, coppa_verified = ?, "
        "parental_consent_given = ? WHERE profile_id = ?",
        (age, verified, verified, profile),
    )


# ---------------------------------------------------------------------------
# Safety records and their alerts
# ---------------------------------------------------------------------------


def test_a_resolved_record_goes_with_its_alert_90_days_after_it_was_resolved(db, night):
    child = _family(db, "ana")
    _incident(db, child, days=200, resolved_days=91)
    late = _incident(db, child, days=200, resolved_days=89)
    assert night() == 0
    assert _ids(db, "safety_incidents", "incident_id") == {late}
    assert _ids(db, "parent_alerts", "related_incident_id") == {late}


def test_an_open_record_goes_after_a_year_but_only_30_days_after_a_warning(
    db, night, mailbox  # noqa: F811
):
    child = _family(db, "ana")
    old = _incident(db, child, days=900)
    recent = _incident(db, child, days=300)

    assert night() == 0
    assert _ids(db, "safety_incidents", "incident_id") == {old, recent}
    _days_pass(db, 29)
    assert night() == 0
    assert _ids(db, "safety_incidents", "incident_id") == {old, recent}
    _days_pass(db, 2)
    assert night() == 0

    assert _ids(db, "safety_incidents", "incident_id") == {recent}
    assert _ids(db, "parent_alerts", "related_incident_id") == {recent}
    assert _ids(db, "deletion_notices", "item") == set()
    warnings = [m for m in mailbox.delivered if "deleted" in m.subject]
    assert [m.to for m in warnings] == ["ana@example.test"]


def test_an_open_record_is_kept_when_no_warning_was_given(db):
    """Even if the job that warns has not run for a long time."""
    child = _family(db, "ana")
    kept = _incident(db, child, days=900)
    assert retention.delete_old_incidents(db) == 0
    assert _ids(db, "safety_incidents", "incident_id") == {kept}


def test_a_record_resolved_after_the_warning_is_kept_for_90_days_more(db, night):
    child = _family(db, "ana")
    record = _incident(db, child, days=900)
    night()
    incident_logger.resolve_incident(record, "talked about it")
    _days_pass(db, 31)
    night()
    assert _ids(db, "safety_incidents", "incident_id") == {record}
    assert _ids(db, "deletion_notices", "item") == set()


def test_marking_an_alert_as_read_starts_the_90_days(db, night):
    from safety.safety_monitor import SafetyMonitor

    child = _family(db, "ana")
    record = _incident(db, child, days=200)
    (alert,) = db.execute_query("SELECT alert_id FROM parent_alerts")
    assert SafetyMonitor(db=db).acknowledge_alert(str(alert["alert_id"]))
    night()
    assert _ids(db, "safety_incidents", "incident_id") == {record}


def test_a_record_without_a_child_goes_too_and_the_operator_is_told(
    db, night, mailbox  # noqa: F811
):
    _insert(
        db,
        "safety_incidents",
        incident_type="self_harm",
        severity="critical",
        timestamp=_ago(days=400),
        resolved=False,
    )
    night()
    assert len(_ids(db, "safety_incidents", "incident_id")) == 1
    (told,) = [m for m in mailbox.delivered if "deleted" in m.subject]
    assert told.to == "operator@example.test"
    assert "self_harm" not in told.body
    _days_pass(db, 31)
    night()
    assert _ids(db, "safety_incidents", "incident_id") == set()


def test_alerts_that_earlier_versions_left_behind_are_deleted(db, night):
    """Their record is gone, with the child or by age, and they name the child."""
    child = _family(db, "ana", child="Marigold")
    _incident(db, child, days=2)
    kept = _incident(db, child, days=1)
    db.execute_write("DELETE FROM safety_incidents WHERE incident_id <> ?", (kept,))
    assert _ids(db, "parent_alerts", "related_incident_id") == {None, kept}
    night()
    assert _ids(db, "parent_alerts", "related_incident_id") == {kept}


# ---------------------------------------------------------------------------
# Reports of wrongly blocked messages, and errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("reviewed", [True, False])
def test_reports_of_blocked_messages_go_after_180_days(db, night, reviewed):
    child = _family(db, "ana")
    for reason, days in (("old", 181), ("recent", 179)):
        _insert(
            db,
            "safety_false_positives",
            profile_id=child,
            message_text="volcano",
            block_reason=reason,
            triggered_keywords="[]",
            created_at=_ago(days=days),
            reviewed_at=_ago(days=days) if reviewed else None,
        )
    assert night() == 0
    assert _ids(db, "safety_false_positives", "block_reason") == {"recent"}


def test_errors_go_90_days_after_they_were_last_seen(db, night):
    for kind, days, resolved in (("a", 91, 0), ("b", 91, 1), ("c", 89, 0)):
        _insert(
            db,
            "error_tracking",
            error_hash=kind,
            error_type=kind,
            error_message="m",
            module="m",
            function="f",
            line_number=1,
            first_seen=_ago(days=500),
            last_seen=_ago(days=days),
            severity="error",
            resolved=resolved,
        )
    assert night() == 0
    assert _ids(db, "error_tracking", "error_type") == {"c"}


# ---------------------------------------------------------------------------
# Study notes
# ---------------------------------------------------------------------------


def test_a_note_unchanged_for_a_year_goes_30_days_after_a_warning(
    db, night, mailbox  # noqa: F811
):
    child = _family(db, "ana")
    old = _note(child, "Cells", 500)
    used = _note(child, "Atoms", 100)

    night()
    _days_pass(db, 29)
    night()
    assert old.exists()
    _days_pass(db, 2)
    assert night() == 0

    assert not old.exists()
    assert used.exists()
    (warning,) = [m for m in mailbox.delivered if "deleted" in m.subject]
    assert warning.to == "ana@example.test"
    assert "1 study note" in warning.body
    assert "Cells" not in warning.body


def test_a_note_changed_after_the_warning_stays(db, night):
    child = _family(db, "ana")
    note = _note(child, "Cells", 500)
    night()
    # Edited in SilverBullet, which changes the file and not the date inside it.
    os.utime(note)
    _days_pass(db, 40)
    night()
    assert note.exists()
    assert _ids(db, "deletion_notices", "item") == set()


def test_a_note_warned_about_long_ago_gets_a_new_warning(db):
    """If the job that warns stood still while the note was used and forgotten."""
    child = _family(db, "ana")
    note = _note(child, "Cells", 500)
    retention.record_notices(db)
    _days_pass(db, 450)
    _age(note, 400)
    assert retention.delete_old_notes(db) == 0
    assert note.exists()


def test_the_table_of_warnings_does_not_say_what_a_note_is_about(db, night):
    child = _family(db, "ana")
    _note(child, "Photosynthesis", 500)
    night()
    (row,) = db.execute_query("SELECT * FROM deletion_notices")
    assert "hotosynthesis" not in str(dict(row))


def test_other_files_in_a_childs_folder_go_too_and_links_are_not_followed(
    db, night, tmp_path
):
    child = _family(db, "ana")
    folder = _note(child, "Cells", 1).parent
    (folder / "pictures").mkdir()
    picture = folder / "pictures" / "leaf.png"
    picture.write_bytes(b"x")
    _age_binary(picture, 500)
    outside = tmp_path / "outside.md"
    outside.write_text("not in the vault")
    _age_binary(outside, 500)
    (folder / "link.md").symlink_to(outside)
    night()
    _days_pass(db, 31)
    night()
    assert not picture.exists()
    assert outside.exists()


def _age_binary(path, days):
    when = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()
    os.utime(path, (when, when))


def test_the_folder_of_a_child_who_is_gone_is_deleted_after_30_days(db, night):
    """Deletions used to fail without a word when a file could not be removed."""
    _family(db, "ana")
    gone = study_vault.root_dir / ("ab" * 16)
    family_page = study_vault.root_dir / "Recipes"
    for folder in (gone, family_page):
        folder.mkdir(parents=True)
        (folder / "page.md").write_text("text")
    night()
    assert gone.exists()  # a restored database may still be catching up
    _days_pass(db, 31)
    night()
    assert not gone.exists()
    assert family_page.exists()


# ---------------------------------------------------------------------------
# Children under 13 without consent
# ---------------------------------------------------------------------------


def test_a_profile_without_consent_goes_30_days_after_the_warning(
    db, night, mailbox  # noqa: F811
):
    waiting = _family(db, "ana")
    _asks(db, waiting)
    _note(waiting, "Cells", 1)
    for key, age, verified in (("ben", 9, True), ("cat", 13, False)):
        _asks(db, _family(db, key), age, verified)

    night()
    _days_pass(db, 29)
    night()
    assert waiting in _ids(db, "child_profiles", "profile_id")
    _days_pass(db, 2)
    assert night() == 0

    assert _ids(db, "child_profiles", "profile_id") == {"ben-child", "cat-child"}
    assert not (study_vault.root_dir / waiting).exists()
    assert "ana" in _ids(db, "accounts", "parent_id")
    (warning,) = [m for m in mailbox.delivered if "deleted" in m.subject]
    assert warning.to == "ana@example.test"
    (record,) = db.execute_query(
        "SELECT user_id, action, details FROM audit_log "
        "WHERE event_type = 'profile_deleted_without_consent'"
    )
    assert record["user_id"] == "system"
    assert json.loads(record["details"])["profile_id"] == waiting


def test_asking_again_starts_the_30_days_again(db, night, mailbox):  # noqa: F811
    child = _family(db, "ana")
    _asks(db, child)
    retention.consent_requested(db, child)
    _days_pass(db, 25)
    retention.consent_requested(db, child)
    _days_pass(db, 25)
    night()
    assert child in _ids(db, "child_profiles", "profile_id")
    # The consent email said when the profile goes, so there is no second one.
    assert [m for m in mailbox.delivered if "deleted" in m.subject] == []


def test_consent_in_the_last_minute_keeps_the_profile(db, night):
    child = _family(db, "ana")
    _asks(db, child)
    night()
    _days_pass(db, 31)
    _asks(db, child, verified=True)
    night()
    assert child in _ids(db, "child_profiles", "profile_id")
    assert _ids(db, "deletion_notices", "item") == set()


# ---------------------------------------------------------------------------
# The warning
# ---------------------------------------------------------------------------


def test_one_email_covers_everything_and_names_no_child(
    db, night, mailbox  # noqa: F811
):
    child = _family(db, "ana", child="Marigold")
    _incident(db, child, days=500)
    _incident(db, child, days=501)
    _note(child, "Cells", 500)
    _asks(db, child)
    night()
    night()
    (warning,) = [m for m in mailbox.delivered if "deleted" in m.subject]
    assert "Marigold" not in warning.subject + warning.body
    assert "2 safety alerts" in warning.body
    assert "1 study note" in warning.body
    assert "1 profile" in warning.body
    day = datetime.now(timezone.utc) + timedelta(days=30)
    assert f"{day:%B} {day.day}, {day.year}" in warning.subject + warning.body


def test_a_parent_without_email_still_gets_the_date_on_the_dashboard(
    db, night, mailbox  # noqa: F811
):
    child = _family(db, "ana", email_notifications_enabled=False)
    _incident(db, child, days=500)
    assert night() == 0
    assert [m for m in mailbox.delivered if m.to == "ana@example.test"] == []
    (item,) = retention.upcoming(db, "ana")
    day = (datetime.now(timezone.utc) + timedelta(days=30)).date().isoformat()
    assert item == {
        "kind": "incident",
        "profile_id": child,
        "count": 1,
        "delete_on": day,
    }


def test_a_warning_that_could_not_be_sent_is_tried_again(
    db, night, mailbox  # noqa: F811
):
    _incident(db, _family(db, "ana"), days=500)
    _incident(db, _family(db, "ben"), days=500)
    mailbox.rejected.add("ana@example.test")
    assert night() == 1
    mailbox.rejected.clear()
    assert night() == 0
    warned = [m.to for m in mailbox.delivered if "deleted" in m.subject]
    assert sorted(warned) == ["ana@example.test", "ben@example.test"]


# ---------------------------------------------------------------------------
# Settings, and where the jobs run
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["", "soon", "0", "-1", "89", "100000"])
def test_a_wrong_period_stops_the_start_and_deletes_nothing(monkeypatch, value):
    from config import _retention_days

    monkeypatch.setenv("OPEN_INCIDENT_RETENTION_DAYS", value)
    if value == "":  # not set in the compose file's words
        assert _retention_days("OPEN_INCIDENT_RETENTION_DAYS", 365, 90) == 365
        return
    with pytest.raises(ValueError, match="OPEN_INCIDENT_RETENTION_DAYS"):
        _retention_days("OPEN_INCIDENT_RETENTION_DAYS", 365, 90)


def test_the_periods():
    assert (
        safety_config.SAFETY_LOG_RETENTION_DAYS,
        safety_config.OPEN_INCIDENT_RETENTION_DAYS,
        safety_config.FALSE_POSITIVE_RETENTION_DAYS,
        safety_config.STUDY_NOTE_RETENTION_DAYS,
        safety_config.ERROR_RETENTION_DAYS,
        safety_config.CONSENT_WAIT_DAYS,
        safety_config.LOG_FILE_RETENTION_DAYS,
    ) == (90, 365, 180, 365, 90, 30, 30)


def test_every_scheduled_job_has_a_queue_that_a_worker_reads():
    routes = celery_app.conf.task_routes
    for entry in celery_app.conf.beat_schedule.values():
        if entry["task"].endswith("backup_database"):
            continue
        assert routes[entry["task"]]["queue"] == entry["options"]["queue"]


# ---------------------------------------------------------------------------
# A deletion that cannot be finished at once
# ---------------------------------------------------------------------------


def test_notes_that_cannot_be_deleted_are_tried_again(
    db, night, mailbox, monkeypatch  # noqa: F811
):
    child = _family(db, "ana")
    note = _note(child, "Cells", 1)
    once.release("study-notes-not-deleted")
    with monkeypatch.context() as patched:
        patched.setattr("core.study_vault.shutil.rmtree", lambda *a, **k: None)
        assert delete_children(db, [child]).notes_removed is False
        assert child not in _ids(db, "child_profiles", "profile_id")
        assert night() == 0
        night()
    assert note.exists()
    # One email a day, however often the job runs.
    (told,) = [m for m in mailbox.delivered if "still on disk" in m.subject]
    assert told.to == "operator@example.test"

    assert night() == 0
    assert not note.parent.exists()
    assert _ids(db, "deletion_notices", "item") == set()


def test_a_deletion_that_the_database_refuses_keeps_the_notes(db, night):
    child = _family(db, "ana")
    note = _note(child, "Cells", 1)
    db.execute_write("ALTER TABLE sessions RENAME TO sessions_gone")
    with pytest.raises(Exception, match="sessions"):
        delete_children(db, [child])
    db.execute_write("ALTER TABLE sessions_gone RENAME TO sessions")
    assert night() == 0
    assert note.exists()
    assert child in _ids(db, "child_profiles", "profile_id")
    assert _ids(db, "deletion_notices", "item") == set()


def test_an_alert_in_memory_goes_with_the_child(db):
    from safety.safety_monitor import SafetyAlert, SafetyMonitor

    monitor = SafetyMonitor(db=db)
    children = [_family(db, "ana"), _family(db, "ben")]
    for child in children:
        monitor._pending_alerts.append(
            SafetyAlert(
                alert_id=child,
                profile_id=child,
                parent_id=child.partition("-")[0],
                severity="major",
                incident_count=1,
                description="Marigold",
                timestamp=datetime.now(timezone.utc),
            )
        )
    delete_children(db, [children[0]])
    assert monitor.get_pending_alerts("ana") == []
    assert [a.profile_id for a in monitor.get_pending_alerts("ben")] == [children[1]]
