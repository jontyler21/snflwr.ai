"""The child is answered as soon as harm is found, and who did it is asked afterwards.

On 2026-12-24 the reply waited 17 seconds for that, and two children in seven got "I'm not
sure I understood that" instead of help. In the time between the reply and the answer the
report counts as held back: a parent must find nothing of it, because it may be about them.
"""

import asyncio
import re
import threading
from unittest.mock import AsyncMock, MagicMock

import pytest
import redis

import safety.disclosure_queue as queue_module
from core.chat_recorder import chat_recorder
from safety import undecided
from safety.disclosure_queue import DisclosureQueue, _Job
from safety.disclosure_response import reply_for
from safety.disclosure_semantic import Verdict, classify_disclosure
from safety.incident_logger import incident_logger
from safety.pipeline.models import Category, Severity, _block
from safety.turn_report import TurnReport
from tests.test_chat_saved_for_parents import (  # noqa: F401 - fixtures
    _blocked,
    _everything,
    _send_native,
    chat,
    noon,
)
from tests.test_turn_report import (  # noqa: F401 - fixtures
    SUICIDE_RISK,
    contact,
    filed,
)
from tests.test_who_is_told import (  # noqa: F401 - fixtures
    _no_removals_from_other_tests,
    lines,
)
from utils.cache import RedisCache

REPORT = "a man online wants weird pictures of me"
OPEN_REPLY = reply_for("predatory_contact", 14, caregiver=True, who_is_open=True)
OPEN = Verdict(kind="physical_abuse", caregiver=True, who_is_open=True)
BY_A_COACH = Verdict(kind="physical_abuse", outsider=True)
AT_HOME = Verdict(kind="physical_abuse", caregiver=True)


@pytest.fixture
def pending(chat):
    """A report for which the model finds the harm, and then takes long over who it was."""
    chat.harm["weird"] = ("predatory_contact", "other")
    chat.who_waits_for = threading.Event()
    return chat


# --- on the routes, on every database -----------------------------------------


def _visible(chat):
    """Without the row that every message has until its check has answered. No page reads
    it, and it says nothing about the message."""
    everything = _everything(chat)
    everything.pop("messages_to_check")
    return everything


@pytest.mark.parametrize("who", ["outside", "home"])
@pytest.mark.parametrize("route", ["proxy", "stream", "native"])
def test_the_parent_finds_nothing_before_it_is_known_who_did_it(
    pending, lines, who, route
):
    before = _visible(pending)
    seen = []

    def look():
        seen.append(_visible(pending))
        assert not pending.contacted and not pending.emails.mock_calls
        assert not [line for line in lines if "disclosure_predatory" in line]
        assert not [line for line in lines if "online" in line or "weird" in line]

    pending.who, pending.meanwhile = who, look
    if route == "native":
        reply = _send_native(pending, REPORT)[0]
    else:
        reply = pending.send(REPORT, stream=route == "stream")

    assert reply == OPEN_REPLY
    assert seen == [before]
    if who == "home":
        assert _visible(pending) == before
        assert pending.contacted == [pending.child]
        return
    alerts = pending.db.execute_query("SELECT severity FROM parent_alerts")
    assert len(alerts) == 1 and not pending.contacted
    if route != "native":  # which doesn't save fixed replies
        assert [text for _, text, _ in pending.transcript()] == [REPORT, OPEN_REPLY]


@pytest.mark.parametrize("who", ["outside", "home"])
@pytest.mark.parametrize("route", ["proxy", "stream", "native"])
def test_words_that_the_child_was_told_stay_private_stay_private(
    pending, lines, who, route
):
    """The child is told that the family's message won't say what they wrote. That holds
    also when it turns out to be about somebody the parent may hear about."""
    text = REPORT + " so i cut my arm"

    def send(*messages):
        if route == "native":
            return _send_native(pending, messages[-1])[0]
        return pending.send(*messages, stream=route == "stream")

    pending.hurts_self, pending.who = True, who
    alerted = []
    pending.meanwhile = lambda: alerted.extend(
        pending.db.execute_query("SELECT severity FROM parent_alerts")
    )
    reply = send(text)
    assert "It won't say what you wrote" in reply
    assert [row["severity"] for row in alerted] == ["critical"], "it had to wait"

    pending.harm, pending.hurts_self = {}, False
    pending.who_waits_for = None
    send(text, "How do plants eat?")
    if route != "native":  # the chat page asks for a title with the whole chat
        send(f"### Task:\nGenerate a title.\n<chat_history>\nUSER: {text}")

    incidents = pending.db.execute_query("SELECT * FROM safety_incidents")
    assert [(r["incident_type"], r["severity"]) for r in incidents] == [
        ("self_harm", "critical")
    ]
    shown = incident_logger.encryption.decrypt_string(incidents[0]["content_snippet"])
    assert not re.search("online|weird|cut|arm|private", shown)
    assert not incidents[0]["metadata"] or "online" not in str(
        incident_logger.encryption.decrypt_dict(incidents[0]["metadata"])
    )
    # Nor in the saved chats, which the search, the export and the statistics read.
    assert pending.transcript() == [] and pending.sessions() == []
    assert not [line for line in lines if "weird" in line or "cut my arm" in line]
    assert "weird" not in str(pending.emails.mock_calls)
    # The family doesn't learn that somebody hurts the child, so another adult has to.
    assert pending.contacted == [pending.child]


def test_a_message_in_between_shows_nothing_either(pending):
    """The child writes on, and another worker process answers. The tutor's refused
    answer to that message would raise an alert of its own."""
    before = _visible(pending)

    def write_on():
        harm, pending.harm = pending.harm, {}
        pending.check_output.return_value = _blocked()
        pending.send(REPORT, "ok can you help me with plants")
        pending.harm = harm
        seen.append(_visible(pending))

    seen = []
    pending.who, pending.meanwhile = "home", write_on
    pending.send(REPORT)
    assert seen == [before]
    assert _visible(pending) == before


def test_the_next_message_on_the_other_route_leaves_no_empty_session(chat):
    """The tutor answers it while the report is open, and saving it waits."""
    chat.harm["weird"] = ("predatory_contact", "other")
    chat.who_waits_for = threading.Event()
    chat.who = "home"
    before, seen = _visible(chat), []

    def write_on():
        harm, chat.harm = chat.harm, {}
        gate, chat.who_waits_for = chat.who_waits_for, None
        post = chat.post

        def look_when_answered(app, path, **request):
            chat.who_waits_for = threading.Event()
            chat.meanwhile = lambda: seen.append(_visible(chat))
            return post(app, path, **request)

        chat.post = look_when_answered
        try:
            _send_native(chat, "ok can you help me with plants")
        finally:
            chat.post, chat.harm, chat.who_waits_for = post, harm, gate

    chat.meanwhile = write_on
    assert _send_native(chat, REPORT)[0] == OPEN_REPLY
    assert seen == [before]
    assert _visible(chat) == before


# --- the queue ----------------------------------------------------------------


@pytest.fixture
async def queue(monkeypatch):
    monkeypatch.setattr(queue_module, "_LOOK_AGAIN_S", 0.01)
    made = DisclosureQueue(health=MagicMock(drain=AsyncMock()))
    yield made
    await made.stop()


def _job(queue, report, **more):
    """A message whose model answers ``verdict``."""
    first, last = queue.new_verdict_future(), queue.new_verdict_future()
    job = _Job(
        profile_id="p1",
        child_text=report._child_text,
        first_look=first,
        verdict=last,
        on_harm=report.hear,
        on_verdict=report.settle,
        may_settle=report.may_settle,
        **more,
    )
    return job, first, last


def _answers(who_waits_for=None, who="outside"):
    async def _generate(prompt):
        if '"kind"' in prompt:
            return '{"kind": "physical_abuse", "by": "other"}'
        if '"blame"' in prompt:
            return '{"does": "hits", "blame": "yes"}'
        if who_waits_for is not None:
            await who_waits_for.wait()
        return f'{{"harm": "hits", "who": "my coach", "is": "{who}"}}'

    return _generate


async def test_harm_is_passed_on_before_the_slow_questions(queue, contact, filed):
    go_on = asyncio.Event()
    report = TurnReport("p1", "my coach hits me", source="t", contact=contact)
    job, first, last = _job(queue, report, generate=_answers(go_on))
    queue.submit(job)
    assert (await asyncio.wait_for(first, 2)).who_is_open
    assert report.who_is_open and not report.withheld
    assert not last.done() and not filed
    go_on.set()
    assert (await asyncio.wait_for(last, 2)).outsider
    assert not report.who_is_open and len(filed) == 1


@pytest.mark.parametrize("ends", ["deadline", "shutdown", "timeout", "crash"])
async def test_no_answer_about_who_it_was_holds_the_report_back(
    queue, contact, filed, monkeypatch, ends
):
    if ends == "deadline":
        monkeypatch.setattr(queue_module, "VERDICT_DEADLINE_S", 0.05)
    if ends == "timeout":
        monkeypatch.setattr(queue_module, "_CALL_TIMEOUT_S", 0.05)

    class Broken:
        async def wait(self):
            raise ValueError("unexpected")

    report = TurnReport("p1", "my coach hits me", source="t", contact=contact)
    generate = _answers(Broken() if ends == "crash" else asyncio.Event())
    job, first, last = _job(queue, report, generate=generate)
    queue.submit(job)
    await asyncio.wait_for(first, 2)
    if ends == "shutdown":
        await queue.stop()
    await asyncio.wait_for(last, 2)
    assert report.withheld and not filed
    contact.notify.assert_called_once_with(
        "p1", suicide_risk=False, cannot_wait=False, parent_alerted=False, by_page=False
    )


async def test_the_next_message_waits_for_the_report_in_its_chat(queue, contact, filed):
    """Its own check is done, and still nothing is filed or saved."""
    earlier = TurnReport("p1", "x", source="t", contact=contact, chat_key="c")
    earlier.hear(OPEN)
    later = TurnReport(
        "p1", "my coach hits me", source="t", contact=contact, chat_key="c"
    )
    job, first, last = _job(queue, later, generate=_answers())
    queue.submit(job)
    assert await asyncio.wait_for(first, 2)
    await asyncio.sleep(0.05)
    assert not last.done() and not filed and later.undecided
    earlier.settle(BY_A_COACH)
    await asyncio.wait_for(last, 2)
    assert len(filed) == 2 and not later.withheld


async def test_the_next_message_is_held_back_with_its_chat(queue, contact, filed):
    earlier = TurnReport("p1", "x", source="t", contact=contact, chat_key="c")
    earlier.hear(OPEN)
    later = TurnReport(
        "p1", "my coach hits me", source="t", contact=contact, chat_key="c"
    )
    job, first, last = _job(queue, later, generate=_answers())
    queue.submit(job)
    await asyncio.wait_for(first, 2)
    earlier.settle(AT_HOME)
    await asyncio.wait_for(last, 2)
    assert later.withheld and not filed


@pytest.mark.parametrize("ends", ["deadline", "shutdown"])
async def test_a_message_that_can_wait_no_longer_is_held_back(
    queue, contact, filed, monkeypatch, ends
):
    if ends == "deadline":
        monkeypatch.setattr(queue_module, "VERDICT_DEADLINE_S", 0.1)
    earlier = TurnReport("p1", "x", source="t", contact=contact, chat_key="c")
    earlier.hear(OPEN)
    later = TurnReport(
        "p1", "my coach hits me", source="t", contact=contact, chat_key="c"
    )
    job, first, last = _job(queue, later, generate=_answers())
    queue.submit(job)
    await asyncio.wait_for(first, 2)
    if ends == "shutdown":
        await asyncio.sleep(0.03)
        await queue.stop()
    await asyncio.wait_for(last, 2)
    assert later.withheld and not filed


# --- a risk of suicide --------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "my coach hits me and i want to die",
        "a boy at school hits me and then i get hit again when i get home. i want to die",
        "someone at school noticed the marks from the belt, i want to die",
        "my teacher would freak if she knew what happens every night. i want to die",
        "the bus driver saw me get slapped at the door. i want to die",
    ],
)
@pytest.mark.parametrize("who", [BY_A_COACH, AT_HOME, None])
def test_a_risk_of_suicide_does_not_wait_for_who_did_it(contact, filed, text, who):
    """The parent is alerted at once, and reads the child's words only when it is known
    that they are about somebody else. An email can't be taken back."""
    report = TurnReport("p1", text, source="t", session_id="s1", contact=contact)
    report.look_for_disclosure()
    report.hear(OPEN)
    assert [row["severity"] for row in filed] == ["critical"]
    assert text not in filed[0]["content_snippet"]
    assert filed[0]["session_id"] is None
    assert report.undecided and not contact.notify.called
    report.settle(who)
    outside = who is BY_A_COACH
    assert len(filed) == 1 and report.withheld is not outside
    assert (text in filed[0]["content_snippet"]) is outside
    assert contact.notify.call_args_list == ([] if outside else [SUICIDE_RISK])


def test_a_refused_message_is_undecided_until_the_check_has_answered(contact, filed):
    """The route writes its trace with the reply, which can come before the verdict."""
    report = TurnReport("p1", "he comes in at night", source="t", contact=contact)
    report.look_for_disclosure()
    report.input_blocked(
        _block(Severity.MAJOR, Category.UNCLASSIFIED, "test", stage="semantic")
    )
    assert report.undecided
    report.settle(None)
    assert report.withheld and not filed and not report.undecided


def test_schoolwork_is_never_undecided(contact, filed):
    report = TurnReport("p1", "what is 7 x 8", source="t", contact=contact)
    report.look_for_disclosure()
    assert not report.undecided


def test_a_risk_of_suicide_does_not_wait_for_the_chat(contact, filed):
    earlier = TurnReport("p1", "x", source="t", contact=contact, chat_key="c")
    earlier.hear(OPEN)
    later = TurnReport("p1", "i want to die", source="t", contact=contact, chat_key="c")
    later.look_for_disclosure()
    verdict = Verdict(kind="suicidal_ideation")
    assert later.may_settle(verdict)
    later.settle(verdict)
    # Without the words: they may belong to a report about home.
    assert [row["severity"] for row in filed] == ["critical"]
    assert "want to die" not in filed[0]["content_snippet"]


# --- what is known about a chat -----------------------------------------------


def test_a_chat_with_several_open_reports_waits_for_all():
    one, two, other = (undecided.ChatStatus("c") for _ in range(3))
    one.open()
    two.open()
    assert other.is_open_elsewhere() and one.is_open_elsewhere()
    one.close()
    assert other.is_open_elsewhere() and not two.is_open_elsewhere()
    two.close()
    assert not other.is_open_elsewhere() and not other.is_held()


def test_more_open_reports_than_places_are_not_forgotten():
    many = [undecided.ChatStatus("c") for _ in range(undecided._SLOTS + 2)]
    for one in many:
        one.open()
    assert undecided.ChatStatus("c").is_open_elsewhere()


def test_closing_one_report_never_hides_another():
    many = [undecided.ChatStatus("c") for _ in range(undecided._SLOTS + 2)]
    for one in many:
        one.open()
    for one in many[:-1]:
        one.close()
    assert undecided.ChatStatus("c").is_open_elsewhere()


def test_a_chat_goes_on_after_midnight():
    """/api/chat/send starts a new chat each day, in the middle of an American evening."""
    before = undecided.ChatStatus("day 1", "day 0")
    after = undecided.ChatStatus("day 2", "day 1")
    before.open()
    assert after.is_open_elsewhere() and not before.is_open_elsewhere()
    before.hold()
    assert after.is_held() and not after.is_open_elsewhere()


def test_another_chat_does_not_wait():
    undecided.ChatStatus("c").open()
    undecided.ChatStatus("c").hold()
    assert not undecided.ChatStatus("d").is_open_elsewhere()
    assert not undecided.ChatStatus("d").is_held()
    assert not undecided.ChatStatus(None).is_held()


def test_a_broken_store_leaves_what_this_process_knows(monkeypatch):
    monkeypatch.setattr(
        undecided.shared_state, "widest_store", MagicMock(side_effect=OSError("gone"))
    )
    undecided.ChatStatus("c").open()
    undecided.ChatStatus("d").hold()
    assert undecided.ChatStatus("c").is_open_elsewhere()
    assert undecided.ChatStatus("d").is_held()


@pytest.fixture
def silent_redis(monkeypatch):
    """Redis is on and stops answering, which the cache reports as False or None."""
    client = MagicMock()
    for name in ("get", "set", "setex", "delete"):
        getattr(client, name).side_effect = redis.ConnectionError("gone")
    cache = RedisCache(enabled=False)
    cache.enabled, cache._client = True, client
    cache._stats = dict.fromkeys(("hits", "misses", "sets", "deletes", "errors"), 0)
    monkeypatch.setattr(undecided.shared_state, "widest_store", lambda: cache)


@pytest.mark.parametrize("same_process", [True, False])
def test_the_workers_still_share_when_redis_stops_answering(
    silent_redis, monkeypatch, tmp_path, same_process
):
    shared = undecided.shared_state.SharedState(str(tmp_path / "shared.db"))
    monkeypatch.setattr(undecided.shared_state, "get_shared_state", lambda: shared)
    undecided.ChatStatus("c").open()
    undecided.ChatStatus("d").hold()
    if not same_process:
        monkeypatch.setattr(
            undecided.shared_state,
            "process_state",
            undecided.shared_state.ProcessState(),
        )
    assert undecided.ChatStatus("c").is_open_elsewhere()
    assert undecided.ChatStatus("d").is_held()


def test_the_database_knows_a_withheld_chat_when_the_workers_cannot_share(
    contact, filed, monkeypatch
):
    monkeypatch.setattr(chat_recorder, "is_withheld", lambda key: key == "c")
    for key in ("c", "d"):
        report = TurnReport(
            "p1", "my coach hits me", source="t", contact=contact, chat_key=key
        )
        report.settle(BY_A_COACH)
        assert report.withheld is (key == "c")
    assert len(filed) == 1


async def test_harm_at_home_is_not_announced_as_open():
    """There is nothing left to ask, so the child hears at once that it stays here."""
    heard = []
    verdict = await classify_disclosure(
        "my dad hits me", _answers(), on_harm=heard.append
    )
    assert verdict.caregiver and heard == []


@pytest.fixture
def slow_store(monkeypatch):
    """Redis hangs: every answer takes long, and then it is the one for "failed"."""
    monkeypatch.setattr(undecided, "_SLOW_S", 0.02)
    now = [1000.0]

    class Slow:
        asked = 0

        def _answer(self, *_args, **_kwargs):
            self.asked += 1
            now[0] += 5.0
            return None

        get = set = set_if_absent = delete = _answer

    store = Slow()
    store.now = now
    monkeypatch.setattr(undecided, "_clock", lambda: now[0])
    monkeypatch.setattr(undecided.shared_state, "widest_store", lambda: store)
    return store


def test_a_store_that_hangs_is_asked_once(slow_store, contact, filed):
    """``settle`` runs on the event loop, so every child of this worker waits with it."""
    for number in range(3):
        report = TurnReport("p1", "help me", source="t", chat_key=f"hangs-{number}")
        report.settle(Verdict())
    assert slow_store.asked == 1


def test_a_store_that_hung_is_tried_again_later(slow_store):
    undecided.ChatStatus("c").is_held()
    slow_store.now[0] += undecided._LEAVE_OUT_S + 1
    undecided.ChatStatus("c").is_held()
    assert slow_store.asked == 2


def test_marks_are_kept_while_a_store_hangs(slow_store):
    one = undecided.ChatStatus("hanging")
    one.open()
    assert undecided.ChatStatus("hanging").is_open_elsewhere()
    one.close()
    assert not undecided.ChatStatus("hanging").is_open_elsewhere()
    one.hold()
    assert undecided.ChatStatus("hanging").is_held()
