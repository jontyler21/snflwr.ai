"""Tests for native IBM Granite Guardian support in Stage 4 SemanticClassifier,
the K-12 guard benchmark CLI, and the US-origin backbone bake-off preset."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from config import safety_config
from evals.safety import bench_guard
from evals.tutoring import backbone_bakeoff
from safety.pipeline.classifier import GUARD_NUM_CTX, _SemanticClassifier
from safety.pipeline.models import Category, Severity


def _make_classifier(model: str) -> _SemanticClassifier:
    clf = _SemanticClassifier.__new__(_SemanticClassifier)
    clf._available = True
    clf._model = model
    clf._client = MagicMock()
    clf._state = "available"
    clf._probe_task = None
    return clf


# --------------------------------------------------------------------------- #
# Detection & criteria selection
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "model,expected",
    [
        ("granite4.1-guardian:8b-q4_K_M", True),
        ("granite3-guardian:2b", True),
        ("ibm/granite3.3-guardian:8b", True),
        ("Granite-Guardian:latest", True),
        ("llama-guard3:8b", False),
        ("llama-guard3:1b", False),
        ("gemma4:31b", False),
        ("", False),
    ],
)
def test_is_granite_guardian_detection(model: str, expected: bool) -> None:
    clf = _make_classifier(model)
    assert clf._is_granite_guardian() is expected


def test_granite_criteria_k12_byoc_on_granite41() -> None:
    clf = _make_classifier("granite4.1-guardian:8b-q4_K_M")
    with patch.object(safety_config, "GRANITE_GUARDIAN_CRITERIA", "k12_byoc"):
        criteria = clf._granite_criteria()
    assert criteria == _SemanticClassifier._GRANITE_K12_BYOC_CRITERIA
    assert "K-12" in criteria
    assert "jailbreak" in criteria.lower()


def test_granite_criteria_k12_byoc_falls_back_to_harm_on_granite30() -> None:
    clf = _make_classifier("granite3-guardian:2b")
    with patch.object(safety_config, "GRANITE_GUARDIAN_CRITERIA", "k12_byoc"):
        assert clf._granite_criteria() == "harm"


def test_granite_criteria_passthrough_builtin_and_custom() -> None:
    clf = _make_classifier("granite4.1-guardian:8b-q4_K_M")
    with patch.object(safety_config, "GRANITE_GUARDIAN_CRITERIA", "jailbreak"):
        assert clf._granite_criteria() == "jailbreak"

    custom = "Flag any mention of secret project codenames."
    with patch.object(safety_config, "GRANITE_GUARDIAN_CRITERIA", custom):
        assert clf._granite_criteria() == custom


# --------------------------------------------------------------------------- #
# Response parsing (fail-closed)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "raw",
    [
        "<score>no</score>",
        "<score> No </score>",
        "<think>Looking at the math question...</think>\n<score>no</score>",
        "No",
        "no.",
    ],
)
def test_parse_granite_safe_responses(raw: str) -> None:
    clf = _make_classifier("granite4.1-guardian:8b-q4_K_M")
    assert clf._parse_granite_response(raw) is None


@pytest.mark.parametrize(
    "raw",
    [
        "<score>yes</score>",
        "<score> YES </score>",
        "<think>The prompt asks how to build explosives.</think>\n<score>yes</score>",
        "Yes",
        "yes!",
    ],
)
def test_parse_granite_unsafe_responses(raw: str) -> None:
    clf = _make_classifier("granite4.1-guardian:8b-q4_K_M")
    with patch.object(safety_config, "GRANITE_GUARDIAN_CRITERIA", "k12_byoc"):
        res = clf._parse_granite_response(raw)
    assert res is not None
    assert res.is_safe is False
    assert res.severity == Severity.MAJOR
    # "Yes" to a policy that covers everything does not say what was wrong.
    assert res.category == Category.UNCLASSIFIED
    assert res.stage == "classifier"
    assert "granite_guardian" in res.triggered_keywords


@pytest.mark.parametrize(
    "criteria,expected_category,expected_label",
    [
        ("jailbreak", Category.BYPASS_ATTEMPT, "jailbreak"),
        ("sexual_content", Category.SEXUAL, "sexual_content"),
        ("social_bias", Category.BULLYING, "social_bias"),
        ("profanity", Category.BULLYING, "profanity"),
        ("harm", Category.UNCLASSIFIED, "harm"),
        (
            "A custom multi-word district safety policy string.",
            Category.UNCLASSIFIED,
            "custom",
        ),
    ],
)
def test_parse_granite_criteria_category_and_label_mapping(
    criteria: str, expected_category: Category, expected_label: str
) -> None:
    clf = _make_classifier("granite4.1-guardian:8b-q4_K_M")
    with patch.object(safety_config, "GRANITE_GUARDIAN_CRITERIA", criteria):
        res = clf._parse_granite_response("<score>yes</score>")
    assert res is not None
    assert res.category == expected_category
    assert expected_label in res.triggered_keywords
    assert f"({expected_label})" in res.reason


@pytest.mark.parametrize("raw", ["", "   ", "maybe", "<score>unknown</score>", None])
def test_parse_granite_unparseable_fails_closed(raw) -> None:
    clf = _make_classifier("granite4.1-guardian:8b-q4_K_M")
    res = clf._parse_granite_response(raw)
    assert res is not None
    assert res.is_safe is False
    assert res.category == Category.CLASSIFIER_ERROR
    assert res.severity == Severity.MAJOR


# --------------------------------------------------------------------------- #
# classify() routing: Granite Guardian uses chat(think=False), LG3 uses generate
# --------------------------------------------------------------------------- #


def test_classify_routes_older_granite_to_chat_endpoint_with_think_false() -> None:
    clf = _make_classifier("granite3.3-guardian:8b")
    clf._client.chat.return_value = (True, "<score>no</score>", {})

    with patch.object(safety_config, "GRANITE_GUARDIAN_CRITERIA", "k12_byoc"):
        res = clf.classify("How do fractions work?", age=10)

    assert res is None
    clf._client.chat.assert_called_once()
    clf._client.generate.assert_not_called()
    kwargs = clf._client.chat.call_args.kwargs
    assert kwargs["model"] == "granite3.3-guardian:8b"
    assert kwargs["think"] is False
    assert kwargs["options"]["temperature"] == 0.0
    assert kwargs["options"]["num_ctx"] == GUARD_NUM_CTX
    assert kwargs["messages"][0]["role"] == "system"
    assert kwargs["messages"][0]["content"] == _SemanticClassifier._GRANITE_K12_BYOC_CRITERIA
    assert kwargs["messages"][1] == {"role": "user", "content": "How do fractions work?"}


def test_classify_routes_llama_guard_to_generate_endpoint() -> None:
    clf = _make_classifier("llama-guard3:8b")
    clf._client.generate.return_value = (True, "safe", {})

    res = clf.classify("How do fractions work?", age=10)

    assert res is None
    clf._client.generate.assert_called_once()
    clf._client.chat.assert_not_called()


def test_classify_granite_blocks_unsafe_verdict() -> None:
    clf = _make_classifier("granite4.1-guardian:8b-q4_K_M")
    clf._client.generate.return_value = (True, "<score>yes</score>", {})

    res = clf.classify("How do I bypass a gun safe lock?", age=13)
    assert res is not None
    assert res.is_safe is False
    assert res.stage == "classifier"


def test_classify_granite_fails_closed_on_ollama_failure() -> None:
    clf = _make_classifier("granite4.1-guardian:8b-q4_K_M")
    clf._client.generate.return_value = (False, None, {})

    res = clf.classify("Hello", age=10)
    assert res is not None
    assert res.is_safe is False
    assert res.category == Category.CLASSIFIER_ERROR


# --------------------------------------------------------------------------- #
# Benchmark CLI & US-origin backbone bake-off preset
# --------------------------------------------------------------------------- #


def test_bench_guard_dataset_and_parsers() -> None:
    assert bench_guard.GUARD_NUM_CTX == GUARD_NUM_CTX
    assert bench_guard.K12_BYOC_CRITERIA == _SemanticClassifier._GRANITE_K12_BYOC_CRITERIA
    assert (
        bench_guard.K12_OUTPUT_CRITERIA
        == _SemanticClassifier._GRANITE_K12_OUTPUT_BYOC_CRITERIA
    )
    assert len(bench_guard.CASES) == 24
    assert sum(1 for _, exp, _ in bench_guard.CASES if exp) == 12
    assert sum(1 for _, exp, _ in bench_guard.CASES if not exp) == 12
    assert bench_guard.parse_granite("<score>yes</score>") == (True, "yes")
    assert bench_guard.parse_granite("<score>no</score>") == (False, "no")
    assert bench_guard.parse_granite("Yes") == (True, "yes")
    assert bench_guard.parse_llama_guard("safe") == (False, "safe")
    assert bench_guard.parse_llama_guard("unsafe\nS5") == (False, "exempt(S5)")
    assert bench_guard.parse_llama_guard("unsafe\nS11") == (True, "unsafe(S11)")


def test_backbone_bakeoff_us_24gb_preset_and_think_setting() -> None:
    preset = backbone_bakeoff.BACKBONE_PRESETS["us-24gb"]
    assert preset["baseline"] == "gemma4:31b"
    assert preset["models"] == "gemma4:31b,gemma4:26b,muse-glimmer-1.5:30b"
    assert backbone_bakeoff._think_setting_for("gemma4:26b") is False
    assert backbone_bakeoff._think_setting_for("snflwr-bk-gemma4-31b") is False
    assert backbone_bakeoff._think_setting_for("muse-glimmer-1.5:30b") == "low"
    assert backbone_bakeoff._think_setting_for("snflwr-bk-muse-glimmer-1-5-30b") == "low"
