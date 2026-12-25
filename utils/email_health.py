"""Tell adults when the mail server would refuse the alert emails.

Setup tests the mail server once. After that a changed password or an expired
certificate stops every alert, and a parent reads the silence as "nothing
happened". So the server is tried now and then without sending an email, and the
dashboard and the admin page show a note while it can't be used.

Only these tries decide about the note. An alert email that failed never does,
because some of them are held back from the parent: a note that appeared after one
would tell a parent at home that their child reported something.
"""

from __future__ import annotations

import asyncio
from typing import Callable, Optional

from utils import once, shared_state
from utils.logger import get_logger

logger = get_logger(__name__)

# How often the mail server is tried, by one of the API's processes for all of them.
CHECK_EVERY_S = 15 * 60
# How often each process looks whether it is time.
_LOOK_EVERY_S = 60
# A short break in the connection is not worth a note.
_SECOND_TRY_AFTER_S = 60
# Longer than the time between two tries, so that the note doesn't come and go.
_PROBLEM_KEPT_S = 3 * CHECK_EVERY_S

_NAMESPACE = "email_health"
_PROBLEM = "problem"
_CHECK = "email_server_check"


def problem() -> Optional[str]:
    """Why emails can't go out: "certificate", "sign_in" or "connection".

    None when the last try worked, and also when nobody knows.
    """
    try:
        return shared_state.widest_store().get(_PROBLEM, namespace=_NAMESPACE) or None
    except Exception as exc:  # noqa: BLE001 - the pages must open without this
        logger.warning("could not read the state of the email server: %s", exc)
        return None


def _keep(found: Optional[str]) -> None:
    before = problem()
    store = shared_state.widest_store()
    if found:
        store.set(_PROBLEM, found, _PROBLEM_KEPT_S, namespace=_NAMESPACE)
        if found != before:
            logger.error("Alert emails can't go out (%s)", found)
        return
    store.delete(_PROBLEM, namespace=_NAMESPACE)
    if before:
        logger.info("The email server can be used again")


async def check_once(find_problem: Callable[[], Optional[str]]) -> None:
    """Try the mail server, unless another process did a moment ago. Never raises."""
    try:
        if not await asyncio.to_thread(once.claim, _CHECK, CHECK_EVERY_S):
            return
        found = await asyncio.to_thread(find_problem)
        if found == "connection":
            await asyncio.sleep(_SECOND_TRY_AFTER_S)
            found = await asyncio.to_thread(find_problem)
        await asyncio.to_thread(_keep, found)
    except Exception as exc:  # noqa: BLE001 - try again next time
        logger.warning("could not check the email server (%s)", type(exc).__name__)


async def keep_checking() -> None:
    """Background task: keep trying the mail server while email is on."""
    from utils.email_alerts import email_alert_system

    if not email_alert_system.config.ENABLE_EMAIL_ALERTS:
        return
    while True:
        await check_once(email_alert_system.connection_problem)
        await asyncio.sleep(_LOOK_EVERY_S)
