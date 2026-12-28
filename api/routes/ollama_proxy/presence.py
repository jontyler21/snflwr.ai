"""Is the child still waiting for the answer?

Stop in the chat page, and closing it, end the request. Nobody reads the answer then, and
the tutor answers one question at a time, so going on with it only keeps the next one
waiting. What the child wrote is checked and reported all the same: only work for the
answer may be put into ``while_here``.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from typing import Any, Iterator, Optional, Set

import anyio
from starlette.types import Receive

from utils.logger import get_logger

logger = get_logger(__name__)


class ChildLeft(Exception):
    """The child pressed Stop or closed the page before the answer was ready."""


class Presence:
    """Watches one request, whose body has been read, until it is answered."""

    def __init__(self, receive: Optional[Receive] = None):
        self.left = False
        self._receive = receive
        self._watching: Optional["asyncio.Task[None]"] = None
        self._work: Set[anyio.CancelScope] = set()

    async def __aenter__(self) -> "Presence":
        if self._receive is not None:
            self._watching = asyncio.create_task(self._watch(self._receive))
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        # Until it has ended, the response can't listen for the same thing itself.
        if self._watching is not None:
            self._watching.cancel()
            await asyncio.gather(self._watching, return_exceptions=True)

    async def _watch(self, receive: Receive) -> None:
        try:
            while (await receive())["type"] != "http.disconnect":
                pass
        except Exception as exc:  # noqa: BLE001 - then the child gets their answer
            logger.warning("Could not watch whether a child still waits: %r", exc)
            return
        self.left = True
        for scope in tuple(self._work):
            scope.cancel()

    @contextmanager
    def while_here(self) -> Iterator[None]:
        """Cancel what is awaited inside, and raise ``ChildLeft``, once the child leaves."""
        if self.left:
            raise ChildLeft
        with anyio.CancelScope() as scope:
            self._work.add(scope)
            try:
                yield
            finally:
                self._work.discard(scope)
        if scope.cancelled_caught:
            raise ChildLeft
