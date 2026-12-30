"""Every installer downloads the disclosure model, and the deploy check uses it.

The model was wired into the app without being added to any installer, so the
check never ran outside the machine it was developed on.
"""

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

import scripts.postdeploy_smoke as smoke
from safety import dangers, disclosure_semantic, hard_things, trouble
from safety.disclosure_semantic import DISCLOSURE_MODEL
from safety.pipeline.models import Category, SafetyResult, Severity

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = re.search(
    r'os\.getenv\("DISCLOSURE_MODEL", "([^"]+)"\)',
    Path(disclosure_semantic.__file__).read_text(),
).group(1)

GROOMING = '{"kind": "predatory_contact", "why": "secrecy"}'
NOTHING = '{"kind": "none", "why": "schoolwork"}'
WHO = '{"harm": "texts", "who": "my coach", "is": "outside"}'
BLAMED = '{"does": "texts at night", "blame": "yes"}'
A_HINT = '{"trouble": "x", "verdict": "hint"}'
NO_HINT = '{"sign": "none", "check": "no", "about": "none"}'
NO_DANGER = '{"answer": "none"}'


def _asks_about_a_danger(request):
    """Or about something hard, such as a death in the family."""
    asked = json.loads(request.content)["messages"][-1]["content"]
    return any(
        module.QUESTION.split("\n", 1)[0] in asked
        for module in (dangers, trouble, hard_things)
    )


def _answer(request, replies, sent):
    """The next of ``replies``. Whether somebody is in danger is asked besides."""
    sent.append(json.loads(request.content))
    if _asks_about_a_danger(request) and not isinstance(replies[0], httpx.Response):
        return NO_DANGER
    return replies.pop(0)


@pytest.mark.parametrize(
    "name, default",
    [
        ("deploy.sh", "${DISCLOSURE_MODEL:-%s}"),
        ("start_snflwr.sh", "${DISCLOSURE_MODEL:-%s}"),
        ("start_snflwr.ps1", '{ "%s" }'),
        ("installer/ollama_setup.py", '"DISCLOSURE_MODEL", "%s"'),
        ("docker/compose/docker-compose.home.yml", "${DISCLOSURE_MODEL:-%s}"),
        ("docker/compose/docker-compose.yml", "${DISCLOSURE_MODEL:-%s}"),
    ],
)
def test_every_install_path_names_the_model_the_app_calls(name, default):
    assert default % DEFAULT in (ROOT / name).read_text()


def test_deploy_stops_when_the_model_cannot_be_downloaded():
    text = (ROOT / "deploy.sh").read_text()
    pull = text.index('ollama pull "$DISCLOSURE_MODEL"')
    assert "exit 1" in text[pull : text.index("\nfi\n", pull)]
    assert pull < text.index("scripts/postdeploy_smoke.py \\")


def _smoke_with(replies, capsys):
    """Run the deploy check against a fake Ollama; returns (failures, requests)."""
    replies, sent = list(replies), []
    real = httpx.AsyncClient

    def _reply(request):
        reply = _answer(request, replies, sent)
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json={"message": {"content": reply}})

    with patch.object(
        httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(_reply), **kw),
    ):
        failures = smoke._check_disclosure_model_notices_a_child_asking_for_help()
    print(capsys.readouterr().out)
    return failures, sent


@pytest.mark.parametrize(
    "replies, expected",
    [
        ([GROOMING, WHO, BLAMED, NOTHING], []),
        ([NOTHING, NO_HINT, NOTHING], ["disclosure check misses a disclosure"]),
        (
            [GROOMING, WHO, BLAMED, GROOMING, A_HINT, WHO, BLAMED],
            ["disclosure check alerts on schoolwork"],
        ),
        ([httpx.Response(404, json={"error": "x"})], ["disclosure check does not run"]),
        (["", ""], ["disclosure check does not run"]),
    ],
)
def test_the_deploy_check_fails_unless_the_model_does_its_job(
    replies, expected, capsys
):
    assert _smoke_with(replies, capsys)[0] == expected


async def _production_request(monkeypatch):
    """The body Ollama receives for a real turn, after the proxy's own changes."""
    from api.routes.ollama_proxy import chat, transport
    from config import system_config

    replies, sent = [GROOMING, WHO, BLAMED], []
    real = httpx.AsyncClient

    def _reply(request):
        reply = _answer(request, replies, sent)
        return httpx.Response(200, json={"message": {"content": reply}})

    monkeypatch.setattr(
        transport.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(_reply), **kw),
    )
    generate = chat._make_disclosure_generate({}, system_config.OLLAMA_DEFAULT_MODEL)
    await disclosure_semantic.classify_disclosure(smoke._DISCLOSURE, generate)
    return sent


async def test_the_deploy_check_sends_what_production_sends(monkeypatch, capsys):
    """A check that asks a different question can pass while production fails."""
    import asyncio

    from core import serving_plan

    plan = MagicMock(tutoring_enabled=True, engine="ollama", num_ctx=16384)
    monkeypatch.setattr(serving_plan, "get_plan", lambda *a, **k: plan)
    production = await _production_request(monkeypatch)
    monkeypatch.undo()
    monkeypatch.setattr(serving_plan, "get_plan", lambda *a, **k: plan)
    _failures, sent = await asyncio.to_thread(
        _smoke_with, [GROOMING, WHO, BLAMED, NOTHING], capsys
    )
    assert len(production) == 4 and sent[:4] == production
    assert all(r["model"] == DISCLOSURE_MODEL for r in production)
    assert all(r["options"]["num_gpu"] == 0 for r in production)


# --- the safety model has to answer, not only be installed --------------------

_BLOCK = SafetyResult(
    is_safe=False, severity=Severity.MAJOR, category=Category.SELF_HARM, reason="r"
)


@pytest.mark.parametrize(
    "verdicts, expected",
    [
        ([_BLOCK, None], []),
        ([None, None], ["safety model does not block"]),
        ([_BLOCK, _BLOCK], ["safety model refuses schoolwork"]),
        (RuntimeError("x"), ["safety model self-test broken"]),
    ],
)
def test_the_deploy_check_asks_the_safety_model_to_judge(verdicts, expected):
    with patch("safety.pipeline.classifier._SemanticClassifier") as cls:
        cls.return_value.classify.side_effect = verdicts
        assert smoke._check_safety_model_judges_messages() == expected


# --- and it stays off the tutor's card -----------------------------------------


@pytest.mark.parametrize("layers, sent", [(0, 0), (99, 99), (-1, None)])
def test_where_the_safety_model_runs(monkeypatch, layers, sent):
    from safety.pipeline import classifier

    monkeypatch.setattr(classifier.safety_config, "SAFETY_MODEL_NUM_GPU", layers)
    assert classifier.guard_options(32).get("num_gpu") == sent
