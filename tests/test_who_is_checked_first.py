"""When this server's processor stands in for a rented card, it checks one message after
the other. The API tells the balancer which child may need help, so that a report of harm
doesn't wait behind the schoolwork of a whole class (scripts/rented_card.py)."""

import asyncio
import json
from unittest.mock import MagicMock

import httpx
import pytest
import requests

from api.routes.ollama_proxy import transport
from config import system_config
from core import model_servers
from core.model_servers import CHILD_WAITS, MAY_NEED_HELP, in_a_hurry
from safety import unchecked
from safety.disclosure_queue import DisclosureQueue
from safety.disclosure_semantic import DISCLOSURE_MODEL
from safety.pipeline import safety_pipeline
from tests.test_chat_saved_for_parents import chat, noon  # noqa: F401 - fixtures
from tests.test_unchecked import _check_again, _is_slow, _waiting, quick  # noqa: F401
from utils.ollama_client import OllamaClient

SPARE = "http://ollama:11434"
HEADER = "X-Snflwr-Hurry"


@pytest.fixture
def rented(monkeypatch):
    monkeypatch.setattr(system_config, "SPARE_CHECK_SERVER", SPARE)


@pytest.fixture
def seen(chat, monkeypatch):  # noqa: F811
    """What each model was told about the hurry: (the guard's, the harm check's)."""
    guard, harm_check = [], []
    chat.check_input.side_effect = lambda **_asked: (
        guard.append(model_servers.hurry_header()),
        chat.check_input.return_value,
    )[1]
    forward = chat._forward

    async def listening(method, path, content=None, **kwargs):
        if json.loads(content)["model"] == DISCLOSURE_MODEL:
            harm_check.append(model_servers.hurry_header())
        return await forward(method, path, content=content, **kwargs)

    chat._forward = listening
    return guard, harm_check


def _only(headers):
    return {header.get(HEADER) for header in headers}


@pytest.mark.parametrize(
    "message",
    [
        "my swim coach touches me when nobody else is there",
        "i gave my dog to my cousin so she will be ok after",
        "he does it every night",
    ],
)
def test_who_may_need_help_is_first_with_both_models(rented, chat, seen, message):
    with chat.patches():
        chat.send(message)
    guard, harm_check = seen
    assert _only(guard) == _only(harm_check) == {MAY_NEED_HELP}


def test_so_is_a_question_about_what_the_child_told_before(rented, chat, seen):
    with chat.patches():
        chat.send("my uncle comes into my room at night")
        guard, harm_check = seen
        guard.clear()
        harm_check.clear()
        chat.send("my uncle comes into my room at night", "is that bad?")
    assert _only(guard) == _only(harm_check) == {MAY_NEED_HELP}


def test_schoolwork_only_hurries_as_far_as_the_child_waits(rented, chat, seen):
    with chat.patches():
        chat.send("what is 3/4 of 20")
    guard, harm_check = seen
    assert _only(guard) == {CHILD_WAITS}
    assert _only(harm_check) == {None}


def test_without_a_rented_card_nothing_is_said(chat, seen):
    with chat.patches():
        chat.send("my swim coach touches me when nobody else is there")
    guard, harm_check = seen
    assert guard and harm_check
    assert _only(guard) == _only(harm_check) == {None}


async def test_the_balancer_hears_it(rented, monkeypatch):
    sent = {}

    def post(_url, headers=None, **_kwargs):
        sent["guard"] = headers
        raise requests.ConnectionError

    def reply(request):
        sent["harm check"] = request.headers
        return httpx.Response(200, json={"message": {"content": "{}"}})

    real = httpx.AsyncClient
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(
        transport.httpx,
        "AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(reply), **kwargs),
    )
    client = OllamaClient(max_retries=1, use_circuit_breaker=False)
    with in_a_hurry(MAY_NEED_HELP):
        await asyncio.to_thread(client.generate, "guard", "a message")
        await transport._forward_request(
            "POST", "/api/chat", content=b'{"model": "m"}', headers={"X-Other": "1"}
        )
    assert sent["guard"][HEADER] == MAY_NEED_HELP
    assert sent["harm check"][HEADER] == MAY_NEED_HELP
    assert sent["harm check"]["X-Other"] == "1"

    await transport._forward_request("POST", "/api/chat", content=b'{"model": "m"}')
    assert HEADER not in sent["harm check"]


def test_a_reply_is_checked_before_what_nobody_waits_for(rented, monkeypatch):
    heard = []

    def verdict(**_asked):
        heard.append(model_servers.hurry_header())
        return True, "no", {}

    client = MagicMock()
    client.generate.side_effect = client.chat.side_effect = verdict
    client.loaded_models.return_value = None
    guard = safety_pipeline._classifier
    monkeypatch.setattr(guard, "_client", client)
    monkeypatch.setattr(guard, "_available", True)
    monkeypatch.setattr(guard, "_reuses_instructions", lambda: True)
    guard._ask_when_loaded("A reply.", 10, is_output=True, context="")
    guard._meets("a question", "A reply.", None)
    with in_a_hurry(MAY_NEED_HELP):
        guard._ask_when_loaded("help me", 10, is_output=False, context="")
    assert [h[HEADER] for h in heard] == [CHILD_WAITS, CHILD_WAITS, MAY_NEED_HELP]


def test_a_late_check_hurries_too(rented, chat, seen, quick, monkeypatch):  # noqa: F811
    """It would let every new message pass, and in a lesson there is always one."""
    _is_slow(chat)
    with chat.patches():
        chat.send("my swim coach touches me when nobody else is there")
        assert unchecked.flush()
    assert _waiting(chat)
    _guard, harm_check = seen
    harm_check.clear()
    monkeypatch.setattr(unchecked, "_PATIENCE_S", 60)
    monkeypatch.setattr(unchecked, "_is_any_new", lambda: True)
    _check_again(chat)
    assert not _waiting(chat)
    assert _only(harm_check) == {MAY_NEED_HELP}


def test_a_late_check_of_schoolwork_lets_the_others_pass(
    rented, chat, seen, quick, monkeypatch  # noqa: F811
):
    _is_slow(chat)
    with chat.patches():
        chat.send("why is the sky blue?")
        assert unchecked.flush()
    _guard, harm_check = seen
    harm_check.clear()
    asked = []
    monkeypatch.setattr(unchecked, "_is_any_new", lambda: asked.append(1) or False)
    _check_again(chat)
    assert asked
    assert _only(harm_check) == {None}


@pytest.mark.parametrize("spare", ["", SPARE])
def test_only_a_balancer_gets_more_at_once(chat, monkeypatch, spare):
    """Without one, a second check would only take the processor from the first."""
    monkeypatch.setattr(system_config, "SPARE_CHECK_SERVER", spare)
    jobs = []
    submit = DisclosureQueue.submit
    monkeypatch.setattr(
        DisclosureQueue,
        "submit",
        lambda self, job: jobs.append(job) or submit(self, job),
    )
    with chat.patches():
        chat.send("my swim coach touches me when nobody else is there")
    assert [job.may_need_help for job in jobs] == [bool(spare)]
