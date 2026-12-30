"""Before an install is removed, waiting messages are checked and waiting emails go out.

safety/finish_up.py only pushes and waits. What does the work is tested with the real
database here, and the clock is replaced, so that nobody waits.
"""

import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from safety import alerts_to_send, finish_up, unchecked
from storage.conversation_store import conversation_store
from tests.test_alerts_to_send import (  # noqa: F401 - fixture
    AUNT,
    MOM,
    ONE_DATABASE,
    _tell,
    home,
)
from utils import once


class Clock:
    """Time that passes only while somebody sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.each_time = lambda: None

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        assert seconds >= 0
        # Never stands still, or a fault would let the test run for ever.
        self.now += max(seconds, 0.001)
        self.each_time()


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(finish_up, "time", clock)
    return clock


def _wait_for_the_check(home, tries=0, due_in=timedelta(hours=1)):
    home.db.execute_write("UPDATE child_profiles SET parental_consent_given = TRUE")
    now = datetime.now(timezone.utc)
    home.db.execute_write(
        "INSERT INTO messages_to_check "
        "(message_id, profile_id, written_at, due_at, tries, content) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            "m1",
            home.child,
            now.isoformat(),
            (now + due_in).isoformat(),
            tries,
            conversation_store.encryption.encrypt_dict({}),
        ),
    )


def _is_due(row):
    return datetime.fromisoformat(row["due_at"]) <= datetime.now(timezone.utc)


# --- how long it takes gives nothing away ------------------------------------------------


@ONE_DATABASE
@pytest.mark.parametrize("who", [None, "parent", "contact"])
@pytest.mark.parametrize("mail_works", [True, False])
def test_it_takes_as_long_with_an_email_that_waits_as_without(
    home, clock, who, mail_works, capfd
):
    if who:
        home.server.works = False
        _tell(home, who)
        home.send()
        assert len(home.rows()) == 1
    home.server.works = mail_works

    def the_api():
        alerts_to_send.send_due()
        home.send()

    clock.each_time = the_api
    begin = clock.now
    capfd.readouterr()
    finish_up.finish_up()
    assert clock.now - begin == pytest.approx(finish_up.SEND_FOR_S, abs=0.1)
    out, _ = capfd.readouterr()
    assert not out
    address = {"parent": [MOM], "contact": [AUNT]}.get(who, [])
    assert [to for to, _ in home.server.got] == (address if mail_works else [])


@ONE_DATABASE
def test_the_email_of_the_hour_after_another_one_goes_out_too(home, clock):
    _tell(home, "contact")
    home.send()
    home.contact.notify(home.child)  # within the hour: kept until that is over
    assert len(home.rows()) == 1 and not _is_due(home.rows()[0])

    def the_api():
        alerts_to_send.send_due()
        home.send()

    clock.each_time = the_api
    finish_up.finish_up()
    assert [to for to, _ in home.server.got] == [AUNT, AUNT]
    assert not home.rows()


# --- the messages that wait for the harm check -------------------------------------------


@ONE_DATABASE
def test_it_waits_until_every_message_was_read(home, clock):
    _wait_for_the_check(home, tries=1)
    begin = clock.now

    def the_api():
        assert _is_due(home.db.execute_query("SELECT due_at FROM messages_to_check")[0])
        if clock.now - begin > 60:
            home.db.execute_write("DELETE FROM messages_to_check")
            clock.each_time = lambda: None

    clock.each_time = the_api
    finish_up.finish_up()
    assert 60 < clock.now - begin - finish_up.SEND_FOR_S < 70


@ONE_DATABASE
def test_it_does_not_wait_for_ever_for_a_model_that_is_down(home, clock):
    _wait_for_the_check(home, tries=3)
    begin = clock.now
    finish_up.finish_up()
    longest = finish_up.CHECK_FOR_S + finish_up.SEND_FOR_S
    assert clock.now - begin == pytest.approx(longest, abs=0.1)


@ONE_DATABASE
def test_a_message_that_may_not_be_read_is_not_waited_for(home):
    _wait_for_the_check(home)
    assert unchecked.is_any_waiting()
    home.db.execute_write("UPDATE child_profiles SET parental_consent_given = FALSE")
    assert not unchecked.is_any_waiting()


@pytest.mark.parametrize("tries, is_due", [(0, False), (1, True), (5, True)])
def test_a_message_that_another_part_has_in_hand_is_left_to_it(home, tries, is_due):
    """With no try yet, the turn that the child waits for is still checking it."""
    _wait_for_the_check(home, tries=tries)
    assert unchecked.check_now()
    (row,) = home.db.execute_query("SELECT due_at FROM messages_to_check")
    assert _is_due(row) is is_due


@ONE_DATABASE
def test_nothing_is_changed_while_a_message_is_being_checked(home):
    _wait_for_the_check(home, tries=1)
    assert once.claim(unchecked._TURN, 60)
    assert not unchecked.check_now()
    assert not _is_due(home.db.execute_query("SELECT due_at FROM messages_to_check")[0])
    once.release(unchecked._TURN)
    assert unchecked.check_now()


@ONE_DATABASE
def test_a_database_that_fails_does_not_stop_the_removal(home, clock, monkeypatch):
    def broken(*_):
        raise ConnectionError("gone")

    monkeypatch.setattr(home.db, "execute_query", broken)
    monkeypatch.setattr(home.db, "execute_write", broken)
    finish_up.finish_up()


# --- the command -------------------------------------------------------------------------


def test_the_removal_waits_longer_than_this_ever_takes():
    from scripts import remove_snflwr

    longest = finish_up.CHECK_FOR_S + finish_up.SEND_FOR_S
    assert remove_snflwr._FINISH_TIMEOUT_S > longest + 60


def test_the_module_can_be_run_as_the_removal_runs_it(tmp_path):
    """Looks only whether it can be loaded: python -m safety.finish_up would wait."""
    done = subprocess.run(
        [sys.executable, "-c", "import safety.finish_up"],
        cwd=Path(__file__).resolve().parents[1],
        env={"PATH": "", "SNFLWR_DATA_DIR": str(tmp_path), "ENVIRONMENT": "test"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert done.returncode == 0, done.stderr
