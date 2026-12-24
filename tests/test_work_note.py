"""What the calculator tells the tutor about shown work (core.pedagogy.work_note).

The bar that matters most: the note says "the answer is right" only when the message
asks for a rounding and for nothing else, and the calculator covered all of it. In
every other case a right sum may be the wrong method, and the tutor has to judge.
"""

import pytest

from core.chat_pipeline.turn_prep import maybe_annotate_arithmetic
from core.pedagogy.work_note import build_note

RIGHT_ANSWER = "the student's answer is right"
RIGHT_STEPS = "A calculator confirms"

ROUNDED_RIGHT = [
    # The three that the tutor rejected in every reply, 2026-12-24, and more like them.
    "My homework says round 6,748 to the nearest hundred. I wrote 6,700. Is that right?",
    "I had to do 100 divided by 7 and round to the nearest tenth. 100 / 7 = 14.3. Is that right?",
    "100 divided by 7, rounded to the nearest tenth, is 14.3. Is that right?",
    "what is 45.62 rounded to the nearest whole number? i put 46",
    "Round 7.96 to the nearest tenth. I wrote 8.0. ok?",
    "round $12.347 to the nearest cent. I got $12.35",
    "round 0.3471 to 2 decimal places. i said 0.35",
    "22 / 7 rounded to two decimal places = 3.14, right?",
    "Round 1,249,000 to the nearest hundred thousand. I got 1,200,000.",
    "I had to work out 22 / 7 and round to two decimal places. I wrote 3.14. Did I do it right?",
    "round -6.7 to the nearest whole number. i wrote -7",
]

# Rounding that is not the whole task, is wrong, or can't be settled.
NOT_VOUCHED_FOR = [
    # wrong, or rounded to another place
    "Round 6,748 to the nearest hundred. I wrote 6,800.",
    "Round 6,748 to the nearest ten. I wrote 6,700.",
    "100 divided by 7, rounded to the nearest tenth, is 14.29. Is that right?",
    "Round 6,748 to the nearest hundred. I wrote 6,748.",
    # halfway, or one decimal short: teachers differ
    "Round 2.45 to the nearest tenth. I wrote 2.5.",
    "Round 2.45 to the nearest tenth. I wrote 2.4.",
    "Round 7.96 to the nearest tenth. I wrote 8.",
    # there is more to the question
    "I drove 100 miles in 7 hours. round to the nearest tenth. 100 / 7 = 14.3. right?",
    "My speed, rounded to the nearest tenth: 100 / 7 = 14.3. Is that right?",
    "Estimate 48 x 6 by rounding to the nearest ten. I got 290.",
    "Round 48 and 52 to the nearest ten. I got 50.",
    "Round 48 to the nearest ten and add 7. I got 50.",
    "Round 6,748 to the nearest hundred and to the nearest ten. I got 6,700.",
    "Round √50 to the nearest whole number. I wrote 50.",
    "Round 12% to the nearest ten. I wrote 10.",
    "Round 48 to the nearest ten of a ton. I wrote 50.",
    # nobody claimed that it is right
    "Is 6,748 rounded to the nearest hundred 6,700 or 6,800?",
    "My teacher says 6,748 rounded to the nearest hundred is not 6,700.",
    "round up 6,748 to the nearest hundred. i wrote 6,700",
    "Round 6,748 to the nearest hundred.",
]


@pytest.mark.parametrize("text", ROUNDED_RIGHT)
def test_a_rounding_that_was_checked_completely_is_called_right(text):
    assert RIGHT_ANSWER in build_note(text)


@pytest.mark.parametrize("text", NOT_VOUCHED_FOR)
def test_nothing_else_is_called_right(text):
    assert RIGHT_ANSWER not in (build_note(text) or "")


@pytest.mark.parametrize(
    "text, step",
    [
        ("solve 4x + 5 = 29. i did 29 + 5 = 34 so x = 34. right?", "29 + 5 = 34"),
        ("force 56 N, mass 8 kg, acceleration? 56 x 8 = 448 m/s2", "56 * 8 = 448"),
        ("How many more is 9 than 5? I did 9 + 5 = 14. right?", "9 + 5 = 14"),
        # No story in this message, but nothing says that this was the task.
        ("8 + 5 = 13. is it right?", "8 + 5 = 13"),
    ],
)
def test_right_steps_are_confirmed_and_the_method_is_left_to_the_tutor(text, step):
    note = build_note(text)
    assert note.startswith(f"{RIGHT_STEPS} `{step}`")
    assert "not checked whether these are the right steps" in note


@pytest.mark.parametrize(
    "text, vouches",
    [
        ("One egg, to the nearest cent? 3.49 / 12 = 0.29", True),
        ("One egg, to the nearest cent? 3.49 / 12 = 0.291", False),
        ("Density with three significant figures: 57.3 / 21.2 = 2.7", False),
        ("How many moles? 25.0 / 58.44 = 0.428", True),
    ],
)
def test_the_rounding_of_a_step_is_confirmed_only_when_it_was_checked(text, vouches):
    note = build_note(text)
    assert note.startswith(RIGHT_STEPS)
    assert ("including the rounding" in note) is vouches
    assert ("not checked whether the answer is rounded as asked" in note) is not vouches


def test_an_answer_rounded_after_the_last_step_is_checked_too():
    question = (
        "Circumference, diameter 7 cm, to the nearest tenth? 3.14 x 7 = 21.98 so "
    )
    note = build_note(question + "it is 22.0 cm. right?")
    assert "that `21.98`, rounded to the nearest tenth, is `22.0`" in note
    assert "not checked whether these are the right steps" in note
    for wrong in ("21.9 cm", "22 cm", "22.1 cm", "done"):
        note = build_note(question + wrong)
        assert "not checked whether the answer is rounded as asked" in note, wrong


@pytest.mark.parametrize(
    "text, step",
    [
        ("to the nearest tenth: 20² / 19.6 = 20.5 m. right?", "20^2 / 19.6 = 20.5"),
        ("area to the nearest tenth: 3.14 x 4.5² = 63.5", "3.14 * 4.5^2 = 63.5"),
        ("One egg, to the nearest cent? $3.49 / 12 = $0.30", "3.49 / 12 = 0.30"),
        (
            "I got 17 out of 24 questions, to the nearest tenth of a percent that's 70.9%",
            "17 out of 24 = 70.9%",
        ),
        ("17/24 is what percent? I got 70.9 percent", "17 out of 24 = 70.9%"),
        ("17 out of 24 to the nearest hundredth of a percent: 70.84%", "70.84%"),
    ],
)
def test_a_number_that_is_not_rounded_right_is_named(text, step):
    note = build_note(text)
    assert step in note and "error" in note
    assert "without stating the correct value" in note


@pytest.mark.parametrize(
    "text",
    [
        "to the nearest tenth: 20² / 19.6 = 20.4 m",
        "17 out of 24 to the nearest tenth of a percent is 70.8%",
        "17 out of 24 is 71%",
        "17 out of 24 is 70.8333%",
        # cut off, and nobody asked for the nearest
        "5 out of 6 is 83.33%. 1 out of 6",
        "5 out of 9 is 55.5%",
        # another percentage
        "I got 17 out of 24 wrong. What percent did I get right? 29.2%",
        "I got 17 out of 24. Do I pass with 70%?",
        "0 out of 0 is 0.1%",
        # halfway
        "to the nearest tenth: 4.9 / 2 = 2.5 and 1.25 * 1 = 1.3",
        "to the nearest tenth: 1.25 * 1 = 1.3",
        "to the nearest tenth: 1.25 * 1 = 1.2",
        # the unrounded number was used, or numbers were rounded first
        "nearest tenth please. 22 / 7 = 3.1 and 3.1 * 5 = 15.7. right?",
        "to the nearest ten: 44 + 44 = 80",
        "round to the nearest whole number: 3.6 * 2.4 = 8",
        # not finished yet: the tutor explains the last step well
        "round to the nearest tenth. 100 / 7 = 14.29",
    ],
)
def test_rounding_that_may_be_right_is_never_called_wrong(text):
    assert " error" not in (build_note(text) or "")


def test_a_wrong_step_comes_before_everything_else():
    note = build_note("18 x 4 = 72 and 72 + 6 = 76. is that right?")
    assert "`72 + 6 = 76` has an arithmetic error" in note
    assert RIGHT_STEPS not in note and "78" not in note


def _turn(*questions):
    messages = []
    for question in questions:
        messages += [
            {"role": "user", "content": question},
            {"role": "assistant", "content": "What do you think?"},
        ]
    messages.pop()
    annotated, _ = maybe_annotate_arithmetic(messages, questions[-1], enabled=True)
    return annotated[-1]["content"] if annotated else questions[-1]


def test_a_sum_may_answer_an_earlier_question():
    story = "A car drives 100 miles in 7 hours. What is its speed?"
    answer = "round 7 / 100 to the nearest hundredth. 7 / 100 = 0.07. right?"
    assert RIGHT_ANSWER in _turn(answer)
    assert RIGHT_ANSWER not in _turn(story, answer)
    assert RIGHT_STEPS in _turn(story, answer)
    # This one names its own task.
    assert RIGHT_ANSWER in _turn(story, ROUNDED_RIGHT[0])


def test_a_long_message_does_not_hold_up_the_turn():
    import time

    started = time.monotonic()
    build_note("round 6,748 to the nearest hundred " * 2000)
    build_note("round " + "1" * 280)
    assert time.monotonic() - started < 2
