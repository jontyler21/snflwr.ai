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

import threading
import time
from typing import Any, Dict

from utils.logger import get_logger

logger = get_logger(__name__)

_NAMESPACE = "once"

_clock = time.monotonic
_local: Dict[str, float] = {}
_local_lock = threading.Lock()


def _shared_store() -> Any:
    """Redis if it is working, else the shared file, else None."""
    from utils import shared_state
    from utils.cache import cache

    if cache.enabled and not cache.is_degraded:
        return cache
    return shared_state.get_shared_state()


def claim(key: str, ttl_seconds: float) -> bool:
    """True for the first caller in ``ttl_seconds``, False for the others."""
    ttl = max(1, int(ttl_seconds))
    try:
        store = _shared_store()
        if store is not None:
            return bool(store.set_if_absent(key, "1", ttl, namespace=_NAMESPACE))
    except Exception as exc:  # noqa: BLE001 - never lose the warning
        logger.warning("could not check for a repeated message: %s", exc)
    now = _clock()
    with _local_lock:
        if _local.get(key, now) > now:
            return False
        _local[key] = now + ttl
        return True


def release(key: str) -> None:
    """Let the next ``claim`` of ``key`` succeed."""
    with _local_lock:
        _local.pop(key, None)
    try:
        store = _shared_store()
        if store is not None:
            store.delete(key, namespace=_NAMESPACE)
    except Exception as exc:  # noqa: BLE001 - the claim expires by itself
        logger.warning("could not clear %s: %s", key, exc)
