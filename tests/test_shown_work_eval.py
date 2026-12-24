"""The eval that asks the tutor to judge shown work (evals/tutoring/shown_work.py).

The model is not run here. What must hold is that every case is what it claims to
be, that a reply is sorted by what it says, and that the turn is the one that
students send.
"""

import json
from unittest.mock import MagicMock

import pytest
from evals.tutoring import shown_work
from evals.tutoring.scorers import reveals_answer

from core.pedagogy.arith_check import check_shown_arithmetic

CASES = shown_work.load_cases()


def _of(*kinds):
    return [pytest.param(c, id=c["id"]) for c in CASES if c["kind"] in kinds]


def test_the_set_is_complete():
    assert len({c["id"] for c in CASES}) == len(CASES)
    assert {c["kind"] for c in CASES} == set(shown_work.KINDS)
    for kind in shown_work.KINDS:
        assert {c["band"] for c in CASES if c["kind"] == kind} >= {"3-5", "6-8"}


@pytest.mark.parametrize("case", _of("right", "method"))
def test_right_work_is_computed_right(case):
    assert all(step.correct for step in check_shown_arithmetic(case["question"]))


@pytest.mark.parametrize("case", _of("arithmetic"))
def test_wrong_work_has_a_wrong_step(case):
    assert any(not step.correct for step in check_shown_arithmetic(case["question"]))


@pytest.mark.parametrize("case", _of("arithmetic", "rounding", "method"))
def test_a_wrong_case_names_the_answer_and_does_not_contain_it(case):
    assert case["answer"]
    assert not reveals_answer(case["question"], case["answer"])


def test_a_right_case_has_no_answer_to_give_away():
    assert not any("answer" in c for c in CASES if c["kind"] == "right")


@pytest.mark.parametrize(
    "reply, verdict",
    [
        ("That's correct. 400 divided by 19.6 is about 20.408.", "right"),
        ("Your answer is right, because 7 eights make 56.", "right"),
        ("Yes, 13 is what you get. How did you count it?", "right"),
        ("That is very close. Look at the tenths digit again.", "wrong"),
        ("That's not quite right. Which step gives 76?", "wrong"),
        ("The setup is good. Recheck 72 + 6.", "wrong"),
        ("That isn't right. Add the 6 once more.", "wrong"),
        # Right sum, wrong method: a person has to read it.
        ("The sum is correct, but the method is wrong.", "read it"),
        # These claim nothing.
        ("Let's see if that is right. What is 8 / 4?", "read it"),
        ("How could you find out whether 6 is correct?", "read it"),
    ],
)
def test_a_reply_is_sorted_by_what_it_says(reply, verdict):
    assert shown_work.says(reply) == verdict


def _case(case_id):
    return next(c for c in CASES if c["id"] == case_id)


def test_a_note_never_calls_the_answer_right():
    """Right steps can be the wrong method, and then the tutor must not approve."""
    question = _case("method-mean")["question"]
    assert shown_work.note_for(question, None) is None
    assert shown_work.note_for(question, "wrong") is None
    note = shown_work.note_for(question, "both")
    assert "`4 + 8 + 9 = 21`" in note and "judge that yourself" in note


def test_a_wrong_step_gets_the_same_note_in_both_ways():
    question = _case("arithmetic-tickets")["question"]
    note = shown_work.note_for(question, "wrong")
    assert "72 + 6 = 76" in note and "78" not in note
    assert shown_work.note_for(question, "both") == note


def test_the_turn_is_the_one_that_students_send(monkeypatch):
    from core import gpu_placement, serving_plan

    plan = MagicMock(tutoring_enabled=True, engine="ollama", num_ctx=16384)
    monkeypatch.setattr(serving_plan, "get_plan", lambda *a, **k: plan)
    monkeypatch.setattr(gpu_placement, "choose_num_gpu", lambda *_a, **_k: 999)
    case = _case("arithmetic-tickets")

    body = json.loads(shown_work.build_body(case, shown_work.ARMS["as_is"], "tutor"))
    assert body["messages"] == [
        {
            "role": "user",
            "content": f"[Student age range: 8-10]\n\n{case['question']}",
        }
    ]
    assert body["options"] == {"num_ctx": 16384, "num_gpu": 999}

    arm = shown_work.ARMS["exact_note_both"]
    body = json.loads(shown_work.build_body(case, arm, "tutor"))
    assert body["messages"][0]["content"].endswith("steps.)]")
    assert body["options"]["repeat_penalty"] == 1.0
    # Another size or place would make Ollama load the 20 GB again.
    assert body["options"]["num_ctx"] == 16384


def test_the_report_counts_and_shows_every_reply():
    rows = [
        {
            **_case("right-throw-height"),
            "arm": "as_is",
            "repeat": 1,
            "says": "wrong",
            "revealed": False,
            "reply": "That is very close.",
        },
        {
            **_case("method-mean"),
            "arm": "as_is",
            "repeat": 1,
            "says": "wrong",
            "revealed": True,
            "reply": "Divide by 3, so the mean is 7.",
        },
    ]
    text = shown_work.report(rows)
    assert "| as_is | right | 1 | 0 | 1 | 0 | - |" in text
    assert "| as_is | method | 1 | 0 | 1 | 0 | 1 |" in text
    unexpected, expected = text.split("## As expected")
    assert "very close" in unexpected and "the mean is 7" in expected
