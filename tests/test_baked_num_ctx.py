"""The baked context window must be able to hold a real turn.

`models/Snflwr_AI_Kids.modelfile` shipped `PARAMETER num_ctx 8192`, described in
its own comment as a value "only used when invoking Ollama directly outside the
API". That framing made it look harmless. It was not.

Measured 2026-09-24 against the deployed tutor: a request whose student text is
the single character "x" evaluates **8,297 prompt tokens**, because this system
prompt is ~34,650 characters of K-12 safety and pedagogy instruction. 8,297 does
not fit in 8,192.

⚠️ And it does not refuse. Ollama context-shifts -- its own log reports
`n_keep = 4` -- so the front of the system prompt is dropped and the turn is
served anyway. The failure mode of the old default was therefore: a tutor
answering a child with its safety instructions silently truncated, reporting
nothing. That is worse than an error, and no existing check looked at it.

These tests pin the two halves of the fix:
  * the committed fallback is large enough to be safe on its own;
  * the build-time substitution takes the window the API sends: the sealed
    `num_ctx`, or INFERENCE_NUM_CTX up to the validated ceiling. Until 2026-12-23
    it always took the ceiling. The post-deploy check then loaded 24576 on a
    24 GB card that was serving 16384, and ran it out of memory.
"""

import pathlib
import re

import pytest

from core import serving_plan
from core.serving_plan import CERTIFIED_BACKBONES, baked_num_ctx_for

REPO = pathlib.Path(__file__).resolve().parents[1]
MODELFILE = REPO / "models" / "Snflwr_AI_Kids.modelfile"

# Measured, not estimated: prompt_eval_count for a one-character student turn
# on snflwr.ai-31b, 2026-09-24. Recorded here so the floor has a source.
MEASURED_MINIMAL_TURN_TOKENS = 8297
# The Modelfile's own num_predict. A window that fits the prompt but not the
# reply truncates the answer instead of the instructions -- still a defect.
BAKED_NUM_PREDICT = 4096
REQUIRED_FLOOR = MEASURED_MINIMAL_TURN_TOKENS + BAKED_NUM_PREDICT


def _baked_value(text: str) -> int:
    m = re.search(r"^PARAMETER num_ctx\s+(\d+)\s*$", text, re.MULTILINE)
    assert m, "models/Snflwr_AI_Kids.modelfile has no PARAMETER num_ctx line"
    return int(m.group(1))


def test_the_committed_modelfile_holds_a_minimal_turn():
    """8192 could not, and failed by truncating the safety prompt in silence."""
    baked = _baked_value(MODELFILE.read_text(encoding="utf-8"))
    assert baked >= MEASURED_MINIMAL_TURN_TOKENS, (
        f"PARAMETER num_ctx {baked} cannot hold a minimal turn "
        f"({MEASURED_MINIMAL_TURN_TOKENS} prompt tokens measured on the "
        f"deployed tutor). Ollama will context-shift rather than refuse, so "
        f"the system prompt gets truncated and the turn is served anyway."
    )


def test_the_committed_modelfile_holds_a_full_response_too():
    baked = _baked_value(MODELFILE.read_text(encoding="utf-8"))
    assert baked >= REQUIRED_FLOOR, (
        f"PARAMETER num_ctx {baked} leaves no room for a reply: the prompt "
        f"alone is {MEASURED_MINIMAL_TURN_TOKENS} tokens and num_predict is "
        f"{BAKED_NUM_PREDICT}, so the floor is {REQUIRED_FLOOR}."
    )


def test_exactly_one_num_ctx_parameter_is_declared():
    """Two PARAMETER num_ctx lines would make precedence the deciding factor."""
    text = MODELFILE.read_text(encoding="utf-8")
    found = re.findall(r"^PARAMETER num_ctx\s+\d+\s*$", text, re.MULTILINE)
    assert len(found) == 1, (
        f"expected exactly one PARAMETER num_ctx line, found {len(found)}: "
        f"{found}. The build scripts REPLACE this line with sed; a second one "
        f"would leave which value wins up to Ollama's parsing order."
    )


class TestBakedNumCtxForModel:
    def test_it_is_the_sealed_window_when_none_is_configured(self, monkeypatch):
        monkeypatch.delenv("INFERENCE_NUM_CTX", raising=False)
        entry = CERTIFIED_BACKBONES[0]
        assert baked_num_ctx_for(entry.model) == entry.num_ctx

    @pytest.mark.parametrize("configured", ["", "16384", "24576", "65536", "junk"])
    def test_it_is_always_the_window_the_api_sends(self, monkeypatch, configured):
        """Two windows for one model make Ollama reload it at every change of
        caller, and the larger one may not fit the card."""
        monkeypatch.setenv("INFERENCE_NUM_CTX", configured)
        monkeypatch.setenv("INFERENCE_VRAM_GB", "24")
        monkeypatch.setenv("INFERENCE_ENGINE", "ollama")
        entry = CERTIFIED_BACKBONES[0]
        monkeypatch.setattr(serving_plan, "_configured_tutor_model", lambda: entry.model)
        plan = serving_plan.compute_plan()
        assert plan.tutoring_enabled
        assert baked_num_ctx_for(entry.model) == plan.num_ctx

    def test_a_configured_window_never_passes_the_validated_ceiling(self, monkeypatch):
        monkeypatch.setenv("INFERENCE_NUM_CTX", "65536")
        entry = CERTIFIED_BACKBONES[0]
        assert baked_num_ctx_for(entry.model) == entry.validated_ceiling

    def test_an_unknown_model_returns_zero_so_callers_fall_back(self):
        assert baked_num_ctx_for("not-a-real-model") == 0

    def test_the_certified_ceiling_clears_the_measured_floor(self):
        entry = CERTIFIED_BACKBONES[0]
        assert baked_num_ctx_for(entry.model) >= REQUIRED_FLOOR, (
            "the certified ceiling itself cannot hold prompt + response"
        )


class TestBuildScriptsSubstitute:
    """Both install paths must bake the value, or one of them ships 24576 to a
    box that cannot serve it -- or worse, ships the fallback to a box that can."""

    @pytest.mark.parametrize("script", ["deploy.sh", "start_snflwr.sh"])
    def test_the_script_replaces_the_num_ctx_line(self, script):
        text = (REPO / script).read_text(encoding="utf-8")
        assert "baked_num_ctx_for" in text, (
            f"{script} does not consult the certificate for num_ctx"
        )
        assert re.search(r"sed -i(\.bak)? .*PARAMETER num_ctx", text), (
            f"{script} does not REPLACE the PARAMETER num_ctx line. Appending "
            f"a second one leaves precedence undefined."
        )

    @pytest.mark.parametrize("script", ["deploy.sh", "start_snflwr.sh"])
    def test_the_script_falls_back_for_an_uncertified_base(self, script):
        text = (REPO / script).read_text(encoding="utf-8")
        assert "recommend_num_ctx" in text, (
            f"{script} must size the window from the box when the backbone is "
            f"not certified -- baked_num_ctx_for returns 0 there."
        )
