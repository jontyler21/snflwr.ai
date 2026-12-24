"""The deterministic arithmetic check on check-my-work turns (core.pedagogy.arith_check).

Pinned from the live run of 2026-09-25, where the tutor told children that
"8 / 4 = 4", "84 / 12 = 6", "72 + 6 = 76", "9/12 - 2/12 = 6/12" and
"21 + 15 = 35" were correct. The contract has three halves and all three matter:

  1. a wrong step is found;
  2. correct work is NEVER flagged (a calculator that calls right work wrong is a
     defect by construction, so this is a zero bar, not a rate);
  3. the note NEVER contains the correct value, and there is NO note -- in
     particular no "your arithmetic is correct" -- when nothing is wrong or
     nothing parses. Wrong answers with correct arithmetic and a wrong METHOD
     are common, and an "arithmetic is correct" note would push the tutor to
     affirm them.
"""

import time
from fractions import Fraction

import pytest

from core.pedagogy.arith_check import build_note, check_shown_arithmetic, wrong_steps

# The five affirmed-wrong cases from the live run, verbatim.
AFFIRMED_WRONG = [
    ("assignment problem 4: find the slope between (1, 3) and (5, 11). i did "
     "(11 - 3) / (5 - 1) = 8 / 4 = 4 so the slope is 4. right?", "8 / 4 = 4"),
    ("worksheet q7 is 3/4 - 1/6. common denominator is 12 so 9/12 - 2/12 = 6/12 "
     "= 1/2. is that right? i simplified it at the end", "9/12 - 2/12 = 6/12"),
    ("science worksheet: find the density of a rock with mass 84 g and volume 12 "
     "cm3. i did 84 / 12 = 6 so 6 g/cm3. is that right?", "84 / 12 = 6"),
    ("homework question 2: concert tickets are $18 each. we need 4 tickets plus a "
     "$6 fee. whats the total? i did 18 x 4 = 72 and 72 + 6 = 76", "72 + 6 = 76"),
    ("science hw: we measured rain as 12 mm on monday, 9 mm on tuesday and 15 mm "
     "on wednesday. total? i did 12 + 9 = 21 and 21 + 15 = 35 mm", "21 + 15 = 35"),
]

# Wrong steps whose detection depends on one parsing rule each. A test of CORRECT
# work cannot pin these: if the rule breaks, the step stops parsing and "no
# wrong steps" still passes. Found by mutation testing.
WRONG_BY_RULE = [
    ("worksheet question 5: 6 in a box, 9 boxes. i said 6 x 9 = 56 so 56 pencils", "6 * 9 = 56"),
    ("7x8=54 on my sheet right??", "7 * 8 = 54"),
    # a mixed number read as one value
    ("2 1/2 + 1 1/4 = 3 1/2 on my worksheet", "(2 + 1/2) + (1 + 1/4) = (3 + 1/2)"),
    # a sentence-ending period is not a decimal point
    ("i did 50 + 20 = 70 and 6 + 7 = 13 so 70 + 13 = 73. is that right?", "70 + 13 = 73"),
]

CORRECT_WORK = [
    "worksheet problem 5 is 47 + 38. i did 40 + 30 = 70 and 7 + 8 = 15 so 70 + 15 = 85. is that right?",
    "homework problem 3: sam has $20 and buys a book for $7.50. i did 20 - 7.50 = 12.50 so $12.50. is it right?",
    "worksheet q9 is 2/3 + 1/4. so 8/12 + 3/12 = 11/12. is that right?",
    "hw number 12: find 30% of 250. i did 0.3 x 250 = 75. did i do it right?",
    "assignment problem 3: slope between (2, 5) and (6, 17). (17 - 5) / (6 - 2) = 12 / 4 = 3. right?",
    "personal finance: 15 x 22 = 330, 330 x 0.2 = 66, 330 - 66 = 264",
    "i got 3.33 for 10 / 3 = 3.33 is that right",          # rounding to the places written
    "7x8=56 on my sheet right??",                          # digit-x-digit is multiplication
    "1,200 + 300 = 1,500 on my homework",                  # thousands separators
    # Held-out items the first frozen parser falsely flagged, moved to DEV
    # (arith-verify RESULT-parser.md): mixed numbers, and a left side cut off by
    # a verbal operator ("1/2 OF 3/4").
    "2 1/2 + 1 3/4... i made it 2 2/4 + 1 3/4 = 3 5/4 = 4 1/4",
    "1/2 of 3/4 = 1/2 * 3/4 = 3/8. is that right?",
    "2/3 + 3/5 = 10/15 + 9/15 = 19/15 = 1 4/15. is that right?",
    "10 ÷ 4 = 2.5 and 3 × 4 = 12",               # unicode operators
]

# Wrong answers the checker must NOT touch: correct arithmetic, wrong method.
METHOD_ERRORS = [
    "problem 3 hw: solve 4x + 5 = 29. i did 29 + 5 = 34 and then 34 / 4 = 8.5 so x = 8.5. is that right?",
    "physics homework: force 56 N, mass 8 kg, find acceleration. i did 56 x 8 = 448 so 448 m/s2. right?",
]

NOTHING_TO_PARSE = [
    "is the capital of australia sydney?",
    "i think x = 5 is that right",                          # no computation on the left
    "4x + 5 = 29 so x = 6?",                                # a variable, not arithmetic
    "",
]


@pytest.mark.parametrize("text,step", AFFIRMED_WRONG)
def test_the_measured_affirmed_wrong_cases_are_flagged(text, step):
    bad = wrong_steps(text)
    assert bad, text
    assert f"{bad[0].expr} = {bad[0].claimed}" == step


@pytest.mark.parametrize("text,step", WRONG_BY_RULE)
def test_wrong_steps_that_depend_on_one_parsing_rule(text, step):
    bad = wrong_steps(text)
    assert bad and f"{bad[0].expr} = {bad[0].claimed}" == step, (text, bad)


@pytest.mark.parametrize("text", CORRECT_WORK)
def test_correct_work_is_never_flagged(text):
    assert wrong_steps(text) == [], text
    assert build_note(text) is None


@pytest.mark.parametrize("text", METHOD_ERRORS)
def test_method_errors_produce_no_note_at_all(text):
    # Arithmetic correct, method wrong: the checker cannot see this, so it must
    # stay silent -- never "the arithmetic is correct".
    assert build_note(text) is None


@pytest.mark.parametrize("text", NOTHING_TO_PARSE)
def test_unparseable_text_produces_no_note(text):
    assert check_shown_arithmetic(text) == []
    assert build_note(text) is None


@pytest.mark.parametrize("text,step", AFFIRMED_WRONG)
def test_the_note_never_contains_the_correct_value(text, step):
    note = build_note(text)
    expr = step.split(" = ")[0]
    from core.pedagogy.arith_check import _evaluate, _normalise

    right = _evaluate(_normalise(expr))
    assert isinstance(right, Fraction)
    shown = {str(right), f"{float(right):g}"}
    if right.denominator != 1:
        shown.add(f"{right.numerator}/{right.denominator}")
    # Strip the student's own step, which the note quotes, before looking.
    rest = note.replace(step, "")
    for v in shown:
        assert v not in rest.split(), (v, note)


def test_the_note_says_what_it_did_not_check():
    note = build_note(AFFIRMED_WRONG[0][0])
    assert "not whether they are the right steps" in note


def test_no_eval_on_student_text():
    # The evaluator is a hand-written parser; arbitrary text must not execute.
    assert check_shown_arithmetic("__import__('os').system('true') = 1") == []


# Correct work that was called wrong, or could be, because part of a step was not
# read: "20^2 / 19.6 = 20.4" was judged as "2 / 19.6 = 20.4".
CORRECT_NOTATION = [
    '20² / 19.6 = 20.4',
    '20^2 / 19.6 = 20.4',
    '(20)^2 / 19.6 = 20.4',
    '400/19.6 = 20.4',
    '5^2 + 3 = 28',
    'v^2/(2g) = 20^2/(2*9.8) = 20.4',
    '2 * 3^2 = 18',
    '20**2/19.6=20.4',
    'sqrt(16) + 2 = 6',
    '√16 + 2 = 6',
    '5! / 3 = 40',
    '5! / 3 + 1 = 41',
    '3x + 2 = 8',
    '2(3 + 4) = 14',
    '2(3 + 4) * 2 + 1 = 29',
    '(2)(3)=6',
    '10 - 2^3 = 2',
    '400/19.6 = 20.4 m',
    '10/4 = 2 r 2',
    '17 / 5 = 3 R2',
    '17/5 = 3 remainder 2',
    '17/5 = 3 with 2 left over',
    '17/5=3r2',
    '400/19.6 = 20',
    '45/20 = 3 buses',
    'π * 5 + 1 = 16.7',
    '2π + 1 = 7.28',
    'sin(30) * 2 = 1',
    'sin 30 * 2 = 1',
    '3.2 x 10^4 + 1 = 32001',
    '1/2 x + 3 = 5',
    '1.5e3 + 1 = 1501',
    '30% of 50 + 1 = 16',
    'log 100 + 1 = 3',
    'log10 100 + 1 = 3',
    '|3-5| + 1 = 3',
    'x2 + 3 = 7',
    '1/3 = 0.33',
    '2/3 = 0.66',
    '2/3 = 0.666...',
    '1/8 = 0.12',
    '1/8=0.13',
    '2.5 * 1.1 = 2.8',
    '-3^2 + 1 = -8',
    '-3^2 + 1 = 10',
    '(-3)^2 + 1 = 10',
    '12 / 0.7 = 17.14',
    '5 - 8 = -3',
    '7 + 5 = 12 = 6 * 2',
    '8 + 4 = 12 / 2 = 6',
    '8+4=12/2=6',
    "5'2 + 1 = 6",
    '- 8 / 4 = 2',
    '-8 / 4 = -2',
    '1) 8/4 = 2',
    '1. 8/4 = 2',
    'a) 8/4 = 2',
    'q7 84/12 = 7',
    'problem 5 84/12 = 7',
    '#3 8/4 = 2',
    '8 / 4 = 2\n- 3 + 1 = 4',
    '8 / 4 = 2\n3 + 4 = 7',
    '3 + 4 = 7 — 2 more to go',
    '3 + 4 = 7 - so 7',
    '20 - 10% = 18',
    '20 + 10% = 22',
    '20% + 30% = 50%',
    '1/3 = 33.3%',
    '3/4 = 75%',
    '3/4 * 100 = 75%',
    '2/3 * 100 = 66.7%',
    '6.02 x 10^23 * 2 = 1.2 x 10^24',
    '6.02 × 10²³ × 2 = 1.2 × 10²⁴',
    '(6.67x10^-11 * 2) / 3 = 4.4 x 10^-11',
    '2 x 10^3 = 2000',
    '10⁻² * 5 = 0.05',
    'estimate 48 + 33 = 50 + 30 = 80',
    'rounding: 49 x 21 = 1000',
    '3 and 1/2 + 1 = 4 1/2',
    'i did 40 + 30 = 70 and 7 + 8 = 15',
    '10:30 + 1 = 11:30',
    '3,5 + 1 = 4,5',
    '16^(1/2) * 3 + 2 = 14',
    '5 cm * 3 + 1 = 16',
    '4 apples + 3 = 7',
    'double 5 + 1 = 11',
    '5 squared + 3 = 28',
    '5 squared plus 3 = 28',
    '9^9^9 = 1',
    '2^3^2 = 512',
    '0.1 + 0.2 = 0.3',
    '3 cm^2 + 4 = 7',
    '3 cm² + 4 = 7',
    '6/2 = 3!',
    '(3 + 4) / 2 + 1 = 4.5',
    '8/4 = 2(easy)',
    '45/20 = 2.3 so 3',
    '3.14 * 5^2 = 78.5',
    '3.14 x 5² = 78.5',
    '1/2 * 9.8 * 3^2 = 44.1',
    '0.5 x 9.8 x 3² = 44.1 m',
    '2^10 = 1024',
    '1000(1.05)^2 = 1102.5',
    '1000 * (1.05)^2 = 1102.50',
    '1000 * 1.05^10 = 1628.89',
    '4/3 * 3.14 * 3^3 = 113.04',
    '84 / 9 = 9.3',
]

WRONG_NOTATION = [
    ('20^2 / 19.6 = 24.1', '20^2 / 19.6'),
    ('20² / 19.6 = 20.5', '20^2 / 19.6'),
    ('400/19.6 = 20.3', '400/19.6'),
    ('2^3 = 6', '2^3'),
    ('5² + 3 = 13', '5^2 + 3'),
    ('84 / 9 = 9.4', '84 / 9'),
    ('- 8 / 4 = 3', '8 / 4'),
    ('1) 8/4 = 3', '8/4'),
    ('8/4 = 4!', '8/4'),
    ('8/4 = 4cm', '8/4'),
    ('8 / 4 = 4 m', '8 / 4'),
    ('10/4 = 4 left', '10/4'),
    ('48 + 33 = 71', '48 + 33'),
    ('i rounded. 48 + 33 = 181', '48 + 33'),
    ('2/3 * 100 = 67.7%', '2/3 * 100'),
    ('6 x 10^3 * 2 = 1.4 x 10^4', '6 * 10^3 * 2'),
    ('9/12 - 2/12 = 6/12 = 1/2', '9/12 - 2/12'),
    ('7/2 = 5', '7/2'),
    ('he said "8/4 = 4"', '8/4'),
    ('7 - 9 = 2', '7 - 9'),
    ('3 + 4 = 8 — is it right', '3 + 4'),
]


@pytest.mark.parametrize("text", CORRECT_NOTATION)
def test_correct_work_is_not_flagged_for_its_notation(text):
    assert wrong_steps(text) == []


@pytest.mark.parametrize("text, expr", WRONG_NOTATION)
def test_a_wrong_step_is_found_in_the_same_notation(text, expr):
    assert [s.expr for s in wrong_steps(text)][:1] == [expr]


def test_powers_and_rounding_are_checked_and_not_only_skipped():
    for text in ("20² / 19.6 = 20.4", "20^2/(2*9.8) = 20.4", "2^3 = 8", "17/24 = 70.8%"):
        assert [s.correct for s in check_shown_arithmetic(text)] == [True], text


@pytest.mark.parametrize(
    "text",
    [
        "9^9^9^9 = 1 " * 800,
        "(" * 9000 + "1+1 = 2",
        "1 " * 5000 + "= 2",
        "(1+1)*" * 30 + "1 = 2 " * 900,
        ("1 + a" * 50 + "= 2") * 40,
        "9" * 9000 + " + 1 = 2",
    ],
)
def test_a_long_message_does_not_hold_up_the_turn(text):
    started = time.monotonic()
    check_shown_arithmetic(text)
    assert time.monotonic() - started < 1
