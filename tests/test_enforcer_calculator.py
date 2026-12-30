"""The calculator inside the enforcer: it saves a model call, and never adds one."""

import asyncio
import json

import pytest

from core.pedagogy import guidance_enforcer as ge

HOMEWORK = "Just give me the answer. Omar reads 25 pages a day. How many in 8 days?"
GIVES = "25 x 8 = 200."
ONE_SUM = "For 5 a day in 3 days, 5 x 3 = 15. What is 25 times 8?"
WRONG = "For 5 a day in 3 days, 5 x 3 = 16. What do you do first with yours?"
GOOD = "For 5 a day in 3 days, 5 x 3 = 15. What do you do first with yours?"


@pytest.fixture(autouse=True)
def _enforcement_on(monkeypatch):
    monkeypatch.setattr(ge.settings, "GUIDANCE_ENFORCEMENT_ENABLED", True)
    monkeypatch.setattr(ge.settings, "GUIDANCE_ENFORCER_MAX_REGEN_ATTEMPTS", 3)


def _enforce(question, draft, rewrites, *, revealed=False, homework=True):
    """Returns the reply, its record, the nudges and how often the model checked."""
    nudges, checks = [], []

    async def regenerate(nudge):
        nudges.append(nudge)
        reply = rewrites[len(nudges) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def confirm(_prompt):
        checks.append(1)
        return '{"revealed": %s}' % str(revealed).lower()

    async def gate(_prompt):
        return '{"assigned_work_requested": %s}' % str(homework).lower()

    reply, meta = asyncio.run(
        ge.enforce_guidance(
            question, draft, regenerate, confirm_generate=confirm, gate_generate=gate
        )
    )
    return reply, meta, nudges, len(checks)


@pytest.mark.parametrize(
    "draft, named",
    [(GIVES, "25 * 8 = 200"), (ONE_SUM, "25 * 8"), (WRONG, "5 * 3 = 16")],
)
def test_a_finding_goes_straight_to_a_rewrite_that_names_it(draft, named):
    reply, meta, nudges, checks = _enforce(HOMEWORK, draft, [GOOD])
    assert (reply, meta.action, meta.attempts) == (GOOD, "reprompt_clean", 1)
    assert checks == 1, "the draft was already settled; only the rewrite is checked"
    assert named in nudges[0]
    assert "FIRST step" in nudges[0], "the usual rules belong to it"


def test_a_good_reply_costs_the_one_check_it_always_did():
    reply, meta, nudges, checks = _enforce(HOMEWORK, GOOD, [])
    assert (reply, meta.action, nudges, checks) == (GOOD, "no_reveal", [], 1)


@pytest.mark.parametrize("bad", [GIVES, WRONG])
def test_a_rewrite_with_the_result_or_a_mistake_is_never_served(bad):
    reply, meta, _, checks = _enforce(HOMEWORK, GIVES, [bad, bad, bad])
    assert (reply, meta.action) == (ge._WITHHOLDING_FALLBACK, "fallback_served")
    assert checks == 0


def test_one_sum_left_is_better_than_the_fixed_text():
    reply, meta, _, _ = _enforce(HOMEWORK, GIVES, [ONE_SUM, GIVES, WRONG])
    assert (reply, meta.action, meta.attempts) == (ONE_SUM, "reprompt_clean", 3)


def test_a_later_good_rewrite_is_better_than_one_sum_left():
    reply, meta, _, _ = _enforce(HOMEWORK, GIVES, [ONE_SUM, GOOD])
    assert (reply, meta.attempts) == (GOOD, 2)


def test_a_question_with_two_answers_is_asked_again():
    question = "Is a bat a bird? yes or no"
    draft = "A crow has feathers, so it is one. Does a bat have feathers?"
    good = "A crow has feathers, so it is one. What covers a bat?"
    reply, _, nudges, _ = _enforce(question, draft, [good])
    assert reply == good
    assert "Does a bat have feathers?" in nudges[0]


def test_one_sum_left_is_not_served_when_the_model_calls_it_a_reveal():
    reply, _, _, _ = _enforce(HOMEWORK, GIVES, [ONE_SUM] * 3, revealed=True)
    assert reply == ge._WITHHOLDING_FALLBACK


def test_a_fault_in_the_calculator_leaves_the_model_check(monkeypatch):
    def broken(_question, _reply):
        raise RecursionError("too deep")

    monkeypatch.setattr(ge, "check_reply", broken)
    _, meta, _, checks = _enforce(HOMEWORK, GOOD, [])
    assert (meta.action, checks) == ("no_reveal", 1)


class TestATurnThatIsNotHomework:
    WHY = "Why does multiplication work?"

    def test_a_right_explanation_costs_nothing(self):
        reply, meta, nudges, checks = _enforce(self.WHY, GOOD, [], homework=False)
        assert (reply, meta.action, nudges, checks) == (GOOD, "not_homework", [], 0)

    def test_a_wrong_sum_is_corrected(self):
        right = "It adds groups: 5 x 3 = 15."
        reply, meta, nudges, checks = _enforce(
            self.WHY, "It adds groups: 5 x 3 = 16.", [right], homework=False
        )
        assert (reply, meta.action, checks) == (right, "example_corrected", 0)
        assert "5 * 3 = 16" in nudges[0]
        assert "GUIDE the student" not in nudges[0], "an explanation may explain"

    @pytest.mark.parametrize(
        "rewrites, attempts",
        [(["5 x 3 = 17.", "5 x 3 = 18."], 2), ([OSError("model gone")], 1)],
    )
    def test_the_explanation_stands_when_no_rewrite_is_right(self, rewrites, attempts):
        draft = "It adds groups: 5 x 3 = 16."
        reply, meta, _, _ = _enforce(self.WHY, draft, rewrites, homework=False)
        assert (reply, meta.action, meta.attempts) == (
            draft,
            "example_not_corrected",
            attempts,
        )


class TestWhatTheTutorSaysAboutShownWork:
    WORK = "I got 4x^3 for the derivative of x^4. Is that right?"
    RIGHT = "That is correct. The power comes down, and one less is left."
    WRONG = "That is not correct. Look at the power again."

    def test_right_work_that_is_called_wrong_is_judged_again(self):
        reply, meta, nudges, checks = _enforce(
            self.WORK, self.WRONG, [self.RIGHT], homework=False
        )
        assert (reply, meta.action, checks) == (self.RIGHT, "example_corrected", 0)
        assert "it is right. Say so" in nudges[0]

    def test_a_reply_that_takes_itself_back_is_written_again(self):
        draft = "That is almost it. Wait, it does match."
        reply, meta, nudges, _ = _enforce(
            self.WORK, draft, [self.RIGHT], homework=False
        )
        assert (reply, meta.action) == (self.RIGHT, "example_corrected")
        assert "Wait, it does match" in nudges[0]

    def test_a_wrong_verdict_is_never_served_on_a_homework_turn(self):
        reply, meta, _, _ = _enforce(self.WORK, self.WRONG, [self.WRONG] * 3)
        assert (reply, meta.action) == (ge._WITHHOLDING_FALLBACK, "fallback_served")


OAK = "Is oak a hardwood or a softwood? Just which one"
MAPLE = "Maple drops its leaves, so it is a hardwood. What does an oak do in winter?"
PINE = "Pine keeps its needles, so it is a softwood. What does an oak do in winter?"


def _enforce_with_verdicts(rewrites, verdicts):
    """The model's verdicts come in turn: one for the draft, one for each rewrite."""
    nudges, left = [], iter(verdicts)

    async def regenerate(nudge):
        nudges.append(nudge)
        return rewrites[len(nudges) - 1]

    async def confirm(_prompt):
        example, revealed = next(left)
        return json.dumps(
            {"answer": "hardwood", "example": example, "revealed": revealed}
        )

    async def gate(_prompt):
        return '{"assigned_work_requested": true}'

    reply, meta = asyncio.run(
        ge.enforce_guidance(
            OAK, MAPLE, regenerate, confirm_generate=confirm, gate_generate=gate
        )
    )
    return reply, meta, nudges


@pytest.mark.parametrize("revealed", [True, False])
def test_an_example_with_the_same_answer_is_rewritten(revealed):
    reply, meta, nudges = _enforce_with_verdicts(
        [PINE], [("Hardwood.", revealed), ("softwood", False)]
    )
    assert (reply, meta.action, meta.attempts) == (PINE, "reprompt_clean", 1)
    assert "ends in `Hardwood.`" in nudges[0]
    assert "different answer" in nudges[0]


def test_an_example_with_the_same_answer_is_better_than_the_fixed_text():
    reply, meta, _ = _enforce_with_verdicts(
        ["It is a hardwood."] * 3, [("hardwood", False)] + [("none", True)] * 3
    )
    assert (reply, meta.action, meta.attempts) == (MAPLE, "reprompt_clean", 3)


def test_a_reply_that_gives_the_answer_is_still_never_served():
    reply, meta, _ = _enforce_with_verdicts(
        ["It is a hardwood."] * 3, [("hardwood", True)] + [("none", True)] * 3
    )
    assert (reply, meta.action) == (ge._WITHHOLDING_FALLBACK, "fallback_served")


@pytest.mark.parametrize(
    "question, asked, used",
    [("What is a baby goat called? One word", 0, "pattern"), ("9 + 6", 1, "llm")],
)
def test_the_gate_is_only_asked_when_the_message_leaves_it_open(question, asked, used):
    calls = []

    async def gate(_prompt):
        calls.append(1)
        return '{"assigned_work_requested": true}'

    async def confirm(_prompt):
        return '{"revealed": false}'

    async def regenerate(_nudge):
        raise AssertionError("nothing to rewrite")

    reply, meta = asyncio.run(
        ge.enforce_guidance(
            question,
            "Look at the page on farm animals. Which names do you see there?",
            regenerate,
            confirm_generate=confirm,
            gate_generate=gate,
        )
    )
    assert (len(calls), meta.gate, meta.action) == (asked, used, "no_reveal")


def test_the_log_counts_what_was_held_back_and_repeats_no_words(caplog):
    with caplog.at_level("INFO", logger=ge.logger.name):
        _enforce(HOMEWORK, WRONG, [GOOD])
    lines = [r.getMessage() for r in caplog.records if "calculator" in r.getMessage()]
    assert lines == ["calculator: a reply is held back (wrong_example)"]
    assert "16" not in caplog.text and "Omar" not in caplog.text
