"""Chats in which it is not known yet whom a child's report is about.

The child is answered as soon as harm is found. Finding out who did it takes the model
another quarter of a minute, and until then the parent must see nothing of that chat. The
child can write on in that time, or the chat page asks for a title, and another worker
process may handle it. So what is known about a chat is kept where all of them can read it:
in Redis when that is on, and otherwise in the SQLite file that the workers share.
"""

from __future__ import annotations

import secrets
from typing import Any, Iterator, Optional

from utils import shared_state
from utils.logger import get_logger

logger = get_logger(__name__)

_NAMESPACE = "chat"
# Says nothing to somebody who opens the file. The keys in it are hashed.
_HELD = "1"
# A chat rarely has two open reports at once.
_SLOTS = 3
# Longer than a verdict can take (safety/disclosure_queue.py), for a process that was
# killed before it could close its report.
_OPEN_TTL_S = 120
# Long enough for every message that was sent before the chat was held back. Those sent
# later find it in the database.
_HELD_TTL_S = 900


class ChatStatus:
    """What one message's report knows about the other reports in its chat."""

    def __init__(self, chat_key: Optional[str]):
        self._chat_key = chat_key
        self._mine = secrets.token_hex(8)
        self._slot: Optional[str] = None

    def open(self) -> None:
        """This message reports harm, and nobody knows yet by whom."""
        if self._chat_key is None or self._slot is not None:
            return
        for slot in self._slots():
            if self._do("set_if_absent", slot, self._mine, _OPEN_TTL_S):
                self._slot = slot
                return
        self._slot = slot  # all taken: the last one is replaced
        self._do("set", slot, self._mine, _OPEN_TTL_S)

    def close(self) -> None:
        """It was somebody whom the parent may hear about."""
        if self._slot is not None:
            self._do("delete", self._slot)
            self._slot = None

    def hold(self) -> None:
        """The chat is kept from the parent, for every message in it."""
        if self._chat_key is not None:
            self._do("set", self._chat_key, _HELD, _HELD_TTL_S)
        self.close()

    def is_held(self) -> bool:
        """Has another message caused the whole chat to be held back?"""
        return self._chat_key is not None and _HELD in self._read(self._chat_key)

    def is_open_elsewhere(self) -> bool:
        """Is another message of this chat a report that is still open?"""
        return self._chat_key is not None and any(
            self._read(slot) - {self._mine} for slot in self._slots()
        )

    # ---- internals ---------------------------------------------------------

    def _slots(self) -> Iterator[str]:
        return (f"{self._chat_key}:{number}" for number in range(_SLOTS))

    @staticmethod
    def _do(action: str, *args: Any) -> bool:
        """Do it in the shared store, or in this process alone when that fails."""
        try:
            store = shared_state.widest_store()
            return bool(getattr(store, action)(*args, namespace=_NAMESPACE))
        except Exception as exc:  # noqa: BLE001 - never cost the child their answer
            logger.warning("could not share a chat's state (%s)", type(exc).__name__)
            here = shared_state.process_state
            return bool(getattr(here, action)(*args, namespace=_NAMESPACE))

    @staticmethod
    def _read(key: str) -> set:
        found = {shared_state.process_state.get(key, namespace=_NAMESPACE)}
        try:
            found.add(shared_state.widest_store().get(key, namespace=_NAMESPACE))
        except Exception as exc:  # noqa: BLE001 - what this process knows is left
            logger.warning("could not read a chat's state (%s)", type(exc).__name__)
        return found - {None}
