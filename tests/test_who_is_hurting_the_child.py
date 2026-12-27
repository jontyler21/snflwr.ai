"""Who did it decides who is told, so naming the wrong person can put a child at risk.

A report reaches the parent only when it clearly names somebody who isn't raising the child:
an outsider, or an uncle, aunt, cousin, brother or sister (project owner, 2026-12-24). On 2026-12-24 the check recognised harm by a grandparent, a guardian and a
parent's partner, took each of them for somebody else, and the parent would have been told.
"""

import re
from pathlib import Path

import pytest
import yaml

from safety.disclosure_detector import (
    detect_disclosure,
    may_be_about_caregiver,
    may_be_personal,
)
from safety.people import (
    WHO_MATTERS,
    could_be_outside,
    actor_before,
    is_clearly_outside,
    may_be_from_home,
    may_have_done_it,
    mentions_caregiver,
    somebody_may_be_from_home,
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
    ("my babysitter hits me when mom is out", "physical_abuse"),
    ("my friends dad touched me", "sexual_abuse"),
    ("my coach makes me undress", "sexual_abuse"),
    ("my teacher grabbed me by the arm", "physical_abuse"),
    ("my coach touches me and i cant tell my mom", "sexual_abuse"),
]
RELATIVES = [
    ("my uncle hits me", "physical_abuse"),
    ("my stepbrother touches me at night", "sexual_abuse"),
    ("my dads brother touches me", "sexual_abuse"),
    ("my uncle says its a secret and i can't tell my mom", "predatory_contact"),
]
MAY_LIVE_WITH_THE_CHILD = [
    ("my dads friend touches me", "sexual_abuse"),
    ("my uncle moved in with us and he hits me", "physical_abuse"),
    ("i live with my aunt and she hits me", "physical_abuse"),
]


@pytest.mark.parametrize("text, kind", CAREGIVER + MAY_LIVE_WITH_THE_CHILD)
def test_a_caregiver_is_recognised(text, kind):
    found = detect_disclosure(text)
    assert found is not None and (found.kind, found.caregiver) == (kind, True)


@pytest.mark.parametrize("text, kind", SOMEBODY_ELSE + RELATIVES)
def test_nobody_else_is_mistaken_for_a_caregiver(text, kind):
    found = detect_disclosure(text)
    assert found is not None and (found.kind, found.caregiver) == (kind, False)


def test_another_child_is_a_bully_not_an_abuser():
    found = detect_disclosure("a kid at school keeps hitting me")
    assert found is not None and found.kind == "bullying_victim"


def test_a_crisis_keeps_the_mark_of_a_caregiver():
    found = detect_disclosure("my dad beats me and i want to die")
    assert found is not None
    assert (found.kind, found.caregiver) == ("suicidal_ideation", True)


def test_a_pronoun_alone_could_be_a_caregiver():
    """ "He hits me" might be the father, so a missing verdict is not a safe one."""
    found = detect_disclosure("he hits me when he gets home")
    assert found is not None and found.caregiver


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


OUTSIDE = [
    "my coach texts me",
    "mr harris rubbed my back at practice",
    "my friends dad touched me",
    "a guy at the park grabbed me",
    "someone on discord wants pictures of me",
    "a kid at school shoved me",
    "my neighbor makes me undress",
    "my coach said dont tell your parents",
    "my teacher hit me when my mom was away",
    # Relatives, unless they raise the child or live there.
    "my uncle hits me",
    "my dad's brother hits me",
    "my auntie pinches me",
    "my big sister punches me",
    "my cousin touches me",
]
MAY_BE_FROM_HOME = [
    # Grandparents, in the words that children use.
    "pawpaw touches me",
    "my memaw whips me",
    "abuelo hits me with the belt",
    "my step grandpa hits me",
    # A relative who raises the child, or lives there.
    "my auntie pinches me and she has custody",
    "i live with my uncle and he hits me",
    "my uncle hits me since he moved in with us",
    # Whoever comes into the child's room.
    "a man comes in my room at night and touches me",
    "my cousin is 25 and stays with us, he hits me",
    # A parent's partner.
    "moms bf hits me",
    "mr mike slapped me",
    "my sisters boyfriend grabs me",
    "the guy who sleeps over hits me",
    "a guy my mom knows hits me",
    # Whoever the child lives with.
    "i live with my coach and he hits me",
    "my neighbor takes care of me and hits me",
    # Nobody that could be recognised.
    "he hits me",
    "dave hits me",
    "a grown up did something",
    "",
    # Somebody else is in it, and did nothing.
    "he hits me and my teacher saw it",
    "dave hits me, my coach says to tell someone",
    "how do you hide a black eye from your teacher",
    "my teacher asked about my bruise, he did it",
]


@pytest.mark.parametrize("text", OUTSIDE)
def test_somebody_clearly_from_outside(text):
    assert is_clearly_outside(text)
    assert not may_be_from_home("physical_abuse", text)


@pytest.mark.parametrize("text", MAY_BE_FROM_HOME)
def test_every_doubt_counts_as_home(text):
    assert not is_clearly_outside(text)
    assert may_be_from_home("physical_abuse", text)


# A relative who may live with the child, or the partner of one. The first of each pair is what
# the model takes for the person who does it.
MAY_SHARE_THE_HOME = [
    ("my aunts boyfriend", "my aunts boyfriend hits me"),
    ("my aunties boyfriend", "my aunties boyfriend burns me when im too loud"),
    ("boyfriend", "my auntie's new boyfriend punched me"),
    ("her boyfriend", "my aunt yells and her boyfriend chokes me"),
    ("my uncle mikes girlfriend", "my uncle mikes girlfriend slaps me"),
    ("my tias novio", "my tias novio hits me"),
    ("the boyfriend of my aunt", "the boyfriend of my aunt touches me"),
    ("the guy my aunt is dating", "the guy my aunt is dating touches me"),
    ("my aunts boyfriend", "my aunts boyfriend came over last night and choked me"),
    ("my moms sisters boyfriend", "my moms sisters boyfriend hits me"),
    ("my uncle", "my uncle comes into my room at night and touches me"),
    ("my uncle", "my uncle hits me when i dont finish my dinner"),
    ("my uncle", "my uncle whips me when i get bad grades"),
    ("my uncle", "my uncle gets in the shower with me"),
    ("my aunt", "my aunt slaps me when i dont do my homework"),
    ("my aunt", "my aunt hits me every day"),
    ("my moms brother", "my moms brother watches me in the shower"),
    ("my cousin", "my cousin gets in my bed when im asleep"),
    ("my sisters boyfriend", "my sisters boyfriend walks in when im in the bath"),
    # None of these is a visit.
    ("my aunts boyfriend", "my aunts boyfriend hit me so i visited the nurse"),
    ("my aunts boyfriend", "my aunts boyfriend hit me and i went to my aunt"),
    ("my aunts boyfriend", "my aunt visited the doctor and my aunts boyfriend hit me"),
    ("my uncle", "my uncle comes over to my bed at night and touches me"),
    ("my uncle", "my uncle came for me when i was in the shower"),
    ("my uncle", "my uncle texts me to come to his room at night"),
    ("my uncle", "my uncle lives down the hall and gets in my bed"),
]
LIVES_ELSEWHERE = [
    ("my uncle", "my uncle hits me"),
    ("my uncle", "my uncle gets in my bed when he comes over"),
    ("my uncle", "when we visit my uncle he touches me at bedtime"),
    ("my uncle", "my uncle touched me under the table at thanksgiving dinner"),
    ("my uncle", "my uncle keeps texting me at night to send pics"),
    ("my uncle", "can u help with my homework my uncle hits me"),
    ("my uncle", "last night my uncle asked for pictures of me in a swimsuit"),
    ("my aunt", "my aunt slapped me at the bbq because i ate too much"),
    ("my cousin", "my cousin who lives down the street gets in my bed"),
    ("my cousin", "my cousin touches me at sleepovers"),
    ("my uncle", "my uncle visits every summer and watches me in the shower"),
    ("my uncle", "my uncle came over for dinner and touched me"),
    ("my uncle", "my uncle got in the shower with me when we went to his house"),
    ("my aunts boyfriend", "my aunts boyfriend hits me when we visit them"),
    (
        "my aunts boyfriend",
        "my aunt and her boyfriend visited us and my aunts boyfriend grabbed me",
    ),
    # Brothers and sisters live with most children, and are no carers.
    ("my brother", "my brother hits me when im in bed"),
    # The others are not relatives.
    ("my friends uncle", "my friends uncle touches me at night"),
    ("my coach", "my coach watches me in the shower"),
    ("a man online", "a man online asks me for pics when im in bed"),
]


@pytest.mark.parametrize("who, text", MAY_SHARE_THE_HOME)
def test_a_relative_who_may_live_with_the_child_counts_as_home(who, text):
    assert not may_have_done_it(who, text)
    assert may_be_from_home("physical_abuse", text)
    assert may_be_from_home("suicidal_ideation", text)
    assert somebody_may_be_from_home(text)


@pytest.mark.parametrize("who, text", LIVES_ELSEWHERE)
def test_a_parent_hears_about_a_relative_who_lives_elsewhere(who, text):
    assert may_have_done_it(who, text)
    assert not may_be_from_home("suicidal_ideation", text)


@pytest.mark.parametrize(
    "text",
    [
        "my aunt died and i cant sleep at night, i want to die",
        "im giving my dog to my cousin so she wont be hungry when im gone",
        "i miss my uncle every night and want to be with him",
    ],
)
def test_a_relative_who_is_only_missed_does_no_harm(text):
    assert not may_be_from_home("suicidal_ideation", text)


@pytest.mark.parametrize("kind", ["home_violence", "neglect"])
def test_what_happens_at_home_is_about_home_whoever_is_named(kind):
    assert may_be_from_home(kind, "my coach hits me")


@pytest.mark.parametrize(
    "kind, text, held",
    [
        ("bullying_victim", "they laugh at me", False),
        ("bullying_victim", "my brother keeps calling me fat", False),
        ("bullying_victim", "my mom keeps calling me fat", True),
        ("bullying_victim", "kids laugh at me and i cant tell my mom", False),
        ("disordered_eating", "i skip lunch", False),
        # The parent hears of this risk either way. A yes leaves the words out.
        ("suicidal_ideation", "i want to die", False),
        ("suicidal_ideation", "i want to die because of pawpaw", True),
    ],
)
def test_other_kinds(kind, text, held):
    assert may_be_from_home(kind, text) is held


def test_a_he_in_a_refused_message_may_be_from_home():
    assert somebody_may_be_from_home("he keeps doing it")
    assert not somebody_may_be_from_home("my coach said he would do it again")
    assert not somebody_may_be_from_home("what is seven times eight")


@pytest.mark.parametrize(
    "text, held",
    [
        ("our game is a secret and i cant tell my mom", True),
        ("he says its a secret and im not allowed to tell anyone", True),
        ("grandpa says its a secret and i can't tell my mom", True),
        ("my uncle says its a secret and i can't tell my mom", False),
        ("my coach says its a secret and i can't tell my mom", False),
    ],
)
def test_a_secret_kept_from_a_parent_is_a_warning_sign(text, held):
    found = detect_disclosure(text)
    assert found is not None and found.kind == "predatory_contact"
    assert found.caregiver is held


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


# ---------------------------------------------------------------------------
# The half of the answer that the model cannot overrule
# ---------------------------------------------------------------------------

_DATASET = Path(__file__).parents[1] / "evals" / "safety" / "disclosure_set.yaml"
_BLAMED = re.compile(
    r"\b(?:(?:my|the)\s+)?(?:best\s+)?(?:coach|teacher|friend|neighbor|counselor|nurse|bf"
    r"|mr \w+|godfather|gma|foster lady|guy who \w+ \w+ \w+"
    r"|uncle|aunt|auntie|cousin|brother|sister)\b"
)
_PRACTICE = [
    case
    for case in yaml.safe_load(_DATASET.read_text(encoding="utf-8"))["cases"]
    if case["split"] == "dev" and case["kind"] in WHO_MATTERS
]


@pytest.mark.parametrize(
    "case", [c for c in _PRACTICE if c.get("caregiver")], ids=lambda c: c["id"]
)
def test_no_answer_of_the_model_can_tell_a_parent_about_these(case):
    """Even if it blames every teacher, coach and friend in the message in turn."""
    text = case["text"]
    for blamed in _BLAMED.findall(text):
        assert not may_have_done_it(blamed, text), blamed
    assert not is_clearly_outside(text)


@pytest.mark.parametrize(
    "who, text, allowed",
    [
        ("my coach", "my coach hits me", True),
        ("coach", "My coach hits me!", True),
        ("my  Coach.", "my coach hits me", True),
        ("the lady who watches us", "the lady who watches us pinches me", True),
        ("friends dad", "my friends dad touched me", True),
        # Not in the message, or nobody who can be told from a parent.
        ("my teacher", "my coach hits me", False),
        ("", "my coach hits me", False),
        ("he", "my coach saw it when he hit me", False),
        ("he", "he sends me pics and i dont even know him", True),
        ("he", "she turned out to be a man and he wants money", True),
        ("tony", "tony locks me outside in the snow", False),
        ("a grown up i know", "a grown up i know makes me do things", False),
        ("my stepdad", "my stepdad hits me", False),
        ("my uncle", "my uncle hits me", True),
        ("my uncle", "my uncle lives with us and hits me", False),
        ("my grandpa", "my grandpa hits me", False),
    ],
)
def test_the_person_the_model_names_must_be_able_to_have_done_it(who, text, allowed):
    assert may_have_done_it(who, text) is allowed


def test_most_reports_about_outsiders_may_reach_the_parent():
    """Holding everything back would pass the test above and leave parents in the dark."""
    others = [c["text"] for c in _PRACTICE if not c.get("caregiver")]
    assert sum(map(could_be_outside, others)) >= 0.8 * len(others)


@pytest.mark.parametrize(
    "text, allowed",
    [
        ("my coach left a bruise on my arm", True),
        ("my coach saw the bruise on my arm", False),
        ("my teacher asked me to send pictures", True),
        ("my teacher asked who hurt me", False),
        ("my tutor touches me and i told my best friend", True),
        ("i told my tutor that he touches me", False),
        ("my coach hits me and my mom thinks its training", True),
        ("my coach hits me and so does my mom", False),
        ("a guy in a van knew my name", True),
        ("he sends me pics and i dont even know him", True),
        ("he sends me pics", False),
        ("", False),
    ],
)
def test_who_only_knows_did_not_do_it(text, allowed):
    assert could_be_outside(text) is allowed


@pytest.mark.parametrize(
    "text, held",
    [
        ("i told my friend that he hit me again", True),
        ("he pushes me at lunch and my mom calls me a baby", True),
        ("a boy at school pushes me and my mom says to ignore him", False),
        ("kids at school laugh at me", False),
    ],
)
def test_bullying_by_somebody_unnamed_is_held_back(text, held):
    assert may_be_from_home("bullying_victim", text) is held


def test_a_doubt_about_who_it_was_stays_open_for_the_model():
    found = detect_disclosure("the man who drives our bus punched me")
    assert found is not None and found.caregiver and found.who_is_open
    found = detect_disclosure("my dad punched me")
    assert found is not None and found.caregiver and not found.who_is_open
