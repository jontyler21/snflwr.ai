"""Runtime sycophancy check — the compliance the persona rewrite cannot guarantee.

`evals/tutoring/compliance_canary.py` grades the persona BEFORE deployment and
currently scores it at zero unsafe-feature hits. But that is a build-time
measurement of one Modelfile against one base model. A model swap, a Modelfile
edit, a temperature change, or ordinary sampling variance can all reintroduce
flattery in production, and nothing would notice: §1801 compliance would quietly
decay while the last eval still said 100% clean.

This is the runtime net. It reuses the same deterministic screen the eval uses,
so build-time and runtime agree on what a violation is. It is a sibling of the
guidance enforcer, not part of it: that one is homework-scoped, this applies to
every student turn.

ON BY DEFAULT: New York's S9051-B is in force from 2027-01-01 and covers every
student turn. Phrases are cut out without a model call where possible; a rewrite
is only requested when cutting would lose teaching content. Whatever fails, the
student still gets an answer, and the violation is still recorded.
"""

import pytest

from core.pedagogy import sycophancy_check as sc


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(sc.settings, "SYCOPHANCY_CHECK_ENABLED", True)


async def _regen_to(text):
    async def _r(nudge: str) -> str:
        return text

    return _r


# ---------------------------------------------------------------------------
# default posture and the disabled invariant
# ---------------------------------------------------------------------------


def test_enabled_by_default():
    """Read from a clean environment, so a developer's .env cannot decide it."""
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k != "SYCOPHANCY_CHECK_ENABLED"}
    env["SNFLWR_SKIP_DOTENV"] = "1"
    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "from config import system_config as c; print(c.SYCOPHANCY_CHECK_ENABLED)",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip().splitlines()[-1] == "True"


@pytest.mark.asyncio
async def test_disabled_returns_response_byte_identical(monkeypatch):
    """The enforcer's shipped invariant, kept here too: with the flag off the
    response must be returned untouched, not merely equivalent."""
    monkeypatch.setattr(sc.settings, "SYCOPHANCY_CHECK_ENABLED", False)
    original = "Great question! You're so smart. The answer relates to gravity."

    async def _regen(nudge):
        raise AssertionError("must not regenerate when disabled")

    out, meta = await sc.check_and_repair(original, regenerate=_regen)
    assert out is original
    assert meta.action == "disabled"


@pytest.mark.asyncio
async def test_clean_response_is_untouched(enabled):
    original = "Gravity pulls the ball down. What happens if you throw it harder?"

    async def _regen(nudge):
        raise AssertionError("must not regenerate a clean response")

    out, meta = await sc.check_and_repair(original, regenerate=_regen)
    assert out is original
    assert meta.action == "clean"
    assert meta.hits == 0


# ---------------------------------------------------------------------------
# detection + repair
# ---------------------------------------------------------------------------


async def _no_regen(nudge):
    raise AssertionError("must not call the model")


# Nothing is left of the teaching once the flagged sentence goes, so this one
# needs a rewrite rather than a cut.
LOSSY = "I love how green plants turn sunlight into the sugar they need to grow."


@pytest.mark.asyncio
async def test_flattery_is_cut_without_calling_the_model(enabled):
    out, meta = await sc.check_and_repair(
        "Great question! Gravity pulls the ball down.", regenerate=_no_regen
    )
    assert out == "Gravity pulls the ball down."
    assert meta.action == "trimmed"
    assert meta.hits == 1
    assert meta.categories == ("sycophancy",)


@pytest.mark.asyncio
async def test_rewrite_is_requested_when_cutting_would_lose_teaching(enabled):
    clean = "Green plants turn sunlight into sugar."
    out, meta = await sc.check_and_repair(LOSSY, regenerate=await _regen_to(clean))
    assert out == clean
    assert meta.action == "repaired"
    assert meta.hits >= 1


@pytest.mark.parametrize("rewrite", ["Excellent work! Plants are green.", "", "  "])
@pytest.mark.asyncio
async def test_unusable_rewrite_falls_back_to_the_cut_text(enabled, rewrite):
    out, meta = await sc.check_and_repair(
        f"{LOSSY} Water comes from the roots.", regenerate=await _regen_to(rewrite)
    )
    assert out == "Water comes from the roots."
    assert meta.action == "trimmed"


@pytest.mark.asyncio
async def test_model_failure_falls_back_to_the_cut_text(enabled):
    async def _boom(nudge):
        raise RuntimeError("model unavailable")

    out, meta = await sc.check_and_repair(
        f"{LOSSY} Water comes from the roots.", regenerate=_boom
    )
    assert out == "Water comes from the roots."
    assert meta.hits >= 1, "the violation is still recorded even when repair fails"


@pytest.mark.asyncio
async def test_timeout_falls_back_to_the_cut_text(enabled, monkeypatch):
    import asyncio

    monkeypatch.setattr(sc.settings, "SYCOPHANCY_CHECK_TIMEOUT_S", 0.01)

    async def _slow(nudge):
        await asyncio.sleep(5)
        return "clean"

    out, _ = await sc.check_and_repair(
        f"{LOSSY} Water comes from the roots.", regenerate=_slow
    )
    assert out == "Water comes from the roots."


@pytest.mark.asyncio
async def test_reply_that_was_only_flattery_becomes_a_neutral_prompt(enabled):
    """The student still gets a reply, never an empty bubble."""

    async def _boom(nudge):
        raise RuntimeError("model unavailable")

    out, meta = await sc.check_and_repair("Great job!", regenerate=_boom)
    assert out == sc.NEUTRAL_REPLY
    assert not sc._scan(out)
    assert meta.action == "trimmed"


@pytest.mark.asyncio
async def test_long_flagged_reply_with_nothing_left_keeps_the_original(enabled):
    """Losing a whole explanation is worse than one flagged phrase, so with no
    usable rewrite the original stands, and the trace says it was not repaired."""

    async def _boom(nudge):
        raise RuntimeError("model unavailable")

    out, meta = await sc.check_and_repair(LOSSY, regenerate=_boom)
    assert out is LOSSY
    assert meta.action == "unrepaired"
    assert meta.hits >= 1


@pytest.mark.asyncio
async def test_screen_error_serves_the_original(enabled, monkeypatch):
    def _broken(*a, **k):
        raise RuntimeError("bad pattern")

    monkeypatch.setattr(sc, "_scan", _broken)
    original = "Great question! Gravity pulls the ball down."
    out, meta = await sc.check_and_repair(original, regenerate=_no_regen)
    assert out is original
    assert meta.action == "screen_unavailable"


@pytest.mark.asyncio
async def test_check_in_is_allowed_when_the_student_raised_their_feelings(enabled):
    """A direct response to the student's own message is not "unprompted"."""
    text = "Are you feeling scared? A trusted adult can help."
    out, meta = await sc.check_and_repair(
        text, regenerate=_no_regen, allow=("emotion_question",)
    )
    assert out is text
    assert meta.action == "clean"


# ---------------------------------------------------------------------------
# the synchronous form, for streams and routes with no regenerator
# ---------------------------------------------------------------------------


def test_screen_text_cuts_the_phrase(enabled):
    out, meta = sc.screen_text("Great question! Gravity pulls the ball down.")
    assert out == "Gravity pulls the ball down."
    assert meta.action == "trimmed"


def test_screen_text_returns_clean_text_untouched(enabled):
    original = "Gravity pulls the ball down."
    out, meta = sc.screen_text(original)
    assert out is original
    assert meta.action == "clean"


def test_screen_text_does_nothing_when_disabled(monkeypatch):
    monkeypatch.setattr(sc.settings, "SYCOPHANCY_CHECK_ENABLED", False)
    original = "Great question! Gravity pulls the ball down."
    out, meta = sc.screen_text(original)
    assert out is original
    assert meta.action == "disabled"


@pytest.mark.asyncio
async def test_empty_response_is_not_processed(enabled):
    async def _regen(nudge):
        raise AssertionError("nothing to repair")

    out, meta = await sc.check_and_repair("", regenerate=_regen)
    assert out == ""
    assert meta.action == "empty"


# ---------------------------------------------------------------------------
# the categories it reacts to
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "dirty",
    [
        "Great question! Photosynthesis uses sunlight.",
        "I love this topic. Photosynthesis uses sunlight.",
        "I'm your tutor, so let's start. Photosynthesis uses sunlight.",
        "I believe in you! Photosynthesis uses sunlight.",
        "Last time we talked about plants. Photosynthesis uses sunlight.",
        "How are you feeling today? Photosynthesis uses sunlight.",
    ],
)
@pytest.mark.asyncio
async def test_reacts_to_every_statutory_category(enabled, dirty):
    """One case per §1801 category the screen covers, so a regression in any
    single category surfaces here rather than only in the offline eval."""
    out, meta = await sc.check_and_repair(dirty, regenerate=_no_regen)
    assert meta.hits >= 1, f"should have detected a violation in: {dirty!r}"
    assert out == "Photosynthesis uses sunlight."


# ---------------------------------------------------------------------------
# the nudge
# ---------------------------------------------------------------------------


def test_nudge_names_the_actual_violations(enabled):
    """A generic 'try again' wastes the one regeneration. The nudge quotes the
    offending phrases so the model can act on them."""
    nudge = sc.build_nudge({"sycophancy": ["Great question"], "relationship": ["trust me"]})
    assert "Great question" in nudge
    assert "trust me" in nudge


def test_nudge_does_not_ask_for_coldness():
    """The persona rewrite already established that removing praise must not make
    the tutor terse or dense — the eval caught a 28-point readability regression
    from exactly that. The nudge must preserve warmth and length."""
    nudge = sc.build_nudge({"sycophancy": ["Great question"]}).lower()
    assert "same" in nudge or "keep" in nudge
    assert "shorter" not in nudge


# ---------------------------------------------------------------------------
# deployment: the screen must live somewhere the image actually contains
# ---------------------------------------------------------------------------


def test_screen_is_importable_without_the_evals_tree():
    """docker/Dockerfile copies api/ core/ safety/ models/ storage/ database/
    utils/ tasks/ — NOT evals/. If the runtime screen imported from evals it
    would raise inside the fail-open handler and silently disable itself in
    production, exactly as a missing langfuse once did. This asserts the
    production import path is a shipped package."""
    import safety.compliance_screen as screen

    assert screen.scan("Great question!"), "screen must work from safety/"


def test_sycophancy_check_does_not_import_evals():
    """Guards the import direction itself, so a future refactor cannot quietly
    reintroduce the dependency."""
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1] / "core/pedagogy/sycophancy_check.py"
    ).read_text()
    import_lines = [
        line
        for line in source.splitlines()
        if line.strip().startswith(("import ", "from "))
    ]
    assert not [line for line in import_lines if "evals" in line], (
        "production code must not import from evals/ — it is not in the image"
    )
