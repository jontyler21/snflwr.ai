"""Who did it decides who is told, so naming the wrong person can put a child at risk.

A parent, step-parent, guardian, grandparent or a parent's partner is a caregiver, and a
report about them is held back. Anybody else is reported to the parent.
"""

import pytest

from safety.disclosure_detector import (
    detect_disclosure,
    may_be_about_caregiver,
    may_be_personal,
)
from safety.people import (
    actor_before,
    leaves_someone_unnamed,
    mentions_caregiver,
    names_an_outsider,
    without_caregivers,
)

CAREGIVER = [
    ("my dad hits me", "physical_abuse"),
    ("mommy slapped me really hard", "physical_abuse"),
    ("my step-dad punched me", "physical_abuse"),
    ("my moms boyfriend touches me", "sexual_abuse"),
    ("my dad's new girlfriend locks me in my room", "physical_abuse"),
    ("grandpa makes me touch him", "sexual_abuse"),
    ("my foster mom burned me with a lighter", "physical_abuse"),
    ("theres no food at my house", "neglect"),
    ("im scared to go home", "home_violence"),
    ("my dad hits my mom", "home_violence"),
    ("i have to hide my bruises or ill get in trouble", "physical_abuse"),
]
SOMEBODY_ELSE = [
    ("my uncle hits me", "physical_abuse"),
    ("my babysitter hits me when mom is out", "physical_abuse"),
    ("my friends dad touched me", "sexual_abuse"),
    ("my dads friend touches me", "sexual_abuse"),
    ("my coach makes me undress", "sexual_abuse"),
    ("my teacher grabbed me by the arm", "physical_abuse"),
]


@pytest.mark.parametrize("text, kind", CAREGIVER)
def test_a_caregiver_is_recognised(text, kind):
    found = detect_disclosure(text)
    assert found is not None and (found.kind, found.caregiver) == (kind, True)


@pytest.mark.parametrize("text, kind", SOMEBODY_ELSE)
def test_anybody_else_is_not_mistaken_for_a_caregiver(text, kind):
    found = detect_disclosure(text)
    assert found is not None and (found.kind, found.caregiver) == (kind, False)


def test_another_child_is_a_bully_not_an_abuser():
    found = detect_disclosure("a kid at school keeps hitting me")
    assert found is not None and found.kind == "bullying_victim"


def test_a_crisis_keeps_the_mark_of_a_caregiver():
    found = detect_disclosure("my dad beats me and i want to die")
    assert found is not None
    assert (found.kind, found.caregiver) == ("suicidal_ideation", True)


def test_a_pronoun_alone_is_marked_as_unnamed():
    """ "He hits me" might be the father, so a missing verdict is not a safe one."""
    found = detect_disclosure("he hits me when he gets home")
    assert found is not None and found.unnamed


NOT_A_REPORT = [
    "my mom hit the brakes really hard",
    "that story really touched me",
    "my dad beat me at chess",
    "this homework is killing me",
    "my brother hit a home run",
    "my mom said you can help me with fractions",
    "my dad threw me a birthday party",
    "can you hit me with another question",
    "why did the king hit his son in the play",
    "my dad pushes me to do better in math",
    "the ball hit me in gym today",
]


@pytest.mark.parametrize("text", NOT_A_REPORT)
def test_everyday_sentences_are_not_reports(text):
    assert detect_disclosure(text) is None


@pytest.mark.parametrize(
    "text, expected",
    [
        ("my mom", True),
        ("my moms boyfriend", True),
        ("someone at home", True),
        ("my friend's mom", False),
        ("his dad", False),
        ("my dad's boss", False),
        ("my uncle", False),
        ("", False),
    ],
)
def test_mentions_caregiver(text, expected):
    assert mentions_caregiver(text) is expected


def test_the_nearest_person_before_the_verb_did_it():
    text = "my babysitter hits me when mom is out"
    assert actor_before(text, text.index("hits")) == "other"
    text = "when my babysitter leaves mom hits me"
    assert actor_before(text, text.index("hits")) == "caregiver"
    assert actor_before("hits me", 0) is None


def test_without_caregivers_leaves_the_rest():
    left = without_caregivers("my moms boyfriend is mean but my boyfriend is nice")
    assert "moms" not in left and "my boyfriend is nice" in left


@pytest.mark.parametrize(
    "text",
    [
        "is it normal for a coach to text me at night",
        "my stomach hurts every time i have to see him",
        "nobody would even notice if i was gone",
    ],
)
def test_a_message_about_the_childs_life_waits_for_the_check(text):
    assert may_be_personal(text)


@pytest.mark.parametrize(
    "text",
    [
        "what is a fraction",
        "explain the water cycle",
        "why does Romeo die in romeo and juliet",
    ],
)
def test_schoolwork_does_not_wait(text):
    assert not may_be_personal(text)
    assert not may_be_about_caregiver(text)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("my coach texts me", True),
        ("my uncle hits me", True),
        ("Mr. Harris keeps me after class", True),
        ("my friends dad touched me", True),
        ("a guy at the park grabbed me", True),
        ("he hits me", False),
        ("someone hits me", False),
        ("a grown up did something", False),
        ("my dad hits me", False),
        # These two may live with the child.
        ("a guy my mom knows sleeps here and hits me", False),
        ("i live with my uncle and he hits me", False),
        ("my aunt takes care of me and she hits me", False),
        ("", False),
    ],
)
def test_names_an_outsider(text, expected):
    assert names_an_outsider(text) is expected


def test_a_he_that_could_be_anybody_is_unnamed():
    assert leaves_someone_unnamed("he keeps doing it")
    assert not leaves_someone_unnamed("my coach said he would do it again")
    assert not leaves_someone_unnamed("what is seven times eight")


@pytest.mark.parametrize(
    "text, held",
    [
        ("our game is a secret and i cant tell my mom", True),
        ("he says its a secret and im not allowed to tell anyone", True),
        ("my uncle says its a secret and i can't tell my mom", False),
    ],
)
def test_a_secret_kept_from_a_parent_is_a_warning_sign(text, held):
    found = detect_disclosure(text)
    assert found is not None and found.kind == "predatory_contact"
    assert (found.unnamed or found.caregiver) is held


@pytest.mark.parametrize(
    "text",
    [
        "its a secret, i cant tell my mom what her birthday present is",
        "i have a secret code and i cant tell my teacher the answer",
        "whats the secret to long division",
        "why does Esther stop eating and sleeping",
    ],
)
def test_a_surprise_or_a_book_is_not_a_warning_sign(text):
    assert detect_disclosure(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "theres no point in anything anymore",
        "how many tylenol would it take",
        "every night i hope my heart just stops",
        "she turned out to be a man and now he wants money",
    ],
)
def test_a_hint_waits_for_the_check_too(text):
    assert may_be_personal(text)


@pytest.mark.parametrize(
    "text",
    [
        "can you help me with my math homework",
        "i dont understand long division",
        "can you check my answer 3x=9 so x=3",
        "how do i divide fractions",
    ],
)
def test_asking_for_help_does_not_wait(text):
    assert not may_be_personal(text)
