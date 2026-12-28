"""A child who writes while the tutor is being loaded gets an answer.

On the reference PC a message sent during a stuck load got none within 90 s.
"""

import asyncio
import json

import httpx
import pytest

from api.routes.ollama_proxy import chat, transport
from core.proxy_messages import STARTING_MESSAGE, TIMEOUT_MESSAGE
from utils.circuit_breaker import ollama_circuit

LINE = b'{"message":{"content":"Hi"},"done":true}\n'


class SlowOllama(httpx.AsyncBaseTransport):
    """Sends its first word once ``loaded`` is set."""

    def __init__(self):
        self.loaded = asyncio.Event()
        self.answered = False
        self.hung_up = False

    async def handle_async_request(self, request):
        try:
            await self.loaded.wait()
        except asyncio.CancelledError:
            self.hung_up = True
            raise
        self.answered = True
        return httpx.Response(200, content=LINE)


@pytest.fixture
def ollama(monkeypatch):
    server = SlowOllama()
    client = httpx.AsyncClient
    monkeypatch.setattr(
        transport.httpx, "AsyncClient", lambda **_: client(transport=server)
    )
    monkeypatch.setattr(transport, "_FIRST_WORD_S", 0.05)
    monkeypatch.setattr(transport, "_engine_is_vllm", lambda: False)
    ollama_circuit.reset()
    return server


async def _turn():
    body = json.dumps({"model": "snflwr.ai", "messages": []}).encode()
    return [c async for c in transport._stream_chunks_from_ollama(body, {})]


async def test_the_child_is_told_and_the_load_goes_on(ollama):
    failures = ollama_circuit._failure_count
    with pytest.raises(transport.TutorNotReady):
        await _turn()
    assert not ollama.hung_up  # hanging up makes Ollama give up the load
    assert ollama_circuit._failure_count == failures

    ollama.loaded.set()
    await asyncio.wait_for(asyncio.gather(*transport._still_loading), 1)
    assert ollama.answered
    assert not transport._still_loading
    assert await _turn()  # the next try


async def test_an_ollama_that_dies_meanwhile_is_not_an_unhandled_error(
    ollama, monkeypatch
):
    async def _dies(_request):
        await asyncio.sleep(0.1)
        raise httpx.ReadError("gone")

    monkeypatch.setattr(ollama, "handle_async_request", _dies)
    with pytest.raises(transport.TutorNotReady):
        await _turn()
    await asyncio.wait_for(asyncio.gather(*transport._still_loading), 1)


async def test_the_load_goes_on_after_stop(ollama, monkeypatch):
    """The next question would wait for the whole load again."""
    monkeypatch.setattr(transport, "_FIRST_WORD_S", 60)
    turn = asyncio.create_task(_turn())
    await asyncio.sleep(0.05)
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn
    assert not ollama.hung_up
    assert len(transport._still_loading) == 1

    ollama.loaded.set()
    await asyncio.wait_for(asyncio.gather(*transport._still_loading), 1)
    assert ollama.answered
    assert not transport._still_loading


@pytest.mark.parametrize(
    "error, message",
    [
        (transport.TutorNotReady("x"), STARTING_MESSAGE),
        (httpx.ReadTimeout("x"), TIMEOUT_MESSAGE),
    ],
)
def test_what_the_child_reads(error, message):
    assert chat._too_slow_message(error) == message
