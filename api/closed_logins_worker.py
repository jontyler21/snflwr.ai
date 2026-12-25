"""Runs core/closed_logins.py for as long as the API is up.

Not one of the nightly jobs: a child whose parent has just consented should not wait
until tomorrow, and a home install has nothing that runs jobs more often than daily.
"""

from __future__ import annotations

import threading
from datetime import timedelta
from typing import Any

from core import closed_logins
from core.chat_page_copy import ChatPageUnavailable
from utils import once
from utils.logger import get_logger

logger = get_logger(__name__)

START_DELAY_SECONDS = 10.0
_CHECK_SECONDS = 30.0
# Held by the process that works, and renewed for each account.
_TURN = "closed-chat-logins"
_TURN_SECONDS = 25
_ACCOUNT_SECONDS = 120
_ONCE_A_DAY = 23 * 3600
# The chat page starts after the API, and an update restarts both.
_ALERT_AFTER = timedelta(hours=1)
_ALERT = "chat-logins-not-closed"
_CHECK_ALL = "chat-logins-check-all"


class ClosedLogins(threading.Thread):
    """A daemon, so it never holds up the end of the API: what it does is safe to stop
    and is done again."""

    def __init__(self, db: Any) -> None:
        super().__init__(name="closed-logins", daemon=True)
        self._db = db
        self._stopping = threading.Event()

    def run(self) -> None:
        delay = START_DELAY_SECONDS
        while not self._stopping.wait(delay):
            tick(self._db)
            delay = _CHECK_SECONDS

    def stop(self) -> None:
        self._stopping.set()


def tick(db: Any) -> None:
    """Do what is due, in one of the API's processes. Never raises."""
    if not once.claim(_TURN, _TURN_SECONDS):
        return
    check_all = once.claim(_CHECK_ALL, _ONCE_A_DAY)
    try:
        closed_logins.update(
            db,
            check_all=check_all,
            still_working=lambda: once.renew(_TURN, _ACCOUNT_SECONDS),
        )
    except Exception as exc:  # noqa: BLE001 - tried again in half a minute
        if check_all:
            once.release(_CHECK_ALL)
        # The chat page is away during each start and update.
        level = logger.info if isinstance(exc, ChatPageUnavailable) else logger.error
        level("Chat logins not compared with consents: %s", exc)
    finally:
        once.renew(_TURN, _TURN_SECONDS)
    try:
        _alert_operator(db)
    except Exception as exc:  # noqa: BLE001 - tried again in half a minute
        logger.error("Could not look for chat logins to report: %s", exc)


def _alert_operator(db: Any) -> None:
    late = closed_logins.overdue(db, _ALERT_AFTER)
    if not late or not once.claim(_ALERT, _ONCE_A_DAY):
        return
    from core.email_service import email_service

    reason = next((row["last_error"] for row in late if row["last_error"]), "not known")
    logger.error(
        "%d chat logins of children without consent are open: %s", len(late), reason
    )
    sent, _ = email_service.send_operator_alert(
        subject="A child can use the chat page without a parent's consent",
        description=(
            f"{len(late)} children under 13 are waiting for a parent's consent, and "
            "their chat page login could not be closed. The tutor doesn't answer them, "
            "but the chat page (Open WebUI) saves what they write. The reason: "
            f"{reason} snflwr.ai keeps trying."
        ),
    )
    if not sent:
        once.release(_ALERT)
