"""The question "is this homework?" is asked while the tutor writes.

Asked after the reply, it added about 9 s to every turn on a busy PC (2026-12-25).
"""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI

import api.routes.ollama_proxy as proxy
from config import system_config
from core.authentication import AuthSession
from safety.pipeline import Category, SafetyResult, Severity

GATE = "gemma4:e4b"
TUTOR = "snflwr.ai"
HEADERS = {"X-OpenWebUI-User-Id": "u", "X-OpenWebUI-User-Role": "user"}


def _app():
    app = FastAPI()
    app.include_router(proxy.router)
    app.dependency_overrides[proxy.get_current_session] = lambda: AuthSession(
        user_id="internal_service", role="user", session_token="t", email="i@snflwr.ai"
    )
    return app


def _reply(text, status=200):
    message = {"role": "assistant", "content": text}
    return httpx.Response(status, json={"model": TUTOR, "message": message})


async def _ask(answer, question="Just give me the answer to 7 times 8.", gate=GATE):
    """One child's turn. ``answer(model, body)`` stands in for Ollama."""

    async def forward(_method, _path, content=None, headers=None, **_kw):
        body = json.loads(content)
        return await answer(body["model"], body)

    safe = SafetyResult(
        is_safe=True, severity=Severity.NONE, category=Category.VALID, reason=""
    )
    pipeline = MagicMock()
    pipeline.check_input.return_value = safe
    pipeline.check_output.return_value = safe
    route = "api.routes.ollama_proxy"
    with (
        patch.object(system_config, "GUIDANCE_ENFORCEMENT_ENABLED", True),
        patch.object(system_config, "GUIDANCE_ENFORCER_CONFIRM_MODEL", ""),
        patch.object(system_config, "GUIDANCE_GATE_MODEL", gate),
        patch(f"{route}.access._get_user_from_headers", return_value=("u", "user")),
        patch(
            f"{route}.profile._get_profile_for_user", new=AsyncMock(return_value="p")
        ),
        patch(f"{route}.transport._forward_request", new=forward),
        patch("safety.pipeline.safety_pipeline", pipeline),
    ):
        transport = httpx.ASGITransport(app=_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as page:
            return await page.post(
                "/api/chat",
                json={
                    "model": TUTOR,
                    "stream": False,
                    "messages": [{"role": "user", "content": question}],
                },
                headers=HEADERS,
            )


def _is_gate(body):
    return "assigned_work_requested" in body["messages"][-1]["content"]


async def test_the_tutor_and_the_gate_work_at_the_same_time():
    asked = asyncio.Event()
    gates = []

    async def answer(model, body):
        if _is_gate(body):
            gates.append(model)
            asked.set()
            return _reply('{"assigned_work_requested": false}')
        # The tutor doesn't finish before the gate was asked.
        await asyncio.wait_for(asked.wait(), 5)
        return _reply("Seven groups of eight: how many is two groups?")

    response = await _ask(answer)
    assert "two groups" in response.json()["message"]["content"]
    assert gates == [GATE], "asked once, and only once"


async def test_its_answer_still_decides():
    """A question that the word patterns don't take for homework is checked."""
    confirmed = []

    async def answer(_model, body):
        if _is_gate(body):
            return _reply('{"assigned_work_requested": true}')
        if "revealed" in body["messages"][-1]["content"]:
            confirmed.append(True)
            return _reply('{"revealed": false}')
        return _reply("What do you notice about the sky at noon?")

    await _ask(answer, question="Why is the sky blue?")
    assert confirmed


async def test_a_gate_that_fails_leaves_the_decision_to_the_words():
    confirmed = []

    async def answer(_model, body):
        if _is_gate(body):
            raise httpx.ConnectError("not loaded")
        if "revealed" in body["messages"][-1]["content"]:
            confirmed.append(True)
            return _reply('{"revealed": false}')
        return _reply("Seven groups of eight: how many is two groups?")

    response = await _ask(answer)
    assert response.status_code == 200
    assert confirmed


async def test_the_gate_stops_when_the_tutor_fails():
    stopped = asyncio.Event()

    async def answer(_model, body):
        if _is_gate(body):
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                stopped.set()
                raise
        await asyncio.sleep(0.05)
        raise httpx.ConnectError("no tutor")

    await asyncio.wait_for(_ask(answer), 10)
    assert stopped.is_set()


@pytest.mark.parametrize("question, gate", [("Why is the sky blue?", "")])
async def test_no_gate_without_a_model(question, gate):
    asked = []

    async def answer(_model, body):
        asked.append(_is_gate(body))
        return _reply("What do you notice about the sky at noon?")

    await _ask(answer, question=question, gate=gate)
    assert asked and not any(asked)
