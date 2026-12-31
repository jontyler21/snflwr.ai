"""Load the models before a child writes, so that the first reply is not slow.

A message needs three models: the safety model reads it, the disclosure model
looks for signs of harm, and the tutor answers. Loading them takes over a minute
on a 24 GB card (84 s measured on a 3090 Ti), and a family that waits that long
for the first answer thinks the tutor is broken.

``keep_ready`` runs in every API process and loads whatever is missing when

* the API starts,
* Ollama comes back, whether it was seen to be gone or only lost its models,
* somebody opens the chat page or writes there (``chat_opened``), because the tutor
  gives the graphics card back after ``OLLAMA_KEEP_ALIVE`` without a message, and a
  chat can stay open for longer than that,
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

Then the harm check's model reads its questions, so that a child's message doesn't wait
for that (read_questions.py). A message that comes meanwhile goes first.

``load_all`` loads the models once, for an installer that has to know when the models
have answered.

One process loads for all of them (``utils.once``), one model at a time: eight that
ask at once keep a model busy, and Ollama waits for it to go idle before it can
load the tutor. A failure is logged and tried again later; a message that arrives
first loads what it needs, as before.
"""

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator, Awaitable, Callable, Dict, List, Set, Tuple

import httpx

from api.routes.ollama_proxy import read_questions, transport
from api.routes.ollama_proxy.chat import _make_disclosure_generate
from config import system_config
from core import gpu_placement, model_servers, serving_plan
from safety import disclosure_health, disclosure_semantic, unchecked
from utils import once, shared_state

logger = logging.getLogger(__name__)

# How often to look at what is loaded. /api/ps answers from memory in under 1 ms.
_LOOK_EVERY_S = 15.0

# How often to try to reach an Ollama that is down. Whoever asks first after a
# restart decides what is loaded first. If a child's message does, the safety
# model is loaded, pushed out by the tutor and loaded again, which took 60 s on
# the reference PC.
_TRY_TO_CONNECT_EVERY_S = 0.5

# After a connection has ended, before asking whether the server has as well.
_SETTLE_S = 0.05

_LOOK_TIMEOUT_S = 5.0

# No server, or one that is just stopping. A slow answer is neither.
_DOWN = (httpx.NetworkError, httpx.RemoteProtocolError)

# Models can be unloaded on purpose: deploy.sh does it to measure the free
# graphics memory. Seeing none of them twice leaves it time to finish, and still
# notices a restart that ``_ollama_restarts`` missed.
_LOOKS_BEFORE_RELOADING = 2

# Reading 20 GB from a slow disk takes minutes.
_LOAD_TIMEOUT_S = 600.0

# How long to wait after a failure, doubled each time. Ollama may only have been
# restarted while it was loading. If another program holds the graphics card,
# trying often would disturb it.
_RETRY_AFTER_S = 30.0
_RETRY_AT_MOST_EVERY_S = 600.0

# How often ``load_all`` tries, and the pause in between. A fault that lasts, such
# as too little memory, must not keep an installer waiting until its time limit.
_TRIES = 3
_BETWEEN_TRIES_S = 20.0

# Who loads. Renewed during a load, so that a process that was killed holds up
# the next start for a minute at most.
_CLAIM = "model_warm_up"
_CLAIM_S = 60.0

# Set while the claim only marks the pause after a failure, and nobody is loading.
_PAUSED = "model_warm_up_paused"

# How many attempts have failed in a row, for all processes together. Each would
# otherwise start again from the shortest wait.
_FAILURES = "model_warm_up_failures"

# Set while the harm check's model should still know its questions. It forgets them when it
# is unloaded, which is noticed unless somebody loads it again between two looks. So they
# are sent once more after this time, if anybody is there: what it still knows costs it
# under a second each.
_QUESTIONS_READ = "harm_check_questions_read"
_QUESTIONS_KEPT_S = 600.0
_READING = "harm_check_questions_reading"
_READ, _FAILED = "read", "failed"

# One for each server that keep_ready looks after. Made there, because an event
# belongs to one loop.
_opened: Set[asyncio.Event] = set()

Loader = Callable[[], Awaitable[None]]


def chat_opened() -> None:
    """Somebody opened the chat page or wrote there: have the models ready."""
    for opened in _opened:
        opened.set()


def _here(key: str) -> str:
    """``key``, for the server that is being asked: each card has its own models."""
    server = model_servers.asked()
    return f"{key}@{server}" if server else key


def _full_name(model: str) -> str:
    """The name Ollama lists: an untagged model is listed as ``:latest``."""
    return model if ":" in model else f"{model}:latest"


async def _names(path: str) -> Set[str]:
    """The model names that Ollama lists at ``path``. Raises when it is down."""
    url = model_servers.ollama_url() + path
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
    url = model_servers.ollama_url() + "/api/chat"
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


def _harm_check_model() -> str:
    return _full_name(disclosure_semantic.DISCLOSURE_MODEL)


def _forget_questions() -> None:
    """The harm check's model is not in memory, and nothing it has read is either."""
    shared_state.widest_store().delete(_here(_QUESTIONS_READ))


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
    if plan.engine != "remote":
        loaders.setdefault(
            _harm_check_model(),
            lambda: _load_disclosure_model(tutor),
        )
    return loaders


async def _hold_claim(claim: str) -> None:
    while True:
        await asyncio.sleep(_CLAIM_S / 3)
        await asyncio.to_thread(once.renew, _here(claim), _CLAIM_S)


def _claim(cut_pause_short: bool = False) -> bool:
    """Whether this process may load now. Nobody else does until it lets go."""
    store = shared_state.widest_store()
    if cut_pause_short and store.get(_here(_PAUSED)):
        once.release(_here(_CLAIM))
    if not once.claim(_here(_CLAIM), _CLAIM_S):
        return False
    store.delete(_here(_PAUSED))
    return True


@asynccontextmanager
async def _claim_held(claim: str = _CLAIM) -> AsyncIterator[None]:
    """Keep a claim that was just won for as long as the work takes."""
    renewing = asyncio.create_task(_hold_claim(claim))
    try:
        yield
    finally:
        renewing.cancel()
        await asyncio.wait({renewing})
        # Also when the API is stopped half way: the next one must not wait.
        await asyncio.to_thread(once.release, _here(claim))


def _pause_after(failed: bool) -> None:
    """After a failure, keep every process from trying again for a while."""
    store = shared_state.widest_store()
    if not failed:
        store.delete(_here(_FAILURES))
        return
    failures = int(store.get(_here(_FAILURES)) or 0)
    store.set(_here(_FAILURES), failures + 1, int(3 * _RETRY_AT_MOST_EVERY_S))
    pause_s = min(_RETRY_AFTER_S * 2**failures, _RETRY_AT_MOST_EVERY_S)
    if once.claim(_here(_CLAIM), pause_s):
        store.set(_here(_PAUSED), 1, int(pause_s))


class ModelKeeper:
    """What one process knows about the models, from one look to the next."""

    def __init__(self) -> None:
        # Models that have been loaded since the last reason to load them all.
        # One that is gone again was unloaded after a quiet time, and stays so.
        self._seen: Set[str] = set()
        self._looks_without_any = 0
        # Somebody may write soon, and the harm check may not know its questions.
        self._questions_wanted = True

    def want_all(self) -> None:
        self._seen.clear()
        self._questions_wanted = True

    async def look(self) -> None:
        """Load what is missing, if there is a reason to."""
        loaders = await asyncio.to_thread(_loaders)
        if not loaders:
            return
        try:
            await self._load_missing(loaders)
            if self._questions_wanted:
                await self._have_questions_read(loaders)
        except _DOWN as exc:
            logger.debug("Ollama is not answering: %s", exc)
            self.want_all()
            # What the last attempt loaded is gone, so it need not hold up a new one.
            await asyncio.to_thread(once.release, _here(_CLAIM))

    async def _load_missing(self, loaders: Dict[str, Loader]) -> None:
        """Raises one of ``_DOWN`` when Ollama is down, or goes down meanwhile."""
        loaded = await _names("/api/ps")
        if loaded.isdisjoint(loaders):
            self._looks_without_any += 1
            if self._looks_without_any >= _LOOKS_BEFORE_RELOADING:
                self.want_all()
        else:
            self._looks_without_any = 0

        if _harm_check_model() not in loaded:
            await asyncio.to_thread(_forget_questions)
        self._seen |= loaded
        tutor = _full_name(_tutor())
        tutor_is_loaded = tutor in loaded
        missing = [
            model
            for model in loaders
            if model not in loaded and (tutor_is_loaded or model not in self._seen)
        ]
        if missing:
            # A safety model that is loaded without the tutor is pushed out by it
            # later. This happens after a restart that was too short to be seen.
            if tutor in loaders and not tutor_is_loaded and tutor not in missing:
                missing.append(tutor)
            await self._load(loaders, missing)

    async def _load(self, loaders: Dict[str, Loader], missing: List[str]) -> None:
        installed = await _names("/api/tags")
        tutor = _full_name(_tutor())
        if tutor in missing and tutor not in installed:
            return  # an install that is still downloading: the tutor goes first
        if installed.isdisjoint(missing):
            return
        if not await asyncio.to_thread(_claim):
            return
        self._looks_without_any = 0
        failed = False
        async with _claim_held():
            # Another process may have loaded it since this one looked.
            if tutor in missing and tutor not in await _names("/api/ps"):
                failed = not await self._load_one(tutor, loaders[tutor])
            # Loading the tutor pushes out models that were loaded a moment ago.
            ready = await _names("/api/ps")
            for model in loaders:
                if model != tutor and model in installed and model not in ready:
                    if await self._load_one(model, loaders[model]):
                        ready.add(model)
                    else:
                        failed = True
                        # Raises if Ollama was stopped: then start over with the
                        # tutor, and don't have it load the next one first.
                        await _names("/api/ps")
            pushed_out = ready.intersection(loaders) - await _names("/api/ps")
            if pushed_out and not failed:
                failed = True
                logger.warning(
                    "Ollama did not keep %s loaded next to the other models. Check "
                    "that OLLAMA_MAX_LOADED_MODELS is at least 3 and that there is "
                    "enough memory",
                    ", ".join(sorted(pushed_out)),
                )
        await asyncio.to_thread(_pause_after, failed)

    async def _have_questions_read(self, loaders: Dict[str, Loader]) -> None:
        """Once for all processes, and only while every model stays loaded.

        If one is gone, loading it again matters more, and the next look does that.
        """
        if _harm_check_model() not in loaders:
            self._questions_wanted = False
            return
        store = shared_state.widest_store()
        last = await asyncio.to_thread(store.get, _here(_QUESTIONS_READ))
        if last:
            self._questions_wanted = last != _READ
            return

        async def all_loaded() -> bool:
            return set(loaders) <= await _names("/api/ps")

        async def may_go_on() -> bool:
            await unchecked.let_new_ones_pass()
            return await all_loaded()

        if not await all_loaded():
            return
        if not await asyncio.to_thread(once.claim, _here(_READING), _CLAIM_S):
            return
        async with _claim_held(_READING):
            result, keep_s = _READ, _QUESTIONS_KEPT_S
            try:
                if not await read_questions.read_ahead(
                    model_servers.ollama_url(), _tutor(), may_go_on
                ):
                    return
            except _DOWN:
                raise
            except Exception as exc:  # noqa: BLE001 - the check works, only slower
                if not isinstance(exc, read_questions.CannotReadAhead):
                    result, keep_s = _FAILED, _RETRY_AFTER_S
                logger.warning(
                    "The harm check's model reads its questions again with every "
                    "message, which takes several times as long: %r",
                    exc,
                )
            await asyncio.to_thread(
                store.set, _here(_QUESTIONS_READ), result, int(keep_s)
            )
        self._questions_wanted = result != _READ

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


async def load_all(
    limit_s: float, on_step: Callable[[str], None] = lambda _step: None
) -> Dict[str, str]:
    """Have every model that a message needs answer once, within ``limit_s``.

    For the checks after an install. A model that is only listed is not enough for
    them, because Ollama also lists one that it is still reading from disk. While
    this asks, the API processes load nothing that could push a model out again.

    ``on_step`` hears which model is being asked. Returns the models that did not
    answer, with the reason. Leaves out models that are not installed, and raises
    one of ``_DOWN`` when Ollama can't be reached: waiting helps with neither.

    With several graphics cards, every card's models have to answer. A rented card may
    be off, and then only this server's own have to.
    """

    async def one(server: model_servers.CheckServer) -> Dict[str, str]:
        try:
            with model_servers.asking(server.url):
                silent = await _load_all(limit_s, on_step)
        except _DOWN:
            if (
                system_config.CARD_IS_RENTED
                and server.url != system_config.SPARE_CHECK_SERVER
            ):
                return {}
            raise
        return {f"{model} on {server.place}": why for model, why in silent.items()}

    servers = model_servers.check_servers()
    if not servers:
        return await _load_all(limit_s, on_step)
    found = await asyncio.gather(*map(one, servers))
    return {model: why for silent in found for model, why in silent.items()}


async def _load_all(limit_s: float, on_step: Callable[[str], None]) -> Dict[str, str]:
    loaders = await asyncio.to_thread(_loaders)
    silent: Dict[str, str] = {}
    try:
        await asyncio.wait_for(_ask_all(loaders, silent, on_step), limit_s)
    except asyncio.TimeoutError:
        logger.warning("Not all models answered within %.0fs", limit_s)
    return silent


async def _ask_all(
    loaders: Dict[str, Loader], silent: Dict[str, str], on_step: Callable[[str], None]
) -> None:
    """Keeps ``silent`` up to date, because the time limit can end this anywhere."""
    silent.update(dict.fromkeys(loaders, "it was still loading"))
    tries_left = _TRIES
    while silent:
        try:
            installed = await _names("/api/tags")
        except httpx.TimeoutException:
            # The server is there, but the disk or the processor is too busy.
            await asyncio.sleep(_BETWEEN_TRIES_S)
            continue
        except _DOWN:
            tries_left -= 1
            if not tries_left:
                raise
            await asyncio.sleep(_BETWEEN_TRIES_S)
            continue
        for model in silent.keys() - installed:
            del silent[model]
        on_step("the models")  # an API process may be loading them
        while not await asyncio.to_thread(_claim, cut_pause_short=True):
            await asyncio.sleep(1)
        async with _claim_held():
            # All of them again, the tutor first: loading it pushes out the others.
            for model in [m for m in loaders if m in installed]:
                on_step(model)
                try:
                    await loaders[model]()
                except Exception as exc:  # noqa: BLE001 - reported by the caller
                    silent[model] = f"{type(exc).__name__}: {exc}"
                    logger.warning("%s did not answer: %r", model, exc)
                else:
                    silent.pop(model, None)
        tries_left -= 1
        if not tries_left:
            return
        if silent:
            await asyncio.sleep(_BETWEEN_TRIES_S)


async def _connect() -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Raises ``OSError`` when nobody listens, or when the name is unknown."""
    url = httpx.URL(model_servers.ollama_url())
    secure = url.scheme == "https"
    return await asyncio.wait_for(
        asyncio.open_connection(
            url.host, url.port or (443 if secure else 80), ssl=secure or None
        ),
        timeout=_LOOK_TIMEOUT_S,
    )


async def _ollama_restarts() -> None:
    """Return once Ollama has gone away and is back.

    It loses its models then, and can be back in under a second, which looking
    now and then would miss. So this holds a connection open: it ends the moment
    that the server does.
    """
    gone = False
    while True:
        try:
            reader, writer = await _connect()
        except (OSError, asyncio.TimeoutError):
            if not gone:
                gone = True
                # What the last attempt loaded is gone, so it need not hold up a
                # new one. Not later: by then somebody may be loading again.
                await asyncio.to_thread(once.release, _here(_CLAIM))
            await asyncio.sleep(_TRY_TO_CONNECT_EVERY_S)
            continue
        try:
            if gone:
                return
            await reader.read()  # nothing was asked, so this waits for the end
        except OSError:
            pass  # the connection was reset instead of closed
        finally:
            writer.close()
        # A proxy in between may close an idle connection. Only a server that
        # can't be reached now has stopped.
        await asyncio.sleep(_SETTLE_S)


async def keep_ready() -> None:
    """Background task: have the models loaded before a child writes.

    With several graphics cards, on each of them, and with a rented one also on this
    server, which stands in for it. The address in front of them would only show the
    models of the one that happened to answer.
    """

    async def one(server: model_servers.CheckServer) -> None:
        with model_servers.asking(server.url):
            await _keep_ready()

    servers = model_servers.check_servers()
    if servers:
        await asyncio.gather(*map(one, servers))
    else:
        await _keep_ready()


async def _keep_ready() -> None:
    opened = asyncio.Event()
    _opened.add(opened)
    keeper = ModelKeeper()
    restarted = asyncio.create_task(_ollama_restarts())
    asked = asyncio.create_task(opened.wait())
    waiting: Set[asyncio.Task] = {restarted, asked}
    try:
        while True:
            try:
                await keeper.look()
            except Exception as exc:  # noqa: BLE001 - the task must keep running
                # One card of several is reported by core/card_watch.py, once.
                say = logger.debug if model_servers.asked() else logger.warning
                say("Could not check that the models are loaded: %s", exc)
            done, waiting = await asyncio.wait(
                waiting, timeout=_LOOK_EVERY_S, return_when=asyncio.FIRST_COMPLETED
            )
            if asked in done:
                opened.clear()
                keeper.want_all()
                asked = asyncio.create_task(opened.wait())
                waiting.add(asked)
            if restarted in done:
                fault = restarted.exception()
                if fault is None:
                    keeper.want_all()
                    restarted = asyncio.create_task(_ollama_restarts())
                    waiting.add(restarted)
                else:  # looking now and then still notices most restarts
                    logger.warning("Not watching Ollama for restarts: %r", fault)
    finally:
        _opened.discard(opened)
        for task in waiting:
            task.cancel()
