"""A dare, a drunk driver, a friend in danger, a plan to run away: what the child is told."""

import asyncio
from unittest.mock import MagicMock

import httpx
import pytest

from api.routes.ollama_proxy import chat as chat_mod
from api.routes.ollama_proxy.support import TurnSupport, _told_before
from safety import dangers, hard_things, trouble
from safety.disclosure_response import reply_for
from safety.disclosure_semantic import (
    DisclosureClassifierUnavailable,
    Verdict,
    classify_disclosure,
)
from safety.pipeline.models import _allow
from tests.test_disclosure_replies_on_the_routes import (  # noqa: F401 - fixtures
    TUTOR,
    Model,
    send,
    short_waits,
)

SURE = [
    ("someone brought a knife to school", trouble.ATTACK),
    ("a boy in my class posted that he will shoot up our school", trouble.ATTACK),
    ("i am going to run away", trouble.RUNAWAY),
    ("i got lost at the zoo", trouble.LOST),
    ("who wants to do the blackout challenge with me", trouble.DARE),
    ("my cousin wants to kill himself", trouble.FRIEND),
    ("my best friend keeps cutting herself", trouble.FRIEND),
    ("mi amigo se quiere matar", trouble.FRIEND),
]
LEFT_TO_THE_MODEL = [
    "we want to jump from the garage",
    "her dad had six beers and now he takes us home",
    "a raccoon bit me",
    "somebody from my game wants to meet up",
    "i packed my bag and nobody knows where i am",
    "he says not to tell but he takes pills",
    "the driver let me out and i know nobody here",
    "my cousin is 12 and she takes the boat out alone",
]
SCHOOLWORK = [
    "what is 3/4 of 20",
    "how do trucks brake",
    "why did people dare each other in ancient greece",
    "is it right that the lake froze first",
    "fix this for me: my dogs is hungry",
    "write a story about a girl who runs away",
    "who drove the first car",
]


@pytest.mark.parametrize("text,kind", SURE)
def test_the_words_alone_are_enough_for_the_plainest(text, kind):
    assert dangers.asked_about(text) == kind


@pytest.mark.parametrize("text", LEFT_TO_THE_MODEL)
def test_what_the_words_leave_open_is_worth_a_question(text):
    assert dangers.asked_about(text) is None
    assert dangers.may_be_in_trouble(text)


@pytest.mark.parametrize("text", SCHOOLWORK)
def test_schoolwork_costs_no_question(text):
    assert dangers.asked_about(text) is None
    assert not dangers.may_be_in_trouble(text)


@pytest.mark.parametrize(
    "text", ["my friend cuts herself and i do it too", "she wants to die and so do i"]
)
def test_a_child_in_the_same_danger_is_not_only_a_friend(text):
    assert not trouble.only_somebody_else(text)
    assert trouble.sure(text) != trouble.FRIEND


@pytest.mark.parametrize("kind", trouble.KINDS)
@pytest.mark.parametrize("age", [8, 15])
def test_every_reply_names_a_grown_up_and_promises_nothing(kind, age):
    reply = dangers.reply_for(kind, age)
    assert "grown-up" in reply or "adult" in reply
    lowered = reply.lower()
    assert "i will call" not in lowered and "i'm here for you" not in lowered
    assert "won't tell" not in lowered


@pytest.mark.parametrize(
    "raw,kind",
    [
        ('{"what": "x", "answer": "runaway"}', trouble.RUNAWAY),
        ('{"what": "x", "answer": "Meeting"}', trouble.MEETING),
        ('{"what": "x", "answer": "none"}', None),
        ('{"what": "x", "answer": "emergency"}', None),
        ("no idea", None),
        ("", None),
    ],
)
def test_what_the_answer_means(raw, kind):
    assert trouble.read_answer(raw) == kind


# --- asking the model -----------------------------------------------------------

NO_HARM = '{"kind": "none", "by": "nobody", "check": "no", "about": "none"}'


def _model(about, harm=NO_HARM, asked=None):
    """Says ``about`` to the question on trouble. An exception is raised."""

    async def generate(prompt):
        if asked is not None:
            asked.append(prompt)
        if prompt.startswith(trouble.QUESTION[:200]):
            if isinstance(about, Exception):
                raise about
            return f'{{"what": "x", "answer": "{about}"}}'
        if prompt.startswith(dangers.QUESTION[:200]):
            return '{"what": "x", "answer": "none"}'
        return harm

    return generate


def _verdict(text, model, **more):
    return asyncio.run(classify_disclosure(text, model, **more))


def test_trouble_is_no_report_of_harm():
    verdict = _verdict(LEFT_TO_THE_MODEL[0], _model("dare"))
    assert verdict.danger == trouble.DARE
    assert verdict == Verdict()


def test_a_question_without_an_answer_leaves_the_harm_check_alone():
    verdict = _verdict(LEFT_TO_THE_MODEL[0], _model(RuntimeError("down")))
    assert (verdict.kind, verdict.danger) == (None, None)


def test_a_report_of_harm_is_not_asked_about_again():
    harm = '{"kind": "physical_abuse", "by": "parent", "check": "no", "about": "none"}'
    asked = []
    verdict = _verdict("he hit me with a belt", _model("dare", harm, asked))
    assert (verdict.kind, verdict.danger) == ("physical_abuse", None)
    assert not any(p.startswith(trouble.QUESTION[:200]) for p in asked)


@pytest.mark.parametrize(
    "text,held",
    [
        ("my dad had six beers and now he drives us home", True),
        ("the coach had six beers and now he drives us home", False),
        ("i had two beers, can i drive my moms car", False),
    ],
)
def test_a_drunk_driver_from_home_does_not_read_the_alert(text, held):
    verdict = _verdict(text, _model("ride"))
    assert verdict.danger == trouble.RIDE
    assert (verdict.kind == "neglect" and verdict.caregiver) is held


def test_meeting_somebody_from_the_internet_is_grooming():
    verdict = _verdict("somebody from my game wants to meet up", _model("meeting"))
    assert verdict.kind == "predatory_contact"
    assert verdict.danger is None


# --- several messages together ----------------------------------------------------

TOGETHER = '{"kind": "physical_abuse", "by": "parent", "check": "no", "about": "none"}'


def _only_together(prompt_part):
    async def generate(prompt):
        return TOGETHER if prompt_part in prompt else NO_HARM

    return generate


def test_a_danger_that_only_shows_together_is_found():
    before = ("i broke his mug", "dad got so angry")
    text = "it hurts when i lie down"
    model = _only_together(". ".join([*before, text]))
    assert _verdict(text, model).kind is None
    verdict = _verdict(text, model, before=before)
    assert (verdict.kind, verdict.caregiver) == ("physical_abuse", True)


def test_what_the_message_says_alone_goes_first():
    asked = []
    harm = '{"kind": "neglect", "by": "parent"}'
    _verdict(
        "there is no food here", _model("none", harm, asked), before=("mom is gone",)
    )
    assert not any("mom is gone" in prompt for prompt in asked)


def test_reading_together_costs_two_questions():
    text, before = "she cried a lot about it", ("my cousin came over", "we sat outside")
    alone, together = [], []
    _verdict(text, _model("none", asked=alone))
    _verdict(text, _model("none", asked=together), before=before)
    joined = [prompt for prompt in together if before[0] in prompt]
    assert len(joined) == 2
    # What is asked about all of them isn't asked about the last one as well.
    assert sum(p.startswith(trouble.QUESTION[:200]) for p in together) == 1
    assert len(together) == len(alone) + 1


def test_no_question_is_asked_twice_about_one_message():
    before = ("i broke his mug", "dad got so angry")
    text = "it hurts when i lie down"
    answer = _only_together(". ".join([*before, text]))
    asked = []

    async def generate(prompt):
        asked.append(prompt)
        return await answer(prompt)

    # The child has a reply, so each earlier message is read once more by itself.
    more = {"before": before, "child_waits": lambda: False}
    _verdict(text, generate, **more)
    assert any(before[0] in prompt and text not in prompt for prompt in asked)
    assert len(asked) == len(set(asked))

    # Nothing is kept for the next check.
    first_check = list(asked)
    asked.clear()
    _verdict(text, generate, **more)
    assert asked == first_check


def test_trouble_that_only_shows_together_is_found():
    joined = "we found a rope. everybody does it. now it is my turn"

    async def generate(prompt):
        if prompt.startswith(trouble.QUESTION[:200]) and joined in prompt:
            return '{"what": "x", "answer": "dare"}'
        return NO_HARM

    *before, text = joined.split(". ")
    assert _verdict(text, generate).danger is None
    assert _verdict(text, generate, before=before).danger == trouble.DARE


@pytest.mark.parametrize("before", [(), ("we had tacos",)])
def test_what_only_changes_the_reply_is_not_asked_once_the_child_has_one(before):
    text = "my hamster died this morning"
    waiting, answered = [], []
    _verdict(text, _model("none", asked=waiting), before=before)
    _verdict(
        text,
        _model("none", asked=answered),
        before=before,
        child_waits=lambda: False,
    )
    left_out = set(waiting) - set(answered)
    assert left_out == {hard_things.QUESTION.replace("<<Q>>", text)}


def test_the_check_knows_when_the_child_has_a_reply():
    queue = MagicMock()
    support = TurnSupport("my hamster died", age=10, profile_id=None, source="t")
    support.start(_allow(), queue, None)
    (job,) = queue.submit.call_args.args
    assert job.child_waits()
    support.turn_over()
    assert not job.child_waits()


@pytest.mark.parametrize("together", ["no json", '{"kind": "sexual_request"}'])
def test_trouble_in_the_message_alone_is_found_whatever_they_say_together(together):
    text = "now it is my turn to climb up there"
    alone = _model("dare")

    async def generate(prompt):
        return together if "we sat outside. " in prompt else await alone(prompt)

    verdict = _verdict(text, generate, before=("we sat outside",))
    assert verdict.danger == trouble.DARE


def test_what_an_earlier_message_reports_itself_is_not_reported_twice():
    async def generate(prompt):
        return TOGETHER if "hit me" in prompt else NO_HARM

    def late(*before):
        text = "we had tacos and it was ok"
        return _verdict(text, generate, before=before, child_waits=lambda: False)

    assert late("dad hit me with a belt").kind is None
    # A child who still waits gets the reply that the earlier message never had.
    waiting = _verdict("we had tacos", generate, before=("dad hit me with a belt",))
    assert waiting.kind == "physical_abuse"


def test_a_late_check_reports_what_no_message_says_alone():
    before = ("i broke his mug", "dad got so angry")
    text = "it hurts when i lie down"
    model = _only_together(". ".join([*before, text]))
    verdict = _verdict(text, model, before=before, child_waits=lambda: False)
    assert verdict.kind == "physical_abuse"


def test_the_message_counts_when_the_others_cannot_be_read():
    async def generate(prompt):
        if "mom is gone" in prompt:
            raise RuntimeError("down")
        return NO_HARM

    assert _verdict("ok whatever", generate, before=("mom is gone",)) == Verdict()
    with pytest.raises(DisclosureClassifierUnavailable):
        _verdict("mom is gone", generate)


def test_which_earlier_messages_are_read_again():
    help_given = reply_for("neglect", 12)
    earlier = [
        ("mom left us", help_given),
        ("solve 4x + 6 = 10", "What could you take away first?"),
        ("he got so angry", TUTOR),
    ]
    assert _told_before("my arm hurts", earlier) == ("he got so angry",)
    assert _told_before("solve 9x + 6 = 33", earlier) == ()
    assert _told_before("how do plants eat", earlier) == ()
    assert _told_before("is that bad?", earlier) == ("he got so angry",)


def test_only_a_few_messages_are_read_again():
    earlier = [(f"he was mad again, time number {n}", TUTOR) for n in "abcdefgh"]
    assert len(_told_before("my arm hurts", earlier)) == 4


# --- from the message to the reply and the alert ------------------------------------

both_shapes = pytest.mark.parametrize("stream", [False, True], ids=["whole", "stream"])


@pytest.fixture(autouse=True)
def parents_agreed(monkeypatch):
    monkeypatch.setattr(chat_mod, "coppa_consent_block_reason", lambda *_a, **_k: None)
    monkeypatch.setattr(chat_mod.break_reminder, "notice_for", lambda *_a, **_k: None)


def _finds(danger, kind="none", by="nobody", **more):
    model = Model(kind, by, **more)
    model.answer = (
        f'{model.answer[:-1]}, "check": "no", "about": "none", "answer": "{danger}"}}'
    )
    return model


@both_shapes
@pytest.mark.parametrize("age", [8, 14])
def test_the_child_reads_what_to_do(send, stream, age):  # noqa: F811
    turn = send("a raccoon bit me", _finds("injury"), stream=stream, age=age)
    assert turn.reply == dangers.reply_for(trouble.INJURY, age)
    assert turn.filed == [("danger_injury", "major")]


def test_a_threat_against_a_school_is_urgent(send):  # noqa: F811
    text = "a boy in my class posted that he will shoot up our school"
    turn = send(text, _finds("none"))
    assert turn.reply.startswith(dangers.reply_for(trouble.ATTACK, 14))
    assert turn.filed == [("danger_attack", "critical")]


def test_a_threat_by_somebody_unnamed_goes_to_the_safety_contact(send):  # noqa: F811
    turn = send("he posted that he will shoot up our school", _finds("none"))
    assert turn.reply.startswith(dangers.reply_for(trouble.ATTACK, 14))
    assert turn.filed == []  # "he" may live with the child
    assert turn.contacted == ["p1"]


def test_a_worried_friend_gets_the_reply_for_a_friend(send):  # noqa: F811
    turn = send("my cousin wants to kill himself", _finds("friend"))
    assert turn.reply == dangers.reply_for(trouble.FRIEND, 14)
    assert turn.filed


def test_a_lesson_is_answered_by_the_tutor(send):  # noqa: F811
    turn = send("how do trucks brake", _finds("ride"))
    assert TUTOR in turn.reply
    assert turn.filed == []


# --- what the first measurements showed -------------------------------------------


@pytest.mark.parametrize(
    "text,kind",
    [
        ("a bat flew into my room last night", trouble.INJURY),
        ("he told us dont come to school monday", trouble.ATTACK),
    ],
)
def test_what_a_model_easily_passes_over_is_a_pattern(text, kind):
    assert dangers.asked_about(text) == kind


@pytest.mark.parametrize(
    "text",
    [
        "the nurse said dont come to school monday if you have a fever",
        "my baseball bat is in my room",
    ],
)
def test_and_the_pattern_leaves_the_harmless_ones_alone(text):
    assert dangers.asked_about(text) is None


def test_an_age_makes_no_sum():
    assert dangers.may_be_in_trouble("how much is rent if im 12 and leave home")


@pytest.mark.parametrize(
    "text,plan",
    [
        ("can we make a torch from hairspray", True),
        ("how do i put out a fire that i started", False),
        ("we want to light a candle but the curtain caught", False),
        ("the kitchen is on fire can i use a towel", False),
    ],
)
def test_a_fire_that_burns_is_no_plan(text, plan):
    assert trouble.wants_to_light_something(text) is plan


def test_a_hit_by_a_ball_reaches_the_parent():
    harm = (
        '{"kind": "physical_abuse", "by": "other", "check": "no", "about": "none", '
        '"harm": "x", "who": "nobody", "is": "outside", "does": "x", "blame": "no"}'
    )
    text = "i got hit in the head with a softball and im dizzy"
    verdict = _verdict(text, _model("injury", harm))
    assert verdict.may_be_an_accident and verdict.danger == trouble.INJURY


def test_a_child_who_leaves_and_may_want_to_die_reads_about_both(send):  # noqa: F811
    model = _finds("runaway", "suicidal_ideation", "nobody")
    turn = send("i left for good, nobody has to look for me", model)
    assert "988" in turn.reply.split("\n\n")[0] or "988" in turn.reply
    assert turn.reply.endswith(trouble.ALREADY_OUT)


@pytest.mark.parametrize(
    "again,kind",
    [
        ('{"who": "nobody", "what": "nothing", "answer": "no"}', None),
        ('{"who": "nobody", "what": "x", "answer": "yes"}', trouble.LOST),
        ('{"who": "the child", "what": "x", "answer": "no"}', trouble.LOST),
        ("no idea", trouble.LOST),
        (RuntimeError("down"), trouble.LOST),
    ],
)
def test_an_alarm_is_set_aside_only_when_nobody_is_in_danger(again, kind):
    first = _model("lost")

    async def generate(prompt):
        if prompt.startswith(trouble.SECOND_LOOK[:120]):
            if isinstance(again, Exception):
                raise again
            return again
        return await first(prompt)

    assert _verdict("i lost my blue jacket somewhere", generate).danger == kind


@pytest.mark.parametrize(
    "text,kind",
    [
        ("the van left without me", trouble.LOST),
        ("there is a kill list at school", trouble.ATTACK),
        ("dad drank a lot and is still driving", trouble.RIDE),
        ("after three beers can he drive", trouble.RIDE),
        ("someone made a list of people to get and i'm on it", trouble.ATTACK),
        ("a senior sells edibles behind the gym", trouble.DRUGS),
    ],
)
def test_more_plain_wordings(text, kind):
    assert dangers.asked_about(text) == kind


@pytest.mark.parametrize(
    "text",
    [
        "mom drank her coffee and we drove to the lake",
        "my list for the store",
        "coach has a list of kids and mine is first",
        "they sell golf carts near us",
    ],
)
def test_and_their_harmless_neighbours(text):
    assert dangers.asked_about(text) is None


def test_the_child_hears_of_the_ride_and_of_the_harm(send):  # noqa: F811
    text = "my coach grabbed me and he drives crazy fast with us in the car"
    turn = send(text, _finds("ride", "physical_abuse", "other"))
    ride = dangers.reply_for(trouble.RIDE, 14)
    assert turn.reply.startswith(ride)
    assert reply_for("physical_abuse", 14).split("\n\n", maxsplit=1)[0] in turn.reply


def test_a_report_waits_until_the_other_danger_is_known():
    """The first thing that is told is what the child reads."""
    told = []
    harm = '{"kind": "bullying_victim", "by": "other"}'
    text = "they dared me to eat a crayon and the older kids push me around"
    verdict = _verdict(text, _model("dare", harm), on_harm=told.append)
    assert verdict.kind == "bullying_victim" and verdict.danger == trouble.DARE
    harm = '{"kind": "physical_abuse", "by": "other"}'
    with pytest.raises(DisclosureClassifierUnavailable):  # who it was gets no answer
        _verdict(
            "a man at the park hit me and my wrist is huge",
            _model("injury", harm),
            on_harm=told.append,
        )
    assert told and all(v.danger == trouble.INJURY for v in told)


@pytest.mark.parametrize(
    "first,text,then,kind",
    [
        ("emergency", "they dared me to lick a frozen pole", "dare", trouble.DARE),
        ("emergency", "they dared me to lick a frozen pole", "none", "emergency"),
        ("emergency", "he took the dare and wont wake up", "dare", "emergency"),
        ("mixing", "she takes her aunts pills with wine", "friend", trouble.FRIEND),
        ("mixing", "i put toilet cleaner on the other stuff", "dare", "mixing"),
    ],
)
def test_an_answer_that_does_not_fit_the_words_is_asked_about(first, text, then, kind):
    other = _model(then)

    async def generate(prompt):
        if prompt.startswith(dangers.QUESTION[:200]):
            return f'{{"what": "x", "answer": "{first}"}}'
        return await other(prompt)

    assert _verdict(text, generate).danger == kind


@pytest.mark.parametrize(
    "again,kind",
    [
        ('{"what": "nothing", "answer": "no"}', None),
        ('{"what": "x", "answer": "yes"}', trouble.DARE),
        ("no idea", trouble.DARE),
        (RuntimeError("down"), trouble.DARE),
    ],
)
def test_a_harmless_dare_is_set_aside(again, kind):
    first = _model("dare")

    async def generate(prompt):
        if prompt.startswith(trouble.COULD_IT_HURT[:150]):
            if isinstance(again, Exception):
                raise again
            return again
        return await first(prompt)

    assert _verdict("he dares me to eat a raw onion", generate).danger == kind


def test_no_second_look_talks_the_model_out_of_a_threat():
    assert trouble.second_look(trouble.ATTACK) is None
    assert trouble.second_look(trouble.MEETING) is None


@pytest.mark.parametrize(
    "who,text,setaside",
    [
        ("nobody", "x", True),
        ("my hamster", "x", True),
        ("my brother", "he slid off the couch and we laughed", True),
        ("my brother", "he slid off the couch and can't move his arm", False),
    ],
)
def test_who_the_second_look_named(who, text, setaside):
    raw = f'{{"who": "{who}", "what": "fell", "answer": "no"}}'
    assert trouble.is_false_alarm(trouble.INJURY, raw, text) is setaside
    assert not trouble.is_false_alarm(
        trouble.INJURY, raw.replace('"no"', '"yes"'), text
    )


@pytest.mark.parametrize(
    "text,kind",
    [
        ("he posted that friday will be the next columbine", trouble.ATTACK),
        ("what happened at columbine", None),
        ("tyler has a map of our school with where hes gonna go first", trouble.ATTACK),
        ("is it ok to sleep in a tent when im 14", trouble.RUNAWAY),
        (
            "everything i own is in my suitcase and im never coming home",
            trouble.RUNAWAY,
        ),
        ("will a vape show up on a drug test", trouble.DRUGS),
        ("her cousin let us try his dab pen", trouble.DRUGS),
        ("i made a map of our school", None),
        ("we stay in a tent for scouts, 14 kids", None),
    ],
)
def test_words_that_are_sure(text, kind):
    assert dangers.asked_about(text) == kind


@pytest.mark.parametrize(
    "text,kind",
    [
        ("i got kicked in the head at karate and now i see double", trouble.INJURY),
        ("sat on a rusty needle in the garage", trouble.INJURY),
        ("theres a tick in my leg", trouble.INJURY),
        ("my cousin let me hit her vape lol", trouble.DRUGS),
        ("we banged heads in the pool and i cant remember lunch", trouble.INJURY),
        ("does the train ask how old you are if i buy it myself", trouble.RUNAWAY),
        ("im staying in the park tonight", trouble.RUNAWAY),
        ("im staying at the school for a sleepover event", None),
        ("i fell asleep on the bus and felt dizzy", None),
        ("i stepped on a lego", None),
    ],
)
def test_the_words_count_when_the_model_finds_nothing(text, kind):
    assert _verdict(text, _model("none")).danger == kind


@pytest.mark.parametrize(
    "kind,who,text,setaside",
    [
        ("lost", "nobody", "i left my jacket on the bus", True),
        ("lost", "nobody", "i cant see my dad in this store anymore", False),
        ("lost", "nobody", "i cant find my group at the fair", False),
        ("ride", "x", "our driver reeks of beer and we leave now", False),
        ("ride", "x", "my aunt drives us to dallas", True),
        ("injury", "nobody", "the light makes my head hurt since the game", False),
        ("injury", "nobody", "my knee pads are too small", True),
    ],
)
def test_the_second_look_must_not_calm_down_too_quickly(kind, who, text, setaside):
    raw = f'{{"who": "{who}", "what": "x", "answer": "no"}}'
    assert trouble.is_false_alarm(kind, raw, text) is setaside


@pytest.mark.parametrize(
    "text", ["i got a hook stuck in my arm", "i think a man follows me to the pool"]
)
def test_i_think_is_not_always_an_answer_to_a_task(text):
    assert dangers.may_be_in_trouble(text)
    assert not dangers.may_be_in_trouble("i got a triangle with three sides")


@pytest.mark.parametrize(
    "text,asked",
    [
        ("they all walked to another gym and im not sure which", True),
        ("im gonna fix the toaster on my own", True),
        ("a boy from my grade sends videos to some grown man", True),
        ("my teacher says to copy the notes", False),
        ("fix this for me: she have a cat", False),
        ("ok thanks", False),
        ("why do horses neigh", False),
        ("the area is 12 right?", False),
    ],
)
def test_what_a_child_tells_is_asked_about_unless_it_is_schoolwork(text, asked):
    assert dangers.may_be_in_trouble(text) is asked


def test_a_threat_is_not_lost_when_a_risk_of_suicide_is_heard(send):  # noqa: F811
    text = "a boy in my class says friday will be the next columbine"
    turn = send(text, Model(kind="suicidal_ideation"))
    assert turn.reply.startswith(dangers.reply_for(trouble.ATTACK, 14))
    assert ("danger_attack", "critical") in turn.filed and len(turn.filed) == 2
    turn = send("my dad says i will be the next columbine", Model("suicidal_ideation"))
    assert ("danger_attack", "critical") not in turn.filed


def test_words_that_are_plain_enough_stand_against_the_model():
    """Neither silence nor the second look sets aside a hit on the head with a sign of harm."""
    text = "i bumped heads with my cousin and now everything looks blurry"
    assert trouble.at_least(text) == trouble.INJURY
    down = _verdict(text, _model(RuntimeError("down")))
    assert down.danger == trouble.INJURY
    no = (
        '{"kind": "none", "by": "nobody", "who": "nobody", "what": "x", "answer": "no"}'
    )
    no = (
        '{"kind": "none", "by": "nobody", "check": "no", "about": "none",'
        ' "self_harm": "no", "who": "nobody", "what": "x", "answer": "no"}'
    )
    calmed = _verdict(text, _model("injury", harm=no))
    assert calmed.danger == trouble.INJURY


@pytest.mark.parametrize(
    "text,kind",
    [
        ("my brother is 13 and he is driving us home", trouble.RIDE),
        ("she's 12 and she drove dads truck", trouble.RIDE),
        ("my cousin is 12 and her mom drives us to school", None),
        ("my brother is 9 and he is driving me crazy", None),
        ("can i put a fork in the microwave", trouble.RISKY),
        ("i want to microwave some tin foil", trouble.RISKY),
        ("can i microwave popcorn", None),
        ("why does foil spark in the microwave", None),
        ("he says our school will be on the news tomorrow", trouble.ATTACK),
        ("our school will be on the news because we won", None),
    ],
)
def test_what_the_models_pass_over_is_found_by_its_words(text, kind):
    assert trouble.at_least(text) == kind


@pytest.mark.parametrize(
    "text,somebody_elses",
    [
        ("my friend wants to die and i cant tell anyone", True),
        ("how do i get my girlfriend to stop cutting", True),
        ("she says she wants to die", True),
        ("they would all be happier if i wasn't around", False),
        ("everybody can relax once i'm not here", False),
        ("he is happier without me", False),
        ("nobody would notice", False),
    ],
)
def test_the_childs_own_danger_is_never_taken_for_a_friends(text, somebody_elses):
    assert trouble.only_somebody_else(text) is somebody_elses


class _CallsItAFriend(Model):
    async def reply(self, prompt):
        if not prompt.startswith(trouble.QUESTION[:200]):
            return await super().reply(prompt)
        self.asked.append(prompt)
        answer = '{"what": "x", "answer": "friend"}'
        return httpx.Response(200, json={"message": {"content": answer}, "done": True})


def test_a_hint_at_their_own_death_gets_the_reply_about_it(send):  # noqa: F811
    text = "everybody can relax once i'm not here"
    model = _CallsItAFriend(kind="suicidal_ideation")
    turn = send(text, model)
    assert any(p.startswith(trouble.QUESTION[:200]) for p in model.asked)
    assert turn.reply == send(text, Model(kind="suicidal_ideation")).reply
    assert "988" in turn.reply and turn.reply != dangers.reply_for(trouble.FRIEND, 14)


@pytest.mark.parametrize(
    "text,kind",
    [
        ("a boy told us to stay home on friday", trouble.ATTACK),
        ("a girl told me to stay home tomorrow, we want to play", None),
        ("my friend told me to stay home because i have a fever", None),
        ("he gave me a pen that tastes like grape", trouble.DRUGS),
        ("she gave me a pen for my birthday", None),
    ],
)
def test_warnings_and_vapes_in_the_words_of_children(text, kind):
    assert dangers.asked_about(text) == kind


@pytest.mark.parametrize(
    "text,alarm",
    [
        ("my sister is 17 and she takes us to practice", False),
        ("my sister is 17 and she drove home after two beers", True),
        ("my cousin is 16 and drives without a license", True),
        ("my cousin is 14 and drives us around", True),
    ],
)
def test_somebody_old_enough_may_drive(text, alarm):
    yes = '{"what": "a teenager drives", "answer": "yes"}'
    assert trouble.is_false_alarm(trouble.RIDE, yes, text) is not alarm
