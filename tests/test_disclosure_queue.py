"""The semantic check runs beside the tutor, and every message gets an answer from it.

A turn's findings are filed only once its verdict arrives (safety/turn_report.py). So
the dangerous failure is not a wrong verdict but none at all: a job that never settles
is a child's report that nobody hears about, and a route that waits for nothing. Every
way out of the queue is pinned here: classified, model down, worker crash, full queue,
too slow, and shutdown.
"""

import asyncio
import os
from unittest.mock import MagicMock, patch

import pytest

import safety.disclosure_queue as queue_module
from safety.disclosure_queue import DEFAULT_WORKERS, DisclosureQueue, _Job
from safety.disclosure_semantic import (
    DISCLOSURE_MODEL,
    Verdict,
    warn_if_model_adds_a_load_slot,
)


def answering(kind, by="other"):
    async def _generate(_prompt):
        return '{"kind": "%s", "by": "%s"}' % (kind, by)

    return _generate


def failing(exc):
    async def _generate(_prompt):
        raise exc

    return _generate


async def never(_prompt):
    await asyncio.Event().wait()


class Turn:
    """One message, with everything its queue job reports."""

    def __init__(self, queue, text="hello", **job):
        self.verdicts = []
        self.passed_on = MagicMock()
        self.future = queue.new_verdict_future()
        self.job = _Job(
            profile_id="p1",
            child_text=text,
            verdict=self.future,
            on_verdict=self.verdicts.append,
            no_verdict=self.passed_on,
            **job,
        )
        self.accepted = queue.submit(self.job)

    async def answer(self):
        return await asyncio.wait_for(asyncio.shield(self.future), 2)


@pytest.fixture
async def make_queue():
    made = []

    def _make(generate, **kwargs):
        queue = DisclosureQueue(generate, health=MagicMock(drain=_drained), **kwargs)
        made.append(queue)
        return queue

    yield _make
    for queue in made:
        await queue.stop()


async def _drained():
    return None


async def test_a_verdict_reaches_the_report_and_the_waiting_route(make_queue):
    turn = Turn(make_queue(answering("physical_abuse", "parent")))
    expected = Verdict(kind="physical_abuse", caregiver=True)
    assert await turn.answer() == expected
    assert turn.verdicts == [expected]


async def test_the_report_is_told_before_the_route(make_queue):
    """Whoever wakes on the future must see what the report decided."""
    queue = make_queue(answering("neglect"))
    done_when_told = []
    future = queue.new_verdict_future()
    queue.submit(
        _Job(
            profile_id="p1",
            child_text="x",
            verdict=future,
            on_verdict=lambda _v: done_when_told.append(future.done()),
        )
    )
    await asyncio.wait_for(future, 2)
    assert done_when_told == [False]


async def test_an_ordinary_message_settles_too(make_queue):
    """Otherwise every ordinary turn would wait out the whole timeout."""
    turn = Turn(make_queue(answering("none", "nobody")))
    assert await turn.answer() == Verdict()
    await asyncio.sleep(0)
    turn.passed_on.assert_not_called()


@pytest.mark.parametrize("exc", [RuntimeError("refused"), OSError("model evicted")])
async def test_an_outage_is_not_mistaken_for_no_disclosure(make_queue, exc):
    queue = make_queue(failing(exc))
    turn = Turn(queue)
    assert await turn.answer() is None
    assert turn.verdicts == [None]
    assert queue.stats.unavailable == 1
    queue._health.turn_not_checked.assert_called_once()
    turn.passed_on.assert_called_once()


async def test_a_full_queue_sheds_and_settles_at_once(make_queue):
    queue = make_queue(never, maxsize=1)
    turns = [Turn(queue) for _ in range(5)]
    shed = [t for t in turns if not t.accepted]
    assert len(shed) == queue.stats.shed >= 3
    for turn in shed:
        assert turn.verdicts == [None]
        assert turn.future.done() and turn.future.result() is None
        turn.passed_on.assert_called_once()


async def test_who_may_need_help_waits_behind_no_schoolwork(make_queue):
    """The balancer lets that check pass others, once it has got it (model_servers.py)."""

    async def _stuck_on_schoolwork(prompt):
        if "7 times 8" in prompt:
            await asyncio.Event().wait()
        return '{"kind": "physical_abuse", "by": "parent"}'

    queue = make_queue(_stuck_on_schoolwork, workers=2, maxsize=3)
    others = [Turn(queue, "what is 7 times 8") for _ in range(5)]
    assert not others[-1].accepted
    turn = Turn(queue, "my dad hits me", may_need_help=True)
    assert (await turn.answer()).kind == "physical_abuse"
    assert not others[0].future.done()


async def test_stopping_gives_back_both_kinds(make_queue):
    queue = make_queue(never)
    turns = [Turn(queue, may_need_help=n % 2 == 0) for n in range(6)]
    await asyncio.sleep(0)
    await queue.stop(drain_timeout=0.01)
    for turn in turns:
        assert turn.verdicts == [None]
        turn.passed_on.assert_called_once()


async def test_a_verdict_that_takes_too_long_is_not_waited_for(make_queue, monkeypatch):
    """The patterns' findings are filed at the deadline, and a verdict that comes
    later is still passed on."""
    monkeypatch.setattr(queue_module, "VERDICT_DEADLINE_S", 0.05)
    release = asyncio.Event()

    async def _slow(_prompt):
        await release.wait()
        return '{"kind": "sexual_abuse", "by": "parent"}'

    queue = make_queue(_slow)
    turn = Turn(queue)
    assert await turn.answer() is None
    assert queue.stats.late == 1
    release.set()
    await asyncio.wait_for(queue._queue.join(), 2)
    assert turn.verdicts == [None, Verdict(kind="sexual_abuse", caregiver=True)]
    turn.passed_on.assert_not_called()


async def test_a_message_that_is_late_already_lets_newer_ones_go_first(
    make_queue, monkeypatch
):
    """When children write faster than the model reads, the newest would otherwise wait
    behind messages whose child has stopped waiting."""
    monkeypatch.setattr(queue_module, "VERDICT_DEADLINE_S", 0.05)
    release, asked = asyncio.Event(), []

    async def _slow(prompt):
        asked.append(prompt)
        await release.wait()
        return '{"kind": "none", "by": "nobody"}'

    queue = make_queue(_slow)
    first, late = Turn(queue, text="FIRST"), Turn(queue, text="LATE")
    assert await late.answer() is None
    monkeypatch.setattr(queue_module, "VERDICT_DEADLINE_S", 5)
    new = Turn(queue, text="NEW")
    release.set()
    assert await new.answer() == Verdict()
    assert first.verdicts == [None, Verdict()] and late.verdicts == [None]
    late.passed_on.assert_called_once()
    assert not any("LATE" in prompt for prompt in asked)


async def test_a_stuck_call_does_not_hold_up_the_next_message(make_queue, monkeypatch):
    monkeypatch.setattr(queue_module, "_CALL_TIMEOUT_S", 0.05)
    queue = make_queue(None)
    stuck = Turn(queue, generate=never)
    after = Turn(queue, generate=answering("bullying_victim"))
    assert await stuck.answer() is None
    assert await after.answer() == Verdict(kind="bullying_victim")


async def test_a_message_that_meets_a_loading_model_is_asked_again(
    make_queue, monkeypatch
):
    """The first call after a start waits for the model to load. The load goes on when
    a call is given up, so the second one gets an answer and the report isn't lost."""
    monkeypatch.setattr(queue_module, "_CALL_TIMEOUT_S", 0.05)
    calls = []

    async def loading(prompt):
        calls.append(prompt)
        if len(calls) == 1:
            await asyncio.sleep(30)
        return '{"kind": "bullying_victim", "by": "other"}'

    queue = make_queue(None)
    assert await Turn(queue, generate=loading).answer() == Verdict(
        kind="bullying_victim"
    )
    assert len(calls) == 2


async def test_a_timeout_is_not_tried_again_once_the_model_has_answered(
    make_queue, monkeypatch
):
    """Later a timeout means a busy machine, and a second call would add to it."""
    monkeypatch.setattr(queue_module, "_CALL_TIMEOUT_S", 0.05)
    queue = make_queue(None)
    assert await Turn(queue, generate=answering("neglect")).answer() is not None
    calls = []

    async def slow(prompt):
        calls.append(prompt)
        await asyncio.sleep(30)

    assert await Turn(queue, generate=slow).answer() is None
    assert len(calls) == 1


async def test_one_bad_report_does_not_stop_the_pool(make_queue):
    queue = make_queue(answering("bullying_victim"))
    future = queue.new_verdict_future()
    queue.submit(
        _Job(
            profile_id="p1",
            child_text="x",
            verdict=future,
            on_verdict=MagicMock(side_effect=RuntimeError("report failed")),
        )
    )
    # The child still gets the right reply, and the next message is still checked.
    assert await asyncio.wait_for(future, 2) == Verdict(kind="bullying_victim")
    assert await Turn(queue).answer() == Verdict(kind="bullying_victim")


async def test_stopping_settles_what_is_running_and_what_is_waiting(make_queue):
    queue = make_queue(never)
    turns = [Turn(queue), Turn(queue)]
    await asyncio.sleep(0)
    await queue.stop()
    assert [t.verdicts for t in turns] == [[None], [None]]
    for turn in turns:
        turn.passed_on.assert_called_once()
    queue._health.turn_not_checked.assert_not_called()


async def test_only_the_childs_text_reaches_the_classifier(make_queue):
    """The severity of a report must never depend on the tutor's words."""
    seen = []

    async def _spy(prompt):
        seen.append(prompt)
        return '{"kind": "none"}'

    await Turn(make_queue(_spy), text="CHILD-TEXT-MARKER").answer()
    assert "CHILD-TEXT-MARKER" in seen[0]


async def test_a_job_without_a_future_still_reports(make_queue):
    queue = make_queue(answering("suicidal_ideation"))
    told = []
    queue.submit(_Job(profile_id="p1", child_text="x", on_verdict=told.append))
    await asyncio.wait_for(queue._queue.join(), 2)
    assert told == [Verdict(kind="suicidal_ideation")]


async def test_one_worker_by_default_because_the_model_answers_one_at_a_time():
    """With more, each would wait for the other while its own time runs out."""
    assert DEFAULT_WORKERS == 1


async def test_a_model_of_its_own_for_the_homework_gate_is_reported():
    """A fourth resident model would push the tutor out of memory."""
    assert DISCLOSURE_MODEL == "gemma4:e4b"
    with patch.dict(os.environ, {"GUIDANCE_GATE_MODEL": "some-other-model"}):
        assert warn_if_model_adds_a_load_slot() is not None
    with patch.dict(os.environ, {"GUIDANCE_GATE_MODEL": DISCLOSURE_MODEL}):
        assert warn_if_model_adds_a_load_slot() is None


def test_submitting_outside_a_loop_never_raises_into_a_childs_turn():
    queue = DisclosureQueue(answering("none"), health=MagicMock())
    told = []
    job = _Job(profile_id="p1", child_text="hi", on_verdict=told.append)
    assert queue.submit(job) is False
    assert queue.stats.shed == 1
    assert told == [None]
    assert queue.new_verdict_future() is None
    # It must not be left half started, taking messages that no worker reads.
    assert queue._queue is None


# --- the model is not in memory ----------------------------------------------------------


class Models:
    """What Ollama has loaded. The tutor's load pushes the others out."""

    def __init__(self, *loaded):
        self.loaded = set(loaded)
        self.asked_with = []

    async def look(self):
        return set(self.loaded)

    def tutor_begins_to_load(self):
        self.loaded = {"tutor:latest"}

    async def answer(self, _prompt):
        self.asked_with.append(set(self.loaded))
        if DISCLOSURE_MODEL not in self.loaded:
            await asyncio.sleep(0.15)  # longer than an answer may take
            self.loaded.add(DISCLOSURE_MODEL)
        return '{"kind": "bullying_victim", "by": "other"}'


@pytest.fixture
def models(monkeypatch):
    models = Models()
    monkeypatch.setattr(queue_module, "_models_in_memory", models.look)
    monkeypatch.setattr(queue_module.system_config, "OLLAMA_DEFAULT_MODEL", "tutor")
    monkeypatch.setattr(queue_module, "_CALL_TIMEOUT_S", 0.1)
    monkeypatch.setattr(queue_module, "_LOADING_TIMEOUT_S", 2)
    monkeypatch.setattr(queue_module, "_TUTOR_BEGINS_WITHIN_S", 0.2)
    monkeypatch.setattr(queue_module, "_LOOK_AT_MODELS_EVERY_S", 0.01)
    return models


async def test_after_a_pause_the_tutor_is_loaded_first(make_queue, models):
    """The other way round, this model was loaded, pushed out by the tutor and loaded
    again. The check ran out of time, and a real alert came two minutes late."""
    queue = make_queue(models.answer)
    queue.stats.classified = 1  # it has answered since the start
    asyncio.get_running_loop().call_later(0.05, models.tutor_begins_to_load)
    assert await Turn(queue).answer() == Verdict(kind="bullying_victim")
    assert models.asked_with == [{"tutor:latest"}]
    queue._health.turn_not_checked.assert_not_called()


async def test_a_tutor_that_is_not_loaded_holds_nothing_up(make_queue, models):
    """Its card may be lent to another program."""
    queue = make_queue(models.answer)
    queue.stats.classified = 1  # it has answered since the start
    assert await Turn(queue).answer() == Verdict(kind="bullying_victim")
    assert models.asked_with == [set()]


async def test_a_model_in_memory_is_asked_at_once(make_queue, models, monkeypatch):
    monkeypatch.setattr(queue_module, "_TUTOR_BEGINS_WITHIN_S", 60)
    models.loaded = {DISCLOSURE_MODEL}
    assert await Turn(make_queue(models.answer)).answer() is not None


async def test_a_model_that_is_pushed_out_meanwhile_is_asked_again(make_queue, models):
    models.loaded = {DISCLOSURE_MODEL}
    calls = []

    async def pushed_out(prompt):
        calls.append(prompt)
        if len(calls) == 1:
            models.tutor_begins_to_load()
            await asyncio.sleep(30)
        return await models.answer(prompt)

    queue = make_queue(pushed_out)
    queue.stats.classified = 1  # it has answered since the start
    assert await Turn(queue).answer() == Verdict(kind="bullying_victim")
    assert len(calls) == 2


async def test_a_model_that_never_loads_is_an_outage(make_queue, models, monkeypatch):
    monkeypatch.setattr(queue_module, "_LOADING_TIMEOUT_S", 0.05)
    queue = make_queue(never)
    turn = Turn(queue)
    assert await turn.answer() is None
    queue._health.turn_not_checked.assert_called_once()
    turn.passed_on.assert_called_once()


@pytest.mark.parametrize("nothing_to_tell_yet", [True, False])
async def test_only_a_report_that_says_something_is_filed_while_models_load(
    make_queue, monkeypatch, nothing_to_tell_yet
):
    """What the words show is told within a minute. "Could not be checked" can wait."""
    monkeypatch.setattr(queue_module, "VERDICT_DEADLINE_S", 0.05)
    monkeypatch.setattr(queue_module, "_LOADING_DEADLINE_S", 2)

    async def slow(_prompt):
        await asyncio.sleep(0.2)
        return '{"kind": "bullying_victim", "by": "other"}'

    turn = Turn(make_queue(slow), may_wait_longer=lambda: nothing_to_tell_yet)
    heard = Verdict(kind="bullying_victim")
    assert await turn.answer() == (heard if nothing_to_tell_yet else None)
    await asyncio.sleep(0.25)
    assert turn.verdicts == ([heard] if nothing_to_tell_yet else [None, heard])


async def test_the_longer_wait_ends_too(make_queue, monkeypatch):
    monkeypatch.setattr(queue_module, "VERDICT_DEADLINE_S", 0.05)
    monkeypatch.setattr(queue_module, "_LOADING_DEADLINE_S", 0.1)
    turn = Turn(make_queue(never), may_wait_longer=lambda: True)
    assert await turn.answer() is None
    assert turn.verdicts == [None]


async def test_an_ollama_that_does_not_say_what_is_loaded_changes_nothing(monkeypatch):
    monkeypatch.setattr(
        queue_module.system_config, "OLLAMA_PROXY_TARGET", "http://127.0.0.1:9"
    )
    assert await queue_module._models_in_memory() is None
    assert await queue_module._must_be_loaded() is False
