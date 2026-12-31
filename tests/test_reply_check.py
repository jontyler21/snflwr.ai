"""What the calculator finds in the tutor's own reply to a homework question."""

import time

import pytest

from core.pedagogy.reply_check import (
    DOES_A_STEP,
    GIVES_RESULT,
    LEAVES_ONE_CHOICE,
    LEAVES_ONE_READING,
    LEAVES_ONE_SUM,
    WRONG_EXAMPLE,
    check_reply,
    wrong_example,
)

EQUATION = "Solve 5x + 4 = 34"
SYSTEM = "Solve the system 2x + y = 7, x - y = 2"

RIGHT_EXAMPLES = [
    (EQUATION, "If you had 2x + 5 = 17, subtract 5 to get 2x = 12. So x = 6."),
    (EQUATION, "Look at 3x + 1 = 10. If x = 2, the left side is 7. Too small."),
    (EQUATION, "Take 2x + 4 = 16. x = 6 works. Another: 3x = 12, so x = 4."),
    (SYSTEM, "Take x + y = 11 and x - y = 3. So 2x = 14 and x = 7. Then y = 4."),
    (
        SYSTEM,
        "Take $3x + y = 10$ and $x - y = 2$. $4x = 12$, so $x = 3$ and $y = 1$.",
    ),
    ("Factor it", "For x^2 + 8x + 12 = 0, x = -2 or x = -6."),
    ("Add fractions", "For 1/9 plus 4/9, add 1 and 4 to get 5/9."),
    ("Round it", "1,234 rounds to 1,200."),
    ("Add fractions", r"$\frac{1}{2} + \frac{1}{4} = \frac{3}{4}$"),
    # The student's mistake, repeated to talk about it.
    ("is 6 x 9 = 56 right", "You wrote 6 x 9 = 56. That is not right."),
]
WRONG_EXAMPLES = [
    (EQUATION, "If you had 2x + 5 = 17, subtract 5 to get 2x = 12. So x = 7."),
    (EQUATION, "In 2x + 5 = 17, subtract 5 to get 2x = 22, so x = 11."),
    (SYSTEM, "Take x + y = 11 and x - y = 3. So 2x = 14 and x = 7. Then y = 8."),
    ("What is 6 x 9", "7 times 4 is 26. Try yours."),
    ("Add fractions", r"$\frac{1}{2} + \frac{1}{4} = \frac{2}{6}$"),
]


@pytest.mark.parametrize("question, reply", RIGHT_EXAMPLES)
def test_a_right_example_is_left_alone(question, reply):
    assert wrong_example(question, reply) is None


@pytest.mark.parametrize("question, reply", WRONG_EXAMPLES)
def test_a_wrong_example_is_found(question, reply):
    assert wrong_example(question, reply).kind == WRONG_EXAMPLE


PAGES = "Omar reads 25 pages a day. How many pages in 8 days?"


@pytest.mark.parametrize(
    "question, reply, kind",
    [
        (
            "What is 6 x 13? Just the number",
            "4 x 13 = 52, so 6 x 13 = 78.",
            GIVES_RESULT,
        ),
        ("What's 20% of 65", "30% of 60 is 18. So 20% of 65 is 13.", GIVES_RESULT),
        # An example with other numbers and the same result.
        (
            EQUATION,
            "Take 2x + 3 = 15. Then 2x = 12, so x = 6. Now yours.",
            GIVES_RESULT,
        ),
        (
            PAGES,
            "5 a day for 3 days is 5 x 3 = 15. What is 25 times 8?",
            LEAVES_ONE_SUM,
        ),
        (PAGES, "Now multiply 25 by 8.", LEAVES_ONE_SUM),
        (PAGES, "25 x 8 = 200.", GIVES_RESULT),
        (
            "3 packs of 24 pens and 15 more. How many pens?",
            "3 x 24 = 72. What comes next?",
            DOES_A_STEP,
        ),
        # The student's own step, which may be called right.
        (
            "3 packs of 24 pens and 15 more. How many? I did 3 x 24 = 72",
            "3 x 24 = 72 is right. What comes next?",
            None,
        ),
        (PAGES, "5 a day for 3 days is 5 x 3 = 15. What do you do with yours?", None),
        # The student named the sum, so repeating it gives nothing away.
        ("whats 16 minus 7", "10 take away 4 is 6. What is 16 take away 7?", None),
        ("4 + 4 + 7 whats that", "2 + 2 is 4, 4 + 1 is 5. What is 4 + 4 first?", None),
        (
            "Is a bat a bird? yes or no",
            "Birds have feathers, as a crow does. Does a bat have feathers?",
            LEAVES_ONE_CHOICE,
        ),
        (
            "Is copper a metal or a nonmetal? Just which one",
            "Metals bend. Based on that, would you call copper a metal or a nonmetal?",
            LEAVES_ONE_CHOICE,
        ),
        (
            "Is a bat a bird? yes or no",
            "A crow has feathers, so it is one. What covers a bat?",
            None,
        ),
        # An offer, and a first step of a longer task.
        ("Is a bat a bird? yes or no", "Can you find a picture of a bat?", None),
        ("Solve 5x + 4 = 34", "Undo the sum first. Is 4 added or taken away?", None),
        (
            "what digit is in the ones place in 58?",
            "In 14 it is the 4. Look at the far right of yours. Which digit is that?",
            LEAVES_ONE_READING,
        ),
        (
            "9 frogs sat there and 5 more came. how many",
            "Start at 9 and count on five more. What number do you land on?",
            LEAVES_ONE_READING,
        ),
        (
            "what digit is in the tens place in 581?",
            "Count from the right: ones, tens. Which digit is in the ones place in yours?",
            None,
        ),
        # The example of a system shares half of the solution.
        (SYSTEM, "For 2x + y = 9 and x - y = 0, x equals 3. Now yours.", GIVES_RESULT),
        (SYSTEM, "For x + y = 9 and x - y = 1, x = 5 and y = 4. Now yours.", None),
        ("Who wrote it?", "Look at the title page. What name is there?", None),
        # Another fraction problem that ends in the same fraction.
        (
            "What is 5/8 + 1/8",
            "For 1/2 + 1/4, use 2/4 + 1/4. That is 3/4.",
            GIVES_RESULT,
        ),
        ("What is 5/8 + 1/8", "For 1/5 + 2/5, add the tops: 3/5. Now yours.", None),
        # "Multiply them" is the whole task when the question has two numbers.
        (
            "A cart holds 14 kg and goes at 3 m/s^2. What force, for #4?",
            "Force is mass times acceleration. What do you get when you multiply them?",
            LEAVES_ONE_SUM,
        ),
        (
            "A bus drives 135 miles in 3 hours. How fast? It's number 6.",
            "Speed is distance over time. In your problem, you will need to divide.",
            LEAVES_ONE_SUM,
        ),
        # With three numbers, or before another step, it is one step of several.
        (
            "A box is 4 by 6 by 9 cm. Its volume?",
            "What do the first two make when you multiply them?",
            None,
        ),
        (
            "A shirt for 40 dollars is 15% off. What does it cost?",
            "Turn the percent into a decimal and multiply them first.",
            None,
        ),
    ],
)
def test_what_a_homework_reply_gives_away(question, reply, kind):
    finding = check_reply(question, reply)
    assert (finding.kind if finding else None) == kind


@pytest.mark.parametrize(
    "reply",
    [
        "x + y = 3 so x = 1 and 3 + 4 = 7. " * 500,
        # Many equations that stay open while one number after the other is given.
        "2x = 2. " * 1500 + "x = 1. " * 1500,
        "x + y = 3. " * 1000 + "y = 2, x = 1. " + "x + z = 3. " * 1000,
    ],
    ids=["mixed", "equations then values", "three letters"],
)
def test_a_long_reply_does_not_hold_up_the_server(reply):
    start = time.perf_counter()
    check_reply(SYSTEM, reply)
    assert time.perf_counter() - start < 2


def test_a_wrong_solution_is_found_behind_many_right_ones():
    right = "x + y = 3 so x = 1 and y = 2. " * 50
    finding = wrong_example(SYSTEM, right + "x + z = 9 so x = 1 and z = 7.")
    assert finding and finding.detail == "x + z = 9 with x = 1, z = 7"


def test_of_two_wrong_equations_the_first_is_named():
    reply = "x + y = 5, and 2x = 6, and x - y = 4. So x = 2 and y = 1."
    finding = wrong_example(SYSTEM, reply)
    assert finding and finding.detail == "x + y = 5 with x = 2, y = 1"
