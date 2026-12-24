"""A child's age goes up by itself, and never too early.

A parent enters an age, not a birthday. A child who is 8 today is at least 9 in one
year, so that much is certain without asking for anything more. Being early would end
the under-13 rules for a child they still protect; being late only keeps them longer.
"""

from datetime import date, timedelta

import pytest

from core import child_age
from core.coppa_gate import coppa_consent_block_reason
from core.profile_manager import field_crypto
from tests.test_scheduled_jobs_databases import _family, _run
from tests.test_scheduled_jobs_databases import db  # noqa: F401 - a fixture

START = date(2026, 12, 24)


def _set(db, child, **columns):
    names = ", ".join(f"{name} = ?" for name in columns)
    db.execute_write(
        f"UPDATE child_profiles SET {names} WHERE profile_id = ?",
        (*columns.values(), child),
    )


def _child(db, age, key="ana", **columns):
    child = _family(db, key)
    _set(db, child, age=age, coppa_verified=True, **columns)
    return child


def _age(db, child):
    (row,) = db.execute_query(
        "SELECT age FROM child_profiles WHERE profile_id = ?", (child,)
    )
    return row["age"]


def _born(day):
    return field_crypto.encrypt_birthdate(day.isoformat())


def test_the_first_run_only_starts_counting(db):
    """Nobody wrote down when an age was entered, so the count starts today."""
    child = _child(db, 8, created_at="2020-01-01T00:00:00+00:00")
    assert child_age.raise_ages(db, START) == 0
    assert _age(db, child) == 8


def test_the_age_goes_up_after_a_whole_year(db):
    child = _child(db, 8)
    child_age.raise_ages(db, START)
    # A day more than a year, because the server's day can be ahead of the family's.
    assert child_age.raise_ages(db, date(2027, 12, 24)) == 0
    assert _age(db, child) == 8
    assert child_age.raise_ages(db, date(2027, 12, 25)) == 1
    assert _age(db, child) == 9


def test_a_second_run_on_the_same_day_changes_nothing(db):
    child = _child(db, 8)
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, date(2027, 12, 25))
    assert child_age.raise_ages(db, date(2027, 12, 25)) == 0
    assert _age(db, child) == 9


def test_years_without_a_run_are_caught_up(db):
    child = _child(db, 8)
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, date(2029, 12, 30))
    assert _age(db, child) == 11
    # The day itself stays the same: the next step is due a year after 24 December.
    child_age.raise_ages(db, date(2030, 12, 25))
    assert _age(db, child) == 12


def test_a_count_that_starts_on_29_february_waits_for_march(db):
    child = _child(db, 8)
    child_age.raise_ages(db, date(2028, 2, 29))
    child_age.raise_ages(db, date(2029, 3, 1))
    assert _age(db, child) == 8
    child_age.raise_ages(db, date(2029, 3, 2))
    assert _age(db, child) == 9


@pytest.mark.parametrize("entered", [7, 9])
def test_an_age_that_somebody_changes_counts_from_then(db, entered):
    child = _child(db, 8)
    child_age.raise_ages(db, START)
    _set(db, child, age=entered)
    child_age.raise_ages(db, date(2027, 12, 1))
    child_age.raise_ages(db, date(2027, 12, 25))
    assert _age(db, child) == entered
    child_age.raise_ages(db, date(2028, 12, 2))
    assert _age(db, child) == entered + 1


def test_a_parent_can_take_a_step_back(db):
    child = _child(db, 8)
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, date(2027, 12, 25))
    _set(db, child, age=8)
    child_age.raise_ages(db, date(2027, 12, 26))
    assert _age(db, child) == 8


def test_18_is_the_end(db):
    child = _child(db, 17)
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, date(2030, 12, 25))
    assert _age(db, child) == 18


# ---------------------------------------------------------------------------
# Under 13
# ---------------------------------------------------------------------------


def test_a_child_nobody_consented_for_stays_under_13(db, monkeypatch):
    """Otherwise the passing of time would open a tutor that waits for a parent."""
    monkeypatch.setattr("core.authentication.auth_manager.db", db)
    child = _child(db, 11)
    _set(db, child, coppa_verified=False)
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, date(2035, 1, 1))
    assert _age(db, child) == 12
    assert coppa_consent_block_reason(child)


def test_with_consent_a_child_becomes_13(db):
    child = _child(db, 12)
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, date(2027, 12, 25))
    assert _age(db, child) == 13


# ---------------------------------------------------------------------------
# Schools that import a date of birth
# ---------------------------------------------------------------------------


def test_a_known_birthday_is_used(db):
    child = _child(db, 8, encrypted_birthdate=_born(date(2018, 3, 10)))
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, date(2027, 3, 10))
    assert _age(db, child) == 8
    child_age.raise_ages(db, date(2027, 3, 11))
    assert _age(db, child) == 9
    child_age.raise_ages(db, date(2028, 3, 11))
    assert _age(db, child) == 10


def test_a_birthday_missed_before_the_first_run_is_caught_up(db):
    """The import worked the age out once, and until now nothing raised it."""
    child = _child(
        db,
        8,
        encrypted_birthdate=_born(date(2016, 6, 1)),
        created_at="2025-01-15T09:00:00+00:00",
    )
    child_age.raise_ages(db, START)
    assert _age(db, child) == 10


def test_an_age_corrected_before_the_first_run_is_kept(db):
    """It isn't the age that the import worked out, so a person entered it."""
    child = _child(
        db,
        12,
        encrypted_birthdate=_born(date(2013, 6, 1)),
        created_at="2026-07-15T09:00:00+00:00",
    )
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, START + timedelta(days=1))
    assert _age(db, child) == 12


def test_an_age_corrected_by_hand_beats_the_birthday(db):
    """Otherwise a child would lose the under-13 rules again the next day."""
    child = _child(db, 12, encrypted_birthdate=_born(date(2014, 3, 10)))
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, date(2027, 3, 11))
    assert _age(db, child) == 13
    _set(db, child, age=12)
    for day in range(12, 20):
        child_age.raise_ages(db, date(2027, 3, day))
    assert _age(db, child) == 12
    child_age.raise_ages(db, date(2028, 3, 13))
    assert _age(db, child) == 13


@pytest.mark.parametrize("stored", ["not a token", _born(date(2018, 1, 1))[:-9]])
def test_an_unreadable_birthday_is_no_reason_to_stop(db, stored):
    broken = _child(db, 8, encrypted_birthdate=stored)
    other = _child(db, 10, key="ben")
    child_age.raise_ages(db, START)
    child_age.raise_ages(db, date(2027, 12, 25))
    assert (_age(db, broken), _age(db, other)) == (9, 11)


# ---------------------------------------------------------------------------
# The job
# ---------------------------------------------------------------------------


def test_the_job_runs_every_day_on_every_install(db):
    from utils.celery_config import celery_app

    entry = celery_app.conf.beat_schedule["raise-childrens-ages"]
    assert entry["schedule"] == timedelta(days=1)

    child = _child(db, 8)
    _set(db, child, age_counted=8, age_counted_since="2020-01-01")
    result = _run("raise-childrens-ages")
    assert (result.state, result.result) == ("SUCCESS", 1)
    assert _age(db, child) > 8


def test_an_age_changed_during_the_run_is_left_alone(db, monkeypatch):
    child = _child(db, 8)
    child_age.raise_ages(db, START)
    real = child_age._next

    def parent_saves_first(*args):
        _set(db, child, age=7)
        return real(*args)

    monkeypatch.setattr(child_age, "_next", parent_saves_first)
    assert child_age.raise_ages(db, date(2027, 12, 25)) == 0
    assert _age(db, child) == 7
