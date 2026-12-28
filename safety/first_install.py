"""Tell a first install that is still downloading from a safety model that is missing.

``./deploy.sh`` starts the API first and downloads the models next, which takes from
half an hour to a night. Until then the safety models are missing, and every new owner
was told by email that the checks are off, and later that they are on again.

The installer builds the tutor last. Until it is there nobody can chat, so no message
goes unread. ``still_installing`` is therefore True only while the tutor has never been
there, or where this computer is too small for one. As soon as there is a tutor, a
missing safety model is a fault. It is one as well on an install that had a tutor
before, and when the download takes longer than ``_AT_MOST_S``.

It says nothing about an Ollama that doesn't answer: that is a fault at any time.
"""

import logging
import time
from typing import Collection

from utils import shared_state

logger = logging.getLogger(__name__)

# 35 GB in this time need a line of 7 Mbit/s. After it somebody should have a look.
_AT_MOST_S = 12 * 3600

_NAMESPACE = "first_install"
_HAD_TUTOR = "had_tutor"
_SINCE = "since"
_KEPT_S = 10 * 365 * 24 * 3600


def has_model(names: Collection[str], wanted: str) -> bool:
    """Whether Ollama lists ``wanted``. It lists an untagged name as ``:latest``."""
    return wanted in names or (":" not in wanted and f"{wanted}:latest" in names)


def still_installing(installed: Collection[str]) -> bool:
    """Whether a missing safety model is one that the installer has yet to fetch.

    ``installed`` is what Ollama lists. Call it at every look, also when all is well,
    or it doesn't learn that the install was finished. When in doubt it returns False,
    so that the owner is told. Reads the shared store, so not on the event loop.
    """
    try:
        return _still_installing(installed)
    except Exception as exc:  # noqa: BLE001 - a warning too many is the lesser harm
        logger.warning("could not tell whether the install is finished: %s", exc)
        return False


def _still_installing(installed: Collection[str]) -> bool:
    from config import system_config
    from core.serving_plan import get_plan

    plan = get_plan()
    if plan.tutoring_enabled and plan.engine != "ollama":
        return False  # the tutor is not in Ollama, so its list doesn't show it

    store = shared_state.widest_store()
    tutor = system_config.OLLAMA_DEFAULT_MODEL or plan.tutor_model or "snflwr.ai"
    if has_model(installed, tutor):
        store.set_if_absent(_HAD_TUTOR, "1", _KEPT_S, namespace=_NAMESPACE)
        return False
    if store.get(_HAD_TUTOR, namespace=_NAMESPACE):
        return False
    if not plan.tutoring_enabled:
        return True

    now = time.time()
    store.set_if_absent(_SINCE, str(now), _KEPT_S, namespace=_NAMESPACE)
    since = float(store.get(_SINCE, namespace=_NAMESPACE) or now)
    return now - since < _AT_MOST_S
