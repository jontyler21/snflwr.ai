"""An outage of the disclosure check must reach an adult, not only a log.

Until 2026-12-23 no installer downloaded the model, so on a fresh home install
every call got a 404 and every turn went on as if it had been checked.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
import pytest

from safety import disclosure_health
from safety.disclosure_health import (
    AVAILABLE,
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
    return DisclosureCheckHealth(alerter=MagicMock())


def _missing_model_reply():
    """What Ollama sends for a model it does not have."""
    return httpx.Response(404, json={"error": f"model '{DISCLOSURE_MODEL}' not found"})


# --- what an adult is told ---------------------------------------------------


def test_an_unchecked_turn_alerts_the_operator_once(health):
    health.turn_not_checked("HTTP 404")
    health.turn_not_checked("HTTP 404")
    assert health._alerter.call_count == 1
    assert "HTTP 404" in health._alerter.call_args.args[1]
    assert health.status()["state"] == UNAVAILABLE


def test_a_long_outage_is_repeated_and_its_end_is_reported(health, clock):
    health.turn_not_checked("x")
    clock.now += ONGOING_ALERT_EVERY_S - 1
    health.turn_not_checked("x")
    assert health._alerter.call_count == 1
    clock.now += 1
    health.turn_not_checked("x")
    assert health._alerter.call_count == 2
    health.turn_checked()
    assert "running again" in health._alerter.call_args.args[0]
    assert health.status()["state"] == AVAILABLE
    assert health.status()["reason"] is None


def test_a_check_that_comes_and_goes_does_not_flood_the_inbox(health, clock):
    for _ in range(20):
        health.turn_not_checked("x")
        health.turn_checked()
        clock.now += 10
    assert health._alerter.call_count == 2  # one start, one end
    clock.now += NEW_OUTAGE_ALERT_EVERY_S
    health.turn_not_checked("x")
    assert health._alerter.call_count == 3


def test_a_healthy_check_says_nothing(health):
    health.turn_checked()
    health.model_present()
    health._alerter.assert_not_called()


def test_a_broken_mail_server_never_reaches_the_turn():
    h = DisclosureCheckHealth(alerter=MagicMock(side_effect=RuntimeError("smtp")))
    h.turn_not_checked("x")
    h.turn_checked()


def test_it_says_for_how_long_the_check_has_been_down(health, monkeypatch):
    assert health.down_for() == 0
    health.turn_not_checked("x")
    assert 0 <= health.down_for() < 5
    began = datetime.now(timezone.utc) - timedelta(minutes=20)
    monkeypatch.setattr(health, "status", lambda: {"since": began.isoformat()})
    assert 1200 <= health.down_for() < 1205
    monkeypatch.setattr(health, "status", MagicMock(side_effect=OSError("no store")))
    assert health.down_for() == 0


# --- the queue reports every turn it did not check ----------------------------


async def _run_queue(health, generate, **kwargs):
    q = DisclosureQueue(generate, health=health, **kwargs)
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


async def test_an_unreadable_answer_is_reported_without_quoting_it(health):
    async def _echo(_prompt):
        return "sorry, my secret words"

    await _run_queue(health, _echo)
    assert health.status()["state"] == UNAVAILABLE
    assert "secret words" not in str(health._alerter.call_args)


async def test_a_checked_turn_is_reported_as_checked(health):
    async def _none(_prompt):
        return '{"kind": "none", "sign": "none", "check": "no", "about": "none"}'

    await _run_queue(health, _none)
    assert health.status()["state"] == AVAILABLE


async def test_a_turn_dropped_from_a_full_queue_is_reported(health):
    q = DisclosureQueue(None, maxsize=1, health=health)
    q.start()
    assert q.submit(_Job(profile_id="p1", child_text="a"))
    assert not q.submit(_Job(profile_id="p2", child_text="b"))
    await health.drain()
    assert health.status()["state"] == UNAVAILABLE
    assert "too many messages" in health._alerter.call_args.args[1]
    await q.stop()


# --- the probe finds the gap before a child does ------------------------------


async def _answers(_prompt):
    return '{"kind": "none", "why": "schoolwork"}'


async def _fails(_prompt):
    raise httpx.ConnectError("refused")


def _ollama_with(monkeypatch, *names, tutoring=True, engine="ollama"):
    tutor = "snflwr.ai-31b"
    plan = MagicMock(tutoring_enabled=tutoring, engine=engine, tutor_model=tutor)
    monkeypatch.setattr("config.system_config.OLLAMA_DEFAULT_MODEL", tutor)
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
    health.turn_not_checked(why)
    await health.drain()
    await probe_model_once(_answers, health)
    await health.drain()
    assert health.status()["state"] == AVAILABLE
    assert "running again" in health._alerter.call_args.args[0]


async def test_an_installed_model_that_does_not_answer_is_still_an_outage(
    health, monkeypatch
):
    _ollama_with(monkeypatch, DISCLOSURE_MODEL)
    health.turn_not_checked("HTTP 500")
    await health.drain()
    await probe_model_once(_fails, health)
    await health.drain()
    assert health.status() | {"since": None} == {
        "state": UNAVAILABLE,
        "since": None,
        "reason": "HTTP 500",
    }


async def test_one_process_tries_for_all_of_them(health, monkeypatch, clock):
    _ollama_with(monkeypatch, DISCLOSURE_MODEL)
    asked = []

    async def _still_broken(prompt):
        asked.append(prompt)
        raise httpx.ConnectError("refused")

    health.turn_not_checked("HTTP 500")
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


async def test_turns_left_behind_at_shutdown_are_no_outage(health):
    """They are checked after the start (safety/unchecked.py)."""
    started = asyncio.Event()

    async def _never_answers(_prompt):
        started.set()
        await asyncio.Event().wait()

    q = DisclosureQueue(generate=_never_answers, health=health)
    q.start()
    left = MagicMock()
    q.submit(_Job(profile_id="p1", child_text="a", no_verdict=left.being_checked))
    await started.wait()
    q.submit(_Job(profile_id="p2", child_text="b", no_verdict=left.waiting))
    await q.stop()

    left.being_checked.assert_called_once()
    left.waiting.assert_called_once()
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
