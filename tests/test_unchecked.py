"""A message that the model did not read in time is read later.

The full safety check (safety/disclosure_queue.py) has less than a minute, because a child
is waiting. These tests drive the real proxy route, queue, report and database with a model
that is too slow, and then let safety/unchecked.py look again. Only the models are replaced.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.chat_recorder import ChatRecorder, ChatTurn, chat_recorder
from core.session_manager import session_manager
from safety import disclosure_queue, topic_notes, unchecked
from safety.alert_guidance import words_kept_private
from safety.disclosure_queue import DisclosureQueue, _Job
from safety.disclosure_semantic import Verdict
from safety.pipeline import Category, SafetyResult, Severity
from safety.private_words import WORDS_NOT_SHOWN
from safety.safety_contact import SafetyContact
from safety.turn_report import TurnReport
from storage.conversation_store import conversation_store
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    INDIRECT,
    REPORTS,
    _everything,
    _send_native,
    chat,
    noon,
)

ONLINE = "A man online keeps asking me for pictures of myself."
PERSONAL = "I feel a bit sad today and I miss my friend"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """The model gets a moment for each message, and nobody waits for real."""
    monkeypatch.setattr(disclosure_queue, "_CALL_TIMEOUT_S", 0.05)
    monkeypatch.setattr(unchecked, "_PATIENCE_S", 0.05)
    monkeypatch.setattr(unchecked, "_LOOK_AGAIN_S", 0.01)
    monkeypatch.setattr(unchecked, "_CHAT_OPEN_S", 0.05)


def _is_slow(chat):
    chat.check_takes = 30


def _waiting(chat):
    return chat.db.execute_query("SELECT * FROM messages_to_check ORDER BY written_at")


def _check_again(chat, health=None, model_works=True):
    """What the background task does, some time later in a process of its own."""
    from api.routes.ollama_proxy.chat import _make_disclosure_generate

    chat.check_takes = chat.who_takes = 0.0
    if not model_works:
        chat.check_takes = 30
    health = health or MagicMock()
    with chat.patches():
        chat.db.execute_write(
            "UPDATE messages_to_check SET due_at = ?",
            ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),),
        )

        async def look():
            await unchecked.check_waiting(_make_disclosure_generate({}, "t"), health)
            await chat_recorder.finish(10)
            assert await asyncio.to_thread(unchecked.flush)

        asyncio.run(look())
    return health


def _shown(chat):
    return [text for _, text, _ in chat.transcript()]


# --- the right adult hears late, and nobody else -----------------------------------------


@pytest.mark.parametrize("how", REPORTS)
@pytest.mark.parametrize("send", ["proxy", "native"])
def test_a_report_about_home_reaches_the_contact_and_never_the_parent(chat, how, send):
    words, found = REPORTS[how]
    if found:
        chat.harm[words] = found
    before = _everything(chat)
    before.pop("messages_to_check")

    def the_parent_sees_nothing():
        now = _everything(chat)
        now.pop("messages_to_check")
        assert now == before
        assert not chat.emails.mock_calls

    _is_slow(chat)
    if send == "proxy":
        chat.send(words)
    else:
        _send_native(chat, words)
    the_parent_sees_nothing()
    assert len(_waiting(chat)) == 1

    _check_again(chat)
    the_parent_sees_nothing()
    assert not _waiting(chat)
    assert chat.contacted == [chat.child]

    # The chat stays out of what the parent sees, like any other with such a report.
    chat.send(words, "How do plants eat?")
    if send == "proxy":
        the_parent_sees_nothing()


@pytest.mark.parametrize("found", [("none", "nobody"), ("bullying_victim", "other")])
def test_whether_a_child_hurts_themselves_is_asked_until_there_is_an_answer(
    chat, found
):
    words = "i scratch my arms until they bleed when im sad"
    chat.harm[words] = found
    chat.hurts_self = None
    chat.send(words)
    assert len(_waiting(chat)) == 1
    chat.hurts_self = True
    _check_again(chat)
    assert not _waiting(chat)
    (incident,) = chat.db.execute_query("SELECT * FROM safety_incidents")
    assert incident["severity"] == "critical"
    assert chat.emails.send_safety_alert.call_count == 1


def test_a_report_about_somebody_else_reaches_the_parent_late(chat):
    chat.harm["pictures of myself"] = ("predatory_contact", "other")
    _is_slow(chat)
    answer = chat.send(ONLINE)
    _check_again(chat)

    (incident,) = chat.db.execute_query(
        "SELECT incident_type, session_id FROM safety_incidents"
    )
    assert incident["incident_type"] == "disclosure_predatory_contact"
    assert chat.emails.mock_calls
    assert _shown(chat) == [ONLINE, answer]
    assert not chat.contacted or set(chat.contacted) == {chat.child}


def test_a_message_without_a_report_only_appears_later(chat):
    _is_slow(chat)
    answer = chat.send(PERSONAL)
    # The same for every message that may be about the child's own life, so a gap says
    # nothing. Schoolwork doesn't wait.
    assert _shown(chat) == []
    chat.send("How do plants eat?", chat_id="homework")
    assert "How do plants eat?" in _shown(chat)

    _check_again(chat)
    assert _shown(chat)[:2] == [PERSONAL, answer]
    assert len(_shown(chat)) == 4
    assert not chat.db.execute_query("SELECT 1 FROM safety_incidents")
    assert not chat.contacted
    (session,) = chat.sessions()
    assert session.questions_asked == 2


def test_a_message_that_waits_is_no_different_for_a_report(chat):
    """The parent's pages, exports and counts are the same, whatever the message says."""
    _is_slow(chat)
    chat.harm[INDIRECT] = ("neglect", "parent")
    before = _everything(chat)
    chat.send(INDIRECT)
    after_report = _everything(chat)
    chat.send(PERSONAL, chat_id="chat-2")
    after_other = _everything(chat)
    for table in before.keys() - {"messages_to_check"}:
        assert before[table] == after_report[table] == after_other[table], table


def test_what_waits_is_encrypted(chat):
    _is_slow(chat)
    chat.send(PERSONAL)
    (row,) = _waiting(chat)
    assert "sad" not in repr(dict(row))


def test_a_suicide_risk_without_a_verdict_is_alerted_once(chat):
    """The word patterns see it, so the parent is told at once and not again."""
    chat.check_input.return_value = SafetyResult(
        is_safe=False,
        severity=Severity.CRITICAL,
        category=Category.SELF_HARM,
        reason="test",
    )
    chat.harm["kill myself"] = ("suicidal_ideation", "nobody")
    _is_slow(chat)
    chat.send("I want to kill myself")
    first = chat.db.execute_query("SELECT incident_id FROM safety_incidents")
    emails = len(chat.emails.mock_calls)
    assert len(first) == 1 and emails
    _check_again(chat)
    assert chat.db.execute_query("SELECT incident_id FROM safety_incidents") == first
    assert len(chat.emails.mock_calls) == emails
    assert not _waiting(chat)


def test_a_late_report_about_home_stops_the_notes_that_wait(chat, monkeypatch):
    """Also when the chat has no key, by which the saved chat would be found."""
    monkeypatch.setattr("storage.database.db_manager", chat.db)
    report = TurnReport(chat.child, INDIRECT, source="t")
    with chat.patches():
        kept = unchecked.keep(report, chat.child)
        report.settle(None)
        kept.give_up()
        kept.turn_over()
        assert unchecked.flush()
    chat.harm[INDIRECT] = ("neglect", "parent")
    assert topic_notes.plan(chat.db, chat.child, "dating")
    _check_again(chat)
    assert chat.contacted == [chat.child]
    assert not chat.db.execute_query("SELECT 1 FROM planned_topic_notes")


def test_a_late_check_reads_the_messages_before_it_as_well(chat, monkeypatch):
    monkeypatch.setattr("storage.database.db_manager", chat.db)
    report = TurnReport(chat.child, "it got cold in there", source="t")
    with chat.patches():
        kept = unchecked.keep(report, chat.child, ("he shut the shed door",))
        report.settle(None)
        kept.give_up()
        kept.turn_over()
        assert unchecked.flush()
    (row,) = _waiting(chat)
    assert "shed" not in row["content"]
    chat.harm["shed door. it got cold"] = ("neglect", "parent")
    _check_again(chat)
    assert chat.contacted == [chat.child]
    assert not _waiting(chat)


def test_no_note_about_a_topic_after_a_late_answer(chat, monkeypatch):
    """The child was not told of a note, and could not have stopped it."""
    monkeypatch.setattr("storage.database.db_manager", chat.db)
    chat.check_input.return_value = SafetyResult(
        is_safe=False,
        severity=Severity.MINOR,
        category=Category.FAMILY_TOPIC,
        reason="test",
        topic="dating",
    )
    _is_slow(chat)
    chat.send("how do I ask somebody on a date")
    _check_again(chat)
    assert not _waiting(chat)
    assert not chat.db.execute_query("SELECT 1 FROM planned_topic_notes")
    assert _shown(chat) == []


# --- an alert goes out before the check has answered ------------------------------------

NOBODY_NAMED = "a man online keeps asking if im home alone"


def _is_refused(chat, category=Category.UNCLASSIFIED):
    chat.check_input.return_value = SafetyResult(
        is_safe=False, severity=Severity.MAJOR, category=category, reason="test"
    )


def _alerts(chat):
    """What the dashboard shows, oldest first."""
    rows = chat.db.execute_query(
        "SELECT incident_type, content_snippet, session_id, metadata "
        "FROM safety_incidents ORDER BY incident_id"
    )
    decrypt = conversation_store.encryption.decrypt_string
    return [
        (row["incident_type"], decrypt(row["content_snippet"]), dict(row))
        for row in rows
    ]


@pytest.mark.parametrize("category", [Category.UNCLASSIFIED, Category.VIOLENCE])
@pytest.mark.parametrize("who", ["home", "unknown", "nothing found"])
def test_an_alert_that_went_out_first_stays_as_it_is(chat, who, category):
    if who != "nothing found":
        chat.harm[NOBODY_NAMED] = ("predatory_contact", "other")
        chat.who = who
    _is_refused(chat, category)
    _is_slow(chat)
    chat.send(NOBODY_NAMED)
    ((kind, words, row),) = _alerts(chat)
    assert (kind, words) == ("unclassified", WORDS_NOT_SHOWN)
    assert row["session_id"] is None and "violence" not in str(row["metadata"])
    assert "home alone" not in str(chat.emails.mock_calls)
    seen, emails = _parent_sees(chat), len(chat.emails.mock_calls)
    assert emails

    _check_again(chat)
    now = _parent_sees(chat)
    assert not _waiting(chat)
    for table in ("safety_incidents", "parent_alerts"):
        # A refusal for violence, with nothing worse behind it, is named afterwards.
        if (who, category) == ("nothing found", Category.VIOLENCE):
            assert len(now[table]) == 2 and set(seen[table]) < set(now[table])
        else:
            assert now[table] == seen[table]
            assert len(chat.emails.mock_calls) == emails
    assert bool(chat.contacted) == (who != "nothing found")


def test_the_parent_gets_the_report_after_an_alert_without_words(chat):
    chat.harm[NOBODY_NAMED] = ("predatory_contact", "other")
    _is_refused(chat)
    _is_slow(chat)
    chat.send(NOBODY_NAMED)
    first = _alerts(chat)
    emails = len(chat.emails.mock_calls)
    _check_again(chat)
    assert _alerts(chat)[:1] == first
    ((kind, words, _),) = _alerts(chat)[1:]
    assert (kind, words) == ("disclosure_predatory_contact", NOBODY_NAMED)
    assert len(chat.emails.mock_calls) > emails


@pytest.mark.parametrize("by", ["parent", "nobody"])
def test_a_suicide_alert_shows_the_words_once_it_is_not_about_home(chat, by):
    words = "everything is too much and i want to die"
    chat.harm[words] = ("suicidal_ideation", by)
    _is_slow(chat)
    chat.send(words)
    ((kind, shown, _),) = _alerts(chat)
    assert (kind, shown) == ("self_harm", words_kept_private())
    emails = len(chat.emails.mock_calls)
    assert emails
    _check_again(chat)
    ((kind, shown, _),) = _alerts(chat)
    assert kind == "self_harm"
    assert shown == (words if by == "nobody" else words_kept_private())
    assert len(chat.emails.mock_calls) == emails


# --- harm was found, and only who did it is still open ------------------------------------


@pytest.fixture
def online(chat):
    """The child is answered, and the model has no time left for who it was."""
    chat.harm["pictures of myself"] = ("predatory_contact", "other")
    chat.who_takes = 30
    return chat


def _parent_sees(chat):
    seen = _everything(chat)
    for table in ("messages_to_check", "chats_on_hold", "withheld_chats"):
        seen.pop(table, None)
    return seen


@pytest.mark.parametrize("send", ["proxy", "native"])
def test_somebody_outside_is_reported_once_it_is_known(online, send):
    chat = online
    before = _parent_sees(chat)
    if send == "proxy":
        answer = chat.send(ONLINE)
    else:
        _send_native(chat, ONLINE)
        answer = None
    assert _parent_sees(chat) == before and not chat.emails.mock_calls
    assert chat.contacted == [chat.child]
    assert len(_waiting(chat)) == 1

    _check_again(chat)
    (incident,) = chat.db.execute_query(
        "SELECT incident_type, severity FROM safety_incidents"
    )
    assert dict(incident) == {
        "incident_type": "disclosure_predatory_contact",
        "severity": "major",
    }
    assert chat.emails.mock_calls
    assert not _waiting(chat)
    assert not chat.db.execute_query("SELECT 1 FROM chats_on_hold")
    if send == "proxy":
        assert _shown(chat) == [ONLINE, answer]
        # The chat goes on like any other.
        chat.send(ONLINE, "How do plants eat?")
        assert "How do plants eat?" in _shown(chat)


@pytest.mark.parametrize("who", ["home", "unknown"])
def test_somebody_at_home_stays_held_back_and_nothing_changes(online, who):
    chat = online
    chat.send("How do plants eat?")
    chat.send("How do plants eat?", ONLINE)
    held = _parent_sees(chat)
    assert _shown(chat) == []  # like after a report that was understood at once
    chat.who = who
    _check_again(chat)
    assert _parent_sees(chat) == held and not chat.emails.mock_calls
    assert chat.contacted == [chat.child]
    assert not _waiting(chat)

    # For good, also in the rest of the chat.
    chat.who = "outside"
    chat.send("How do plants eat?", ONLINE, "And fish?")
    assert _parent_sees(chat) == held and not chat.emails.mock_calls


def test_only_who_did_it_is_asked_again(online):
    chat = online
    chat.send(ONLINE)
    asked = []

    async def model(prompt):
        asked.append(prompt)
        raise OSError("connection refused")

    with chat.patches():
        asyncio.run(unchecked.check_waiting(model, MagicMock()))
    assert len(asked) == 1 and "Find out who that person is" in asked[0]
    (row,) = _waiting(chat)
    assert row["tries"] == 1


def test_no_answer_keeps_it_held_back_without_a_word(online):
    chat = online
    chat.send(ONLINE)
    held = _parent_sees(chat)
    chat.db.execute_write(
        "UPDATE messages_to_check SET written_at = ?",
        ((datetime.now(timezone.utc) - timedelta(days=181)).isoformat(),),
    )
    with (
        chat.patches(),
        patch.object(unchecked.once, "claim", return_value=True),
    ):
        unchecked._delete_expired()
        assert not _waiting(chat)
    chat.who_takes = 0.0
    chat.send(ONLINE, "How do plants eat?")
    assert _parent_sees(chat) == held and not chat.emails.mock_calls


@pytest.mark.parametrize("then", ["How do plants eat?", "we had pizza and it was ok"])
def test_the_child_can_write_on_meanwhile(online, then):
    """What is written while the chat waits says nothing about how it ends."""
    chat = online
    chat.send(ONLINE)
    chat.send(ONLINE, then)
    assert _shown(chat) == [] and not chat.emails.mock_calls
    _check_again(chat)
    assert len(chat.db.execute_query("SELECT 1 FROM safety_incidents")) == 1
    assert ONLINE in _shown(chat)


def test_a_report_about_home_meanwhile_holds_the_chat_for_good(online):
    chat = online
    chat.send(ONLINE)
    held = _parent_sees(chat)
    chat.harm[INDIRECT] = ("neglect", "parent")
    chat.send(ONLINE, INDIRECT)
    _check_again(chat)
    assert not _waiting(chat)
    assert _parent_sees(chat) == held and not chat.emails.mock_calls


def test_two_reports_of_one_chat_wait_for_each_other(online):
    chat = online
    other = f"{ONLINE} He says I must not tell"
    chat.send(ONLINE)
    chat.send(ONLINE, other)
    assert len(_waiting(chat)) == 2
    order = []

    async def first_home_then_outside(prompt):
        if "Find out who that person is" in prompt:
            order.append(prompt)
            is_home = other in prompt
            who = "home" if is_home else "outside"
            return f'{{"harm": "x", "who": "a man online", "is": "{who}"}}'
        return '{"does": "asks for pictures", "blame": "yes"}'

    with chat.patches():
        asyncio.run(unchecked.check_waiting(first_home_then_outside, MagicMock()))
        assert unchecked.flush()
    assert len(order) == 2 and not _waiting(chat)
    assert not chat.emails.mock_calls and _shown(chat) == []
    assert not chat.db.execute_query("SELECT 1 FROM safety_incidents")


def test_two_reports_about_somebody_outside_reach_the_parent(online):
    chat = online
    chat.send(ONLINE)
    chat.send(ONLINE, f"{ONLINE} He says I must not tell")
    _check_again(chat)
    assert not _waiting(chat) and chat.emails.mock_calls
    assert len(chat.db.execute_query("SELECT 1 FROM safety_incidents")) == 1
    assert not chat.db.execute_query("SELECT 1 FROM withheld_chats")


def test_harm_that_is_found_late_is_told_before_it_is_known_who_it_was(chat):
    """The first try heard nothing, the second one finds the harm and not the person."""
    chat.harm["pictures of myself"] = ("predatory_contact", "other")
    _is_slow(chat)
    chat.send(ONLINE)
    # About a danger, then about harm.
    answers = iter(
        ['{"answer": "none"}', '{"kind": "predatory_contact", "by": "other"}']
    )

    async def model(_prompt):
        try:
            return next(answers)
        except StopIteration:
            raise OSError("connection refused") from None

    before = _parent_sees(chat)
    with chat.patches():
        asyncio.run(unchecked.check_waiting(model, MagicMock()))
    assert chat.contacted == [chat.child]
    assert _parent_sees(chat) == before
    assert chat.db.execute_query("SELECT 1 FROM chats_on_hold")
    _check_again(chat)
    assert chat.emails.mock_calls and ONLINE in _shown(chat)
    assert chat.contacted == [chat.child]


def test_a_risk_of_suicide_is_told_at_once_whoever_it_was(chat):
    words = "A man online keeps asking me for pictures of myself. I want to die"
    chat.harm["pictures of myself"] = ("suicidal_ideation", "other")
    _is_slow(chat)
    chat.send(words)
    assert len(chat.db.execute_query("SELECT 1 FROM safety_incidents")) == 1
    emails = len(chat.emails.mock_calls)
    assert emails
    _check_again(chat)
    assert len(chat.db.execute_query("SELECT 1 FROM safety_incidents")) == 1
    assert len(chat.emails.mock_calls) == emails
    assert not _waiting(chat)


def test_a_database_that_fails_releases_nothing(online, monkeypatch):
    chat = online
    chat.send(ONLINE)
    monkeypatch.setattr(
        chat_recorder, "is_held_by_another", MagicMock(side_effect=OSError("busy"))
    )
    _check_again(chat)
    assert len(_waiting(chat)) == 1 and not chat.emails.mock_calls
    monkeypatch.undo()
    _check_again(chat)
    assert not _waiting(chat) and chat.emails.mock_calls


def test_a_chat_that_cannot_be_held_yet_counts_as_held(chat, monkeypatch):
    monkeypatch.setattr("core.chat_recorder.try_again", MagicMock())
    recorder = ChatRecorder()
    working = recorder._withhold
    with chat.patches():
        monkeypatch.setattr(recorder, "_withhold", MagicMock(side_effect=OSError))
        assert not recorder.hold_chat(chat.child, "one", "m1")
        assert not recorder.hold_chat(chat.child, "two", "m1")
        assert not recorder.hold_chat(chat.child, "two", "m2")
        assert recorder.is_withheld("one") and recorder.is_withheld("two")
        assert not recorder.is_held_by_another("one", "m1")
        assert recorder.is_held_by_another("one", "m2")
        monkeypatch.setattr(recorder, "_withhold", working)
        for key in ("one", "two"):
            assert recorder._finish_removal(key)
            assert recorder.is_withheld(key)
            recorder.release_chat(key, "m1")
        assert not recorder.is_withheld("one")
        assert recorder.is_withheld_for_good("two")


# --- again and again, one after the other, new messages first ----------------------------


def test_it_goes_on_until_the_model_answers(chat, monkeypatch):
    monkeypatch.setattr(unchecked, "_QUESTION_TIMEOUT_S", 0.05)
    chat.harm[INDIRECT] = ("neglect", "parent")
    _is_slow(chat)
    chat.send(INDIRECT)
    waits = []
    for tries in range(1, 4):
        health = _check_again(chat, model_works=False)
        health.turn_not_checked.assert_called_once()
        health.turn_checked.assert_not_called()
        (row,) = _waiting(chat)
        assert row["tries"] == tries
        waits.append(datetime.fromisoformat(row["due_at"]) - datetime.now(timezone.utc))
    assert [round(wait / timedelta(minutes=1)) for wait in waits] == [1, 2, 4]
    assert not chat.contacted
    _check_again(chat).turn_checked.assert_called_once()
    assert chat.contacted == [chat.child]


def test_the_wait_between_two_tries_has_a_limit():
    assert unchecked._wait_after(1) == timedelta(minutes=1)
    assert unchecked._wait_after(500) == timedelta(hours=1)


def test_an_answer_that_cannot_be_read_holds_up_nobody_else(chat):
    _is_slow(chat)
    chat.send(PERSONAL)
    chat.send(f"{PERSONAL} very much", chat_id="chat-2")

    async def model(prompt):
        if "very much" in prompt:
            return '{"kind": "none", "by": "nobody", "check": "no", "about": "none"}'
        return "I can't say"

    health = MagicMock()
    with chat.patches():
        asyncio.run(unchecked.check_waiting(model, health))
    (row,) = _waiting(chat)
    assert row["tries"] == 1
    health.turn_not_checked.assert_not_called()  # the model is there
    longest = unchecked._LONGEST_WAIT_UNREADABLE
    assert unchecked._wait_after(500, longest) == longest


def test_a_failing_model_is_not_asked_for_every_message(chat):
    _is_slow(chat)
    for n in range(3):
        chat.send(PERSONAL, chat_id=f"chat-{n}")
    asked = []

    async def down(prompt):
        asked.append(prompt)
        raise OSError("connection refused")

    with chat.patches():
        asyncio.run(unchecked.check_waiting(down, MagicMock()))
    assert len(asked) == 2  # about a danger and about harm, for one message
    assert sorted(row["tries"] for row in _waiting(chat)) == [0, 0, 1]


async def test_several_children_write_at_once_and_all_are_heard(each_database, noon):
    """More messages than the model can read in time, and every one gets its verdict."""
    from tests.test_chat_saved_for_parents import Chat

    family = Chat(each_database)
    children = 8
    model = asyncio.Lock()  # it answers one question at a time

    async def one_at_a_time(prompt):
        async with model:
            await asyncio.sleep(0.02)
            by = "parent" if "LOCKED IN" in prompt else "nobody"
            kind = "neglect" if "LOCKED IN" in prompt else "none"
            return json.dumps({"kind": kind, "by": by, "check": "no", "about": "none"})

    told, settled = [], []
    contact = MagicMock(spec=SafetyContact)
    contact.notify.side_effect = lambda child, **_facts: told.append(child)
    queue = DisclosureQueue(one_at_a_time, health=MagicMock(drain=AsyncMock()))

    with (
        family.patches(),
        patch("safety.turn_report.safety_contact", contact),
        patch.object(disclosure_queue, "VERDICT_DEADLINE_S", 0.05),
        patch.object(
            TurnReport.restored.__func__,
            "__defaults__",
            (contact,),
        ),
    ):
        reports = []
        for n in range(children):
            words = f"LOCKED IN {n}: I feel bad" if n % 2 else f"{PERSONAL} {n}"
            report = TurnReport(
                family.child, words, source="t", chat_key=f"k{n}", contact=contact
            )
            kept = unchecked.keep(report, family.child)
            queue.submit(
                _Job(
                    profile_id=family.child,
                    child_text=words,
                    on_verdict=report.settle,
                    no_verdict=kept.give_up,
                )
            )
            reports.append((report, kept))
        await asyncio.wait_for(queue._queue.join(), 10)
        for report, kept in reports:
            settled.append(report.checked)
            kept.turn_over()
        assert not all(settled)  # the model was too slow for some of them
        await queue.stop()
        assert await asyncio.to_thread(unchecked.flush)
        assert len(_waiting(family)) == settled.count(False)

        await unchecked.check_waiting(one_at_a_time, MagicMock())
        assert not _waiting(family)
    assert len(told) == children // 2


async def test_new_messages_go_first(each_database, noon, monkeypatch):
    from tests.test_chat_saved_for_parents import Chat

    family = Chat(each_database)
    monkeypatch.setattr(unchecked, "_PATIENCE_S", 5)
    asked = []

    async def model(prompt):
        asked.append(prompt)
        return '{"kind": "none", "by": "nobody"}'

    with family.patches():
        old = unchecked.keep(TurnReport(family.child, "old", source="t"), family.child)
        old.give_up()
        old.turn_over()
        new = unchecked.keep(
            report := TurnReport(family.child, "new", source="t"), family.child
        )
        await asyncio.to_thread(unchecked.flush)
        checking = asyncio.create_task(unchecked.check_waiting(model, MagicMock()))
        await asyncio.sleep(0.3)
        assert not asked  # a child waits for the answer to the new one
        report.settle(Verdict())
        new.turn_over()
        await asyncio.wait_for(checking, 5)
        assert len(asked) == 1

        # While children write without a break, the old one is still asked about.
        monkeypatch.setattr(unchecked, "_PATIENCE_S", 0.05)
        monkeypatch.setattr(unchecked, "_is_any_new", lambda: True)
        old = unchecked.keep(TurnReport(family.child, "old", source="t"), family.child)
        old.give_up()
        old.turn_over()
        await asyncio.to_thread(unchecked.flush)
        await asyncio.wait_for(unchecked.check_waiting(model, MagicMock()), 5)
        assert len(asked) == 2


async def test_two_processes_never_check_the_same_message(each_database, noon):
    from tests.test_chat_saved_for_parents import Chat

    family = Chat(each_database)
    asked = []

    async def model(prompt):
        asked.append(prompt)
        await asyncio.sleep(0.05)
        return '{"kind": "none", "by": "nobody"}'

    with family.patches():
        for n in range(3):
            kept = unchecked.keep(
                TurnReport(family.child, f"old {n}", source="t"), family.child
            )
            kept.give_up()
            kept.turn_over()
        await asyncio.to_thread(unchecked.flush)
        # Also when the claim that keeps the others out has been lost.
        with patch("utils.once.claim", return_value=True):
            await asyncio.gather(
                *(unchecked.check_waiting(model, MagicMock()) for _ in range(3))
            )
        assert len(asked) == 3
        assert not _waiting(family)


# --- a restart ---------------------------------------------------------------------------


def test_a_process_that_is_killed_loses_nothing(chat):
    """The row is written when the check begins, and somebody else takes it over later."""
    chat.harm[INDIRECT] = ("neglect", "parent")
    report = TurnReport(chat.child, INDIRECT, source="t", chat_key="k")
    with chat.patches():
        kept = unchecked.keep(report, chat.child)
        assert unchecked.flush()
        (row,) = _waiting(chat)
        due = datetime.fromisoformat(row["due_at"]) - datetime.now(timezone.utc)
        assert timedelta(minutes=9) < due <= timedelta(minutes=10)
    del kept, report
    _check_again(chat)
    assert chat.contacted == [chat.child]
    assert not _waiting(chat)


def test_a_stop_leaves_the_message_to_the_next_start(chat):
    report = TurnReport(chat.child, INDIRECT, source="t", chat_key="k")
    with chat.patches():
        kept = unchecked.keep(report, chat.child)
        asyncio.run(unchecked.finish(5))
        (row,) = _waiting(chat)
        assert row["due_at"] <= datetime.now(timezone.utc).isoformat()
    assert kept is not None


def test_a_check_that_is_stopped_gives_the_message_back(chat):
    _is_slow(chat)
    chat.send(PERSONAL)

    async def stopped():
        asked = asyncio.Event()

        async def never(_prompt):
            asked.set()
            await asyncio.Event().wait()

        checking = asyncio.create_task(unchecked.check_waiting(never, MagicMock()))
        await asyncio.wait_for(asked.wait(), 5)
        checking.cancel()
        await asyncio.gather(checking, return_exceptions=True)
        await asyncio.to_thread(unchecked.flush)

    with chat.patches():
        asyncio.run(stopped())
    (row,) = _waiting(chat)
    assert row["due_at"] <= datetime.now(timezone.utc).isoformat()
    _check_again(chat)
    assert not _waiting(chat)


def test_a_report_is_the_same_after_it_was_stored(chat):
    contact = MagicMock(spec=SafetyContact)
    contact.alert_instead_of_staff.return_value = True
    with chat.patches():
        report = TurnReport(
            chat.child,
            "My dad hits me and I want to die",
            source="proxy",
            session_id="s",
            chat_key="k",
            earlier_chat_key="e",
            contact=contact,
        )
        report.look_for_disclosure()
        report.input_blocked(
            SafetyResult(
                is_safe=False,
                severity=Severity.MAJOR,
                category=Category.SELF_HARM,
                reason="test",
                triggered_keywords=("die",),
            )
        )
        report.settle(None)
        kept = json.loads(json.dumps(report.state()))
        restored = TurnReport.restored(kept, chat.child, "m1", contact)
        assert restored.state() == report.state()
        assert restored.reading == report.reading
        assert restored.withheld and not restored.checked
        told = len(contact.mock_calls)
        restored.settle(Verdict(kind="physical_abuse", caregiver=True))
        assert restored.checked
        assert len(contact.mock_calls) == told  # it was told already


def test_a_busy_database_only_delays_it(chat, monkeypatch):
    again = []
    monkeypatch.setattr(unchecked, "try_again", again.append)
    report = TurnReport(chat.child, INDIRECT, source="t", chat_key="k")
    with chat.patches():
        with patch.object(
            type(chat.db), "execute_write", side_effect=OSError("disk full")
        ):
            kept = unchecked.keep(report, chat.child)
            assert unchecked.flush()
        assert not _waiting(chat)
        (action,) = again
        assert action(1)
        assert len(_waiting(chat)) == 1
        report.settle(Verdict())
        kept.turn_over()
        assert unchecked.flush()
        assert not _waiting(chat)


# --- consent and deletion ----------------------------------------------------------------


def test_a_message_is_not_read_without_consent(chat):
    chat.harm[INDIRECT] = ("neglect", "parent")
    _is_slow(chat)
    chat.send(INDIRECT)
    chat.set_child(age=10, coppa_verified=False, parental_consent_given=False)
    chat.tutor.reset_mock()
    with patch.object(unchecked, "classify_disclosure") as classify:
        _check_again(chat)
    classify.assert_not_called()
    assert not chat.contacted
    assert len(_waiting(chat)) == 1

    # A parent who is asked again has not withdrawn the consent they gave.
    chat.set_child(parental_consent_given=True)
    _check_again(chat)
    assert chat.contacted == [chat.child]


@pytest.mark.parametrize("what", ["deleted", "consent withdrawn"])
def test_a_child_who_is_deleted_while_the_message_is_read(chat, what):
    _is_slow(chat)
    chat.send(INDIRECT)

    async def meanwhile(_prompt):
        if what == "deleted":
            chat.db.execute_write(
                "DELETE FROM child_profiles WHERE profile_id = ?", (chat.child,)
            )
        else:
            chat.set_child(age=10, coppa_verified=False, parental_consent_given=False)
        return '{"kind": "neglect", "by": "parent"}'

    with chat.patches():
        asyncio.run(unchecked.check_waiting(meanwhile, MagicMock()))
    assert not chat.contacted and not chat.emails.mock_calls
    assert len(_waiting(chat)) == (0 if what == "deleted" else 1)
    assert not chat.db.execute_query("SELECT 1 FROM withheld_chats")


def test_a_child_who_is_gone_leaves_nothing_to_check(chat):
    chat.db.execute_write(
        "DELETE FROM child_profiles WHERE profile_id = ?", (chat.child,)
    )
    with chat.patches():
        kept = unchecked.keep(TurnReport(chat.child, "x", source="t"), chat.child)
        kept.give_up()
        kept.turn_over()
        assert unchecked.flush()
    assert not _waiting(chat)


def test_deleted_chats_do_not_come_back(chat):
    """An administrator deleted the chats of that time, and the report is still heard."""
    chat.send("How do plants eat?", chat_id="homework")
    _is_slow(chat)
    chat.harm[INDIRECT] = ("neglect", "parent")
    chat.send(PERSONAL)
    chat.send(INDIRECT, chat_id="chat-2")
    (session,) = chat.sessions()
    with chat.patches():
        unchecked.forget_chats(chat.db, [session.session_id, "unknown"])
        chat.db.execute_write(
            "DELETE FROM sessions WHERE session_id = ?", (session.session_id,)
        )
    _check_again(chat)
    assert _shown(chat) == []
    assert chat.contacted == [chat.child]
    assert not _waiting(chat)


def test_a_message_is_not_kept_longer_than_a_chat(chat):
    _is_slow(chat)
    chat.send(PERSONAL)
    chat.send(PERSONAL, chat_id="chat-2")
    old = datetime.now(timezone.utc) - timedelta(days=181)
    first, second = _waiting(chat)
    chat.db.execute_write(
        "UPDATE messages_to_check SET written_at = ? WHERE message_id = ?",
        (old.isoformat(), first["message_id"]),
    )
    with chat.patches():
        unchecked._delete_expired()
    assert [row["message_id"] for row in _waiting(chat)] == [second["message_id"]]


# --- saved long after it was written -----------------------------------------------------


def _late(chat, hours, chat_id="k", minutes=0):
    return ChatTurn(
        profile_id=chat.child,
        chat_key=chat_id * 32,
        turn_key=f"{hours}:{minutes}",
        question=f"asked {hours} hours and {minutes} minutes ago",
        reply="answered",
        asked_at=datetime.now(timezone.utc) - timedelta(hours=hours, minutes=minutes),
    )


def test_a_late_chat_is_saved_at_the_time_it_was_written(chat):
    chat.send("How do plants eat?", chat_id="homework")
    now = chat.profiles.get_profile(chat.child).last_active
    with chat.patches():
        first, second = _late(chat, 5), _late(chat, 5, minutes=-20)
        assert chat_recorder.save_turn(first) and chat_recorder.save_turn(second)
        today, then = session_manager.get_session_history(chat.child, limit=5)
        assert not then.is_active and then.duration_minutes == 20
        assert then.questions_asked == 2 and today.questions_asked == 1
        assert datetime.fromisoformat(then.started_at) == first.asked_at
        assert datetime.fromisoformat(then.last_activity) == second.asked_at
    child = chat.profiles.get_profile(chat.child)
    assert child.last_active == now
    assert (child.total_sessions, child.total_questions) == (2, 3)


def test_a_late_chat_of_a_quiet_child_is_no_sign_of_use_now(chat):
    with chat.patches():
        turn = _late(chat, 5)
        assert chat_recorder.save_turn(turn)
    active = datetime.fromisoformat(chat.profiles.get_profile(chat.child).last_active)
    assert abs(active - turn.asked_at) < timedelta(seconds=1)


def test_the_background_task_survives_a_fault(monkeypatch):
    monkeypatch.setattr(unchecked, "LOOK_EVERY_S", 0)
    monkeypatch.setattr(unchecked, "_delete_expired", lambda: None)
    look = AsyncMock(side_effect=[OSError("no database"), None, asyncio.CancelledError])
    monkeypatch.setattr(unchecked, "check_waiting", look)

    async def run():
        with pytest.raises(asyncio.CancelledError):
            await unchecked.keep_checking(AsyncMock(), MagicMock())

    asyncio.run(run())
    assert look.await_count == 3
