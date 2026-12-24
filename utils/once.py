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

from utils import shared_state
from utils.logger import get_logger

logger = get_logger(__name__)

_NAMESPACE = "once"


def claim(key: str, ttl_seconds: float) -> bool:
    """True for the first caller in ``ttl_seconds``, False for the others."""
    ttl = max(1, int(ttl_seconds))
    try:
        store = shared_state.widest_store()
        return bool(store.set_if_absent(key, "1", ttl, namespace=_NAMESPACE))
    except Exception as exc:  # noqa: BLE001 - never lose the warning
        logger.warning("could not check for a repeated message: %s", exc)
        return shared_state.process_state.set_if_absent(
            key, "1", ttl, namespace=_NAMESPACE
        )


def release(key: str) -> None:
    """Let the next ``claim`` of ``key`` succeed."""
    shared_state.process_state.delete(key, namespace=_NAMESPACE)
    try:
        shared_state.widest_store().delete(key, namespace=_NAMESPACE)
    except Exception as exc:  # noqa: BLE001 - the claim expires by itself
        logger.warning("could not clear %s: %s", key, exc)
