"""The models are loaded before a child writes.

After a restart of the model server the first message took 84 s on the reference
card, which looks broken to a family. The tests run the real loop against a fake
Ollama that lists, loads and loses models as the real one does.
"""

import asyncio
import json
import logging
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from api.routes.ollama_proxy import passthrough, transport, warm_up
from config import system_config
from core import gpu_placement, serving_plan
from safety import disclosure_semantic, unchecked
from safety.disclosure_semantic import DISCLOSURE_MODEL
from safety.pipeline import safety_pipeline
from utils import once, shared_state

TUTOR = "snflwr.ai-31b:latest"
GUARD = "granite4.1-guardian:8b-q4_K_M"
ALL = {TUTOR, GUARD, DISCLOSURE_MODEL}


class FakeOllama:
    def __init__(self):
        self.up = True
        self.error = httpx.ConnectError  # while it is down
        self.installed = set(ALL)
        self.loaded = set()
        self.loads = []  # model names, in order
        self.bodies = {}
        self.full_card = False
        self.room_for = 3  # OLLAMA_MAX_LOADED_MODELS
        self.read = []  # what the harm check's model was sent without a message
        self.writes_requests_out = True

    def load(self, model):
        """As Ollama 0.30.9 does it: the tutor pushes everything else out."""
        self.loads.append(model)
        if model not in self.loaded and model == TUTOR:
            self.loaded.clear()
        elif model not in self.loaded and len(self.loaded) >= self.room_for:
            self.loaded.pop()
        self.loaded.add(model)
        return True

    def restart(self):
        self.loaded.clear()
        self.loads.clear()

    def reply(self, request):
        if not self.up:
            raise self.error("gone", request=request)
        path = request.url.path
        if path in ("/api/ps", "/api/tags"):
            names = self.loaded if path == "/api/ps" else self.installed
            return httpx.Response(200, json={"models": [{"name": n} for n in names]})
        body = json.loads(request.content)
        if body.get("_debug_render_only") and self.writes_requests_out:
            texts = [m["content"] for m in body["messages"]]
            written_out = "<turn>".join(texts) + "<turn>model"
            return httpx.Response(
                200, json={"_debug_info": {"rendered_template": written_out}}
            )
        if path == "/api/generate":
            if body["model"] not in self.loaded:
                self.load(body["model"])
            self.read.append(body)
            return httpx.Response(200, json={"response": "{"})
        assert path == "/api/chat"
        name = warm_up._full_name(body["model"])
        self.bodies[name] = body
        if name == TUTOR and self.full_card:
            return httpx.Response(500, json={"error": "cudaMalloc failed"})
        self.load(name)
        verdict = '{"kind": "none", "why": "schoolwork"}'
        return httpx.Response(200, json={"message": {"content": verdict}})


@pytest.fixture
def plan(monkeypatch):
    plan = MagicMock(tutoring_enabled=True, engine="ollama", num_ctx=16384)
    monkeypatch.setattr(serving_plan, "get_plan", lambda *a, **k: plan)
    return plan


@pytest.fixture
def ollama(monkeypatch, plan):
    fake = FakeOllama()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(lambda r: fake.reply(r)), **kw),
    )
    monkeypatch.setattr(system_config, "OLLAMA_DEFAULT_MODEL", "snflwr.ai-31b")
    monkeypatch.setattr(
        gpu_placement, "choose_num_gpu", lambda *_a, **_k: gpu_placement.ALL_LAYERS
    )
    monkeypatch.delenv("SNFLWR_GPU_ARBITER_URL", raising=False)
    monkeypatch.setattr(transport.ollama_circuit, "can_execute", lambda: True)
    # Tests must not depend on whether this computer runs a real one.
    monkeypatch.setattr(warm_up, "_ollama_restarts", asyncio.Event().wait)
    guard = MagicMock(available=True, model=GUARD)
    guard.warm_up.side_effect = lambda: fake.load(GUARD)
    monkeypatch.setattr(safety_pipeline, "_classifier", guard)
    monkeypatch.setattr(unchecked, "_is_any_new", lambda: False)
    fake.guard = guard
    return fake


async def _until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


async def test_a_start_loads_everything_a_message_needs(ollama):
    await warm_up.ModelKeeper().look()
    assert ollama.loads == [TUTOR, GUARD, DISCLOSURE_MODEL]


async def test_the_tutor_is_loaded_the_way_a_turn_loads_it(ollama):
    """Another context size or placement makes Ollama load the 20 GB again."""
    await warm_up.ModelKeeper().look()
    ahead = dict(ollama.bodies[TUTOR]["options"])
    ahead.pop("num_predict")
    turn = {"model": "snflwr.ai-31b", "messages": [], "think": False}
    await transport._forward_request(
        "POST", "/api/chat", content=json.dumps(turn).encode()
    )
    assert ollama.bodies[TUTOR]["options"] == ahead
    assert ahead["num_ctx"] == 16384


async def test_the_safety_models_stay_off_the_graphics_card(ollama):
    await warm_up.ModelKeeper().look()
    assert ollama.bodies[DISCLOSURE_MODEL]["options"]["num_gpu"] == 0


async def test_only_one_process_loads(ollama):
    keepers = [warm_up.ModelKeeper() for _ in range(8)]
    await asyncio.gather(*(k.look() for k in keepers))
    for k in keepers:
        await k.look()
    assert sorted(ollama.loads) == sorted(ALL)


async def test_a_look_from_before_the_load_does_not_load_again(ollama):
    late = warm_up.ModelKeeper()
    loaders = warm_up._loaders()
    await warm_up.ModelKeeper().look()
    await late._load(loaders, list(loaders))  # it looked while nothing was loaded
    assert sorted(ollama.loads) == sorted(ALL)


async def test_the_models_are_loaded_when_ollama_comes_back(ollama):
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    ollama.up = False
    ollama.restart()
    await keeper.look()
    assert ollama.loads == []
    ollama.up = True
    await keeper.look()
    assert set(ollama.loads) == ALL


async def test_a_restart_has_the_tutor_loaded_first_and_at_once(ollama, monkeypatch):
    """Before a child's message has the safety model loaded, and loaded again."""
    back = asyncio.Event()
    monkeypatch.setattr(warm_up, "_LOOK_EVERY_S", 60)
    monkeypatch.setattr(warm_up, "_ollama_restarts", back.wait)
    task = asyncio.create_task(warm_up.keep_ready())
    await _until(lambda: len(ollama.read) == len(disclosure_semantic.QUESTIONS))
    ollama.restart()
    back.set()
    await asyncio.sleep(0)
    await _until(lambda: ollama.loaded == ALL)
    assert ollama.loads[:3] == [TUTOR, GUARD, DISCLOSURE_MODEL]
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await _until(lambda: len(asyncio.all_tasks()) == 1)  # nothing is left watching


@pytest.fixture
async def server(monkeypatch):
    """A real one, because the watching relies on what a socket does."""
    connections = []

    async def _accept(_reader, writer):
        connections.append(writer)

    async def _start(port=0):
        return await asyncio.start_server(_accept, "127.0.0.1", port)

    running = [await _start()]
    port = running[0].sockets[0].getsockname()[1]
    monkeypatch.setattr(
        system_config, "OLLAMA_PROXY_TARGET", f"http://127.0.0.1:{port}"
    )
    monkeypatch.setattr(warm_up, "_TRY_TO_CONNECT_EVERY_S", 0.01)

    async def _stop():
        running.pop().close()
        hang_up()

    def hang_up():
        while connections:
            connections.pop().close()

    async def _again():
        running.append(await _start(port))

    yield MagicMock(connections=connections, stop=_stop, start=_again, hang_up=hang_up)
    if running:
        await _stop()


async def test_a_restart_is_noticed_when_the_connection_ends(server):
    assert once.claim(warm_up._CLAIM, 60)
    watch = asyncio.create_task(warm_up._ollama_restarts())
    await _until(lambda: server.connections)
    await server.stop()
    # A load that was cut off must not hold up the next one for its full pause.
    await _until(lambda: once.claim(warm_up._CLAIM, 60))
    assert not watch.done()
    await server.start()
    await asyncio.wait_for(watch, 5)
    assert not once.claim(warm_up._CLAIM, 60)  # another process may be loading


async def test_an_idle_connection_that_a_proxy_closes_is_no_restart(server):
    """Otherwise a tutor that gave the card back would be loaded every minute."""
    watch = asyncio.create_task(warm_up._ollama_restarts())
    for _ in range(3):
        await _until(lambda: server.connections)
        server.hang_up()
    await _until(lambda: server.connections)
    assert not watch.done()
    watch.cancel()
    await asyncio.gather(watch, return_exceptions=True)


async def test_an_address_that_cannot_be_watched_does_not_end_the_task(
    ollama, monkeypatch, caplog
):
    monkeypatch.setattr(
        warm_up, "_ollama_restarts", AsyncMock(side_effect=httpx.InvalidURL("x"))
    )
    monkeypatch.setattr(warm_up, "_LOOK_EVERY_S", 0.01)
    task = asyncio.create_task(warm_up.keep_ready())
    await _until(lambda: "Not watching" in caplog.text)
    await _until(lambda: ollama.loaded == ALL)
    ollama.restart()
    await _until(lambda: ollama.loaded == ALL)
    assert caplog.text.count("Not watching") == 1
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_a_short_restart_while_a_safety_model_loads(ollama):
    """Another process was loading, so this one has never seen that model.

    Loading only what it has not seen would put the safety model first again.
    """
    ollama.loaded = {TUTOR}
    keeper = warm_up.ModelKeeper()
    assert once.claim(warm_up._CLAIM, warm_up._CLAIM_S)
    await keeper.look()
    ollama.restart()
    once.release(warm_up._CLAIM)
    await keeper.look()
    assert ollama.loads == [TUTOR, GUARD, DISCLOSURE_MODEL]
    assert ollama.loaded == ALL


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.RemoteProtocolError])
async def test_a_stop_while_a_safety_model_loads_starts_over_with_the_tutor(
    ollama, error
):
    """Asking the next model at once would have it loaded before the tutor."""

    def _server_stops():
        ollama.restart()
        ollama.up = False
        return False

    ollama.error = error
    load = ollama.guard.warm_up.side_effect
    ollama.guard.warm_up.side_effect = _server_stops
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    ollama.guard.warm_up.side_effect = load
    ollama.up = True
    await keeper.look()
    assert ollama.loads == [TUTOR, GUARD, DISCLOSURE_MODEL]


async def test_a_restart_between_two_looks_is_noticed(ollama):
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    ollama.restart()
    for _ in range(warm_up._LOOKS_BEFORE_RELOADING - 1):
        await keeper.look()
    assert ollama.loads == []  # deploy.sh unloads them too, to measure the card
    await keeper.look()
    assert set(ollama.loads) == ALL


async def test_a_tutor_that_was_unloaded_after_a_quiet_time_stays_unloaded(ollama):
    """It gives the card back on purpose. Opening the chat page asks for it."""
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    ollama.loads.clear()
    ollama.loaded -= {TUTOR}
    for _ in range(5):
        await keeper.look()
    assert ollama.loads == []
    keeper.want_all()
    await keeper.look()
    assert ollama.loads == [TUTOR, GUARD, DISCLOSURE_MODEL]
    assert ollama.loaded == ALL


async def test_safety_models_that_the_tutor_pushed_out_come_back(ollama):
    """On the reference card the message after that took 89 s."""
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    ollama.loads.clear()
    ollama.loaded.discard(TUTOR)
    ollama.load(TUTOR)  # by a child's message, or by the check after an install
    assert ollama.loaded == {TUTOR}
    await keeper.look()
    assert ollama.loads == [TUTOR, GUARD, DISCLOSURE_MODEL]
    assert ollama.loaded == ALL


async def test_the_tutor_goes_first_even_if_a_safety_model_is_loaded(ollama):
    ollama.loaded = {GUARD}
    await warm_up.ModelKeeper().look()
    assert ollama.loads == [TUTOR, GUARD, DISCLOSURE_MODEL]


async def test_nothing_is_loaded_while_the_tutor_is_being_downloaded(ollama):
    ollama.installed -= {TUTOR}
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    assert ollama.loads == []
    ollama.installed.add(TUTOR)
    await keeper.look()
    assert ollama.loads == [TUTOR, GUARD, DISCLOSURE_MODEL]


async def test_a_safety_model_that_becomes_available_later_is_loaded(ollama):
    ollama.guard.available = False
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    assert ollama.loads == [TUTOR, DISCLOSURE_MODEL]
    ollama.guard.available = True
    await keeper.look()
    assert ollama.loads == [TUTOR, DISCLOSURE_MODEL, GUARD]


async def test_too_little_room_does_not_load_in_circles(ollama, caplog):
    """Eight processes, and an Ollama that keeps two models where three are needed."""
    ollama.room_for = 2
    keepers = [warm_up.ModelKeeper() for _ in range(8)]
    now = [0.0]
    store = shared_state.widest_store()
    clock = store._now
    store._now = lambda: clock() + now[0]
    try:
        for _ in range(int(3600 / warm_up._LOOK_EVERY_S)):  # one hour
            for keeper in keepers:
                await keeper.look()
            now[0] += warm_up._LOOK_EVERY_S
    finally:
        store._now = clock
    assert len(ollama.loads) < 40
    assert "OLLAMA_MAX_LOADED_MODELS" in caplog.text


async def test_a_model_is_loaded_once_its_download_has_finished(ollama):
    ollama.installed = {TUTOR}
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    await keeper.look()
    assert ollama.loads == [TUTOR]
    ollama.installed = set(ALL)
    await keeper.look()
    assert ollama.loads == [TUTOR, GUARD, DISCLOSURE_MODEL]


async def test_a_full_card_never_puts_the_tutor_on_the_processor(ollama):
    """The rest still loads, and the tutor is tried again only after a while."""
    ollama.full_card = True
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    assert ollama.bodies[TUTOR]["options"]["num_gpu"] == gpu_placement.ALL_LAYERS
    assert ollama.loads == [GUARD, DISCLOSURE_MODEL]
    ollama.full_card = False
    await keeper.look()
    assert TUTOR not in ollama.loads
    once.release(warm_up._CLAIM)  # what the time limit does
    await keeper.look()
    assert TUTOR in ollama.loads
    assert ollama.loaded == ALL


async def test_no_card_for_the_tutor_leaves_it_to_the_first_message(
    ollama, monkeypatch
):
    monkeypatch.setattr(gpu_placement, "choose_num_gpu", lambda *_a, **_k: 0)
    await warm_up.ModelKeeper().look()
    assert ollama.loads == [GUARD, DISCLOSURE_MODEL]


async def test_a_shared_card_is_not_taken_while_nobody_waits(ollama, monkeypatch):
    monkeypatch.setenv("SNFLWR_GPU_ARBITER_URL", "http://arbiter:11460")
    await warm_up.ModelKeeper().look()
    assert ollama.loads == [GUARD, DISCLOSURE_MODEL]


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"tutoring_enabled": False}, []),
        ({"engine": "remote"}, [GUARD]),
        ({"engine": "vllm"}, [GUARD, DISCLOSURE_MODEL]),
    ],
)
async def test_only_what_this_machine_serves_is_loaded(ollama, plan, changes, expected):
    plan.configure_mock(**changes)
    await warm_up.ModelKeeper().look()
    assert ollama.loads == expected


async def test_stopping_the_api_half_way_does_not_hold_up_the_next_start(
    ollama, monkeypatch
):
    started = asyncio.Event()

    async def _slow(_model):
        started.set()
        await asyncio.Event().wait()

    with monkeypatch.context() as m:
        m.setattr(warm_up, "_load_tutor", _slow)
        task = asyncio.create_task(warm_up.keep_ready())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    await warm_up.ModelKeeper().look()
    assert set(ollama.loads) == ALL


async def test_a_restart_during_a_load_is_made_good_soon(ollama):
    """The real server restarted while the second model was loading."""

    def _server_goes_away():
        ollama.restart()
        return False

    load = ollama.guard.warm_up.side_effect
    ollama.guard.warm_up.side_effect = _server_goes_away
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    ollama.guard.warm_up.side_effect = load
    ollama.restart()
    for _ in range(warm_up._LOOKS_BEFORE_RELOADING):
        await keeper.look()
    assert ollama.loads == []
    clock = shared_state.process_state._now
    shared_state.process_state._now = lambda: clock() + warm_up._RETRY_AFTER_S + 1
    await keeper.look()
    assert set(ollama.loads) == ALL


async def test_a_long_load_keeps_its_claim_and_a_killed_one_loses_it(
    ollama, monkeypatch
):
    monkeypatch.setattr(warm_up, "_CLAIM_S", 1)
    finish = asyncio.Event()

    async def _slow(_model):
        await finish.wait()
        ollama.load(TUTOR)

    monkeypatch.setattr(warm_up, "_load_tutor", _slow)
    loading = asyncio.create_task(warm_up.ModelKeeper().look())
    await asyncio.sleep(1.5)
    assert not once.claim(warm_up._CLAIM, 1)
    finish.set()
    await loading
    assert once.claim(warm_up._CLAIM, 1)  # as a process that is killed holds it
    await asyncio.sleep(1.1)
    assert once.claim(warm_up._CLAIM, 1)


async def test_opening_the_chat_page_loads_a_tutor_that_was_unloaded(
    ollama, monkeypatch
):
    async def _tags(*_a):
        return MagicMock(status_code=503)

    monkeypatch.setattr(transport, "_proxy_to_ollama", _tags)

    task = asyncio.create_task(warm_up.keep_ready())
    await _until(lambda: ollama.loaded == ALL)
    ollama.loaded -= {TUTOR}
    await passthrough.proxy_tags(MagicMock(), MagicMock())
    await _until(lambda: ollama.loaded == ALL)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_a_fault_does_not_end_the_task(ollama, monkeypatch):
    monkeypatch.setattr(warm_up, "_LOOK_EVERY_S", 0.01)
    monkeypatch.setattr(
        warm_up,
        "_loaders",
        MagicMock(side_effect=[RuntimeError("x"), {}] + [{}] * 1000),
    )
    task = asyncio.create_task(warm_up.keep_ready())
    async with asyncio.timeout(5):
        while warm_up._loaders.call_count < 3:
            await asyncio.sleep(0.01)
    assert not task.done()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_opening_the_chat_page_is_harmless_when_the_task_is_not_running(monkeypatch):
    monkeypatch.setattr(warm_up, "_opened", set())
    warm_up.chat_opened()


@pytest.mark.parametrize("level, expected", [("INFO", "WARNING"), ("DEBUG", "NOTSET")])
def test_looking_does_not_fill_the_log(level, expected):
    """Eight processes that look every 15 s would write 46,000 lines a day."""
    from utils.logger import logger_manager

    httpx_logger = logging.getLogger("httpx")
    root = logging.getLogger()
    before = (
        httpx_logger.level,
        root.level,
        root.handlers[:],
        logger_manager.log_level,
    )
    try:
        httpx_logger.setLevel(logging.NOTSET)
        logger_manager.log_level = getattr(logging, level)
        logger_manager._setup_root_logger()
        assert logging.getLevelName(httpx_logger.level) == expected
    finally:
        httpx_logger.setLevel(before[0])
        root.setLevel(before[1])
        root.handlers[:] = before[2]
        logger_manager.log_level = before[3]


# --- load_all: the checks after an install wait for it --------------------------


@pytest.fixture
def no_pause(monkeypatch):
    monkeypatch.setattr(warm_up, "_BETWEEN_TRIES_S", 0)


async def test_an_install_hears_when_every_model_has_answered(ollama):
    steps = []
    assert await warm_up.load_all(5, steps.append) == {}
    assert ollama.loads == [TUTOR, GUARD, DISCLOSURE_MODEL]
    assert steps == ["the models", *ollama.loads]


async def test_a_model_that_is_only_listed_is_asked_too(ollama):
    """Ollama lists a model as soon as it starts reading it from disk."""
    ollama.loaded = set(ALL)
    assert await warm_up.load_all(5) == {}
    assert set(ollama.loads) == ALL


async def test_an_install_waits_for_the_process_that_is_loading(ollama):
    assert once.claim(warm_up._CLAIM, 60)
    waiting = asyncio.create_task(warm_up.load_all(5))
    await asyncio.sleep(0.1)
    assert ollama.loads == []
    once.release(warm_up._CLAIM)
    assert await waiting == {}
    assert ollama.loaded == ALL


async def test_an_install_does_not_sit_out_the_pause_after_a_failure(ollama):
    """Up to ten minutes for a family that waits, with nothing going on."""
    load = ollama.guard.warm_up.side_effect
    ollama.guard.warm_up.side_effect = lambda: False
    await warm_up.ModelKeeper().look()
    assert not once.claim(warm_up._CLAIM, 1)
    ollama.guard.warm_up.side_effect = load
    assert await warm_up.load_all(2) == {}


async def test_a_load_after_a_pause_is_not_taken_for_the_pause(ollama):
    """Another process may load again before the mark of its pause has run out."""
    warm_up._pause_after(failed=True)
    once.release(warm_up._CLAIM)  # Ollama was restarted
    assert warm_up._claim()
    assert not warm_up._claim(cut_pause_short=True)


async def test_a_disk_that_is_too_slow_is_reported_at_the_limit(ollama, monkeypatch):
    async def _slow(_model):
        await asyncio.Event().wait()

    monkeypatch.setattr(warm_up, "_load_tutor", _slow)
    assert await warm_up.load_all(0.2) == dict.fromkeys(
        [TUTOR, GUARD, DISCLOSURE_MODEL], "it was still loading"
    )
    assert once.claim(warm_up._CLAIM, 1)  # the API processes may load again


async def test_a_model_that_cannot_load_is_named_before_the_limit(ollama, no_pause):
    ollama.full_card = True
    silent = await warm_up.load_all(60)
    assert set(silent) == {TUTOR}
    assert "cudaMalloc" in silent[TUTOR]


async def test_a_load_that_fails_once_is_tried_again(ollama, no_pause):
    ollama.guard.warm_up.side_effect = [False, True]
    assert await warm_up.load_all(60) == {}


async def test_a_model_that_is_not_installed_is_not_waited_for(ollama):
    """The check that needs it fails. More time would not change that."""
    ollama.installed -= {DISCLOSURE_MODEL}
    assert await warm_up.load_all(5) == {}


async def test_a_server_that_is_gone_is_an_error_and_not_a_slow_disk(ollama, no_pause):
    ollama.up = False
    with pytest.raises(httpx.ConnectError):
        await warm_up.load_all(60)


async def test_a_server_that_is_too_busy_to_list_its_models_is_still_loading(
    ollama, no_pause
):
    ollama.up, ollama.error = False, httpx.ReadTimeout
    assert set(await warm_up.load_all(0.2)) == ALL


async def test_nothing_is_waited_for_where_tutoring_is_off(ollama, plan):
    plan.tutoring_enabled = False
    assert await warm_up.load_all(5) == {}
    assert ollama.loads == []


# --- the harm check's questions ----------------------------------------------------------


def _read(ollama):
    """The questions that were read ahead, by their first words."""
    system = disclosure_semantic.CLASSIFIER_SYSTEM + "<turn>"
    return [body["prompt"].removeprefix(system) for body in ollama.read]


async def test_the_harm_check_has_read_its_questions_before_a_child_writes(ollama):
    await warm_up.ModelKeeper().look()
    assert _read(ollama) == [
        question.split("<<")[0] for question in disclosure_semantic.QUESTIONS
    ]
    for body in ollama.read:
        assert body["raw"] is True
        assert body["options"].pop("num_predict") == 1
        # Anything else would have Ollama load the model a second time.
        assert body["options"] == ollama.bodies[DISCLOSURE_MODEL]["options"]
        assert "keep_alive" not in body


def test_every_question_of_the_harm_check_is_read_ahead():
    """One that is missing is read in full with each message, and nobody would notice."""
    names = vars(disclosure_semantic).values()
    places = [disclosure_semantic, *(v for v in names if isinstance(v, ModuleType))]
    questions = {
        value
        for place in places
        for value in vars(place).values()
        if isinstance(value, str) and "<<Q>>" in value
    }
    assert questions == set(disclosure_semantic.QUESTIONS)
    assert len(questions) == len(disclosure_semantic.QUESTIONS)


def test_the_message_stands_at_the_end_of_every_question():
    """Everything after it is read again with each message."""
    for question in disclosure_semantic.QUESTIONS:
        assert len(question.partition("<<Q>>")[2]) < 500


async def test_a_child_who_writes_goes_before_the_questions(ollama, monkeypatch):
    waiting = [True, True, False]
    monkeypatch.setattr(unchecked, "_LOOK_AGAIN_S", 0.01)

    def _is_any_new():
        assert not ollama.read or not waiting
        return waiting.pop(0) if waiting else False

    monkeypatch.setattr(unchecked, "_is_any_new", _is_any_new)
    await warm_up.ModelKeeper().look()
    assert waiting == []
    assert len(ollama.read) == len(disclosure_semantic.QUESTIONS)


async def test_the_questions_are_read_once_for_all_processes(ollama):
    keepers = [warm_up.ModelKeeper() for _ in range(8)]
    for _ in range(3):
        await asyncio.gather(*(k.look() for k in keepers))
    assert len(ollama.read) == len(disclosure_semantic.QUESTIONS)


async def test_a_model_that_was_unloaded_reads_its_questions_again(ollama):
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    ollama.read.clear()
    ollama.loaded.clear()  # after a quiet time
    await keeper.look()
    assert ollama.read == []
    keeper.want_all()
    await keeper.look()
    assert len(ollama.read) == len(disclosure_semantic.QUESTIONS)


async def test_a_reload_that_no_look_saw_is_made_good(ollama):
    """A child's message can load the model again between two looks."""
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    ollama.read.clear()
    clock = shared_state.process_state._now
    shared_state.process_state._now = lambda: clock() + warm_up._QUESTIONS_KEPT_S + 1
    await keeper.look()
    assert ollama.read == []  # nobody is there, and asking would keep it loaded
    keeper.want_all()
    await keeper.look()
    assert len(ollama.read) == len(disclosure_semantic.QUESTIONS)


async def test_the_tutor_is_not_kept_waiting_by_the_questions(ollama):
    """If it is unloaded meanwhile, the next look loads it, and then they are read."""
    keeper = warm_up.ModelKeeper()
    reply = ollama.reply

    def _third_question_loses_the_tutor(request):
        answer = reply(request)
        if len(ollama.read) == 3:
            ollama.loaded.discard(TUTOR)
        return answer

    ollama.reply = _third_question_loses_the_tutor
    await keeper.look()
    assert len(ollama.read) == 3
    ollama.reply = reply
    keeper.want_all()
    await keeper.look()
    assert ollama.loaded == ALL
    assert len(ollama.read) == 3 + len(disclosure_semantic.QUESTIONS)


async def test_an_ollama_that_cannot_do_it_is_asked_once(ollama, caplog):
    ollama.writes_requests_out = False
    keeper = warm_up.ModelKeeper()
    for _ in range(3):
        await keeper.look()
        keeper.want_all()
    assert ollama.read == []
    assert ollama.loaded == ALL
    assert caplog.text.count("reads its questions again with every message") == 1


async def test_a_failure_is_tried_again_after_a_pause(ollama, monkeypatch):
    read_ahead = AsyncMock(side_effect=[RuntimeError("x"), True])
    monkeypatch.setattr(warm_up.read_questions, "read_ahead", read_ahead)
    keeper = warm_up.ModelKeeper()
    await keeper.look()
    await keeper.look()
    assert read_ahead.await_count == 1
    clock = shared_state.process_state._now
    shared_state.process_state._now = lambda: clock() + warm_up._RETRY_AFTER_S + 1
    await keeper.look()
    await keeper.look()
    assert read_ahead.await_count == 2


async def test_no_questions_where_the_check_does_not_run(ollama, plan):
    plan.engine = "remote"
    await warm_up.ModelKeeper().look()
    assert ollama.read == []
