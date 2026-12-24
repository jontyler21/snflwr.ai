"""A first `./deploy.sh` on a clean machine has to finish.

Measured 2026-12-23 on a fresh clone in Docker: it exited 1 every time.

* The post-deploy check asks the safety classifier and the reveal confirm to do
  their jobs, and it ran before the section that downloads those models.
* The host asks `core.serving_plan` which tutor to build. Importing it pulled in
  the whole application, so a host Python without the app's packages crashed and
  deploy.sh went on as if no tutor fitted the hardware, whatever the card.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

import scripts.postdeploy_smoke as smoke
from core.serving_plan import CERTIFIED_BACKBONES, GPU_RESERVE_GB, ServingPlan

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = (ROOT / "deploy.sh").read_text(encoding="utf-8")


def _plan(enabled: bool) -> ServingPlan:
    return ServingPlan(
        engine="ollama",
        tutor_model="snflwr.ai-31b" if enabled else None,
        quality_tier="certified" if enabled else "unsupported",
        tutoring_enabled=enabled,
        num_ctx=16384 if enabled else 0,
        max_concurrent_requests=1,
        reason="test",
        vram_gb=0.0,
        memory_gb=16.0,
    )


@pytest.fixture
def model_checks(monkeypatch):
    """Stub every check that needs a model and record which ones ran."""
    ran = []
    monkeypatch.setattr(smoke, "_load_the_models", dict)
    for name in (
        "_check_the_running_prompt_is_the_certified_one",
        "_check_safety_model_is_the_configured_one",
        "_check_confirm_actually_detects_a_reveal",
        "_check_ollama_can_still_reach_the_gpu",
        "_check_the_child_is_not_waiting_longer_than_the_bar",
    ):
        monkeypatch.setattr(smoke, name, lambda name=name: ran.append(name) or [])
    return ran


def test_models_are_downloaded_before_they_are_checked():
    check = DEPLOY.index("docker exec snflwr-api python scripts/postdeploy_smoke.py")
    assert DEPLOY.index('ollama pull "$BASE_MODEL"') < check
    assert DEPLOY.index('ollama pull "$SAFETY_MODEL"') < check
    assert DEPLOY.index('ollama create "$WRAPPED_MODEL"') < check


@pytest.mark.parametrize(
    "code",
    [
        "from core.serving_plan import CERTIFIED_BACKBONES, baked_num_ctx_for",
        "from resource_detection import recommend_base_model, recommend_num_ctx",
    ],
)
def test_host_lookups_need_only_the_standard_library(code):
    # -S leaves site-packages off the path, like a machine that has only Python.
    out = subprocess.run(
        [sys.executable, "-S", "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=ROOT,
    )
    assert out.returncode == 0, out.stderr[-2000:]


def test_the_certified_tutor_is_found_without_the_app_installed():
    entry = CERTIFIED_BACKBONES[0]
    out = subprocess.run(
        [
            sys.executable,
            "-S",
            "scripts/certified_tutor.py",
            "--vram-gb",
            str(entry.vram_gb + GPU_RESERVE_GB),
            "--format",
            "model",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=ROOT,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip() == entry.model


def test_deploy_stops_when_the_tutor_cannot_be_determined():
    failed = re.search(
        r'elif \[\[ "\$CERT_RC" -eq 3 \]\].*?\nelse\n(.*?)\nfi\n', DEPLOY, re.DOTALL
    )
    assert failed, "deploy.sh no longer branches on the registry's exit code"
    assert "exit 1" in failed.group(1)


def test_a_box_that_cannot_tutor_skips_the_absent_models(monkeypatch, model_checks):
    monkeypatch.setattr("core.serving_plan.get_plan", lambda refresh: _plan(False))
    assert smoke.main(["--tutoring-off"]) == 0
    assert model_checks == []


def test_a_tutor_that_is_still_served_is_checked(monkeypatch, model_checks):
    monkeypatch.setattr("core.serving_plan.get_plan", lambda refresh: _plan(True))
    smoke.main(["--tutoring-off"])
    assert len(model_checks) == 5


def test_refusing_to_tutor_is_not_a_pass_without_the_flag(monkeypatch, model_checks):
    monkeypatch.setattr("core.serving_plan.get_plan", lambda refresh: _plan(False))
    smoke.main([])
    assert len(model_checks) == 5


def test_core_still_exports_its_managers():
    import core
    from core.authentication import AuthenticationManager

    assert core.AuthenticationManager is AuthenticationManager
    with pytest.raises(AttributeError):
        core.NoSuchManager
