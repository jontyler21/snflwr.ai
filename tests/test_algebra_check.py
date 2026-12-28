"""Equations, rearrangements and derivatives that a student says they solved.

The tutor approved a wrongly solved equation and a wrong derivative. Putting the numbers
in settles both, so the tutor is told before it answers.
"""

import time

import pytest

from core.pedagogy.algebra_check import check_claims
from core.pedagogy.work_note import build_note

RIGHT = [
    "I solved 3x + 7 = 22 and got x = 5. Good?",
    "I solved 4x - 7 = 21 and got 7. Right?",
    "I got x = 4 for 2x + 1 = 9",
    "I factored x² - 16 as (x - 4)(x + 4). Right?",
    "I got that the derivative of x^4 is 4x^3. Is that right?",
    "I got that the derivative of x e^x is e^x + x e^x",
    "I integrated 9x^2 dx and got 3x^3 + C",
    "I simplified sqrt(48) to 4 sqrt(3). Good?",
    "x + y = 12 and x - y = 2. I got x = 7 and y = 5",
    "I simplified 6x + 3 - 2x + 8 and got 4x + 11",
    "Solve 1/2 x = 6, I got x = 12",
    "solve 3(x-2)=15. x-2=5, x=7. ok",
]
WRONG = [
    "I solved 2(x + 4) = 20 and got x = 8. Good?",
    "I solved 4x - 7 = 21 and got 6",
    "I got (x + 4)^2 = x^2 + 16. Is that correct?",
    "I got (3x)^2 = 3x^2. Is that correct?",
    "I got that the derivative of cos(x) is sin(x). Is that right?",
    "I think the derivative of x cos(x) is -sin(x)?",
    "integral of 9x^2 dx is 9x^3 + C, right?",
    "I simplified sqrt(45) to 5 sqrt(3). Good?",
    "x + y = 12 and x - y = 2. I got x = 8 and y = 4",
    "i expanded (x+3)(x-8) and got x^2 + 5x - 24",
    "I wrote 4x + 3x = 7x^2",
]
# Nothing is claimed, or it can't be settled by putting numbers in.
NOT_JUDGED = [
    "Solve 7x - 3 = 46, only x",
    "What's the derivative of x^6 - 3x^2",
    "is x = 4 a solution of 2x + 1 = 9?",
    "I set up the equation 3x + 7 = 2x + 9. ok?",
    "if x = 3 what is 2x + 5",
    "f(x) = x^2 + 1 so f(2) = 5",
    "y = mx + b with m = 2 and b = 3",
    "sin(30) = 1/2",
    "x + 3 < 8 so x = 5",
    "3x = 10 so x = 3.33",
    "I have a 6 m rope and cut 2 m",
    "in python I wrote x = x + 3, is that ok?",
]


@pytest.mark.parametrize("text", RIGHT)
def test_a_right_result_is_right(text):
    claims = check_claims(text)
    assert claims and all(claim.right for claim in claims)


@pytest.mark.parametrize("text", WRONG)
def test_a_wrong_result_is_wrong(text):
    claims = check_claims(text)
    assert claims and not all(claim.right for claim in claims)


@pytest.mark.parametrize("text", NOT_JUDGED)
def test_silence_where_nothing_is_settled(text):
    assert check_claims(text) == []


def test_each_solution_is_judged():
    claims = check_claims("x^2 - 7x + 12 = 0 and I got x = 3 and x = -4")
    assert [claim.right for claim in claims] == [True, False]


def test_a_right_solution_is_not_called_the_only_one():
    note = build_note("I solved x^2 = 36 and wrote x = 6. Did I get everything?")
    assert "is right" in note
    assert "not checked whether there are other solutions" in note


def test_a_wrong_solution_is_called_wrong_and_the_right_one_is_not_told():
    note = build_note("solve 4x + 5 = 33. i did 33 + 5 = 38 so x = 38. right?")
    assert "does not fit" in note
    assert "x = 7" not in note


@pytest.mark.parametrize(
    "text",
    [
        "I got " + "(" * 5000 + "x",
        "I got x = " + "x^" * 5000 + "2",
        "I solved " + "x + 1 = 2, " * 2000,
        "I got 9^9^9^9^9 x = 3",
        "derivative of " + "sin(" * 300 + "x" + ")" * 300 + " is x",
    ],
)
def test_hostile_input_is_quick(text):
    start = time.perf_counter()
    check_claims(text)
    assert time.perf_counter() - start < 1
