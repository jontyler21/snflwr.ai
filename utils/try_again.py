"""Do something later that could not be done now, such as during a database fault."""

from __future__ import annotations

import threading
from typing import Callable, Sequence

from utils.logger import get_logger

logger = get_logger(__name__)

# A dropped connection is back after seconds, a full disk or a mail server after hours.
WAITS_S = (5.0, 60.0, 600.0, 3600.0, 14400.0)


def try_again(
    action: Callable[[int], bool],
    waits: Sequence[float] = WAITS_S,
    tried: int = 0,
) -> None:
    """Call ``action`` after each of ``waits``, in the background, until it is True.

    It gets the number of tries so far, this one included, and an exception counts as
    False. ``tried`` says how many of the waits are already over. What is left when the
    process stops is not done.
    """
    if tried >= len(waits):
        return

    def run() -> None:
        try:
            done = action(tried + 1)
        except Exception as exc:  # noqa: BLE001 - nobody is there to catch it
            logger.warning("could not finish some work yet (%s)", type(exc).__name__)
            done = False
        if not done:
            try_again(action, waits, tried + 1)

    _after(waits[tried], run)


def _after(seconds: float, run: Callable[[], None]) -> None:
    timer = threading.Timer(seconds, run)
    timer.daemon = True  # must not keep the server from stopping
    timer.start()
