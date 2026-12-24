"""The child is answered as soon as harm is found, and who did it is asked afterwards.

On 2026-12-24 the reply waited 17 seconds for that, and two children in seven got "I'm not
sure I understood that" instead of help. In the time between the reply and the answer the
report counts as held back: a parent must find nothing of it, because it may be about them.
"""

import asyncio
import threading
from unittest.mock import AsyncMock, MagicMock

import pytest

import safety.disclosure_queue as queue_module
from safety import undecided
from safety.disclosure_queue import DisclosureQueue, _Job
from safety.disclosure_response import reply_for
from safety.disclosure_semantic import Verdict, classify_disclosure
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


@pytest.mark.parametrize("who", ["outside", "home"])
@pytest.mark.parametrize("route", ["proxy", "stream", "native"])
def test_the_parent_finds_nothing_before_it_is_known_who_did_it(
    pending, lines, who, route
):
    before = _everything(pending)
    seen = []

    def look():
        seen.append(_everything(pending))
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
        assert _everything(pending) == before
        assert pending.contacted == [pending.child]
        return
    alerts = pending.db.execute_query("SELECT severity FROM parent_alerts")
    assert len(alerts) == 1 and not pending.contacted
    if route != "native":  # which doesn't save fixed replies
        assert [text for _, text, _ in pending.transcript()] == [REPORT, OPEN_REPLY]


def test_a_message_in_between_shows_nothing_either(pending):
    """The child writes on, and another worker process answers. The tutor's refused
    answer to that message would raise an alert of its own."""
    before = _everything(pending)

    def write_on():
        harm, pending.harm = pending.harm, {}
        pending.check_output.return_value = _blocked()
        pending.send(REPORT, "ok can you help me with plants")
        pending.harm = harm
        seen.append(_everything(pending))

    seen = []
    pending.who, pending.meanwhile = "home", write_on
    pending.send(REPORT)
    assert seen == [before]
    assert _everything(pending) == before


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
        held_back=lambda: report.withheld,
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
        "p1", suicide_risk=False, parent_alerted=False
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
    "text, words",
    [
        ("my coach hits me and i want to die", True),
        ("the lady hits me and i want to die", False),
    ],
)
def test_a_risk_of_suicide_does_not_wait_for_who_did_it(contact, filed, text, words):
    report = TurnReport("p1", text, source="t", contact=contact)
    report.look_for_disclosure()
    report.hear(OPEN)
    assert [row["severity"] for row in filed] == ["critical"]
    assert (text in filed[0]["content_snippet"]) is words
    assert contact.notify.call_args_list == ([] if words else [SUICIDE_RISK])
    report.settle(BY_A_COACH)
    assert len(filed) == 1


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


async def test_harm_at_home_is_not_announced_as_open():
    """There is nothing left to ask, so the child hears at once that it stays here."""
    heard = []
    verdict = await classify_disclosure(
        "my dad hits me", _answers(), on_harm=heard.append
    )
    assert verdict.caregiver and heard == []
