"""Sums that a student tells in words are checked like sums with an equals sign.

"I did 503 - 148 and got 355" had no "=", so the tutor was on its own and sometimes called
a right answer wrong.
"""

import time

import pytest

from core.pedagogy.arith_check import check_shown_arithmetic
from core.pedagogy.work_note import build_note

RIGHT = [
    "I did 503 - 148 and got 355. Is that right?",
    "I got 355 when I did 503 - 148",
    "503 - 148, I got 355",
    "I worked out 6 x 17 and wrote 102",
    "i added 1/4 and 1/3 and got 7/12",
    "My answer for 25% of 48 is 12. Good?",
    "3/5 of 35 is 21 right",
    "half of 70 is 35",
    "I subtracted 148 from 503 and got 355",
    "I divided 91 by 7 and got 13",
    "i did 4 - 9 and got -5",
    "I got 15 for 3 x 5",
    "100 divided by 6 is 16.7",
    "I did 2 1/2 + 1 1/4 and got 3 3/4",
    "(12 + 8) / 2 is 10",
    "$30 - $8.50 and got $21.50",
    "I did 1,600 / 4 and got 400",
    "14 - 4 and I got 10 cookies",
    "I did 5 x 3 + 2 x 7 and got 29",
]
WRONG = [
    "I worked out 6 x 17 and wrote 92",
    "I added 1/4 + 1/3 and got 2/7",
    "My answer for 25% of 48 is 14. Good?",
    "I subtracted 148 from 503 and got 365",
    "6 times 9 is 56",
    "the answer is 14 for 7 + 6",
    "10 minus 3 times 2 is 14",
]
# A number after "got" that is not the result, or numbers that are no sum.
NOT_A_SUM = [
    "I scored 19/24 and got 79",
    "9/11 was 2001",
    "read pages 12 - 19 is 8 pages",
    "I did 20 + 30 problems and got 45 right",
    "12 + 4 and got 3 wrong",
    "I did 17 / 5 and got 3 remainder 2",
    "is 3 + 5 more than 6",
    "2 + 3 is 5 more than 0",
    "what is 7 plus 6 for my sheet",
    "I did 5 x 3 and 2 x 7 and got 29",
    "what is 20% of 65",
    "in 2024 - 2025 it was 5",
]


@pytest.mark.parametrize("text", RIGHT)
def test_a_right_sum_in_words_is_right(text):
    steps = check_shown_arithmetic(text)
    assert steps and all(step.correct for step in steps)


@pytest.mark.parametrize("text", WRONG)
def test_a_wrong_sum_in_words_is_wrong(text):
    steps = check_shown_arithmetic(text)
    assert steps and not any(step.correct for step in steps)


@pytest.mark.parametrize("text", NOT_A_SUM)
def test_other_numbers_are_left_alone(text):
    assert check_shown_arithmetic(text) == []


def test_two_sums_in_one_message_are_judged_one_by_one():
    steps = check_shown_arithmetic("I said 6 x 9 is 56 and 56 + 3 is 59")
    assert [step.correct for step in steps] == [False, True]


def test_the_tutor_is_told():
    assert build_note("I did 503 - 148 and got 355. Is that right?").startswith(
        "A calculator confirms `503 - 148 = 355`"
    )


@pytest.mark.parametrize(
    "text", ["1 + " * 5000, "9" * 20000, "got " * 5000, "add 1 and " * 3000]
)
def test_a_long_message_does_not_hold_up_the_server(text):
    start = time.perf_counter()
    check_shown_arithmetic(text)
    assert time.perf_counter() - start < 1
