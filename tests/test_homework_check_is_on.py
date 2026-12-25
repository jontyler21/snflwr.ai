"""New and upgraded installs check for homework answers given away.

The check existed for months while every install shipped with it off, and the README
read as if it ran. Each way to install has its own default, so each is held here.
"""

import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from config import _homework_gate_model
from safety.disclosure_semantic import warn_if_model_adds_a_load_slot

ROOT = Path(__file__).resolve().parents[1]
SWITCH = "GUIDANCE_ENFORCEMENT_ENABLED"


def test_on_without_any_setting():
    code = (ROOT / "config.py").read_text(encoding="utf-8")
    assert re.findall(rf'os\.getenv\(\s*"{SWITCH}",\s*"(\w+)"', code) == ["true"]


@pytest.mark.parametrize("stack", ["docker-compose.home.yml", "docker-compose.yml"])
def test_on_in_docker(stack):
    text = (ROOT / "docker/compose" / stack).read_text(encoding="utf-8")
    env = yaml.safe_load(text)["services"]["snflwr-api"]["environment"]
    assert f"{SWITCH}=${{{SWITCH}:-true}}" in env


def test_on_in_kubernetes():
    text = (ROOT / "enterprise/k8s/configmap.yaml").read_text(encoding="utf-8")
    settings = next(d for d in yaml.safe_load_all(text) if d and "data" in d)["data"]
    assert settings[SWITCH] == "true"


@pytest.mark.parametrize(
    "env, model",
    [
        ({}, "gemma4:e4b"),
        # What .env files of earlier versions say.
        ({"GUIDANCE_GATE_MODEL": ""}, "gemma4:e4b"),
        # The model that is loaded anyway: another one could push the tutor out.
        ({"GUIDANCE_GATE_MODEL": "", "DISCLOSURE_MODEL": "other:4b"}, "other:4b"),
        ({"GUIDANCE_GATE_MODEL": "mine:2b", "DISCLOSURE_MODEL": "o:4b"}, "mine:2b"),
        ({"GUIDANCE_GATE_MODEL": "none"}, ""),
    ],
)
def test_which_model_decides_what_is_homework(env, model):
    clean = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GUIDANCE_GATE_MODEL", "DISCLOSURE_MODEL")
    }
    with patch.dict(os.environ, {**clean, **env}, clear=True):
        assert _homework_gate_model() == model


def test_no_model_for_it_is_no_extra_model():
    with patch.dict(os.environ, {"GUIDANCE_GATE_MODEL": "none"}):
        assert warn_if_model_adds_a_load_slot() is None
