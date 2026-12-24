"""What the Kubernetes model-install Job is told to pull and build."""

import pytest

from core.inference import model_install
from core.inference.modelfile import load
from core.serving_plan import (
    CERTIFIED_BACKBONES,
    _serving_num_ctx,
    fingerprint_system_prompt,
)

TUTOR = CERTIFIED_BACKBONES[0]
GUARDIAN = "granite4.1-guardian:8b-q4_K_M"


def _plan(tmp_path, tutor=TUTOR.model, safety=GUARDIAN, vram_gb=24.0):
    model_install.write_plan(tmp_path, tutor, safety, vram_gb)
    builds = {
        path.with_suffix(".name").read_text().strip(): path
        for path in (tmp_path / "create").glob("*.modelfile")
    }
    return (tmp_path / "pull.txt").read_text().splitlines(), builds


def test_tutor_is_built_on_its_certified_base(tmp_path):
    pulls, builds = _plan(tmp_path)
    assert pulls == [TUTOR.base, GUARDIAN]
    assert list(builds) == [TUTOR.model]
    text = builds[TUTOR.model].read_text()
    assert [line for line in text.splitlines() if line.startswith("FROM ")] == [
        f"FROM {TUTOR.base}"
    ]


def test_tutor_keeps_the_shipped_persona_and_the_window_the_app_asks_for(tmp_path):
    _, builds = _plan(tmp_path)
    spec = load(builds[TUTOR.model])
    assert fingerprint_system_prompt(spec.persona) == TUTOR.serving_sha256
    # Another window makes Ollama load the tutor a second time, into a full GPU.
    assert spec.num_ctx == _serving_num_ctx(TUTOR)


def test_tutor_is_placed_on_the_gpu(tmp_path):
    """gemma4 images can carry `num_gpu 0`, which FROM inherits."""
    _, builds = _plan(tmp_path)
    placed = [
        line
        for line in builds[TUTOR.model].read_text().splitlines()
        if line.startswith("PARAMETER num_gpu ")
    ]
    assert placed == ["PARAMETER num_gpu 99"]


def test_cpu_pinned_classifier_is_built_not_pulled(tmp_path):
    name = "granite4.1-guardian-cpu:latest"
    pulls, builds = _plan(tmp_path, safety=name)
    assert pulls == [TUTOR.base, GUARDIAN]
    assert set(builds) == {TUTOR.model, name}
    assert builds[name].read_text().splitlines()[:2] == [
        f"FROM {GUARDIAN}",
        "PARAMETER num_gpu 0",
    ]


def test_uncertified_tutor_is_refused(tmp_path):
    """The app would refuse to tutor with it, after a 20 GB download."""
    with pytest.raises(model_install.InstallError, match="certified"):
        _plan(tmp_path, tutor="snflwr.ai")


@pytest.mark.parametrize("vram_gb", [0.0, 16.0])
def test_too_small_a_card_is_refused(tmp_path, vram_gb):
    with pytest.raises(model_install.InstallError, match="INFERENCE_VRAM_GB"):
        _plan(tmp_path, vram_gb=vram_gb)


def test_main_reads_the_deployment_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("INFERENCE_VRAM_GB", "24")
    monkeypatch.setattr(model_install, "_settings", lambda: (TUTOR.model, GUARDIAN, []))
    assert model_install.main([str(tmp_path)]) == 0
    assert (tmp_path / "pull.txt").exists()


def test_main_explains_a_refusal(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("INFERENCE_VRAM_GB", "8")
    monkeypatch.setattr(model_install, "_settings", lambda: (TUTOR.model, GUARDIAN, []))
    assert model_install.main([str(tmp_path)]) == 1
    assert "INFERENCE_VRAM_GB" in capsys.readouterr().err


def test_every_other_checker_is_downloaded_once(tmp_path):
    """The app skips a check whose model is missing, so a child disclosing harm
    would go unnoticed."""
    model_install.write_plan(
        tmp_path, TUTOR.model, GUARDIAN, 24.0, ["gemma4:e4b", "", "gemma4:e4b"]
    )
    assert (tmp_path / "pull.txt").read_text().splitlines() == [
        TUTOR.base,
        GUARDIAN,
        "gemma4:e4b",
    ]


def test_the_deployment_needs_the_disclosure_and_adjudicator_models():
    from safety.disclosure_semantic import DISCLOSURE_MODEL
    from safety.speech_act_adjudicator import ADJUDICATOR_MODEL

    *_, checkers = model_install._settings()
    assert {DISCLOSURE_MODEL, ADJUDICATOR_MODEL} <= set(checkers)
