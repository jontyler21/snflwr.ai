"""The daily limit counts minutes in the household's own day.

It used to count sessions by the UTC date they started on, so a child in New York
got a fresh allowance at 7 PM in winter, and a session begun before midnight was
not counted after it.
"""

from datetime import datetime, timedelta, timezone

import pytest

from config import system_config
from core import local_day
from core.session_manager import SessionManager


def _utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "zone, now, start",
    [
        ("America/New_York", "2026-01-15T00:30", "2026-01-14T05:00"),  # 7:30 PM there
        ("America/New_York", "2026-01-15T05:00", "2026-01-15T05:00"),  # midnight there
        ("America/New_York", "2026-07-15T12:00", "2026-07-15T04:00"),
        # Days when the clock changes at 2 AM still start at their own midnight.
        ("America/New_York", "2026-03-08T20:00", "2026-03-08T05:00"),
        ("America/New_York", "2026-11-01T20:00", "2026-11-01T04:00"),
        ("Asia/Kolkata", "2026-01-15T18:30", "2026-01-15T18:30"),
        ("UTC", "2026-01-15T00:30", "2026-01-15T00:00"),
    ],
)
def test_the_day_starts_at_local_midnight(monkeypatch, zone, now, start):
    monkeypatch.setattr(system_config, "HOUSEHOLD_TIMEZONE", zone)
    assert local_day.day_start(_utc(now)) == _utc(start)


@pytest.mark.parametrize("name", ["Mars/Olympus", "../etc/passwd", "/etc/passwd"])
def test_an_unknown_zone_is_reported_once_and_does_not_stop_the_tutor(
    monkeypatch, caplog, name
):
    monkeypatch.setattr(system_config, "HOUSEHOLD_TIMEZONE", name)
    monkeypatch.setattr(local_day, "_warned", set())
    now = _utc("2026-01-15T12:00")
    machine_day = datetime(*now.astimezone().timetuple()[:3]).astimezone(timezone.utc)
    assert local_day.day_start(now) == machine_day
    local_day.day_start(now)
    assert caplog.text.count("SNFLWR_TIMEZONE") == 1


class TestMinutesSinceMidnight:
    """Each case is one session; midnight was two hours ago."""

    @pytest.fixture
    def minutes(self, monkeypatch):
        now = datetime.now(timezone.utc)
        midnight = now - timedelta(minutes=120)
        monkeypatch.setattr(local_day, "day_start", lambda now=None: midnight)

        def ago(minutes):
            if minutes is None:
                return None
            return (now - timedelta(minutes=minutes)).isoformat()

        def count(started, seen=None, ended=None):
            duration = None if ended is None else started - ended
            row = {
                "session_id": "s",
                "started_at": ago(started),
                "last_activity": ago(seen),
                "ended_at": ago(ended),
                "duration_minutes": duration,
            }

            class Db:
                def execute_query(self, sql, params=()):
                    return [row] if "FROM sessions" in sql else []

            return SessionManager(Db()).get_total_session_time_today("child")

        return count

    def test_finished_today(self, minutes):
        assert minutes(started=60, seen=20, ended=20) == 40

    def test_finished_today_but_begun_yesterday(self, minutes):
        assert minutes(started=150, seen=100, ended=100) == 20

    def test_open_and_in_use(self, minutes):
        assert minutes(started=25, seen=5) == 25

    def test_open_and_in_use_since_yesterday(self, minutes):
        assert minutes(started=150, seen=5) == 120

    def test_open_but_left_an_hour_ago(self, minutes):
        assert minutes(started=90, seen=60) == 30

    def test_open_but_left_before_midnight(self, minutes):
        assert minutes(started=300, seen=200) == 0

    def test_never_recorded_use_is_capped(self, minutes):
        assert minutes(started=300) == 60  # 4 hours at most, 3 of them yesterday


def test_an_email_gives_the_time_of_the_family(monkeypatch):
    written = datetime(2026, 12, 27, 4, 41, tzinfo=timezone.utc)
    monkeypatch.setattr(system_config, "HOUSEHOLD_TIMEZONE", "America/Chicago")
    assert local_day.say_when(written) == "2026-12-26 22:41 CST"
    monkeypatch.setattr(system_config, "HOUSEHOLD_TIMEZONE", "UTC")
    assert local_day.say_when(written) == "2026-12-27 04:41 UTC"
