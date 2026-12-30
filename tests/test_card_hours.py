"""When a rented graphics card is on (core/card_hours.py)."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from config import system_config
from core import card_hours

TEXAS = ZoneInfo("America/Chicago")


@pytest.fixture
def school(monkeypatch):
    monkeypatch.setattr(system_config, "HOUSEHOLD_TIMEZONE", "America/Chicago")
    monkeypatch.setattr(
        system_config, "CARD_HOURS", "mon-thu 07:30-16:30; fri 07:30-12:00"
    )
    monkeypatch.setattr(
        system_config, "CARD_DAYS_OFF", "2027-03-15/2027-03-19, 2027-05-31"
    )


def _at(text):
    return datetime.fromisoformat(text).replace(tzinfo=TEXAS).astimezone(timezone.utc)


@pytest.mark.parametrize(
    "when, on",
    [
        ("2027-03-08 07:29", False),  # a Monday
        ("2027-03-08 07:30", True),
        ("2027-03-08 16:29", True),
        ("2027-03-08 16:30", False),
        ("2027-03-12 11:59", True),
        ("2027-03-12 12:00", False),
        ("2027-03-13 10:00", False),
        ("2027-03-15 10:00", False),  # the holidays, the first and the last day too
        ("2027-03-19 10:00", False),
        ("2027-03-22 10:00", True),
        ("2027-05-31 10:00", False),
    ],
)
def test_the_card_is_on_during_school_hours(school, when, on):
    assert card_hours.is_on(_at(when)) is on


def test_the_schools_own_clock_counts(school):
    """The clocks go forward on 2027-03-14, and the server runs in UTC."""
    assert card_hours.is_on(datetime(2027, 3, 11, 13, 45, tzinfo=timezone.utc))
    assert not card_hours.is_on(datetime(2027, 3, 11, 13, 15, tzinfo=timezone.utc))
    assert card_hours.is_on(datetime(2027, 3, 22, 12, 45, tzinfo=timezone.utc))


def test_without_a_timetable_the_card_is_always_on(monkeypatch):
    monkeypatch.setattr(system_config, "CARD_HOURS", "")
    assert card_hours.is_on(_at("2027-03-13 03:00"))
    assert card_hours.changed_at(_at("2027-03-13 03:00")) is None


@pytest.mark.parametrize(
    "now, since",
    [
        ("2027-03-08 08:00", "2027-03-08 07:30"),
        ("2027-03-08 20:00", "2027-03-08 16:30"),
        ("2027-03-14 09:00", "2027-03-12 12:00"),
        ("2027-03-17 09:00", "2027-03-12 12:00"),
        ("2027-03-22 08:00", "2027-03-22 07:30"),
    ],
)
def test_since_when(school, now, since):
    assert card_hours.changed_at(_at(now)) == _at(since)


def test_hours_that_follow_each_other_are_one(monkeypatch, school):
    monkeypatch.setattr(system_config, "CARD_HOURS", "mon 08:00-12:00; mon 12:00-15:00")
    assert card_hours.changed_at(_at("2027-03-08 13:00")) == _at("2027-03-08 08:00")


@pytest.mark.parametrize(
    "hours",
    [
        *("mon-fri", "07:30-16:30", "weekdays 07:30-16:30", "mon 7.30-16.30"),
        *("mon 16:30-07:30", "mon 08:00-08:00", "mon 25:00-26:00", "mon 08:00-24:30"),
    ],
)
def test_hours_that_make_no_sense_are_refused(hours):
    with pytest.raises(ValueError, match="mon-fri 07:30-16:30"):
        card_hours.read_hours(hours)


@pytest.mark.parametrize("days", ["15.3.2027", "2027-03-19/2027-03-15", "2027-02-30"])
def test_days_off_that_make_no_sense_are_refused(days):
    with pytest.raises(ValueError, match="2027-03-15/2027-03-19"):
        card_hours.read_days_off(days)


def test_a_week_that_goes_round_the_weekend(monkeypatch, school):
    monkeypatch.setattr(system_config, "CARD_HOURS", "sat-mon 08:00-10:00")
    found = [_at("2027-03-05 09:00") + timedelta(days=n) for n in range(5)]
    assert [card_hours.is_on(day) for day in found] == [False, True, True, True, False]


def test_a_timetable_nobody_can_read_leaves_the_card_watched(monkeypatch, caplog):
    monkeypatch.setattr(system_config, "CARD_HOURS", "whenever")
    assert card_hours.is_on(_at("2027-03-13 03:00"))
    assert "CARD_HOURS" in caplog.text
