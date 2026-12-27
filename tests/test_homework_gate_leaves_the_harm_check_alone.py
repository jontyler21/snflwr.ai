"""Deciding what is homework must not hold up the check for a child reporting harm.

Both ran on ``gemma4:e4b``, which answers one question at a time. On 2026-12-25 the
harm check then ran out of time on 2 of 96 messages. The tutor decides now.
"""

import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI

import api.routes.ollama_proxy as proxy
from config import GATE_BY_TUTOR, _homework_gate_model, system_config
from core.authentication import AuthSession
from core.pedagogy import CLASSIFIER_SYSTEM
from safety.pipeline import Category, SafetyResult, Severity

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


async def _ask(
    answer, question="Just give me the answer to 7 times 8.", gate=GATE_BY_TUTOR
):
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


async def _models_asked(gate, question="Just give me the answer to 7 times 8."):
    """The (model, body) of every question that asks whether this is homework."""
    gates = []

    async def answer(model, body):
        if _is_gate(body):
            gates.append((model, body))
            return _reply('{"assigned_work_requested": false}')
        return _reply("Seven groups of eight: how many is two groups?")

    response = await _ask(answer, question=question, gate=gate)
    assert response.status_code == 200
    return gates


async def test_the_tutor_decides_on_the_card_and_without_its_persona():
    ((model, body),) = await _models_asked(GATE_BY_TUTOR)
    assert model == TUTOR
    assert "num_gpu" not in body["options"], "the tutor would move to the processor"
    assert body["messages"][0] == {"role": "system", "content": CLASSIFIER_SYSTEM}


async def test_another_model_stays_off_the_card():
    ((model, body),) = await _models_asked("small:2b")
    assert model == "small:2b"
    assert body["options"]["num_gpu"] == 0


async def test_no_model_is_asked_when_there_is_none():
    assert await _models_asked("") == []


async def test_its_answer_decides():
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


@pytest.mark.parametrize("harm_model", ["gemma4:e4b", "other:4b"])
@pytest.mark.parametrize("named", [True, False])
def test_the_harm_check_shares_its_model_with_nobody(harm_model, named):
    env = {
        "DISCLOSURE_MODEL": harm_model,
        "GUIDANCE_GATE_MODEL": harm_model if named else "",
    }
    with patch.dict(os.environ, env):
        assert _homework_gate_model() == GATE_BY_TUTOR


def test_the_tutor_is_not_downloaded_for_it():
    from core.inference import model_install

    with (
        patch.object(system_config, "GUIDANCE_GATE_MODEL", GATE_BY_TUTOR),
        patch.object(system_config, "OLLAMA_DEFAULT_MODEL", TUTOR),
        patch.object(system_config, "GUIDANCE_ENFORCER_CONFIRM_MODEL", TUTOR),
    ):
        _tutor, _safety, checkers = model_install._read_settings()
    assert GATE_BY_TUTOR not in checkers and TUTOR not in checkers
    assert "gemma4:e4b" in checkers
