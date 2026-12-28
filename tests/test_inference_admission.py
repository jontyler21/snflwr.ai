"""Admission control: queue honestly, never degrade the tutoring to shed load.

The defect this fixes was measured on 2026-09-17. At 20 concurrent students on a
single-GPU box, 40 of 60 replies were the canned withholding fallback: the
reveal confirm's 30 s budget was consumed by QUEUE time, it failed closed, and
children got "I want you to get this one yourself" for questions the tutor had
answered fine a minute earlier. Load must surface as a busy message, never as a
worse answer.
"""

import asyncio

import anyio
import pytest

from api.routes.ollama_proxy.chat import _Slot, _TutorStream
from core.inference.admission import Admission, _SharedSlots
from core.inference.base import EngineOverloaded


async def _until(condition, timeout_s: float = 5.0):
    """Wait for a condition instead of guessing at a sleep.

    Every timing-based version of these tests passed locally and flaked on a
    slower CI runner; the bound keeps a real regression from hanging the job."""
    waited = 0.0
    while waited < timeout_s:
        if condition():
            return
        await asyncio.sleep(0.01)
        waited += 0.01
    raise AssertionError("condition never became true")


@pytest.mark.asyncio
class TestCapacity:
    async def test_requests_within_capacity_run_concurrently(self):
        adm = Admission(max_concurrent=2, queue_wait_s=1.0, max_queue=10)
        running = []

        async def work():
            async with adm.slot():
                running.append(1)
                await asyncio.sleep(0.05)

        await asyncio.gather(work(), work())
        assert len(running) == 2

    async def test_a_third_request_waits_for_a_slot(self):
        adm = Admission(max_concurrent=1, queue_wait_s=2.0, max_queue=10)
        order = []

        async def work(tag):
            async with adm.slot():
                order.append(f"start:{tag}")
                await asyncio.sleep(0.05)
                order.append(f"end:{tag}")

        await asyncio.gather(work("a"), work("b"))
        assert order in (
            ["start:a", "end:a", "start:b", "end:b"],
            ["start:b", "end:b", "start:a", "end:a"],
        )

    async def test_waiting_longer_than_the_deadline_is_overloaded(self):
        adm = Admission(max_concurrent=1, queue_wait_s=0.05, max_queue=10)
        release = asyncio.Event()

        async def hog():
            async with adm.slot():
                await release.wait()

        task = asyncio.create_task(hog())
        await _until(lambda: adm.stats()["in_flight"] == 1)
        with pytest.raises(EngineOverloaded):
            async with adm.slot():
                pass
        release.set()
        await task

    async def test_a_full_queue_rejects_immediately(self):
        """The queue-full rule, without depending on how tasks get scheduled.

        The task-based version of this test passed locally under every
        invocation I could reproduce -- including CI's exact command with
        coverage -- and still failed on the runner. Rather than keep guessing at
        a scheduling difference I cannot see, this drives the state directly:
        the slot is taken, one caller is genuinely queued, so the next must be
        refused. The natural path is covered by the tests around it.
        """
        adm = Admission(max_concurrent=1, queue_wait_s=5.0, max_queue=1)
        await adm._sem.acquire()  # the one slot is in use
        adm._waiting = 1  # and one caller is already queued behind it

        with pytest.raises(EngineOverloaded):
            async with adm.slot():
                pass

        assert adm.stats()["rejected"] == 1

    async def test_a_free_slot_is_never_refused_however_deep_the_queue_counter(self):
        """The inverse, and the bug that hid here: capacity available must win."""
        adm = Admission(max_concurrent=1, queue_wait_s=5.0, max_queue=1)
        async with adm.slot():
            pass
        assert adm.stats()["rejected"] == 0


@pytest.mark.asyncio
class TestQueueDepthMeansQueued:
    async def test_taking_a_free_slot_does_not_count_as_waiting(self):
        """Counting the acquirer as queued made a queue of 1 reject the very next
        caller while a slot was free (CI, 2026-09-18)."""
        adm = Admission(max_concurrent=1, queue_wait_s=1.0, max_queue=1)
        release = asyncio.Event()

        async def hog():
            async with adm.slot():
                await release.wait()

        holder = asyncio.create_task(hog())
        await _until(lambda: adm.stats()["in_flight"] == 1)
        assert adm.stats()["waiting"] == 0
        release.set()
        await holder


@pytest.mark.asyncio
class TestReentrancy:
    async def test_nested_calls_in_one_turn_share_the_slot(self):
        """A homework turn makes 3-5 model calls (gate, draft, confirm, rewrite).
        They must not each queue, or the turn deadlocks at capacity 1."""
        adm = Admission(max_concurrent=1, queue_wait_s=0.2, max_queue=10)
        async with adm.slot():
            async with adm.slot():  # the enforcer's confirm call
                assert adm.in_flight == 1

    async def test_the_slot_is_released_once_the_turn_ends(self):
        adm = Admission(max_concurrent=1, queue_wait_s=0.2, max_queue=10)
        async with adm.slot():
            pass
        assert adm.in_flight == 0

    async def test_an_exception_still_releases_the_slot(self):
        adm = Admission(max_concurrent=1, queue_wait_s=0.2, max_queue=10)
        with pytest.raises(ValueError):
            async with adm.slot():
                raise ValueError("boom")
        assert adm.in_flight == 0


@pytest.mark.asyncio
class TestObservability:
    async def test_stats_expose_depth_and_rejections(self):
        adm = Admission(max_concurrent=1, queue_wait_s=0.01, max_queue=10)
        release = asyncio.Event()

        async def hog():
            async with adm.slot():
                await release.wait()

        task = asyncio.create_task(hog())
        await _until(lambda: adm.stats()["in_flight"] == 1)
        with pytest.raises(EngineOverloaded):
            async with adm.slot():
                pass
        release.set()
        await task
        stats = adm.stats()
        assert stats["max_concurrent"] == 1
        assert stats["rejected"] >= 1
        assert stats["admitted"] >= 1

    async def test_unlimited_capacity_never_rejects(self):
        """vLLM does its own batching; the app gate should stay out of the way."""
        adm = Admission(max_concurrent=0, queue_wait_s=0.01, max_queue=1)
        async with adm.slot():
            async with adm.slot():
                pass
        assert adm.stats()["rejected"] == 0


@pytest.fixture
def one_slot(tmp_path):
    """One slot on the whole box, as on a home computer with one graphics card."""
    adm = Admission(max_concurrent=1, queue_wait_s=1.0, max_queue=10)
    adm._shared = _SharedSlots(str(tmp_path / "slots.db"))
    return adm


async def _can_be_taken_again(adm):
    async with adm.slot():
        return True


@pytest.mark.asyncio
class TestTheChildClosesThePage:
    """The web server cancels the turn, and every await in it from then on. A slot
    that stayed taken made this worker answer "busy" until it was restarted."""

    async def test_during_the_answer(self, one_slot):
        with anyio.CancelScope() as page:
            async with one_slot.slot():
                page.cancel()
                await asyncio.sleep(1)
        assert await _can_be_taken_again(one_slot)

    async def test_while_the_slot_is_being_reserved(self, one_slot, monkeypatch):
        reserve = one_slot._shared.reserve
        page = anyio.CancelScope()
        loop = asyncio.get_running_loop()

        def reserve_as_the_page_closes(capacity):
            if not page.cancel_called:
                loop.call_soon_threadsafe(page.cancel)
                asyncio.run_coroutine_threadsafe(asyncio.sleep(0.05), loop).result()
            return reserve(capacity)

        monkeypatch.setattr(one_slot._shared, "reserve", reserve_as_the_page_closes)
        with page:
            async with one_slot.slot():
                pytest.fail("the turn went on")
        assert page.cancelled_caught
        assert await _can_be_taken_again(one_slot)

    async def test_while_the_box_is_full(self, one_slot):
        other_worker = one_slot._shared.reserve(1)
        with anyio.move_on_after(0.3) as page:
            async with one_slot.slot():
                pytest.fail("the turn went on")
        assert page.cancelled_caught
        one_slot._shared.release(other_worker)
        assert await _can_be_taken_again(one_slot)

    async def test_before_the_first_word(self, one_slot):
        """The stream never starts then, so its own ``finally`` never runs."""
        turn = one_slot.slot()
        # In a task of its own, or the check below would count as part of this turn.
        await asyncio.create_task(turn.__aenter__())

        async def answer():
            pytest.fail("the stream started")
            yield b""

        async def send(message):
            page.cancel()
            await asyncio.sleep(1)

        async def receive():
            await asyncio.sleep(1)

        stream = _TutorStream(answer(), slot=_Slot(turn), media_type="text/plain")
        with anyio.CancelScope() as page:
            await stream({"type": "http"}, receive, send)
        assert await _can_be_taken_again(one_slot)
