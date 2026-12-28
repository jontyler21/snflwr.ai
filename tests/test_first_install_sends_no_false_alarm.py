"""A first install must not tell the owner that the safety checks are off.

Measured on an empty PC on 2026-12-27: the API starts before ``./deploy.sh`` downloads
the models, so the owner's first emails were "Safety classifier DISABLED" and
"Disclosure check is behind", and later that both run again. Nothing had been wrong.

Every fault still has to raise them, also one that begins during the first install.
"""

import asyncio
from unittest.mock import MagicMock, patch

import httpx
import pytest

from safety import first_install
from safety.disclosure_health import DisclosureCheckHealth, probe_model_once
from safety.disclosure_semantic import DISCLOSURE_MODEL
from safety.pipeline.classifier import _SemanticClassifier

TUTOR = "snflwr.ai-31b"
BASE = "gemma4:31b"
GUARD = "granite4.1-guardian:8b-q4_K_M"

# As ./deploy.sh and the Kubernetes job download them: the tutor is built last.
NOTHING = ()
BASE_ONLY = (BASE,)
NO_TUTOR_YET = (BASE, GUARD, DISCLOSURE_MODEL)
COMPLETE = (*NO_TUTOR_YET, f"{TUTOR}:latest")


class Home:
    """The two checks of one API process, next to an Ollama that has ``models``."""

    def __init__(self, monkeypatch):
        self.models = NOTHING
        self.reachable = True
        self.plan = MagicMock(tutoring_enabled=True, engine="ollama", tutor_model=TUTOR)
        self.now = 1_000_000.0
        self.emails = []
        monkeypatch.setattr("core.serving_plan.get_plan", lambda: self.plan)
        monkeypatch.setattr("config.system_config.OLLAMA_DEFAULT_MODEL", TUTOR)
        monkeypatch.setattr(first_install.time, "time", lambda: self.now)
        monkeypatch.setattr(
            "core.email_service.email_service.send_operator_alert",
            lambda subject, description: self.emails.append(subject),
        )
        real = httpx.AsyncClient
        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda **kw: real(transport=httpx.MockTransport(self._tags), **kw),
        )
        self.start()

    def start(self):
        client = MagicMock()
        client.check_connection.side_effect = lambda: (self.reachable, "0.30.9")
        client.list_models.side_effect = lambda: (
            self.reachable,
            [{"name": m} for m in self.models] if self.reachable else None,
            None,
        )
        with patch("utils.ollama_client.OllamaClient", return_value=client):
            self.classifier = _SemanticClassifier()
        self.disclosure = DisclosureCheckHealth()

    def _tags(self, _request):
        if not self.reachable:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"models": [{"name": m} for m in self.models]})

    async def look(self, models=None):
        """One round of both background tasks, as the API runs them every minute."""
        if models is not None:
            self.models = models
        rounds = iter([None])

        async def _sleep(_seconds):
            if next(rounds, "stop") == "stop":
                raise asyncio.CancelledError

        with patch("asyncio.sleep", _sleep):
            await self.classifier.run_health_probe()

        async def _answers(_prompt):
            return '{"kind": "none", "why": "schoolwork"}'

        await probe_model_once(_answers, self.disclosure)
        await self.disclosure.drain()


@pytest.fixture
def home(monkeypatch):
    return Home(monkeypatch)


async def test_an_install_that_goes_well_sends_nothing(home):
    for models in (NOTHING, BASE_ONLY, (BASE, GUARD), NO_TUTOR_YET, COMPLETE):
        home.now += 1800
        await home.look(models)
    assert home.classifier.available
    assert home.disclosure.status()["state"] == "available"
    assert home.emails == []


async def test_a_computer_that_restarts_faster_than_ollama_sends_nothing(home):
    await home.look(COMPLETE)
    home.reachable = False
    home.start()
    home.reachable = True
    await home.look()
    assert home.classifier.available
    assert home.emails == []


async def test_a_tutor_without_the_safety_models_is_a_fault_at_once(home):
    """Then a child can write, first install or not."""
    await home.look(NOTHING)
    await home.look((BASE, f"{TUTOR}:latest"))
    assert home.emails == ["Safety classifier DISABLED", "Disclosure check is behind"]
    await home.look(COMPLETE)
    assert home.emails[2:] == [
        "Safety classifier recovered",
        "Disclosure check is running again",
    ]


async def test_ollama_that_does_not_answer_during_the_first_start_is_a_fault(home):
    home.reachable = False
    await home.look()
    assert home.emails == ["Safety classifier DISABLED"]
    await home.look()
    assert len(home.emails) == 1


async def test_a_message_that_was_not_checked_is_a_fault_during_the_first_start(home):
    await home.look(NOTHING)
    home.disclosure.turn_not_checked("HTTP 404")
    await home.disclosure.drain()
    assert home.emails == ["Disclosure check is behind"]


async def test_a_download_that_never_ends_is_reported(home):
    await home.look(BASE_ONLY)
    home.now += first_install._AT_MOST_S - 1
    home.start()  # a restart does not begin a new wait
    await home.look()
    assert home.emails == []
    home.now += 2
    await home.look()
    assert home.emails == ["Safety classifier DISABLED", "Disclosure check is behind"]


async def test_models_that_disappear_later_are_reported_at_once(home):
    await home.look(COMPLETE)
    home.start()
    await home.look(NOTHING)
    assert "Disclosure check is behind" in home.emails
    assert any(s.startswith("Safety classifier") for s in home.emails)


async def test_a_computer_too_small_for_a_tutor_needs_no_safety_models(home):
    """./deploy.sh downloads none there, and nobody can chat."""
    home.plan.tutoring_enabled = False
    home.now += 100 * first_install._AT_MOST_S
    await home.look(NOTHING)
    assert home.emails == []


@pytest.mark.parametrize("engine", ["remote", "vllm"])
def test_a_tutor_outside_ollama_leaves_nothing_to_wait_for(home, engine):
    home.plan.engine = engine
    assert not first_install.still_installing(NOTHING)


def test_in_doubt_the_owner_is_told(monkeypatch):
    def _broken():
        raise RuntimeError("no plan")

    monkeypatch.setattr("core.serving_plan.get_plan", _broken)
    assert not first_install.still_installing(NOTHING)


def test_every_installer_builds_the_tutor_after_the_safety_models():
    """The rule above rests on it."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    deploy = (root / "deploy.sh").read_text(encoding="utf-8")
    tutor = deploy.index('ollama create "$WRAPPED_MODEL"')
    for name in ("SAFETY_MODEL", "DISCLOSURE_MODEL"):
        assert deploy.index(f'ollama pull "${name}"') < tutor
    job = (root / "enterprise/k8s/jobs/install-models.yaml").read_text(encoding="utf-8")
    assert job.index("ollama pull") < job.index("ollama create")
