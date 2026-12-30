"""A school server with several graphics cards.

Each card has a tutor of its own (vLLM) and its own Ollama for the safety models,
behind one address that spreads the requests. What stands behind that address is
loaded and watched card by card: through it, one would only ever see the card that
happened to answer.
"""

import asyncio
import json
from unittest.mock import MagicMock

import httpx
import pytest

from api.routes.metrics import PrometheusMetrics
from api.routes.ollama_proxy import transport, warm_up
from config import safety_config, system_config
from core import card_watch, gpu_placement, model_servers, serving_plan
from safety import unchecked
from safety.disclosure_semantic import DISCLOSURE_MODEL, QUESTIONS
from safety.pipeline import safety_pipeline
from safety.pipeline.classifier import guard_options
from utils import shared_state

GUARD = "granite4.1-guardian:8b-q4_K_M"
BALANCER = "http://cards:11434"
CHECKS = ("http://ollama:11434", "http://ollama-2:11434")
TUTORS = ("http://tutor-1:8000", "http://tutor-2:8000")


class Cards:
    """The servers behind the balancer, and the balancer, which must not be asked."""

    def __init__(self):
        self.down = set()
        self.loaded = {server: set() for server in CHECKS}
        self.installed = {server: {GUARD, DISCLOSURE_MODEL} for server in CHECKS}
        self.on_the_processor = set()
        self.sick = set()
        self.hung = set()
        self.questions = {}
        self.read_ahead = {server: [] for server in CHECKS}
        self.asked = []

    def reply(self, request):
        server = f"{request.url.scheme}://{request.url.host}:{request.url.port}"
        self.asked.append((server, request.url.path))
        if server in self.down:
            raise httpx.ConnectError("gone", request=request)
        path = request.url.path
        if server in TUTORS:
            if path == "/v1/chat/completions":
                return self.write(server, request)
            assert path == "/health"
            return httpx.Response(503 if server in self.sick else 200)
        if path == "/api/tags":
            names = [{"name": n} for n in self.installed[server]]
            return httpx.Response(200, json={"models": names})
        if path == "/api/ps":
            on_card = 0 if server in self.on_the_processor else 9
            names = [
                {"name": n, "size": 9, "size_vram": on_card}
                for n in self.loaded[server]
            ]
            return httpx.Response(200, json={"models": names})
        body = json.loads(request.content)
        if path == "/api/generate" and body.get("raw"):
            self.read_ahead[server].append(body["prompt"])
            return httpx.Response(200, json={})
        if path == "/api/generate":
            return self.write(server, request)
        assert path == "/api/chat"
        if body.get("_debug_render_only"):
            written_out = body["messages"][-1]["content"]
            return httpx.Response(
                200, json={"_debug_info": {"rendered_template": written_out}}
            )
        self.loaded[server].add(body["model"])
        return httpx.Response(
            200, json={"message": {"content": '{"kind": "none", "why": "schoolwork"}'}}
        )

    def write(self, server, request):
        self.questions[server] = json.loads(request.content)
        if server in self.hung:
            raise httpx.ReadTimeout("nothing", request=request)
        return httpx.Response(200, json={})


@pytest.fixture
def cards(monkeypatch):
    fake = Cards()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(fake.reply), **kw),
    )
    plan = MagicMock(tutoring_enabled=True, engine="vllm", num_ctx=16384)
    monkeypatch.setattr(serving_plan, "get_plan", lambda *a, **k: plan)
    monkeypatch.setattr(system_config, "OLLAMA_PROXY_TARGET", BALANCER)
    monkeypatch.setattr(system_config, "OLLAMA_DEFAULT_MODEL", "snflwr.ai-31b")
    monkeypatch.setattr(system_config, "CARD_CHECK_SERVERS", CHECKS)
    monkeypatch.setattr(system_config, "CARD_TUTOR_SERVERS", TUTORS)
    monkeypatch.setattr(
        gpu_placement, "choose_num_gpu", lambda *_a, **_k: gpu_placement.ALL_LAYERS
    )
    monkeypatch.delenv("SNFLWR_GPU_ARBITER_URL", raising=False)
    monkeypatch.setattr(warm_up, "_ollama_restarts", asyncio.Event().wait)
    guard = MagicMock(available=True, model=GUARD)

    def load():
        fake.loaded[model_servers.ollama_url()].add(GUARD)
        return True

    guard.warm_up.side_effect = load
    monkeypatch.setattr(safety_pipeline, "_classifier", guard)
    monkeypatch.setattr(unchecked, "_is_any_new", lambda: False)
    return fake


async def _until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


async def _run_until(coroutine, condition):
    task = asyncio.create_task(coroutine)
    try:
        await _until(condition)
    finally:
        task.cancel()
        await asyncio.wait({task})


class TestLoading:
    async def test_every_card_has_the_safety_models_loaded(self, cards):
        both = {GUARD, DISCLOSURE_MODEL}
        await _run_until(
            warm_up.keep_ready(), lambda: all(v == both for v in cards.loaded.values())
        )
        assert BALANCER not in {server for server, _path in cards.asked}

    async def test_every_card_reads_the_questions_of_the_harm_check(self, cards):
        """What one card's Ollama has read, another one doesn't know."""
        await _run_until(
            warm_up.keep_ready(),
            lambda: all(len(v) == len(QUESTIONS) for v in cards.read_ahead.values()),
        )
        assert BALANCER not in {server for server, _path in cards.asked}

    async def test_a_card_that_is_gone_does_not_hold_up_the_others(self, cards):
        cards.down.add(CHECKS[0])
        await _run_until(
            warm_up.keep_ready(),
            lambda: cards.loaded[CHECKS[1]] == {GUARD, DISCLOSURE_MODEL},
        )

    async def test_a_card_that_is_gone_is_left_to_the_watcher_to_report(
        self, cards, monkeypatch
    ):
        """Every process of the API would write the same line every few seconds."""
        warned = MagicMock()
        monkeypatch.setattr(warm_up.logger, "warning", warned)
        monkeypatch.setattr(warm_up, "_LOOK_EVERY_S", 0.01)
        cards.down.add(CHECKS[0])
        await _run_until(
            warm_up.keep_ready(),
            lambda: sum(server == CHECKS[0] for server, _path in cards.asked) > 3,
        )
        warned.assert_not_called()

    async def test_a_card_that_fails_does_not_stop_the_checks_on_the_others(
        self, cards, monkeypatch
    ):
        """The circuit breaker is for the address that children's messages use."""
        failed = MagicMock()
        monkeypatch.setattr(transport.ollama_circuit, "record_failure", failed)
        cards.down.add(CHECKS[0])
        with model_servers.asking(CHECKS[0]):
            with pytest.raises(httpx.ConnectError):
                await transport._forward_request("POST", "/api/chat", content=b"{}")
        failed.assert_not_called()

    async def test_a_childs_message_goes_to_the_balancer(self, cards):
        assert model_servers.ollama_url() == BALANCER

    async def test_a_server_with_one_card_is_loaded_as_before(self, cards, monkeypatch):
        monkeypatch.setattr(system_config, "CARD_CHECK_SERVERS", ())
        cards.loaded[BALANCER] = set()
        cards.installed[BALANCER] = {GUARD, DISCLOSURE_MODEL}
        await _run_until(
            warm_up.keep_ready(),
            lambda: cards.loaded[BALANCER] == {GUARD, DISCLOSURE_MODEL},
        )
        assert {server for server, _path in cards.asked} == {BALANCER}

    async def test_the_check_after_an_install_asks_every_card(self, cards):
        assert await warm_up.load_all(5) == {}
        assert all(v == {GUARD, DISCLOSURE_MODEL} for v in cards.loaded.values())

    async def test_the_check_after_an_install_names_the_card(self, cards, monkeypatch):
        monkeypatch.setattr(warm_up, "_BETWEEN_TRIES_S", 0)
        guard = safety_pipeline._classifier
        works = guard.warm_up.side_effect
        guard.warm_up.side_effect = (
            lambda: model_servers.ollama_url() != CHECKS[1] and works()
        )
        silent = await warm_up.load_all(5)
        assert list(silent) == [f"{GUARD} on card 2"]


@pytest.fixture
def told(monkeypatch):
    mails = []
    monkeypatch.setattr(
        card_watch, "_alert", lambda subject, text: mails.append((subject, text))
    )
    return mails


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 1_800_000_000.0

    monkeypatch.setattr(card_watch, "_now", lambda: Clock.now)
    return Clock


def _all_loaded(cards):
    for server in CHECKS:
        cards.loaded[server] = {GUARD, DISCLOSURE_MODEL}


class TestWatching:
    async def test_everything_works(self, cards, told, clock):
        _all_loaded(cards)
        await card_watch.look()
        assert [(c["card"], c["part"], c["up"]) for c in card_watch.status()] == [
            (1, "tutor", True),
            (1, "safety models", True),
            (2, "tutor", True),
            (2, "safety models", True),
        ]
        assert told == []

    async def test_a_card_that_stays_away_is_reported_once(self, cards, told, clock):
        _all_loaded(cards)
        await card_watch.look()
        cards.down.add(TUTORS[1])
        await card_watch.look()
        assert [c["up"] for c in card_watch.status()] == [True, True, False, True]
        assert told == []  # a restart takes a few minutes and is no reason to write
        clock.now += card_watch.TELL_AFTER_S + 1
        await card_watch.look()
        await card_watch.look()
        assert len(told) == 1
        subject, text = told[0]
        assert "Graphics card 2" in subject
        assert "1 of 2 cards" in text

    async def test_the_return_is_reported_too(self, cards, told, clock):
        _all_loaded(cards)
        await card_watch.look()
        cards.sick.add(TUTORS[0])
        await card_watch.look()
        clock.now += card_watch.TELL_AFTER_S + 1
        await card_watch.look()
        cards.sick.clear()
        await card_watch.look()
        assert [subject for subject, _ in told] == [
            "Graphics card 1: the tutor doesn't answer",
            "Graphics card 1: the tutor answers again",
        ]

    async def test_a_short_stop_is_not_reported_at_all(self, cards, told, clock):
        _all_loaded(cards)
        await card_watch.look()
        cards.down.add(TUTORS[0])
        await card_watch.look()
        cards.down.clear()
        clock.now += card_watch.TELL_AFTER_S + 1
        await card_watch.look()
        assert told == []

    async def test_a_first_start_has_time_to_download(self, cards, told, clock):
        """The tutor's weights are over 30 GB."""
        cards.down.update(TUTORS)
        await card_watch.look()
        clock.now += card_watch.TELL_AFTER_S + 1
        await card_watch.look()
        assert told == []
        clock.now += card_watch.FIRST_START_S
        await card_watch.look()
        assert len(told) == 2

    async def test_no_card_is_left(self, cards, told, clock):
        _all_loaded(cards)
        await card_watch.look()
        cards.down.update(TUTORS)
        await card_watch.look()
        clock.now += card_watch.TELL_AFTER_S + 1
        await card_watch.look()
        assert "No card is left" in told[-1][1]

    async def test_models_that_left_the_card_are_reported(
        self, cards, told, clock, monkeypatch
    ):
        """Ollama goes on without the card, too slowly for a class."""
        monkeypatch.setattr(safety_config, "SAFETY_MODEL_NUM_GPU", 999)
        _all_loaded(cards)
        cards.on_the_processor.add(CHECKS[1])
        await card_watch.look()
        down = [c for c in card_watch.status() if not c["up"]]
        assert [(c["card"], c["part"]) for c in down] == [(2, "safety models")]
        assert "processor" in down[0]["reason"]

    async def test_a_missing_model_is_reported(self, cards, told, clock):
        _all_loaded(cards)
        cards.installed[CHECKS[0]] = {GUARD}
        await card_watch.look()
        down = [c for c in card_watch.status() if not c["up"]]
        assert DISCLOSURE_MODEL in down[0]["reason"]

    @pytest.mark.parametrize("server", [TUTORS[1], CHECKS[1]])
    async def test_a_card_that_hangs_is_reported(self, cards, told, clock, server):
        """Its programs still say that they are healthy, and write nothing."""
        _all_loaded(cards)
        await card_watch.look()
        cards.hung.add(server)
        await card_watch.look()
        (down,) = [c for c in card_watch.status() if not c["up"]]
        assert down["card"] == 2
        assert down["reason"].startswith("it takes questions and writes no answer")

    async def test_the_test_does_not_reload_or_occupy_a_model(self, cards, told, clock):
        _all_loaded(cards)
        await card_watch.look()
        assert cards.questions[TUTORS[0]]["model"] == "snflwr.ai-31b"
        assert cards.questions[TUTORS[0]]["max_tokens"] == 1
        check = cards.questions[CHECKS[0]]
        assert check["model"] == GUARD
        assert check["options"] == guard_options(num_predict=1)
        assert "keep_alive" not in check

    async def test_one_process_looks_for_all(self, cards, told, clock):
        _all_loaded(cards)
        await asyncio.gather(*(card_watch.look_if_it_is_time() for _ in range(8)))
        assert cards.asked.count((TUTORS[0], "/health")) == 1

    async def test_a_state_nobody_has_looked_at_is_no_outage(self, cards, told):
        assert all(c["up"] is None for c in card_watch.status())

    async def test_without_cards_there_is_nothing_to_watch(self, cards, monkeypatch):
        monkeypatch.setattr(system_config, "CARD_CHECK_SERVERS", ())
        monkeypatch.setattr(system_config, "CARD_TUTOR_SERVERS", ())
        await asyncio.wait_for(card_watch.keep_watching(), 1)
        assert card_watch.status() == []

    async def test_the_state_is_the_same_in_every_process(self, cards, told, clock):
        cards.down.add(TUTORS[0])
        await card_watch.look()
        store = shared_state.widest_store()
        assert store.get(f"since:{TUTORS[0]}", namespace="cards")


class TestReporting:
    async def test_the_metrics_name_each_card(self, cards, told, clock):
        _all_loaded(cards)
        cards.down.add(TUTORS[1])
        await card_watch.look()
        text = "\n".join(await PrometheusMetrics().get_card_metrics())
        assert 'snflwr_card_up{card="1",part="tutor"} 1' in text
        assert 'snflwr_card_up{card="2",part="tutor"} 0' in text

    async def test_a_server_without_cards_has_no_such_metric(self, monkeypatch):
        monkeypatch.setattr(system_config, "CARD_CHECK_SERVERS", ())
        monkeypatch.setattr(system_config, "CARD_TUTOR_SERVERS", ())
        assert await PrometheusMetrics().get_card_metrics() == []
