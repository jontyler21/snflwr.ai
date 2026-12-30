"""Tests for utils/observability.py and the one log line that a turn leaves."""

from pathlib import Path

import utils.observability as obs
from config import system_config

ROOT = Path(__file__).resolve().parents[1]


def test_age_band_buckets():
    assert obs.age_band(9) == "<13"
    assert obs.age_band(13) == "13-17"
    assert obs.age_band(17) == "13-17"
    assert obs.age_band(18) == "18+"
    assert obs.age_band(None) == "unknown"
    assert obs.age_band("oops") == "unknown"


def test_hash_profile_is_stable_and_not_raw(monkeypatch):
    monkeypatch.setattr(system_config, "JWT_SECRET_KEY", "s" * 64)
    first = obs.hash_profile("prof_123")
    assert first == obs.hash_profile("prof_123") != "prof_123"
    assert len(first) == 32
    monkeypatch.setattr(system_config, "JWT_SECRET_KEY", "t" * 64)
    assert obs.hash_profile("prof_123") != first
    assert obs.hash_profile(None) == "anon"


def test_pedagogy_log_line_carries_the_gate_used():
    """A gate that times out falls back to the weaker regex SILENTLY and FAST, so
    latency cannot reveal it. The per-turn log line must carry `gate=` (llm vs
    regex_fallback) or that regression is invisible (needed to watch the #326
    disclosure queue, which shares the gate's model)."""
    src = (ROOT / "api/routes/ollama_proxy/chat.py").read_text()
    assert "pedagogy: action=%s attempts=%d revet=%s gate=%s" in src
    assert '"gate": getattr(meta, "gate", "none")' in src


def test_no_store_for_usage_records_of_children_comes_back():
    """It kept a line for every turn of a child, outside the deletion schedule."""
    for name in (
        "requirements.txt",
        "requirements.lock",
        "config.py",
        "docker/compose/docker-compose.yml",
        ".env.production.example",
    ):
        assert "langfuse" not in (ROOT / name).read_text(encoding="utf-8").lower(), name
