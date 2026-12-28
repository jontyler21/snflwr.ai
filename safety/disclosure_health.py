"""Make an outage of the semantic disclosure check visible to an adult.

The semantic pass (safety/disclosure_semantic.py) neither blocks a turn nor
invents a disclosure when it cannot run: the regex result stands, and the message
is checked again later (safety/unchecked.py). That is only acceptable if somebody
finds out. A missing model answers every call with a 404, and for as long as the
only trace was a log line, an install could run for weeks without the check and
look healthy.

So every failure of the check is reported here, and this module:

* alerts the operator when an outage starts, now and then while it lasts, and
  when it ends;
* reports the state for ``/health`` and ``/health/detailed``;
* says for how long the check has been down (``down_for``), for a note on every
  parent's dashboard.

None of them names a child. Up to 1.4.0 a parent read which child's messages had
gone unchecked, but not when the message was held back from them. Now that the
messages are checked later, such a note could tell a parent of a report.

The API runs several processes, and a child's message or a health request can
reach any of them. The outage is therefore kept where they all see it
(``utils.shared_state``), or ``/health`` would depend on which one answered.

Nothing here may raise into a turn or block the event loop: every report runs in
a worker thread.
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, Set

from safety.first_install import has_model, still_installing
from utils import once, shared_state

logger = logging.getLogger(__name__)

# A new outage is worth an email, and so is one that nobody has fixed for hours.
# The hourly limit is never given back, so a check that fails and recovers again
# and again cannot fill an inbox.
NEW_OUTAGE_ALERT_EVERY_S = 3600.0
ONGOING_ALERT_EVERY_S = 6 * 3600.0
_THIS_HOUR = "disclosure_check_alert_this_hour"
_THIS_OUTAGE = "disclosure_check_alert_this_outage"

# Every dashboard says that the check is behind once it has been for this long.
BEHIND_AFTER_S = 15 * 60.0

UNKNOWN = "unknown"
AVAILABLE = "available"
UNAVAILABLE = "unavailable"

# The outage, as every process sees it. It ends when the model answers again, so
# the limit only matters for an install that nobody uses any more.
_NAMESPACE = "disclosure_check"
_SINCE = "down_since"
_REASON = "down_reason"
_TOLD = "down_told"
_OUTAGE_KEPT_S = 7 * 24 * 3600


def _default_alerter(subject: str, description: str) -> None:
    from core.email_service import email_service

    email_service.send_operator_alert(subject=subject, description=description)


class DisclosureCheckHealth:
    """Tracks whether the semantic disclosure check is covering turns."""

    def __init__(
        self,
        alerter: Callable[[str, str], None] = _default_alerter,
    ):
        self._alerter = alerter
        self._seen_working = False
        self._tasks: Set["asyncio.Task[None]"] = set()

    # ---- reported by the queue and the probe -----------------------------

    def turn_checked(self) -> None:
        """The classifier answered for a turn."""
        self._run(self._end_outage)

    def turn_not_checked(self, reason: str) -> None:
        """The check failed for a turn, which now waits for another try."""
        self._run(self._begin_outage, reason)

    def model_missing(self, model: str) -> None:
        """The probe found that the model is not installed."""
        self._run(self._begin_outage, f"the model {model} is not installed")

    def model_present(self) -> None:
        """The probe found the model, and no outage is recorded."""
        self._seen_working = True

    def status(self) -> Dict[str, Any]:
        """The state every process agrees on. Reads the shared store."""
        store = shared_state.widest_store()
        since = store.get(_SINCE, namespace=_NAMESPACE)
        if since:
            reason = store.get(_REASON, namespace=_NAMESPACE)
            return {"state": UNAVAILABLE, "since": since, "reason": reason}
        state = AVAILABLE if self._seen_working else UNKNOWN
        return {"state": state, "since": None, "reason": None}

    def down_for(self) -> float:
        """The seconds since the check stopped working. 0 while it works. Never raises."""
        try:
            since = self.status()["since"]
            if not since:
                return 0.0
            down = datetime.now(timezone.utc) - datetime.fromisoformat(since)
            return max(0.0, down.total_seconds())
        except Exception as exc:  # noqa: BLE001 - the pages must open without this
            logger.warning("could not read the state of the disclosure check: %s", exc)
            return 0.0

    # ---- internals: these run in a worker thread --------------------------

    def _begin_outage(self, reason: str) -> None:
        store = shared_state.widest_store()
        now = datetime.now(timezone.utc).isoformat()
        store.set(_REASON, reason, _OUTAGE_KEPT_S, namespace=_NAMESPACE)
        store.set_if_absent(_SINCE, now, _OUTAGE_KEPT_S, namespace=_NAMESPACE)
        if not once.claim(_THIS_OUTAGE, ONGOING_ALERT_EVERY_S):
            return
        if not once.claim(_THIS_HOUR, NEW_OUTAGE_ALERT_EVERY_S):
            # The outage before this one was reported less than an hour ago. Leave
            # this one unreported so that it is sent when the hour is over.
            once.release(_THIS_OUTAGE)
            return
        store.set(_TOLD, "1", _OUTAGE_KEPT_S, namespace=_NAMESPACE)
        logger.error("OPERATOR_ALERT disclosure_check_unavailable reason=%s", reason)
        self._alert(
            "Disclosure check is behind",
            "The check that notices when a child is telling us about abuse, "
            "grooming or self-harm is not answering. Until it does, messages "
            "only get the basic word check, and alerts can come late. "
            "snflwr.ai keeps the messages and checks them again by itself. "
            f"Reason: {reason}. If you get this email again, check that Ollama "
            "is running and that the model is installed (on a home server, "
            "./deploy.sh downloads it).",
        )

    def _end_outage(self) -> None:
        store = shared_state.widest_store()
        self._seen_working = True
        # Deleting settles which process ends the outage: only one succeeds.
        if not store.delete(_SINCE, namespace=_NAMESPACE):
            return
        store.delete(_REASON, namespace=_NAMESPACE)
        once.release(_THIS_OUTAGE)
        logger.info("disclosure check is running again")
        if store.delete(_TOLD, namespace=_NAMESPACE):
            self._alert(
                "Disclosure check is running again",
                "The model that notices when a child is telling us about harm "
                "is answering again. Messages that came in meanwhile are checked "
                "within about an hour, or longer if there are many.",
            )

    def _alert(self, subject: str, description: str) -> None:
        try:
            self._alerter(subject, description)
        except Exception as exc:  # noqa: BLE001 - never raise into a turn
            logger.error("could not send the disclosure check alert: %s", exc)

    def _run(self, fn: Callable[..., None], *args: Any) -> None:
        """Run ``fn`` off the event loop, or inline when no loop is running."""

        def _safely() -> None:
            try:
                fn(*args)
            except Exception as exc:  # noqa: BLE001 - never raise into a turn
                logger.error("disclosure check report failed: %s", exc)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _safely()
            return
        task = loop.create_task(asyncio.to_thread(_safely))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait for the reports already started, and any that they start."""
        while self._tasks:
            waiting = list(self._tasks)
            await asyncio.gather(*waiting, return_exceptions=True)
            # Not left to the callback: gather() does not yield to the event loop
            # when everything had finished, so the callback would never run.
            self._tasks.difference_update(waiting)


disclosure_check_health = DisclosureCheckHealth()

# How often to look for the model, and to try it again while an outage lasts.
_PROBE_EVERY_S = 60.0

# Nothing in it is about harm, and the answer does not matter: a verdict of any
# kind shows that the check runs. It names no person, so it is asked about once, and
# the model has read the question that every child's message starts with.
_TRIAL_MESSAGE = "What is a fraction?"
_TRIAL = "disclosure_check_trial"


async def try_the_check(
    generate: Callable[[str], Awaitable[str]],
    health: DisclosureCheckHealth = disclosure_check_health,
) -> None:
    """Check a harmless message. Raises when the check does not run.

    An answer ends the outage, whatever had caused it. Waiting for a child's next
    message to show that would leave ``/health`` wrong until somebody writes.
    """
    from safety.disclosure_semantic import classify_disclosure

    await classify_disclosure(_TRIAL_MESSAGE, generate)
    health.turn_checked()


async def probe_model_once(
    generate: Callable[[str], Awaitable[str]],
    health: DisclosureCheckHealth = disclosure_check_health,
) -> None:
    """Report whether the disclosure check can run. Never raises.

    Says nothing when this machine doesn't tutor, because no child can send a
    message there and no models are installed on purpose. The same goes for a first
    install that is still downloading, and when Ollama can't be reached: the tutor is
    down too, and a turn that does go unchecked reports itself.
    """
    import httpx

    from config import system_config
    from core.serving_plan import get_plan
    from safety.disclosure_semantic import DISCLOSURE_MODEL

    try:
        plan = get_plan()
        if not plan.tutoring_enabled or plan.engine == "remote":
            return
    except Exception as exc:  # noqa: BLE001 - carry on and look for the model
        logger.warning("disclosure check: serving plan unavailable (%s)", exc)

    url = system_config.OLLAMA_PROXY_TARGET.rstrip("/") + "/api/tags"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(url)
            response.raise_for_status()
            names = {m.get("name", "") for m in response.json().get("models", [])}
    except Exception as exc:  # noqa: BLE001 - any failure means "can't tell"
        logger.warning("could not look for the disclosure model: %s", exc)
        return
    installing = await asyncio.to_thread(still_installing, names)
    if not has_model(names, DISCLOSURE_MODEL):
        if installing:
            logger.info("%s is not downloaded yet", DISCLOSURE_MODEL)
            return
        health.model_missing(DISCLOSURE_MODEL)
        return

    try:
        status = await asyncio.to_thread(health.status)
        if status["state"] != UNAVAILABLE:
            health.model_present()
        # One process tries for all of them: they share the outage.
        elif await asyncio.to_thread(once.claim, _TRIAL, _PROBE_EVERY_S):
            await try_the_check(generate, health)
    except Exception as exc:  # noqa: BLE001 - the outage simply goes on
        logger.warning("the disclosure check still does not run: %s", exc)


async def run_model_probe(
    generate: Callable[[str], Awaitable[str]],
    health: DisclosureCheckHealth = disclosure_check_health,
) -> None:
    """Background task: keep looking for the disclosure model."""
    while True:
        await probe_model_once(generate, health)
        await health.drain()
        await asyncio.sleep(_PROBE_EVERY_S)
