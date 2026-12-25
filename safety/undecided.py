"""Chats in which it is not known yet whom a child's report is about.

The child is answered as soon as harm is found. Finding out who did it takes the model
another quarter of a minute, and until then the parent must see nothing of that chat. The
child can write on in that time, or the chat page asks for a title, and another worker
process may handle it. So what is known about a chat is kept where all of them can read it:
in the SQLite file that the workers of one server share, and in Redis when that is on.
"""

from __future__ import annotations

import secrets
import time
from typing import Any, Iterator, List, MutableMapping, Optional, Set, Tuple
from weakref import WeakKeyDictionary

from utils import shared_state
from utils.logger import get_logger

logger = get_logger(__name__)

_NAMESPACE = "chat"
# Says nothing to somebody who opens the file. The keys in it are hashed.
_HELD = "1"
# A chat rarely has two open reports at once.
_SLOTS = 3
# Stands for all reports that found no slot. None of them can tell whether another one
# is behind it, so none of them removes it.
_MORE = "more"
# For messages that go on about something the child wrote a little earlier.
_PRIVATE = "private"
_PRIVATE_TTL_S = 1800
# Longer than a verdict can take (safety/disclosure_queue.py), for a process that was
# killed before it could close its report.
_OPEN_TTL_S = 120
# Long enough for every message that was sent before the chat was held back. Those sent
# later find it in the database.
_HELD_TTL_S = 900
# A store that takes this long to answer is hanging. The reports are settled on the event
# loop, where every child of this worker would wait for each further question to it.
_SLOW_S = 1.0
_LEAVE_OUT_S = 30.0

_clock = time.monotonic
_left_out_until: MutableMapping[Any, float] = WeakKeyDictionary()


class ChatStatus:
    """What one message's report knows about the other reports in its chat.

    Everything is written to each store that works and read from all of them. When Redis
    stops answering, the workers of one server still share the file. A store that hangs is
    left out for a while; a mark that could not be removed from it expires.

    ``earlier_key`` names the same chat before midnight, on the route that starts a new
    one every day.
    """

    def __init__(self, chat_key: Optional[str], earlier_key: Optional[str] = None):
        self._chat_key = chat_key
        self.keys = [key for key in (chat_key, earlier_key) if key is not None]
        self._mine = secrets.token_hex(8)
        self._marks: List[Tuple[Any, str]] = []

    def open(self) -> None:
        """This message reports harm, and nobody knows yet by whom."""
        if self._chat_key is None or self._marks:
            return
        for store in self._stores():
            self._mark(store)

    def close(self) -> None:
        """It was somebody whom the parent may hear about."""
        marks, self._marks = self._marks, []
        for store, slot in marks:
            # The place may belong to another report by now.
            if self._ask(store, "get", slot) == self._mine:
                self._ask(store, "delete", slot)

    def hold(self) -> None:
        """The chat is kept from the parent, for every message in it."""
        if self._chat_key is not None:
            for store in self._stores():
                self._ask(store, "set", self._chat_key, _HELD, _HELD_TTL_S)
        self.close()

    def is_held(self) -> bool:
        """Has another message caused the whole chat to be held back?"""
        return any(_HELD in self._read(key) for key in self.keys)

    def is_open_elsewhere(self) -> bool:
        """Is another message of this chat a report that is still open?"""
        return any(
            self._read(slot) - {self._mine}
            for key in self.keys
            for slot in self._slots(key)
        )

    def note_private(self) -> None:
        """The child wrote something here that says who they are, or whom they like."""
        if self._chat_key is not None:
            for store in self._stores():
                self._ask(
                    store,
                    "set",
                    f"{self._chat_key}:{_PRIVATE}",
                    _HELD,
                    _PRIVATE_TTL_S,
                )

    def was_private(self) -> bool:
        """Was there such a message in this chat within the last half hour?"""
        return any(self._read(f"{key}:{_PRIVATE}") for key in self.keys)

    # ---- internals ---------------------------------------------------------

    @staticmethod
    def _slots(key: str) -> Iterator[str]:
        yield from (f"{key}:{number}" for number in range(_SLOTS))
        yield f"{key}:{_MORE}"

    def _mark(self, store: Any) -> None:
        *slots, more = self._slots(str(self._chat_key))
        for slot in slots:
            if self._ask(store, "set_if_absent", slot, self._mine, _OPEN_TTL_S):
                self._marks.append((store, slot))
                return
        self._ask(store, "set", more, _MORE, _OPEN_TTL_S)

    @staticmethod
    def _stores() -> List[Any]:
        """This process, the file that the workers share, and Redis when it is on."""
        stores: List[Any] = [shared_state.process_state]
        for find in (shared_state.get_shared_state, shared_state.widest_store):
            try:
                store = find()
            except Exception as exc:  # noqa: BLE001 - the others are left
                logger.warning("could not share a chat's state (%s)", _name(exc))
                continue
            if store is not None and all(store is not known for known in stores):
                stores.append(store)
        return stores

    @staticmethod
    def _ask(store: Any, action: str, *args: Any) -> Any:
        """None when the store fails, which must never cost the child their answer."""
        asked_at = _clock()
        if _left_out_until.get(store, asked_at) > asked_at:
            return None
        try:
            return getattr(store, action)(*args, namespace=_NAMESPACE)
        except Exception as exc:  # noqa: BLE001 - the other stores are left
            logger.warning("could not share a chat's state (%s)", _name(exc))
            return None
        finally:
            answered_at = _clock()
            if answered_at - asked_at >= _SLOW_S:
                _left_out_until[store] = answered_at + _LEAVE_OUT_S
                logger.error(
                    "%s took %.1f s to answer and is left out for %.0f s. Workers on "
                    "other servers don't share open reports meanwhile.",
                    type(store).__name__,
                    answered_at - asked_at,
                    _LEAVE_OUT_S,
                )

    def _read(self, key: str) -> Set[str]:
        found = {self._ask(store, "get", key) for store in self._stores()}
        return found - {None}


def _name(exc: Exception) -> str:
    return type(exc).__name__
