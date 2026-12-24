"""Semantic disclosure classification, OFF the child's critical path.

WHY THIS REPLACES A PREFILTER GATE. Measured across three cold sealed sets
written by a peer session:

    set        prefilter passed   classifier, given a pass   end to end
    #2 (27)         10/27               10/10                  10/27
    #3 (23)          9/23                8/9                    8/23

The classifier is right on 18 of the 19 turns it has ever been shown. The GATE
discarded ~60% of disclosures before it saw them, and a different 60% for every
new set of sentences, because it was a hand-written pattern and that is what
hand-written patterns do on open-ended child language.

⚠️ The gate existed to protect a latency budget I never measured, and the
assumption was false twice over:

1. **This work is not on the critical path.** `detect_disclosure` reads the
   CHILD'S INPUT and runs beside the tutor, which takes several times longer.
   The route waits for it only when the message may be about the child's own
   life, and then only for a few seconds (api/routes/ollama_proxy/support.py).
2. **Throughput, measured** (`gemma4:e4b`, `num_gpu=0`): 0.49/s at concurrency
   4, 0.50/s at 8. Flat -- CPU-bound and saturated at 4. At a p90 turn latency
   of ~21.8s that covers ~11 concurrent children at a 100% classify rate.

So: every turn is fed in, nothing is thrown away on a pattern, and the only
recall loss is under genuine saturation -- where it is COUNTED and can be
alarmed on, rather than baked into a regex nobody re-measures.

What a verdict means for the parent is not decided here. The queue hands every
verdict to the turn's ``TurnReport`` (safety/turn_report.py), which files one
incident for the message, or holds it back from a parent the child has named.
"""

import asyncio
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable, Dict, Optional

from safety.disclosure_health import DisclosureCheckHealth, disclosure_check_health
from safety.disclosure_semantic import (
    DisclosureClassifierUnavailable,
    Verdict,
    classify_disclosure,
)

logger = logging.getLogger(__name__)

# ⚠️ ONE, deliberately, and not for throughput.
#
# The classifier shares `gemma4:e4b` with the INPUT GATE, which runs on every
# child turn. A background classify can queue ahead of it on the same model,
# so the cost of extra workers is not CPU -- it is added latency on the
# critical path, in front of a child waiting for an answer.
#
# ⚠️ CORRECTED 2026-09-25. This rationale used to say the gate has "a 6s
# timeout" and that "a gate timeout falls back to the REGEX -- 25 points
# weaker", i.e. that extra workers risked a silent QUALITY regression.
# `GUIDANCE_GATE_TIMEOUT_S` is read by NOTHING (config.py:194 and one comment
# are its only references), so there is no timeout to trip and no fallback to
# cause. The budget this worker count was reasoned from did not exist.
#
# ONE is still right, for the corrected reason: with no bound on the gate call,
# a background classify queued ahead of it adds its full duration to the
# child's turn -- measured live at guid_gate 10-16s under CPU contention. The
# risk is an unbounded WAIT, not a silent downgrade.
#
# Throughput saturates at 4 (0.49/s), so this trades ~0.3/s for that safety.
DEFAULT_WORKERS = 1

# A bound, not a buffer. Past this the shed is recorded and the regex floor is
# used, which is a measurable loss rather than an unbounded queue and a growing
# lag nobody sees.
DEFAULT_MAXSIZE = 64

# Stopping waits this long for reports of messages that went unchecked. Short,
# because it comes on top of the drain, inside the limit in api/lifecycle.py.
_REPORT_DRAIN_S = 1.0

# How long one classification may take. Without a limit, one stuck call would hold
# up every message behind it.
_CALL_TIMEOUT_S = 45.0

# How long a turn's findings may wait for their verdict before they are filed
# without it. Long enough for a queue of ordinary length, short enough that a parent
# hears about a crisis within a minute.
VERDICT_DEADLINE_S = 60.0

# How often a message looks whether the other report in its chat has been decided.
_LOOK_AGAIN_S = 0.5


@dataclass(eq=False)
class _Job:
    """One turn awaiting semantic classification.

    ⚠️ Every job is settled exactly once with an answer or with None: classified,
    classifier unavailable, worker crash, shed, past its deadline, and shutdown. The
    turn's findings are filed by ``on_verdict``, so a job that never settled would
    be a child's report that nobody hears about. A job past its deadline is still
    classified, and ``on_verdict`` is then called a second time with the verdict.
    """

    profile_id: Optional[str]
    child_text: str
    # The model call is carried per job because the proxy's one-shot helper needs the
    # request's forwarded headers (internal auth), which a worker can't reconstruct.
    generate: Optional[Callable[[str], Awaitable[str]]] = None
    # What the route waits on. Set after ``on_verdict`` has run, so that whoever reads
    # the result also sees what the turn's report decided.
    verdict: Optional["asyncio.Future"] = None
    on_verdict: Optional[Callable[[Optional[Verdict]], None]] = None
    # The same two for a report of harm while the model is still asked who did it. The
    # future is also set with the verdict, so whoever answers the child waits for it only.
    first_look: Optional["asyncio.Future"] = None
    on_harm: Optional[Callable[[Verdict], None]] = None
    # False while another message of the chat may still turn out to be about somebody at
    # home. What the parent sees of this one then waits for that.
    may_settle: Callable[[Optional[Verdict]], bool] = lambda _verdict: True
    # True when the parent must hear nothing about this turn, not even that it went
    # unchecked. Asked after ``on_verdict``.
    held_back: Callable[[], bool] = lambda: False
    settled: bool = False
    deadline: Optional["asyncio.TimerHandle"] = None
    # The verdict, while the job waits for ``may_settle``.
    answer: Optional[Verdict] = None


@dataclass
class _Stats:
    submitted: int = 0
    shed: int = 0
    classified: int = 0
    found: int = 0
    unavailable: int = 0
    late: int = 0

    def as_dict(self) -> Dict[str, int]:
        return dict(self.__dict__)


class DisclosureQueue:
    """Bounded worker pool running the semantic disclosure pass after the reply.

    FAIL-SAFE IS THE WHOLE CONTRACT: no method here may raise into a child's
    turn. `submit` is non-blocking and swallows everything; a worker that dies
    is logged and replaced rather than taking the pool down.
    """

    def __init__(
        self,
        generate: Optional[Callable[[str], Awaitable[str]]] = None,
        workers: int = DEFAULT_WORKERS,
        maxsize: int = DEFAULT_MAXSIZE,
        health: DisclosureCheckHealth = disclosure_check_health,
    ):
        self._generate = generate
        self._workers = max(1, workers)
        self._maxsize = max(1, maxsize)
        self._queue: Optional["asyncio.Queue[_Job]"] = None
        self._tasks: list = []
        # Told about every turn, checked or not, so that an outage reaches an
        # adult instead of a log. See safety/disclosure_health.py.
        self._health = health
        self._in_progress = 0
        # Jobs with an answer that wait for another message of their chat.
        self._waiting: Dict[_Job, "asyncio.Task[None]"] = {}
        self.stats = _Stats()
        # Surface the residency footgun at construction, not in a postmortem.
        try:
            from safety.disclosure_semantic import warn_if_model_adds_a_load_slot

            warning = warn_if_model_adds_a_load_slot()
            if warning:
                logger.error("disclosure queue: %s", warning)
        except Exception:  # noqa: BLE001 - a warning must never break startup
            pass

    # ---- lifecycle ------------------------------------------------------

    def start(self) -> None:
        """Create the queue and workers on the running loop. Idempotent."""
        if self._queue is not None:
            return
        loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=self._maxsize)
        for i in range(self._workers):
            self._tasks.append(
                loop.create_task(self._worker(i), name=f"disclosure-{i}")
            )
        logger.info(
            "disclosure queue started (workers=%d maxsize=%d)",
            self._workers,
            self._maxsize,
        )

    async def stop(self, drain_timeout: float = 0.0) -> None:
        """Stop the workers, first giving queued turns `drain_timeout` seconds.

        The queue lives in memory, so a turn left behind loses its semantic
        check. What the word patterns found is filed now, and the parent is told that
        the message was not fully checked.
        """
        if self._queue is None:
            return
        if drain_timeout > 0:
            try:
                await asyncio.wait_for(self._queue.join(), drain_timeout)
            except asyncio.TimeoutError:
                logger.error(
                    "Stopping with %d disclosure check(s) unfinished after %.1fs. "
                    "What the word patterns found in them is still reported.",
                    self._queue.qsize() + self._in_progress,
                    drain_timeout,
                )
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        while not self._queue.empty():
            job = self._queue.get_nowait()
            if not job.settled:
                self._hand_over(job, None)
                self._left_at_shutdown(job)
        for job, looking in list(self._waiting.items()):
            looking.cancel()
            self._hand_over(job, job.answer)
        self._tasks = []
        self._queue = None
        try:
            await asyncio.wait_for(self._health.drain(), _REPORT_DRAIN_S)
        except asyncio.TimeoutError:
            logger.error("Stopping before every unchecked message was reported")

    # ---- submission (called from the request path) ----------------------

    def new_verdict_future(self) -> Optional["asyncio.Future"]:
        """A future the caller can await for THIS turn's semantic kind.

        Returns None with no running loop, so a caller outside async context
        degrades to today's fire-and-forget rather than raising.
        """
        try:
            return asyncio.get_running_loop().create_future()
        except RuntimeError:
            return None

    def _settle(self, job: _Job, verdict: Optional[Verdict]) -> None:
        """Hand over a verdict, or None when there is none. Never raises.

        The first call settles the turn, unless it has to wait for another message of the
        chat. A later call is passed on only when it brings a verdict.
        """
        if verdict is None and (job.settled or job in self._waiting):
            return
        if not job.settled and self._must_wait(job, verdict):
            # The child doesn't wait for it.
            self._notice(job, verdict)
            return
        self._hand_over(job, verdict)

    def _hand_over(self, job: _Job, verdict: Optional[Verdict]) -> None:
        self._waiting.pop(job, None)
        job.settled = True
        if job.deadline is not None:
            job.deadline.cancel()
            job.deadline = None
        if job.on_verdict is not None:
            try:
                job.on_verdict(verdict)
            except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
                logger.error("could not report a turn: %s", exc, exc_info=True)
        for waited_for in (job.first_look, job.verdict):
            if waited_for is not None and not waited_for.done():
                waited_for.set_result(verdict)

    def _must_wait(self, job: _Job, verdict: Optional[Verdict]) -> bool:
        """Start waiting for the other report in the chat, if there is an open one.

        The deadline ends that wait too. The turn's report then keeps the chat back.
        """
        try:
            if job.may_settle(verdict) or job.deadline is None:
                return False
        except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
            logger.error("could not look at the rest of a chat: %s", exc, exc_info=True)
            return False
        job.answer = verdict
        self._waiting[job] = asyncio.get_running_loop().create_task(
            self._look_again(job)
        )
        return True

    async def _look_again(self, job: _Job) -> None:
        while job in self._waiting:
            await asyncio.sleep(_LOOK_AGAIN_S)
            if job in self._waiting and job.may_settle(job.answer):
                self._hand_over(job, job.answer)

    def _notice(self, job: _Job, found: Optional[Verdict]) -> None:
        """Pass on what the child has to be answered. The turn isn't settled by it."""
        if job.settled:
            return
        if job.on_harm is not None and found is not None:
            try:
                job.on_harm(found)
            except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
                logger.error("could not report a turn: %s", exc, exc_info=True)
        if job.first_look is not None and not job.first_look.done():
            job.first_look.set_result(found)

    def _expire(self, job: _Job) -> None:
        """The verdict did not come in time. File what is known."""
        if job.settled:
            return
        if job in self._waiting:
            self._hand_over(job, job.answer)
            return
        self.stats.late += 1
        logger.error("disclosure check is running late (late=%d)", self.stats.late)
        self._hand_over(job, None)

    def submit(self, job: _Job) -> bool:
        """Enqueue a turn. Returns False when SHED.

        Non-blocking and total: any failure is swallowed, because this is
        called while a child is waiting for their answer.

        ⚠️ A shed loses the semantic check, never what the word patterns found. It is
        still the dangerous state, because "shedding for hours and nobody knows" is
        how a degradation becomes permanent -- so it is logged at ERROR, counted, and
        surfaced through `stats` for /health.
        """
        try:
            if self._queue is None:
                self.start()
            assert self._queue is not None
            self._queue.put_nowait(job)
            job.deadline = asyncio.get_running_loop().call_later(
                VERDICT_DEADLINE_S, self._expire, job
            )
            self.stats.submitted += 1
            return True
        except asyncio.QueueFull:
            self._settle(job, None)
            self._shed(job, "queue full (maxsize=%d)" % self._maxsize)
            return False
        except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
            self._settle(job, None)
            self._shed(job, "submit failed: %s" % type(exc).__name__)
            return False

    def _shed(self, job: _Job, why: str) -> None:
        """Count and SHOUT."""
        self.stats.shed += 1
        # ERROR, not WARNING: a sustained shed means disclosures are going
        # unclassified, and the failure is invisible from the outside.
        logger.error(
            "DISCLOSURE QUEUE SHED (%s): shed=%d of submitted=%d. This turn only "
            "got the word patterns.",
            why,
            self.stats.shed,
            self.stats.submitted,
        )
        self._not_checked(job, "too many messages are waiting to be checked")

    def _not_checked(self, job: _Job, reason: str) -> None:
        """Report a turn the semantic pass did not cover. Never raises."""
        try:
            self._health.turn_not_checked(
                job.profile_id,
                reason,
                tell_parent=not (job in self._waiting or job.held_back()),
            )
        except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
            logger.error("could not report an unchecked disclosure turn: %s", exc)

    def _left_at_shutdown(self, job: _Job) -> None:
        """Report a turn dropped because the process is stopping. Never raises."""
        try:
            if not job.held_back():
                self._health.turn_left_at_shutdown(job.profile_id)
        except Exception as exc:  # noqa: BLE001 - shutdown must continue
            logger.error("could not report a disclosure turn left behind: %s", exc)

    # ---- worker ---------------------------------------------------------

    async def _worker(self, n: int) -> None:
        assert self._queue is not None
        while True:
            job = await self._queue.get()
            self._in_progress += 1
            try:
                await self._run_one(job)
            except asyncio.CancelledError:
                if not job.settled and job not in self._waiting:
                    self._hand_over(job, None)
                    self._left_at_shutdown(job)
                raise
            except (
                Exception
            ) as exc:  # noqa: BLE001 - one bad turn must not kill the pool
                logger.error("disclosure worker %d: %s", n, exc, exc_info=True)
                self._settle(job, None)
                self._not_checked(job, f"unexpected error ({type(exc).__name__})")
            finally:
                # Backstop: idempotent, so it fires only on a path that did not
                # settle -- e.g. a crash between dequeue and classification.
                # Without it the route waits out its timeout on exactly the
                # turns where something already went wrong.
                self._settle(job, None)
                self._in_progress -= 1
                self._queue.task_done()

    async def _ask(
        self, job: _Job, generate: Callable[[str], Awaitable[str]]
    ) -> Verdict:
        """One verdict. Until the model has answered once, a timeout is tried again.

        The first call after a start waits while the model loads, which can take
        longer than one call may. The load goes on after the call is given up, so the
        next one finds the model ready and the first child's message is not lost.
        """

        def check() -> Awaitable[Verdict]:
            return classify_disclosure(
                job.child_text, generate, lambda harm: self._notice(job, harm)
            )

        try:
            return await asyncio.wait_for(check(), _CALL_TIMEOUT_S)
        except asyncio.TimeoutError:
            if self.stats.classified:
                raise
            logger.warning("disclosure check: no answer yet, trying once more")
            return await asyncio.wait_for(check(), _CALL_TIMEOUT_S)

    async def _run_one(self, job: _Job) -> None:
        """Classify one turn and hand the verdict over.

        ⚠️ Only the CHILD's text is ever passed. The severity of a report must never
        depend on the tutor's words, so nobody should "helpfully" add the reply here.
        """
        generate = job.generate or self._generate
        try:
            if generate is None:
                raise DisclosureClassifierUnavailable(
                    "no generate", reason="the check has no model to ask"
                )
            try:
                verdict = await self._ask(job, generate)
            except asyncio.TimeoutError as exc:
                raise DisclosureClassifierUnavailable(
                    "timed out", reason="the model took too long to answer"
                ) from exc
        except DisclosureClassifierUnavailable as exc:
            # NOT a negative verdict -- that conflation is how a safety layer reports
            # success while doing nothing.
            self.stats.unavailable += 1
            logger.warning(
                "disclosure classifier unavailable (%s); this turn was NOT "
                "semantically classified. unavailable=%d",
                exc.reason,
                self.stats.unavailable,
            )
            self._settle(job, None)
            self._not_checked(job, exc.reason)
            return
        self.stats.classified += 1
        self._health.turn_checked()
        if verdict.kind is not None:
            self.stats.found += 1
        self._settle(job, verdict)
