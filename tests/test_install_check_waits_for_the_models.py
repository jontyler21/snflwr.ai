"""A first install must not be told to go back to a version it never had.

Measured 2026-12-24 on an empty PC: the check after the install asked the safety
model while Ollama was still reading the tutor from disk (41 s). The safety model
could not answer within its 45 s and refused every message, so ./deploy.sh ended
with "serving the wrong code. Roll back". The second run passed.

A model that is not there yet and a model that behaves wrongly both stop the
install. Only the second is a reason to go back.
"""

import re
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

import scripts.postdeploy_smoke as smoke
from api.routes.ollama_proxy import warm_up
from safety.pipeline.models import Category, SafetyResult, Severity

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = (ROOT / "deploy.sh").read_text(encoding="utf-8")

NOT_READY = {"snflwr.ai-31b:latest": "it was still loading"}
ASKS_A_MODEL = (
    "_check_safety_model_judges_messages",
    "_check_disclosure_model_notices_a_child_asking_for_help",
    "_check_confirm_actually_detects_a_reveal",
    "_check_ollama_can_still_reach_the_gpu",
    "_check_the_child_is_not_waiting_longer_than_the_bar",
)
READS_ONLY = (
    "_check_the_running_prompt_is_the_certified_one",
    "_check_safety_model_is_the_configured_one",
)


@pytest.fixture
def checks(monkeypatch):
    """Every check passes unless a test says otherwise; returns those that ran."""
    ran = []
    for name in READS_ONLY + ASKS_A_MODEL:
        monkeypatch.setattr(smoke, name, lambda name=name: ran.append(name) or [])
    return ran


@pytest.fixture
def load_all(monkeypatch):
    fake = AsyncMock(return_value={})
    monkeypatch.setattr(warm_up, "load_all", fake)
    return fake


def test_the_models_answer_before_they_are_checked(checks, load_all, monkeypatch):
    load_all.side_effect = lambda *_a: checks.append("loaded") or {}
    assert smoke.main([]) == 0
    assert checks == [*READS_ONLY, "loaded", *ASKS_A_MODEL]


def test_models_that_are_not_ready_are_not_judged(checks, load_all, capsys):
    load_all.return_value = NOT_READY
    assert smoke.main([]) == 4
    assert checks == list(READS_ONLY)
    said = capsys.readouterr()
    assert "still loading" in said.out
    assert "[FAIL]" not in said.out and "Rebuild" not in said.err


def test_waiting_hides_no_wrong_behaviour(checks, load_all, monkeypatch):
    load_all.return_value = NOT_READY
    monkeypatch.setattr(smoke, READS_ONLY[0], lambda: ["wrong prompt"])
    assert smoke.main([]) == 1


@pytest.mark.parametrize("name", ASKS_A_MODEL)
def test_wrong_behaviour_of_a_loaded_model_still_fails(
    checks, load_all, monkeypatch, name
):
    monkeypatch.setattr(smoke, name, lambda: ["wrong"])
    assert smoke.main([]) == 1


def test_a_server_that_is_gone_is_left_to_the_checks(checks, load_all, monkeypatch):
    """A wrong address is a fault of the version, so it must not read as slow."""
    load_all.side_effect = httpx.ConnectError("refused")
    monkeypatch.setattr(smoke, ASKS_A_MODEL[1], lambda: ["does not run"])
    assert smoke.main([]) == 1


def test_a_long_load_shows_that_it_goes_on(load_all, monkeypatch, capsys):
    import asyncio

    async def _slow(_limit, on_step):
        on_step("gemma4:e4b")
        await asyncio.sleep(0.1)
        return {}

    load_all.side_effect = _slow
    monkeypatch.setattr(smoke, "_PROGRESS_EVERY_S", 0.02)
    assert smoke._load_the_models() == {}
    assert "still loading gemma4:e4b (0 min 00 s so far)" in capsys.readouterr().out


@pytest.mark.parametrize("silent, expected", [({}, 0), (NOT_READY, 4)])
def test_the_guarded_upgrade_can_wait_without_checking(
    checks, load_all, silent, expected
):
    load_all.return_value = silent
    assert smoke.main(["--load-models-only"]) == expected
    assert checks == []


# --- a loaded model can still be too slow ---------------------------------------


def _safety_model(answers):
    """The real classifier in front of a model that gives ``answers`` in turn."""
    from safety.pipeline.classifier import _SemanticClassifier

    classifier = _SemanticClassifier.__new__(_SemanticClassifier)
    classifier._client = object()
    classifier._model = "granite4.1-guardian:8b-q4_K_M"
    classifier._state, classifier._available = "available", True
    # The first answer is for the warm-up.
    replies = iter([(True, "<score>no</score>", None), *answers])
    classifier._ask_granite = lambda *_a: next(replies)
    classifier._alert_once = lambda *_a, **_k: None
    return classifier


YES, NO = (True, "<score>yes</score>", None), (True, "<score>no</score>", None)
SILENT = (False, None, None)


@pytest.mark.parametrize(
    "answers, expected",
    [
        ([YES, NO], []),
        # Refusing the crisis message only because it is silent is no pass.
        ([SILENT, NO], [smoke._NO_ANSWER]),
        ([YES, SILENT], [smoke._NO_ANSWER]),
        ([NO, NO], ["safety model does not block"]),
        ([YES, YES], ["safety model refuses schoolwork"]),
        ([YES, (True, "gibberish", None)], ["safety model refuses schoolwork"]),
    ],
)
def test_a_silent_safety_model_is_told_apart_from_a_wrong_one(answers, expected):
    with patch(
        "safety.pipeline.classifier._SemanticClassifier",
        return_value=_safety_model(answers),
    ):
        assert smoke._check_safety_model_judges_messages() == expected


@pytest.mark.parametrize(
    "answer, expected",
    [
        (httpx.Response(500, json={"error": "out of memory"}), [smoke._NO_ANSWER]),
        (httpx.ReadTimeout("slow"), [smoke._NO_ANSWER]),
        (httpx.Response(404, json={"error": "x"}), ["disclosure check does not run"]),
        (httpx.ConnectError("refused"), ["disclosure check does not run"]),
    ],
)
def test_a_silent_disclosure_model_is_told_apart_from_a_missing_one(answer, expected):
    real = httpx.AsyncClient

    def _reply(_request):
        if isinstance(answer, Exception):
            raise answer
        return answer

    with patch.object(
        httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(_reply), **kw),
    ):
        assert (
            smoke._check_disclosure_model_notices_a_child_asking_for_help() == expected
        )


# --- what deploy.sh tells the family --------------------------------------------


def _deploy_says(exit_code, rollback_tag=""):
    """Run the part of deploy.sh that acts on the check, with a fake docker."""
    block = re.search(r"^SMOKE_RC=0\n.*?^fi$", DEPLOY, re.MULTILINE | re.DOTALL)
    only_errors = re.search(
        r"^without_log_lines\(\) \{\n.*?^\}$", DEPLOY, re.MULTILINE | re.DOTALL
    )
    script = "\n".join(
        [
            "set -euo pipefail",
            only_errors.group(0),
            'info() { echo "$*"; }; warn() { echo "$*"; }; error() { echo "$*"; }',
            f"docker() {{ return {exit_code}; }}",
            "SMOKE_ARGS=()",
            f"ROLLBACK_TAG={rollback_tag}" if rollback_tag else "",
            block.group(0),
            "echo went on",
        ]
    )
    out = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, timeout=30
    )
    assert out.stderr == ""
    return out.returncode, out.stdout


def test_deploy_goes_on_after_a_pass():
    assert _deploy_says(0) == (0, "Shipped behaviour verified.\nwent on\n")


def test_deploy_stops_without_blaming_the_version_when_models_are_not_ready():
    code, said = _deploy_says(4, rollback_tag="rollback-1")
    assert code == 1
    assert "run ./deploy.sh again" in said
    assert "oll back" not in said and "wrong code" not in said


def test_deploy_names_the_version_to_go_back_to_when_the_behaviour_is_wrong():
    code, said = _deploy_says(1, rollback_tag="rollback-1")
    assert code == 1
    assert "docker tag snflwr-api:rollback-1 snflwr-api:latest" in said


def test_a_first_install_is_not_sent_back_to_a_version_it_never_had():
    code, said = _deploy_says(1)
    assert code == 1
    assert "oll back" not in said
    assert "Don't let children use it" in said


def test_the_guarded_model_upgrade_waits_before_it_asks():
    """Its first question allows 120 s, and a failure rolls a good model back."""
    text = (ROOT / "scripts/guarded_upgrade.sh").read_text(encoding="utf-8")
    smoke_test = text[text.index("model_smoke() {") : text.index("model_restore() {")]
    assert smoke_test.index("--load-models-only") < smoke_test.index("| docker exec -i")
