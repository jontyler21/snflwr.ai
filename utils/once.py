"""Let one process out of many do something that all of them noticed.

The API runs several worker processes and each keeps its own view of the safety
models. When one stops, every worker finds out, and each used to email the
operator: a normal start of an eight-worker home server sent nine copies of the
same message. ``claim`` settles who sends it. It is held in Redis when Redis is
on, and otherwise in the SQLite file that the workers share.

If neither can be used, ``claim`` falls back to this process alone. A repeated
warning is better than a lost one.
"""

from __future__ import annotations

from typing import Any

from utils import shared_state
from utils.logger import get_logger

logger = get_logger(__name__)

_NAMESPACE = "once"


def claim(key: str, ttl_seconds: float, holder: str = "") -> bool:
    """True for the first caller in ``ttl_seconds``, False for the others.

    Also True for a ``holder`` who has it already, such as work that is taken up again
    after the process that began it was stopped.
    """
    ttl = max(1, int(ttl_seconds))
    value = holder or "1"

    def first(store: Any) -> bool:
        return bool(
            store.set_if_absent(key, value, ttl, namespace=_NAMESPACE)
            or (holder and store.get(key, namespace=_NAMESPACE) == holder)
        )

    try:
        return first(shared_state.widest_store())
    except Exception as exc:  # noqa: BLE001 - never lose the warning
        logger.warning("could not check for a repeated message: %s", exc)
        return first(shared_state.process_state)


def renew(key: str, ttl_seconds: float) -> None:
    """Hold a claim for another ``ttl_seconds``, for work that is still going.

    A short claim that is renewed ends soon after its process was killed, where a
    long one would keep everybody else from doing the work.
    """
    ttl = max(1, int(ttl_seconds))
    try:
        shared_state.widest_store().set(key, "1", ttl, namespace=_NAMESPACE)
    except Exception as exc:  # noqa: BLE001 - at worst somebody else helps
        logger.warning("could not renew a claim (%s)", type(exc).__name__)


def is_claimed(key: str) -> bool:
    """Has somebody claimed ``key``, and is that claim still on? False on a fault."""
    try:
        if shared_state.widest_store().get(key, namespace=_NAMESPACE) is not None:
            return True
    except Exception as exc:  # noqa: BLE001 - ``claim`` has fallen back as well
        # Not the key: it can say what a child was heard saying.
        logger.warning("could not look up a claim (%s)", type(exc).__name__)
    return shared_state.process_state.get(key, namespace=_NAMESPACE) is not None


def release(key: str) -> None:
    """Let the next ``claim`` of ``key`` succeed."""
    shared_state.process_state.delete(key, namespace=_NAMESPACE)
    try:
        shared_state.widest_store().delete(key, namespace=_NAMESPACE)
    except Exception as exc:  # noqa: BLE001 - the claim expires by itself
        # Not the key: it can say what a child was heard saying.
        logger.warning("could not end a claim (%s)", type(exc).__name__)
