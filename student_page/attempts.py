"""How often a password may be guessed: as often as before, 15 times in three minutes."""

import time
from collections import deque
from typing import Callable

MOST = 15
WITHIN = 180.0
# Above this many names, those that nobody tried lately are forgotten.
_TIDY_ABOVE = 2_000


class Attempts:
    """Used by one event loop only, so it needs no lock."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._names: dict[str, deque[float]] = {}

    def allow(self, name: str) -> bool:
        """Count one more try for this name, and say whether it is allowed."""
        now = self._clock()
        if len(self._names) > _TIDY_ABOVE:
            self._names = {
                known: tries
                for known, tries in self._names.items()
                if now - tries[-1] < WITHIN
            }
        tries = self._names.setdefault(name, deque())
        while tries and now - tries[0] >= WITHIN:
            tries.popleft()
        if len(tries) >= MOST:
            return False
        tries.append(now)
        return True

    def forget(self, name: str) -> None:
        """A right password ends the counting."""
        self._names.pop(name, None)
