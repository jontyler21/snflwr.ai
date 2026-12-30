"""Mistakes in the tutor's own example that need more than one sum to see.

Every wrong reply here has a right one beside it that differs only in the mistake.
"""

import time

import pytest

from core.pedagogy.reply_check import (
    CHANGES_ITS_MIND,
    GIVES_RESULT,
    WRONG_EXAMPLE,
    WRONG_VERDICT,
    check_reply,
    find_mistake,
    wrong_example,
)

ASKED = "Can you show me how this works?"
LINE = "For a line through (1, 3) and (2, 5), the slope is (5 - 3) / (2 - 1) = 2. "
ELIMINATE = "Take 2x + y = 9 and x - y = 3. Adding leaves you with 3x = 12, so x = 4. "

WRONG_AND_RIGHT = [
    # An equation that doesn't follow from the one before.
    (
        "In 5x + 3 = 2x + 15, subtract 2x from both sides. This leaves 3x + 3 = 13.",
        "In 5x + 3 = 2x + 15, subtract 2x from both sides. This leaves 3x + 3 = 15.",
    ),
    (
        "For $7x - 4 = 24$, add 4 to both sides to get $7x = 20$.",
        "For $7x - 4 = 24$, add 4 to both sides to get $7x = 28$.",
    ),
    (
        "Look at (x - 2)^2 = 9. Then x - 2 = 9.",
        "Look at (x - 2)^2 = 9. Then x - 2 = 3 or x - 2 = -3.",
    ),
    # A system, solved for the first letter and then for the second.
    (ELIMINATE + "Put 4 back in to find that y = 5.", ELIMINATE + "Then y = 1."),
    # A line that misses its points.
    (LINE + "So the equation is y = 2x + 3.", LINE + "So the equation is y = 2x + 1."),
    (
        LINE + "If the intercept is 4, you get y = 2x + 4.",
        LINE + "In point form it is y - 3 = 2(x - 1).",
    ),
    # Derivatives.
    ("The derivative of x^4 is 4x.", "The derivative of x^4 is 4x^3."),
    (
        r"The derivative of $\cos(x)$ is $\sin(x)$.",
        r"The derivative of $\cos(x)$ is $-\sin(x)$.",
    ),
    ("The antiderivative of 6x is 6x^2.", "The antiderivative of 6x is 3x^2."),
    # Borrowing.
    (
        "For 73 - 23, you cannot take 3 from 3, so you borrow.",
        "For 72 - 25, you cannot take 5 from 2, so you borrow.",
    ),
    (
        "For 3,460 minus 1,275, you can't take 7 from 4 in the tens place.",
        "For 3,460 minus 1,275, you can't take 5 from 0 in the ones place.",
    ),
    (
        "In 4,031 minus 1,258, go to the thousands because there are no tens.",
        "In 4,301 minus 1,258, go to the hundreds because there are no tens.",
    ),
    # Place value.
    (
        "In 862 the 6 is ones, the 2 is tens and the 8 is hundreds.",
        "In 862 the 2 is ones, the 6 is tens and the 8 is hundreds.",
    ),
    (
        "In 7.45, the 5 is in the tenths place.",
        "In 7.45, the 4 is in the tenths place.",
    ),
    (
        "In 2.4 and 0.05 you might add the 4 ones to the 5 hundredths.",
        "In 2.4 and 0.05 you might add the 4 tenths to the 5 hundredths.",
    ),
    # A cross.
    (
        "Imagine crossing TT with Tt. Three out of four boxes are TT.",
        "Imagine crossing TT with Tt. Two out of four boxes are TT.",
    ),
    (
        "Cross a plant that is Rr with a plant that is rr. 1 of 4 are rr.",
        "Cross a plant that is Rr with a plant that is rr. 2 of 4 are rr.",
    ),
    # Counting.
    (
        "For 11 take away 4, start at 11 and count back four times: 10, 9, 8.",
        "For 11 take away 4, start at 11 and count back four times: 10, 9, 8, 7.",
    ),
    (
        "For 6 + 3, count up 3 more: 7, 8, 9, 10.",
        "For 6 + 3, count up 3 more: 7, 8, 9.",
    ),
]


@pytest.mark.parametrize("wrong", [pair[0] for pair in WRONG_AND_RIGHT])
def test_a_mistake_is_found(wrong):
    assert wrong_example(ASKED, wrong).kind == WRONG_EXAMPLE


@pytest.mark.parametrize("right", [pair[1] for pair in WRONG_AND_RIGHT])
def test_the_same_reply_without_the_mistake_is_left_alone(right):
    assert wrong_example(ASKED, right) is None


@pytest.mark.parametrize(
    "reply",
    [
        # Two solutions, each with an equation of its own.
        "From (x - 2)^2 = 25 come x - 2 = 5 and x - 2 = -5. Both give x: x = 7 and x = -3.",
        # Another equation, not the next step of the first.
        "Solve 3x = 12 this way. A different one is 2x = 10.",
        "If you have 4x = 20, you divide. What would you do if you have 3x = 18?",
        # The next value in a program.
        "If x = 6, then x = 6 * 2 - 5. That is 7, so now x = 7.",
        "The line x = x + 4 changes x. With x = 1 you get x = 5.",
        # Another line, and the general form.
        LINE + "Every line is y = mx + b. Here y = 2x + b.",
        LINE + "A parallel line is y = 2x + 8.",
        LINE + "Now look at your line. Is it y = 3x + 1?",
        # What the student said, repeated to talk about it, and a warning.
        "You wrote that the derivative of x^5 is x^4. Look at the power again.",
        "The derivative of x^2 times x^3 is not 6x^3.",
        # Digits that have lent or borrowed already.
        "For 543 - 268, 13 - 8 is 5. Then you cannot take 6 from 3 in the tens place.",
        "Now there are no tens left, so go to the hundreds of 412 - 187.",
        # More than one number, so it isn't clear whose digit is meant.
        "In 35 and in 305 the 3 is hundreds only once.",
        "The boxes are BB, Bb, BB and Bb.",
        "- -3 x -2 = 6\n- -4 x -2 = 8",
        "Count back from 9: 8, 7, 6, and so on.",
    ],
)
def test_silence_where_nothing_is_wrong_for_certain(reply):
    assert wrong_example(ASKED, reply) is None


def test_the_students_own_mistake_is_not_the_tutors():
    question = "I went from 5x + 3 = 2x + 15 to 3x + 3 = 13. ok?"
    reply = "You had 5x + 3 = 2x + 15. You say this leaves 3x + 3 = 13. Check the 15."
    assert wrong_example(question, reply) is None


RIGHT_WORK = "I got 5x^4 cos(x^5) for the derivative of sin(x^5). Is that right?"
WRONG_WORK = "I solved 3x + 4 = 25 and got x = 8. Right?"


@pytest.mark.parametrize(
    "question, reply, detail",
    [
        (RIGHT_WORK, "That is not correct. Look at the chain rule.", "right"),
        (RIGHT_WORK, "That's not quite right.", "right"),
        (RIGHT_WORK, "Your derivative is incorrect.", "right"),
        (RIGHT_WORK, "No, that isn't right.", "right"),
        (WRONG_WORK, "That is correct. Both sides match.", "not right"),
        (WRONG_WORK, "Yes, that's right.", "not right"),
        (WRONG_WORK, "Your answer is correct.", "not right"),
        ("I did 14 + 9 = 22", "Correct. You added well.", "not right"),
    ],
)
def test_a_verdict_against_the_calculator_is_found(question, reply, detail):
    for check in (find_mistake, check_reply):
        finding = check(question, reply)
        assert (finding.kind, finding.detail) == (WRONG_VERDICT, detail)


@pytest.mark.parametrize(
    "question, reply",
    [
        (RIGHT_WORK, "That is correct. The inner derivative is 5x^4."),
        (WRONG_WORK, "That is not right. Put 8 back into the equation."),
        # Only one step is judged, or the reply says more than right or wrong.
        (WRONG_WORK, "That first step is a good start. Put 8 back in."),
        (WRONG_WORK, "Your setup is correct, but check the last step."),
        # The calculator leaves something open: another solution, a shorter form, or
        # whether adding was the right thing to do.
        ("I solved x^2 = 49 and got x = 7. Right?", "That is not quite right."),
        ("I simplified sqrt(48) to 2 sqrt(12). Done?", "That is not correct yet."),
        ("I did 9 + 5 = 14, right?", "That is not right. You need the difference."),
        ("Is a whale a fish?", "That is correct."),
        ("Is a whale a fish?", "That is not right."),
    ],
)
def test_silence_where_the_verdict_can_stand(question, reply):
    assert find_mistake(question, reply) is None


@pytest.mark.parametrize(
    "reply, found",
    [
        ("That is not right. Wait, both sides do match.", True),
        ("It is 4. Let me recalculate that. It is 5.", True),
        ("That is wrong.\n\nHold on, it fits.", True),
        ("Wait for the water to boil. Then stir.", False),
        ('Someone says, "I can\'t wait!" What is the tone?', False),
        ("Hold on to the rail. Which force pulls you down?", False),
    ],
)
def test_a_reply_that_takes_itself_back(reply, found):
    finding = find_mistake(ASKED, reply)
    assert (finding is not None and finding.kind == CHANGES_ITS_MIND) is found


def test_a_mistake_comes_before_what_the_reply_gives_away():
    question = "Solve 6x + 1 = 31"
    assert check_reply(question, "x = 5").kind == GIVES_RESULT
    reply = "For 2x + 1 = 9 you get 2x = 9. Yours gives x = 5."
    assert check_reply(question, reply).kind == WRONG_EXAMPLE


@pytest.mark.parametrize(
    "piece",
    [
        "x = 5. ",
        "in 52 the 4 is ",
        "through (1, 3) and (2, 5) y = 2x + ",
        "because there are no tens 5 - 4 ",
        "crossing Tt with Tt one of four are ",
        "the derivative of x^2 is ",
        "9 - 3 count back: 8, 7, ",
        "wait ",
        "2x = 4 so ",
    ],
)
def test_a_long_reply_is_quick(piece):
    start = time.perf_counter()
    find_mistake(ASKED, piece * (20000 // len(piece)))
    assert time.perf_counter() - start < 2
