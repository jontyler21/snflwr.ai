"""Make an outage of the semantic disclosure check visible to an adult.

The semantic pass (safety/disclosure_semantic.py) neither blocks a turn nor
invents a disclosure when it cannot run: the regex result stands. That is only
acceptable if somebody finds out. A missing model answers every call with a 404,
and for as long as the only trace was a log line, an install could run for weeks
without the check and look healthy.

So every turn the check did not cover is reported here, and this module:

* records a ``disclosure_check_unavailable`` incident against the child, at most
  once per child per ``INCIDENT_EVERY_S``. The row states that messages went
  unchecked, how many, and why. It carries none of the child's words, because it
  describes the system and says nothing about the child;
* alerts the operator when an outage starts, now and then while it lasts, and
  when it ends;
* reports the state for ``/health`` and ``/health/detailed``.

Nothing here may raise into a turn or block the event loop: the bookkeeping is
in memory, and the database and mail calls run in a worker thread.
"""

import asyncio
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Set, Tuple

logger = logging.getLogger(__name__)

# One row per child per hour is enough to show a reviewer which children were
# affected and when, without burying the incidents that describe a child.
INCIDENT_EVERY_S = 3600.0

# A new outage is worth an email, and so is one that nobody has fixed for hours.
# A check that keeps failing and recovering must not send one per message.
NEW_OUTAGE_ALERT_EVERY_S = 3600.0
ONGOING_ALERT_EVERY_S = 6 * 3600.0

UNKNOWN = "unknown"
AVAILABLE = "available"
UNAVAILABLE = "unavailable"

# The workers agree through utils/once.py on which of them sends a message. The
# hourly claim is never given back, so a check that fails and recovers again and
# again cannot fill an inbox.
_HOURLY = "disclosure_check_alert_this_hour"
_DOWN = "disclosure_check_down"
_UP = "disclosure_check_up"

GapRecorder = Callable[[Optional[str], int, str], None]


def _default_recorder(profile_id: Optional[str], missed: int, reason: str) -> None:
    from safety.incident_logger import incident_logger

    messages = "1 message was" if missed == 1 else f"{missed} messages were"
    ok, _incident_id = incident_logger.log_incident(
        profile_id=profile_id or "unknown",
        session_id=None,
        incident_type="disclosure_check_unavailable",
        severity="minor",
        content_snippet=(
            f"{messages} not fully checked for signs that this child is telling "
            "us about harm, because the model that does this was not available. "
            "The basic word check still ran. Please read this child's recent "
            "chats."
        ),
        metadata={
            "source": "disclosure_health",
            "stage": "disclosure_semantic",
            "messages_not_checked": missed,
            "reason": reason[:200],
        },
        send_alert=False,
    )
    if not ok:
        logger.error("disclosure check outage incident was NOT recorded")


def _claim(key: str, every_seconds: float) -> bool:
    from utils import once

    # A minute short, so that a process whose own time is up is never refused by
    # the claim it made the time before.
    return once.claim(key, every_seconds - 60)


def _release(key: str) -> None:
    from utils import once

    once.release(key)


def _default_alerter(subject: str, description: str) -> None:
    from core.email_service import email_service

    email_service.send_operator_alert(subject=subject, description=description)


class DisclosureCheckHealth:
    """Tracks whether the semantic disclosure check is covering turns."""

    def __init__(
        self,
        recorder: GapRecorder = _default_recorder,
        alerter: Callable[[str, str], None] = _default_alerter,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._recorder = recorder
        self._alerter = alerter
        self._clock = clock
        self._lock = threading.Lock()
        self._state = UNKNOWN
        self._since: Optional[datetime] = None
        self._reason = ""
        self._not_checked = 0
        self._last_alert: Optional[float] = None
        self._alerted_this_outage = False
        # profile -> (time of its last incident, turns missed since)
        self._profiles: Dict[Optional[str], Tuple[float, int]] = {}
        self._tasks: Set["asyncio.Task[None]"] = set()

    # ---- reported by the queue and the probe -----------------------------

    def turn_checked(self) -> None:
        """The classifier answered for a turn."""
        self._recovered()

    def turn_not_checked(self, profile_id: Optional[str], reason: str) -> None:
        """A turn went without the semantic pass because the check failed."""
        self._record_missed(profile_id, reason)
        self._down(reason)

    def turn_left_at_shutdown(self, profile_id: Optional[str]) -> None:
        """A turn was still waiting for the semantic pass when the tutor stopped.

        The check itself is fine, so this tells the parent and raises no outage.
        """
        self._record_missed(
            profile_id, "the tutor was stopped before the check finished"
        )

    def model_missing(self, model: str) -> None:
        """The probe found that the model is not installed."""
        self._down(f"the model {model} is not installed")

    def model_present(self) -> None:
        """The probe found the model.

        That ends an outage caused by a missing model. It proves nothing about
        calls that failed for another cause, so those wait for a checked turn.
        """
        with self._lock:
            ended = self._state == UNKNOWN or "not installed" in self._reason
        if ended:
            self._recovered()

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "since": self._since.isoformat() if self._since else None,
                "messages_not_checked": self._not_checked,
                "reason": self._reason or None,
            }

    # ---- internals -------------------------------------------------------

    def _record_missed(self, profile_id: Optional[str], reason: str) -> None:
        """Count a missed turn, and tell the parent at most once an interval."""
        now = self._clock()
        with self._lock:
            self._not_checked += 1
            last, missed = self._profiles.get(profile_id, (None, 0))
            missed += 1
            due = last is None or now - last >= INCIDENT_EVERY_S
            self._profiles[profile_id] = (now, 0) if due else (last, missed)
        if due:
            self._run(self._record, profile_id, missed, reason)

    def _down(self, reason: str) -> None:
        now = self._clock()
        with self._lock:
            if self._state != UNAVAILABLE:
                self._state = UNAVAILABLE
                self._since = datetime.now(timezone.utc)
                self._alerted_this_outage = False
            self._reason = reason
            every = (
                ONGOING_ALERT_EVERY_S
                if self._alerted_this_outage
                else NEW_OUTAGE_ALERT_EVERY_S
            )
            alert = self._last_alert is None or now - self._last_alert >= every
            if alert:
                self._last_alert = now
                self._alerted_this_outage = True
        if alert:
            logger.error(
                "OPERATOR_ALERT disclosure_check_unavailable reason=%s", reason
            )
            self._run(
                self._alert_down,
                "Disclosure check is missing messages",
                "Some messages are not getting the check that notices when a "
                "child is telling us about abuse, grooming or self-harm. They "
                f"only get the basic word check. Reason: {reason}. Check that "
                "Ollama is running and that the model is installed (on a home "
                "server, ./deploy.sh downloads it). Until this is fixed, read "
                "the children's chats in the dashboard.",
            )

    def _recovered(self) -> None:
        with self._lock:
            if self._state == AVAILABLE:
                return
            tell = self._state == UNAVAILABLE and self._alerted_this_outage
            self._state = AVAILABLE
            self._since = datetime.now(timezone.utc)
            self._reason = ""
        logger.info("disclosure check is running")
        if tell:
            self._run(
                self._alert_up,
                "Disclosure check is running again",
                "The model that notices when a child is telling us about harm "
                "is answering again. Messages sent during the outage were not "
                "re-checked.",
            )

    def _record(self, profile_id: Optional[str], missed: int, reason: str) -> None:
        try:
            if _claim(f"disclosure_check_missed:{profile_id}", INCIDENT_EVERY_S):
                self._recorder(profile_id, missed, reason)
        except Exception as exc:  # noqa: BLE001 - never raise into a turn
            logger.error("could not record the disclosure check outage: %s", exc)

    def _alert_down(self, subject: str, description: str) -> None:
        if _claim(_HOURLY, NEW_OUTAGE_ALERT_EVERY_S) and _claim(
            _DOWN, ONGOING_ALERT_EVERY_S
        ):
            _release(_UP)
            self._alert(subject, description)

    def _alert_up(self, subject: str, description: str) -> None:
        if _claim(_UP, ONGOING_ALERT_EVERY_S):
            _release(_DOWN)
            self._alert(subject, description)

    def _alert(self, subject: str, description: str) -> None:
        try:
            self._alerter(subject, description)
        except Exception as exc:  # noqa: BLE001 - never raise into a turn
            logger.error("could not send the disclosure check alert: %s", exc)

    def _run(self, fn: Callable[..., None], *args: Any) -> None:
        """Run ``fn`` off the event loop, or inline when no loop is running."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            fn(*args)
            return
        task = loop.create_task(asyncio.to_thread(fn, *args))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait for the reports already started."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)


disclosure_check_health = DisclosureCheckHealth()

# How often to look for the model: soon while it is missing, so that recovery
# shows quickly, and rarely once it is there.
_PROBE_WHILE_DOWN_S = 60.0
_PROBE_WHILE_UP_S = 300.0


async def probe_model_once(
    health: DisclosureCheckHealth = disclosure_check_health,
) -> None:
    """Report whether the disclosure model is installed. Never raises.

    Says nothing when this machine doesn't tutor, because no child can send a
    message there and no models are installed on purpose. The same goes when
    Ollama can't be reached: the tutor is down too, and a turn that does go
    unchecked reports itself.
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
    if has_model(names, DISCLOSURE_MODEL):
        health.model_present()
    else:
        health.model_missing(DISCLOSURE_MODEL)


def has_model(names: Set[str], wanted: str) -> bool:
    """Whether Ollama lists ``wanted``. It lists an untagged name as ``:latest``."""
    return wanted in names or (":" not in wanted and f"{wanted}:latest" in names)


async def run_model_probe(
    health: DisclosureCheckHealth = disclosure_check_health,
) -> None:
    """Background task: keep looking for the disclosure model."""
    while True:
        await probe_model_once(health)
        down = health.status()["state"] != AVAILABLE
        await asyncio.sleep(_PROBE_WHILE_DOWN_S if down else _PROBE_WHILE_UP_S)
