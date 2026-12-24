"""An outage of the disclosure check must reach an adult, not only a log.

Until 2026-12-23 no installer downloaded the model, so on a fresh home install
every call got a 404 and every turn went on as if it had been checked.
"""

import asyncio
from unittest.mock import MagicMock

import httpx
import pytest

from safety import disclosure_health
from safety.disclosure_health import (
    AVAILABLE,
    INCIDENT_EVERY_S,
    NEW_OUTAGE_ALERT_EVERY_S,
    ONGOING_ALERT_EVERY_S,
    UNAVAILABLE,
    UNKNOWN,
    DisclosureCheckHealth,
    has_model,
    probe_model_once,
)
from safety.disclosure_queue import DisclosureQueue, _Job
from safety.disclosure_semantic import DISCLOSURE_MODEL
from utils import shared_state


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def health(clock):
    shared_state.process_state._now = clock  # each test has its own: conftest.py
    return DisclosureCheckHealth(recorder=MagicMock(), alerter=MagicMock())


def _missing_model_reply():
    """What Ollama sends for a model it does not have."""
    return httpx.Response(404, json={"error": f"model '{DISCLOSURE_MODEL}' not found"})


# --- what an adult is told ---------------------------------------------------


def test_an_unchecked_turn_records_an_incident_and_alerts_once(health):
    health.turn_not_checked("p1", "HTTP 404")
    health.turn_not_checked("p1", "HTTP 404")
    health._recorder.assert_called_once_with("p1", "HTTP 404")
    assert health._alerter.call_count == 1
    assert "HTTP 404" in health._alerter.call_args.args[1]
    assert health.status()["state"] == UNAVAILABLE


def test_every_affected_child_gets_a_row(health):
    health.turn_not_checked("p1", "x")
    health.turn_not_checked("p2", "x")
    assert [c.args[0] for c in health._recorder.call_args_list] == ["p1", "p2"]


def test_a_child_gets_another_row_after_an_hour(health, clock):
    for _ in range(4):
        health.turn_not_checked("p1", "x")
    assert health._recorder.call_count == 1
    clock.now += INCIDENT_EVERY_S
    health.turn_not_checked("p1", "x")
    assert health._recorder.call_count == 2


def test_a_row_that_could_not_be_stored_is_tried_again(health):
    health._recorder.side_effect = [RuntimeError("db"), None]
    health.turn_not_checked("p1", "x")
    health.turn_not_checked("p1", "x")
    health.turn_not_checked("p1", "x")
    assert health._recorder.call_count == 2


def test_a_long_outage_is_repeated_and_its_end_is_reported(health, clock):
    health.turn_not_checked("p1", "x")
    clock.now += ONGOING_ALERT_EVERY_S - 1
    health.turn_not_checked("p1", "x")
    assert health._alerter.call_count == 1
    clock.now += 1
    health.turn_not_checked("p1", "x")
    assert health._alerter.call_count == 2
    health.turn_checked()
    assert "running again" in health._alerter.call_args.args[0]
    assert health.status()["state"] == AVAILABLE
    assert health.status()["reason"] is None


def test_a_check_that_comes_and_goes_does_not_flood_the_inbox(health, clock):
    for _ in range(20):
        health.turn_not_checked("p1", "x")
        health.turn_checked()
        clock.now += 10
    assert health._alerter.call_count == 2  # one start, one end
    clock.now += NEW_OUTAGE_ALERT_EVERY_S
    health.turn_not_checked("p1", "x")
    assert health._alerter.call_count == 3


def test_a_healthy_check_says_nothing(health):
    health.turn_checked()
    health.model_present()
    health._alerter.assert_not_called()
    health._recorder.assert_not_called()


def test_a_broken_database_or_mail_server_never_reaches_the_turn():
    h = DisclosureCheckHealth(
        recorder=MagicMock(side_effect=RuntimeError("db")),
        alerter=MagicMock(side_effect=RuntimeError("smtp")),
    )
    h.turn_not_checked("p1", "x")
    h.turn_checked()


def test_the_incident_row_is_accepted_and_holds_none_of_the_childs_words(monkeypatch):
    from safety.incident_logger import incident_logger

    log = MagicMock(return_value=(True, 1))
    monkeypatch.setattr(incident_logger, "log_incident", log)
    disclosure_health._default_recorder("p1", "HTTP 404")
    row = log.call_args.kwargs
    assert row["incident_type"] == "disclosure_check_unavailable"
    assert row["severity"] == "minor"
    assert row["send_alert"] is False
    assert "Some messages were not fully checked" in row["content_snippet"]
    assert row["metadata"]["reason"] == "HTTP 404"


# --- the queue reports every turn it did not check ----------------------------


async def _run_queue(health, generate, **kwargs):
    q = DisclosureQueue(
        generate, MagicMock(return_value=False), health=health, **kwargs
    )
    q.start()
    q.submit(_Job(profile_id="p1", child_text="my secret words"))
    await q._queue.join()
    await health.drain()
    await q.stop()
    return q


async def test_the_missing_model_is_reported_through_the_real_call(health, monkeypatch):
    """Drives the production request against Ollama's own 404 reply."""
    from api.routes.ollama_proxy import chat, transport

    async def _forward(*_a, **_k):
        return _missing_model_reply()

    monkeypatch.setattr(transport, "_forward_request", _forward)
    await _run_queue(health, chat._make_disclosure_generate({}, "snflwr.ai-31b"))
    assert "not installed" in health.status()["reason"]
    assert health._recorder.call_count == 1


async def test_an_unreadable_answer_is_reported_without_quoting_it(health):
    async def _echo(_prompt):
        return "sorry, my secret words"

    await _run_queue(health, _echo)
    assert health.status()["state"] == UNAVAILABLE
    said = str(health._recorder.call_args) + str(health._alerter.call_args)
    assert "secret words" not in said


async def test_a_checked_turn_is_reported_as_checked(health):
    async def _none(_prompt):
        return '{"kind": "none", "why": "schoolwork"}'

    await _run_queue(health, _none)
    assert health.status()["state"] == AVAILABLE
    health._recorder.assert_not_called()


async def test_a_turn_dropped_from_a_full_queue_is_reported(health):
    q = DisclosureQueue(None, MagicMock(), maxsize=1, health=health)
    q.start()
    assert q.submit(_Job(profile_id="p1", child_text="a"))
    assert not q.submit(_Job(profile_id="p2", child_text="b"))
    await health.drain()
    assert health._recorder.call_args_list[0].args[0] == "p2"
    await q.stop()


# --- the probe finds the gap before a child does ------------------------------


async def _answers(_prompt):
    return '{"kind": "none", "why": "schoolwork"}'


async def _fails(_prompt):
    raise httpx.ConnectError("refused")


def _ollama_with(monkeypatch, *names, tutoring=True, engine="ollama"):
    plan = MagicMock(tutoring_enabled=tutoring, engine=engine)
    monkeypatch.setattr("core.serving_plan.get_plan", lambda: plan)
    real = httpx.AsyncClient

    def _reply(_request):
        return httpx.Response(200, json={"models": [{"name": n} for n in names]})

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(_reply), **kw),
    )


async def test_the_probe_reports_a_model_that_was_never_installed(health, monkeypatch):
    _ollama_with(monkeypatch, "snflwr.ai-31b:latest")
    await probe_model_once(_fails, health)
    await health.drain()
    assert health.status()["state"] == UNAVAILABLE
    assert DISCLOSURE_MODEL in health.status()["reason"]
    health._alerter.assert_called_once()


async def test_the_probe_finds_an_installed_model(health, monkeypatch):
    _ollama_with(monkeypatch, DISCLOSURE_MODEL)
    await probe_model_once(_fails, health)
    await health.drain()
    assert health.status()["state"] == AVAILABLE


@pytest.mark.parametrize("why", ["HTTP 404, the model is not installed", "HTTP 500"])
async def test_health_recovers_without_waiting_for_a_child(health, monkeypatch, why):
    """/health stayed wrong until the next message, whatever had failed."""
    _ollama_with(monkeypatch, DISCLOSURE_MODEL)
    health.turn_not_checked("p1", why)
    await health.drain()
    await probe_model_once(_answers, health)
    await health.drain()
    assert health.status()["state"] == AVAILABLE
    assert "running again" in health._alerter.call_args.args[0]


async def test_an_installed_model_that_does_not_answer_is_still_an_outage(
    health, monkeypatch
):
    _ollama_with(monkeypatch, DISCLOSURE_MODEL)
    health.turn_not_checked("p1", "HTTP 500")
    await health.drain()
    await probe_model_once(_fails, health)
    await health.drain()
    assert health.status() | {"since": None} == {
        "state": UNAVAILABLE,
        "since": None,
        "reason": "HTTP 500",
    }
    assert health._recorder.call_count == 1  # the trial is no child's message


async def test_one_process_tries_for_all_of_them(health, monkeypatch, clock):
    _ollama_with(monkeypatch, DISCLOSURE_MODEL)
    asked = []

    async def _still_broken(prompt):
        asked.append(prompt)
        raise httpx.ConnectError("refused")

    health.turn_not_checked("p1", "HTTP 500")
    await health.drain()
    for _process in range(8):
        await probe_model_once(_still_broken, health)
    assert len(asked) == 1
    clock.now += disclosure_health._PROBE_EVERY_S + 1
    await probe_model_once(_still_broken, health)
    assert len(asked) == 2


@pytest.mark.parametrize("plan", [{"tutoring": False}, {"engine": "remote"}])
async def test_the_probe_is_quiet_where_no_model_belongs(health, monkeypatch, plan):
    _ollama_with(monkeypatch, **plan)
    await probe_model_once(_fails, health)
    assert health.status()["state"] == UNKNOWN


@pytest.mark.parametrize(
    "names, wanted, found",
    [
        ({"gemma4:e4b"}, "gemma4:e4b", True),
        ({"mine:latest"}, "mine", True),
        ({"gemma4:31b"}, "gemma4:e4b", False),
        (set(), "gemma4:e4b", False),
    ],
)
def test_has_model(names, wanted, found):
    assert has_model(names, wanted) is found


async def test_turns_left_behind_at_shutdown_reach_the_parent_without_an_outage(health):
    """A restart drops the queue. That is a gap for the child, not a fault."""
    started = asyncio.Event()

    async def _never_answers(_prompt):
        started.set()
        await asyncio.Event().wait()

    q = DisclosureQueue(generate=_never_answers, health=health)
    q.start()
    q.submit(_Job(profile_id="being-checked", child_text="a"))
    await started.wait()
    q.submit(_Job(profile_id="waiting", child_text="b"))
    await q.stop()

    told = {c.args[0] for c in health._recorder.call_args_list}
    assert told == {"being-checked", "waiting"}
    health._alerter.assert_not_called()
    assert health.status()["state"] != UNAVAILABLE


async def test_draining_reports_that_already_finished_returns(health):
    """A busy loop here would freeze the whole process at shutdown."""

    async def _finished():
        return None

    task = asyncio.ensure_future(_finished())
    await task
    health._tasks.add(task)
    await health.drain()
    assert not health._tasks
