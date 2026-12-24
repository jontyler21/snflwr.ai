"""Load the models before a child writes, so that the first reply is not slow.

A message needs three models: the safety model reads it, the disclosure model
looks for signs of harm, and the tutor answers. Loading them takes over a minute
on a 24 GB card (84 s measured on a 3090 Ti), and a family that waits that long
for the first answer thinks the tutor is broken.

``keep_ready`` runs in every API process and loads whatever is missing when

* the API starts,
* Ollama comes back, whether it was seen to be gone or only lost its models,
* somebody opens the chat page (``chat_opened``), because the tutor gives the
  graphics card back after ``OLLAMA_KEEP_ALIVE`` without a message,
* the tutor is loaded and a safety model is not.

The last one is common. Ollama 0.30.9 loads a model next to others only if it
needs less than 80% of the free graphics memory. The tutor never does on a 24 GB
card, so Ollama first unloads everything else, including the safety models, which
use none of that memory. It has no setting against this. So the tutor is loaded
first and alone, and the safety models are brought back whenever a later load of
the tutor has pushed them out.

Each request is the one that a child's message would send, so Ollama puts the
model where it will be used and does not load it a second time. The tutor also
reads its instructions here, which it would otherwise do in the first turn.

One process loads for all of them (``utils.once``), one model at a time: eight that
ask at once keep a model busy, and Ollama waits for it to go idle before it can
load the tutor. A failure is logged and tried again later; a message that arrives
first loads what it needs, as before.
"""

import asyncio
import json
import logging
import time
from typing import Awaitable, Callable, Dict, List, Optional, Set

import httpx

from api.routes.ollama_proxy import transport
from api.routes.ollama_proxy.chat import _make_disclosure_generate
from config import system_config
from core import gpu_placement, serving_plan
from safety import disclosure_health, disclosure_semantic
from utils import once, shared_state

logger = logging.getLogger(__name__)

# How often to look at what is loaded. /api/ps answers from memory in under 1 ms.
_LOOK_EVERY_S = 15.0
_LOOK_TIMEOUT_S = 5.0

# Models can be unloaded on purpose: deploy.sh does it to measure the free
# graphics memory. Seeing none of them twice leaves it time to finish, and still
# notices a restart that fell between two looks.
_LOOKS_BEFORE_RELOADING = 2

# Reading 20 GB from a slow disk takes minutes.
_LOAD_TIMEOUT_S = 600.0

# How long to wait after a failure, doubled each time. Ollama may only have been
# restarted while it was loading. If another program holds the graphics card,
# trying often would disturb it.
_RETRY_AFTER_S = 30.0
_RETRY_AT_MOST_EVERY_S = 600.0

# Who loads. Renewed during a load, so that a process that was killed holds up
# the next start for a minute at most.
_CLAIM = "model_warm_up"
_CLAIM_S = 60.0

# How many attempts have failed in a row, for all processes together. Each would
# otherwise start again from the shortest wait.
_FAILURES = "model_warm_up_failures"

# Set while keep_ready runs. Made there, because an event belongs to one loop.
_opened: Optional[asyncio.Event] = None

Loader = Callable[[], Awaitable[None]]


def chat_opened() -> None:
    """Somebody opened the chat page: have the models ready when they write."""
    if _opened is not None:
        _opened.set()


def _full_name(model: str) -> str:
    """The name Ollama lists: an untagged model is listed as ``:latest``."""
    return model if ":" in model else f"{model}:latest"


async def _names(path: str) -> Set[str]:
    """The model names that Ollama lists at ``path``. Raises when it is down."""
    url = system_config.OLLAMA_PROXY_TARGET.rstrip("/") + path
    async with httpx.AsyncClient(timeout=_LOOK_TIMEOUT_S) as client:
        response = await client.get(url)
        response.raise_for_status()
        return {str(m.get("name", "")) for m in response.json().get("models") or []}


async def _load_tutor(model: str) -> None:
    """Load the tutor onto the graphics card and have it read its instructions.

    Not through ``_forward_request``: when the card is full, that answers from
    the processor instead. A child who is waiting needs that. Nobody is waiting
    here, and the tutor would then stay in main memory and answer slowly.
    """
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": "Hello"}],
            "stream": False,
            "think": False,
            "options": {"num_predict": 1},
        }
    ).encode()

    body = await asyncio.to_thread(transport._as_we_send_it, "/api/chat", body)
    if json.loads(body)["options"].get("num_gpu") == gpu_placement.CPU_ONLY:
        logger.info("The tutor will load with the first message: no graphics card")
        return
    url = system_config.OLLAMA_PROXY_TARGET.rstrip("/") + "/api/chat"
    async with httpx.AsyncClient(timeout=_LOAD_TIMEOUT_S) as client:
        response = await client.post(url, content=body)
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:200]}")


async def _load_safety_model() -> None:
    from safety.pipeline import safety_pipeline

    if not await asyncio.to_thread(safety_pipeline._classifier.warm_up):
        raise RuntimeError("it did not answer")


async def _load_disclosure_model(tutor: str) -> None:
    await disclosure_health.try_the_check(_make_disclosure_generate({}, tutor))


def _tutor() -> str:
    return system_config.OLLAMA_DEFAULT_MODEL or "snflwr.ai"


def _loaders() -> Dict[str, Loader]:
    """What a child's message needs from this Ollama, and how to load each."""
    from safety.pipeline import safety_pipeline

    plan = serving_plan.get_plan()
    if not plan.tutoring_enabled:
        return {}
    loaders: Dict[str, Loader] = {}
    tutor = _tutor()
    # An arbiter would unload another program's model to make room. That is right
    # for a child who is waiting, and rude while nobody is.
    if plan.engine == "ollama" and not gpu_placement.card_is_shared():
        loaders[_full_name(tutor)] = lambda: _load_tutor(tutor)
    classifier = getattr(safety_pipeline, "_classifier", None)
    if classifier is not None and classifier.available and classifier.model:
        loaders[_full_name(classifier.model)] = _load_safety_model
    if plan.engine == "ollama":
        loaders.setdefault(
            _full_name(disclosure_semantic.DISCLOSURE_MODEL),
            lambda: _load_disclosure_model(tutor),
        )
    return loaders


async def _hold_claim() -> None:
    while True:
        await asyncio.sleep(_CLAIM_S / 3)
        await asyncio.to_thread(once.renew, _CLAIM, _CLAIM_S)


def _pause_after(failed: bool) -> None:
    """After a failure, keep every process from trying again for a while."""
    store = shared_state.widest_store()
    if not failed:
        store.delete(_FAILURES)
        return
    failures = int(store.get(_FAILURES) or 0)
    store.set(_FAILURES, failures + 1, int(3 * _RETRY_AT_MOST_EVERY_S))
    once.claim(_CLAIM, min(_RETRY_AFTER_S * 2**failures, _RETRY_AT_MOST_EVERY_S))


class ModelKeeper:
    """What one process knows about the models, from one look to the next."""

    def __init__(self) -> None:
        # Models that have been loaded since the last reason to load them all.
        # One that is gone again was unloaded after a quiet time, and stays so.
        self._seen: Set[str] = set()
        self._looks_without_any = 0

    def want_all(self) -> None:
        self._seen.clear()

    async def look(self) -> None:
        """Load what is missing, if there is a reason to."""
        loaders = await asyncio.to_thread(_loaders)
        if not loaders:
            return
        try:
            loaded = await _names("/api/ps")
        except httpx.ConnectError as exc:
            logger.debug("Ollama is not answering: %s", exc)
            self.want_all()
            # What the last attempt loaded is gone, so it need not hold up a new one.
            await asyncio.to_thread(once.release, _CLAIM)
            return

        if loaded.isdisjoint(loaders):
            self._looks_without_any += 1
            if self._looks_without_any >= _LOOKS_BEFORE_RELOADING:
                self.want_all()
        else:
            self._looks_without_any = 0

        self._seen |= loaded
        tutor_is_loaded = _full_name(_tutor()) in loaded
        missing = [
            model
            for model in loaders
            if model not in loaded and (tutor_is_loaded or model not in self._seen)
        ]
        if missing:
            await self._load(loaders, missing)

    async def _load(self, loaders: Dict[str, Loader], missing: List[str]) -> None:
        installed = await _names("/api/tags")
        tutor = _full_name(_tutor())
        if tutor in missing and tutor not in installed:
            return  # an install that is still downloading: the tutor goes first
        if installed.isdisjoint(missing):
            return
        if not await asyncio.to_thread(once.claim, _CLAIM, _CLAIM_S):
            return
        self._looks_without_any = 0
        failed = False
        renewing = asyncio.create_task(_hold_claim())
        try:
            if tutor in missing:
                failed = not await self._load_one(tutor, loaders[tutor])
            # Loading the tutor pushes out models that were loaded a moment ago.
            ready = await _names("/api/ps")
            for model in loaders:
                if model != tutor and model in installed and model not in ready:
                    if await self._load_one(model, loaders[model]):
                        ready.add(model)
                    else:
                        failed = True
            pushed_out = ready.intersection(loaders) - await _names("/api/ps")
            if pushed_out and not failed:
                failed = True
                logger.warning(
                    "Ollama did not keep %s loaded next to the other models. Check "
                    "that OLLAMA_MAX_LOADED_MODELS is at least 3 and that there is "
                    "enough memory",
                    ", ".join(sorted(pushed_out)),
                )
        finally:
            renewing.cancel()
            await asyncio.wait({renewing})
            # Also when the API is stopped half way: the next one must not wait.
            await asyncio.to_thread(once.release, _CLAIM)
        await asyncio.to_thread(_pause_after, failed)

    async def _load_one(self, model: str, load: Loader) -> bool:
        started = time.monotonic()
        try:
            await load()
        except Exception as exc:  # noqa: BLE001 - the others may still load
            logger.warning("Could not load %s ahead of time: %r", model, exc)
            return False
        self._seen.add(model)
        logger.info("%s is ready (%.1fs)", model, time.monotonic() - started)
        return True


async def keep_ready() -> None:
    """Background task: have the models loaded before a child writes."""
    global _opened  # pylint: disable=global-statement
    opened = _opened = asyncio.Event()
    keeper = ModelKeeper()
    while True:
        try:
            await keeper.look()
        except Exception as exc:  # noqa: BLE001 - the task must keep running
            logger.warning("Could not check that the models are loaded: %s", exc)
        try:
            await asyncio.wait_for(opened.wait(), timeout=_LOOK_EVERY_S)
        except asyncio.TimeoutError:
            continue
        opened.clear()
        keeper.want_all()
