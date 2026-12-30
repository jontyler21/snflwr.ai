"""What a student sets for themselves in the chat (core/student_settings.py).

The routes and the database are real; the tutor and the safety models are the scripted
ones of test_chat_saved_for_parents.py.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

import core.student_settings as own
from api.routes.ollama_proxy import history_ledger as ledger_module
from api.routes.ollama_proxy.break_reminder import (
    NOTICE_TEXT,
    REMINDER_TEXT,
    BreakReminder,
)
from api.routes.ollama_proxy.history_ledger import HistoryLedger
from core.canned_replies import is_canned
from core.proxy_messages import DAILY_LIMIT_MESSAGE
from core.student_settings import Command, Settings, Window
from safety import dangers
from safety.words_alone import listen
from tests.test_chat_saved_for_parents import Chat, _blocked, _send_native
from tests.test_chat_saved_for_parents import noon  # noqa: F401 - a fixture

HOUR = 3600


@pytest.fixture
def chat(each_database, noon):  # noqa: F811 - the fixture
    return Chat(each_database)


@pytest.fixture
def ledger(monkeypatch):
    """A ledger of its own whose clock the test moves."""
    mine = HistoryLedger(ttl_seconds=4 * HOUR)
    monkeypatch.setattr(mine, "_redis", lambda: None)
    mine.clock = datetime.now(timezone.utc).timestamp()
    monkeypatch.setattr(mine, "_now", lambda: mine.clock)
    monkeypatch.setattr(ledger_module, "history_ledger", mine)
    return mine


class Page:
    """The chat page: it keeps the whole chat and sends all of it each time."""

    def __init__(self, chat):
        self.chat = chat
        self.messages = []

    def write(self, words, *, stream=False):
        self.messages.append({"role": "user", "content": words})
        self.chat.tutor.reset_mock()
        response = self.chat.chat_request(
            {"model": "snflwr.ai", "stream": stream, "messages": list(self.messages)},
            "chat-1",
        )
        assert response.status_code == 200, response.text
        reply = "".join(
            json.loads(line)["message"]["content"]
            for line in response.text.splitlines()
            if line.strip()
        )
        self.messages.append({"role": "assistant", "content": reply})
        return reply

    def tutor_saw(self):
        body = json.loads(self.chat.tutor.call_args.kwargs["content"])
        return " | ".join(m["content"] for m in body["messages"])


@pytest.fixture
def page(chat, ledger):
    return Page(chat)


def _settings(chat):
    return own.of(chat.db, chat.child)


# -- what counts as a command ----------------------------------------------------------


@pytest.mark.parametrize(
    "text, command",
    [
        ("my settings", Command("show")),
        ("My settings.", Command("show")),
        ("  show me my settings ", Command("show")),
        ("**my settings**", Command("show")),
        ("my limit", Command("show")),
        ("my limit 30", Command("limit", 30)),
        ("My limit thirty.", Command("limit", 30)),
        ("my limit forty-five minutes", Command("limit", 45)),
        ("set my daily limit to 45 minutes a day", Command("limit", 45)),
        ("my limit 1 hour", Command("limit", 60)),
        ("my limit two hours", Command("limit", 120)),
        ("my limit off", Command("limit")),
        ("my breaks 20", Command("breaks", 20)),
        ("my break every 15 min", Command("breaks", 15)),
        ("my breaks off", Command("breaks")),
        ("my memory off", Command("memory", on=False)),
        ("turn my memory on", Command("memory", on=True)),
        ("Start fresh!", Command("fresh")),
    ],
)
def test_commands(text, command):
    assert own.command_in(text) == command


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        [{"type": "text", "text": "my settings"}],
        "my settings and my dad hits me",
        "my limit 30 pills",
        "my limit is reached",
        "i am at my limit",
        "i want to start fresh somewhere else",
        "start over",
        "my memory is bad",
        "my breaks are lonely",
        "what is my limit",
        "my settings\n\ni want to die",
        "my limit 30 " + "x" * 80,
    ],
)
def test_any_other_word_makes_it_a_message(text):
    assert own.command_in(text) is None


def test_no_command_sounds_like_harm():
    """They are answered without the safety checks."""
    for text in ("my settings", "my limit 30", "my breaks off", "my memory off"):
        assert listen(text) is None
        assert dangers.asked_about(text) is None
        # Whatever a child tells is worth the wider question about trouble
        # (``may_be_in_trouble``), so "my breaks off" would be asked about as well.
        assert not dangers.may_need_help_now(text)
    assert listen("start fresh") is None


def test_every_reply_is_known_as_a_fixed_text(chat):
    for text in ("my settings", "my limit 30", "my limit 2", "start fresh"):
        reply = own.answer(
            chat.db,
            chat.child,
            own.command_in(text),
            allowed_minutes=120,
            minutes_today=0,
            reminder_minutes=50,
        )
        assert is_canned(reply).startswith("settings:"), reply
        assert own.is_reply(f"{NOTICE_TEXT}\n\n{reply}")
    assert is_canned(own.OWN_LIMIT_MESSAGE) == "settings:own_limit"
    assert not own.is_reply("Plants make sugar from sunlight.")


# -- where they are kept ----------------------------------------------------------------


def test_each_setting_is_kept_beside_the_others(page):
    assert _settings(page.chat) == Settings()
    page.write("my limit 30")
    page.write("my breaks 20")
    page.write("my memory off")
    assert _settings(page.chat) == Settings(30, 20, False)
    page.write("my limit off")
    page.write("my breaks off")
    page.write("my memory on")
    assert _settings(page.chat) == Settings()


def test_the_overview_says_what_is_set_and_how_to_change_it(page):
    first = page.write("my settings")
    assert "You have no limit of your own" in first
    assert "Your parent or school allows 2 hours a day" in first
    assert "after 50 minutes" in first
    for command in ("my limit 30", "my breaks 20", "my memory off", "start fresh"):
        assert f"**{command}**" in first
        assert own.command_in(command) is not None

    page.write("my limit 1 hour")
    page.write("my breaks 20")
    page.write("my memory off")
    second = page.write("my settings")
    assert "You set 1 hour a day for yourself" in second
    assert "after 20 minutes" in second
    assert "won't use anything from before a break of an hour" in second


def test_a_student_cannot_go_past_what_a_parent_allows(page):
    page.chat.set_child(daily_time_limit_minutes=60)
    assert "has to be shorter" in page.write("my limit 60")
    assert "10 minutes or more" in page.write("my limit 5")
    assert "10 to 50 minutes" in page.write("my breaks 90")
    assert _settings(page.chat) == Settings()
    # Zero is a parent's "no limit".
    page.chat.set_child(daily_time_limit_minutes=0)
    assert "3 hours a day" in page.write("my limit 3 hours")


def test_a_setting_that_cannot_be_saved_says_so(page, monkeypatch):
    import sqlite3

    def refuse(*_args):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(own, "_keep", refuse)
    assert "nothing has changed" in page.write("my limit 30")


def test_settings_that_cannot_be_read_let_the_tutor_use_less():
    class Broken:
        def execute_query(self, *_args):
            raise RuntimeError("down")

    assert own.of(Broken(), "p") == Settings(remembers=False)


def test_they_go_with_the_child_and_are_in_the_export(page):
    page.write("my limit 30")
    kept = own.for_export(page.chat.db, page.chat.child)
    assert kept["daily_limit_minutes"] == 30
    assert kept["remembers"] is True
    assert "profile_id" not in kept

    page.chat.db.execute_write(
        "DELETE FROM child_profiles WHERE profile_id = ?", (page.chat.child,)
    )
    assert own.for_export(page.chat.db, page.chat.child) == {}
    assert not page.chat.db.execute_query("SELECT 1 FROM student_settings")


# -- in the chat --------------------------------------------------------------------------


@pytest.mark.parametrize("stream", [False, True])
def test_a_command_is_answered_without_the_tutor_and_the_checks(page, stream):
    assert "Your own time limit is 30 minutes" in page.write(
        "my limit 30", stream=stream
    )
    assert page.chat.tutor.await_count == 0
    page.chat.check_input.assert_not_called()
    # A parent reads it like any other message.
    assert [text for _, text, _ in page.chat.transcript()][0] == "my limit 30"


def test_a_picture_with_the_words_is_a_message(page):
    page.chat.sent_to_the_tutor(
        {"role": "user", "content": "my limit 30", "images": ["aGk="]}
    )
    assert _settings(page.chat) == Settings()


def test_a_child_without_consent_sets_nothing(
    each_database, noon, ledger
):  # noqa: F811
    chat = Chat(each_database, age=9, consent=False)
    assert "setting" not in Page(chat).write("my limit 30").lower()
    assert _settings(chat) == Settings()


def test_the_own_limit_stops_the_tutor_and_can_be_taken_back(page):
    page.write("one")
    page.chat.rewind(20)
    page.write("my limit 15")
    assert page.write("two") == own.OWN_LIMIT_MESSAGE
    assert page.chat.tutor.await_count == 0
    page.write("my limit off")
    assert "Plants" in page.write("three")


def test_the_parents_limit_is_named_when_both_are_reached(page):
    page.write("one")
    page.write("my limit 15")
    page.chat.rewind(130)
    page.chat.set_child(daily_time_limit_minutes=10)
    page.chat.db.execute_write(
        "UPDATE sessions SET last_activity = ?, ended_at = NULL",
        (datetime.now(timezone.utc).isoformat(),),
    )
    assert page.write("two") == DAILY_LIMIT_MESSAGE


def test_the_safety_checks_come_before_the_own_limit(page):
    page.write("one")
    page.chat.rewind(20)
    page.write("my limit 15")
    page.chat.check_input.return_value = _blocked("Help is here.")
    assert "Help is here" in page.write("bad")


def test_the_tutor_never_sees_a_command_and_keeps_the_chat_before_it(page):
    page.write("How do plants eat?")
    page.write("my breaks 20")
    page.write("And at night?")
    assert "How do plants eat?" in page.tutor_saw()
    assert "my breaks" not in page.tutor_saw()
    assert "setting" not in page.tutor_saw()


def test_start_fresh_makes_the_tutor_forget(page, ledger):
    page.write("How do plants eat?")
    ledger.clock += 1
    page.write("my breaks 20")
    # The command is kept with the real time, so the ledger has to be before it.
    ledger.clock = datetime.now(timezone.utc).timestamp()
    assert "won't use anything you wrote before" in page.write("start fresh")
    ledger.clock = datetime.now(timezone.utc).timestamp() + 60
    page.write("What did I ask?")
    assert "plants" not in page.tutor_saw()
    ledger.clock += 60
    page.write("And now?")
    assert "What did I ask?" in page.tutor_saw()
    assert "plants" not in page.tutor_saw()


def test_with_the_memory_off_an_hour_long_break_ends_what_the_tutor_uses(page, ledger):
    page.write("How do plants eat?")
    ledger.clock += 2 * HOUR
    page.write("And at night?")
    assert "How do plants eat?" in page.tutor_saw()  # on, as for everybody

    page.write("my memory off")
    ledger.clock += 30 * 60
    page.write("And in winter?")
    assert "And at night?" in page.tutor_saw()
    assert "How do plants eat?" not in page.tutor_saw()
    ledger.clock += HOUR + 60
    page.write("And in space?")
    assert "winter" not in page.tutor_saw()


def test_the_safety_checks_still_know_what_came_before(ledger):
    said = {"role": "user", "content": "How do plants eat?"}
    ledger.record_turn("p", said, "Sugar.")
    chat = [said, {"role": "assistant", "content": "Sugar."}, {"role": "user"}]
    assert ledger.earlier_turns("p", chat) == [("How do plants eat?", "Sugar.")]
    assert ledger.earlier_turns("p", chat, Window(since=ledger.clock)) == []


def test_study_notes_are_left_out_with_the_memory_off(page, monkeypatch):
    asked = []

    def notes(messages, *_args):
        asked.append(1)
        return None, 0

    monkeypatch.setattr("core.study_vault.maybe_prepend_vault_context", notes)
    page.write("How do plants eat?")
    assert asked == [1]
    page.write("my memory off")
    page.write("And at night?")
    assert asked == [1]


def test_the_break_reminder_comes_sooner_but_never_later():
    def after(minutes, own_minutes):
        clock = BreakReminder(interval_seconds=50 * 60, use_shared=False)
        clock.clock = 0.0
        clock._now = lambda: clock.clock
        assert clock.notice_for("p", "hi", own_minutes) == NOTICE_TEXT
        clock.clock = minutes * 60 / 2
        clock.notice_for("p", "hi", own_minutes)
        clock.clock = minutes * 60
        return clock.notice_for("p", "hi", own_minutes)

    assert after(20, None) == ""
    assert after(20, 20) == REMINDER_TEXT
    assert after(50, None) == REMINDER_TEXT
    assert after(50, 500) == REMINDER_TEXT


# -- the native route ---------------------------------------------------------------------


def test_the_native_route_knows_them_too(chat):
    answer, tutor = _send_native(chat, "my limit 15")
    assert "Your own time limit is 15 minutes" in answer
    tutor.assert_not_called()
    chat.check_input.assert_not_called()
    assert "Plants" in _send_native(chat, "How do plants eat?")[0]
    chat.rewind(20)
    chat.db.execute_write(
        "UPDATE sessions SET last_activity = ?",
        (datetime.now(timezone.utc).isoformat(),),
    )
    assert _send_native(chat, "two")[0] == own.OWN_LIMIT_MESSAGE


def test_start_fresh_on_the_native_route(chat):
    def asked(tutor):
        return " | ".join(m["content"] for m in tutor.call_args.kwargs["messages"])

    _send_native(chat, "How do plants eat?")
    _, tutor = _send_native(chat, "And at night?")
    assert "How do plants eat?" in asked(tutor)
    _send_native(chat, "start fresh")
    _, tutor = _send_native(chat, "What did I ask?")
    assert "plants eat" not in asked(tutor)

    _send_native(chat, "my memory off")
    _, tutor = _send_native(chat, "And now?")
    assert "What did I ask?" in asked(tutor)
    long_ago = datetime.now(timezone.utc) - timedelta(minutes=61)
    chat.db.execute_write("UPDATE messages SET timestamp = ?", (long_ago.isoformat(),))
    _, tutor = _send_native(chat, "Still there?")
    assert "What did I ask?" not in asked(tutor)
