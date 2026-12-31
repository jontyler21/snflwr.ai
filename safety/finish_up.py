"""Let the harm check and the alerts finish before an install is removed.

    docker exec -u snflwr snflwr-api python -m safety.finish_up

scripts/remove_snflwr.py runs this once the chat page is closed, while the API still runs.
The work itself is done by the background tasks of the API (safety/unchecked.py and
safety/alerts_to_send.py). This makes everything due that they had put off, and waits.

**It prints nothing, and its time gives nothing away.** The person who removes snflwr.ai
may be the one a child wrote about. Every message waits for the check, whatever is in it,
so that part may take as long as it takes. An email that waits is another matter: the time
for those is always the same, whether there is one or not.
"""

from __future__ import annotations

import sys
import time
from typing import Callable

from safety import alerts_to_send, unchecked
from utils.logger import get_logger

logger = get_logger(__name__)

# How long messages may take that were not read yet. The model may be down.
CHECK_FOR_S = 600.0
# How long emails get. Longer than two tries with a slow mail server.
SEND_FOR_S = 120.0
_LOOK_EVERY_S = 5.0


def finish_up(check_for: float = CHECK_FOR_S, send_for: float = SEND_FOR_S) -> None:
    _until(time.monotonic() + check_for, unchecked.check_now, unchecked.is_any_waiting)
    _until(time.monotonic() + send_for, alerts_to_send.try_now, lambda: True)


def _until(end: float, push: Callable[[], bool], goes_on: Callable[[], bool]) -> None:
    """Push the work until that worked, and look again until it is done or the time is over."""
    pushed = False
    while time.monotonic() < end:
        try:
            pushed = pushed or push()
            if not goes_on():
                return
        except Exception as exc:  # noqa: BLE001 - the removal must not depend on this
            logger.warning(
                "could not look at what is unfinished (%s)", type(exc).__name__
            )
        time.sleep(max(0.0, min(_LOOK_EVERY_S, end - time.monotonic())))


if __name__ == "__main__":
    finish_up()
    sys.exit(0)
