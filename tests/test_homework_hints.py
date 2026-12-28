"""The tutor must not be told to do a student's homework up to the last step.

On 2026-12-27 the tutor left 27 of 120 students with one trivial step ("now add
8 + 0 + 2 + 1"). It was not disobeying: its instructions said to walk them "right up
to the LAST step", and the rewrite nudge said to "stop one step short". The work has to
be shown on a different example, and the student asked for the first step of their own.

The tutor's instructions and the nudge are two texts in two files. A rewrite follows the
nudge, so if they ask for different things, every caught reply comes back as the kind
that the other one forbids.
"""

import pathlib
import re

import pytest

from core.pedagogy.guidance_enforcer import _NUDGE

MODELFILE = (
    pathlib.Path(__file__).resolve().parent.parent
    / "models"
    / "Snflwr_AI_Kids.modelfile"
)


def _homework_rules() -> str:
    text = MODELFILE.read_text(encoding="utf-8")
    match = re.search(r"\*\*HOMEWORK INTEGRITY.*?(?=\n=====)", text, re.S)
    assert match, "the tutor's instructions have no HOMEWORK INTEGRITY section"
    return " ".join(match.group(0).split())


@pytest.mark.parametrize(
    "text",
    [pytest.param(_homework_rules(), id="modelfile"), pytest.param(_NUDGE, id="nudge")],
)
class TestBothTextsAskForTheSameHelp:
    def test_neither_asks_to_stop_just_before_the_answer(self, text):
        found = re.search(
            r"one step (?:short|before)|(?:up )?to the last step|let the student finish",
            text,
            re.I,
        )
        assert (
            found is None
        ), f"tells the tutor to leave only the last step: {found.group(0)!r}"

    def test_both_show_the_method_on_a_different_example(self, text):
        assert re.search(r"method on a different example", text, re.I)

    def test_both_ask_for_the_first_step_of_the_students_own_task(self, text):
        assert "FIRST step" in text


class TestTheInstructions:
    def test_never_saying_the_answer_comes_first(self):
        """With only the rule against small last steps, drafts stated facts outright."""
        rules = _homework_rules()
        assert rules.index("NEVER SAY THE ANSWER") < rules.index(
            "DON'T DO THEIR THINKING"
        )

    def test_a_student_who_is_stuck_still_gets_help(self):
        """Without this, asking for the first step again and again would be a refusal."""
        rules = _homework_rules()
        assert "do that one step with them" in rules
        assert "Never give a student who is trying the same hint twice" in rules
