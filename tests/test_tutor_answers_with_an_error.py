"""Ollama can answer a child's message with an error in place of the tutor.

It does when the tutor can't be loaded or isn't installed, and it writes an error into the
answer when the model stops half way. The child then has to read that the tutor isn't
available, and gets the help lines. An empty answer says nothing.
"""

import json

import httpx
import pytest

from api.routes.ollama_proxy import transport
from utils.circuit_breaker import ollama_circuit

WORD = json.dumps({"message": {"role": "assistant", "content": "Plants "}}).encode()
BROKE_OFF = b'{"error": "model runner has unexpectedly stopped"}'
ABOUT_ERRORS = json.dumps(
    {"message": {"role": "assistant", "content": 'Print the "error" text.'}}
).encode()


def _ollama_answers(monkeypatch, status, content):
    client = httpx.AsyncClient
    server = httpx.MockTransport(lambda _: httpx.Response(status, content=content))
    monkeypatch.setattr(
        transport.httpx, "AsyncClient", lambda **_: client(transport=server)
    )
    monkeypatch.setattr(transport, "_engine_is_vllm", lambda: False)
    ollama_circuit.reset()


async def _turn(received):
    body = json.dumps({"model": "snflwr.ai", "messages": []}).encode()
    async for line in transport._stream_chunks_from_ollama(body, {}):
        received.append(line.strip())


@pytest.mark.parametrize(
    "status, content",
    [
        (404, b'{"error": "model \'snflwr.ai\' not found"}'),
        (500, b'{"error": "llama runner process has terminated"}'),
        (500, b"{}"),
    ],
)
async def test_an_error_is_not_an_answer(monkeypatch, status, content):
    _ollama_answers(monkeypatch, status, content)
    received = []
    with pytest.raises(httpx.ConnectError):
        await _turn(received)
    assert received == []


@pytest.mark.parametrize("end", [b"", b"\n"])
async def test_an_answer_that_breaks_off(monkeypatch, end):
    _ollama_answers(monkeypatch, 200, WORD + b"\n" + BROKE_OFF + end)
    received = []
    with pytest.raises(httpx.ConnectError):
        await _turn(received)
    assert received == [WORD]


async def test_a_lesson_about_errors_is_an_answer(monkeypatch):
    _ollama_answers(monkeypatch, 200, ABOUT_ERRORS + b"\n")
    received = []
    await _turn(received)
    assert received == [ABOUT_ERRORS]
