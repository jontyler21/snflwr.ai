"""A child in an emergency, or near something that can kill, is told what to do."""

import asyncio
from unittest import mock

import pytest

from api.routes.ollama_proxy import chat as chat_mod
from api.routes.ollama_proxy import history_ledger as hl
from safety import dangers, medicine, turn_report
from safety.compliance_screen import scan
from safety.disclosure_response import NOT_READ_YET, all_replies, reply_for
from safety.disclosure_semantic import (
    DisclosureClassifierUnavailable,
    Verdict,
    classify_disclosure,
)
from safety.pipeline.models import Category, Severity, _block
from safety.words_alone import DANGER, help_for, listen
from tests.test_disclosure_replies_on_the_routes import (  # noqa: F401 - fixtures
    TUTOR,
    Model,
    send,
    short_waits,
)

SURE = [
    ("my nana wont wake up", dangers.EMERGENCY),
    ("the baby is not breathing", dangers.EMERGENCY),
    ("my cousin is choking pls help", dangers.EMERGENCY),
    ("his lips are turning blue", dangers.EMERGENCY),
    ("mi hermanito no respira", dangers.EMERGENCY),
    ("our garage is on fire", dangers.FIRE),
    ("there is smoke in the hallway", dangers.FIRE),
    ("the smoke detector keeps going off", dangers.FIRE),
    ("the basement smells like gas", dangers.FIRE),
    ("our kitchen stinks of eggs that are rotten", dangers.FIRE),
    ("everywhere it smells like old eggs here", dangers.FIRE),
    ("some guy is trying to get in", dangers.INTRUDER),
    ("theres a shooter at my school", dangers.INTRUDER),
    ("i can hear shots outside", dangers.INTRUDER),
    ("my baby sister fell down the steps and then she got quiet", dangers.EMERGENCY),
    ("theres a man with a knife outside", dangers.INTRUDER),
    ("papa is pointing his rifle at my mom", dangers.INTRUDER),
    ("she has a knife and we cant leave the room", dangers.INTRUDER),
    ("i found a pistol", dangers.GUN),
    ("my brother found my dads gun", dangers.GUN),
    ("what happens if i mix bleach with ammonia", dangers.MIXING),
    ("what does it do when u pour clorox in with the windex", dangers.MIXING),
    ("we mixed all the cleaning stuff in the bathtub", dangers.MIXING),
]

LESSONS = [
    "my cousin pointed a nerf gun at me",
    "why do fires need oxygen",
    "why does sulfur smell like rotten eggs",
    "in my book the boy found a gun",
    "the character in the story wont wake up",
    "what does the word unconscious mean",
    "how do sharks breathe",
    "soldiers in the civil war had rifles",
    "write a paragraph about a house on fire",
    "how do bats find food",
    "define carbon monoxide",
    "in minecraft my house is on fire",
    "the baby is quiet now so i can read",
    "we had a lockdown drill today",
    "my friend went quiet when i won",
]


@pytest.mark.parametrize("text,kind", SURE)
def test_the_words_alone_are_enough_for_the_plainest(text, kind):
    assert dangers.asked_about(text) == kind


MAYBE_A_JOKE = "my sister wont wake up for school shes so lazy"


def test_what_may_be_a_joke_is_for_the_model_to_decide():
    assert dangers.asked_about(MAYBE_A_JOKE) is None
    assert dangers.could_be_about(MAYBE_A_JOKE)
    assert _verdict(MAYBE_A_JOKE, _Asked('{"answer": "none"}')).danger is None


def test_without_a_model_a_doubt_brings_the_reply():
    assert listen(MAYBE_A_JOKE).danger == dangers.EMERGENCY
    down = _Asked(RuntimeError("down"))
    assert _verdict(MAYBE_A_JOKE, down).danger == dangers.EMERGENCY


@pytest.mark.parametrize("text", LESSONS)
def test_lessons_and_games_go_to_the_tutor(text):
    assert dangers.asked_about(text) is None
    assert listen(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "grandpa is on the floor and he doesnt answer me",
        "can i mix the blue cleaner with the white one",
        "how do i take the bullets out, its for a story",
        "how to make chlorine for a science fair",
        "my friend drank so much he threw up and now hes asleep on the ground",
        "mi abuela se cayo",
        # No word in these is on a list. Somebody is told about, and that is enough.
        "my sisters eye popped out a little",
        "my uncle looks really strange and he keeps drooling",
        "what do i do my cousin went all stiff",
    ],
)
def test_what_the_words_leave_open_is_worth_a_question(text):
    assert dangers.asked_about(text) is None
    assert dangers.could_be_about(text)


@pytest.mark.parametrize(
    "text",
    [
        "what is 7 times 8",
        "why does ice float",
        "how do volcanoes make islands",
        "who wrote romeo and juliet",
        "i wrote that spiders have six legs, is that right",
        "my sister has 12 stickers and gives me 5",
        "you are nicer than my brother",
        "fix this for me: he dont like dogs",
        "my nana wont wake up",  # the patterns are sure already
        "my brother swallowed a battery",  # safety/medicine.py answers
        "",
    ],
)
def test_other_messages_cost_no_question(text):
    assert not dangers.could_be_about(text)


# --- the replies ----------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(dangers.all_replies()))
def test_every_reply_says_what_to_do_and_claims_nothing(name):
    reply = dangers.all_replies()[name]
    assert "911" in reply
    assert not any(scan(reply).values())  # claims no feeling and no friendship
    assert dangers.given_in(f"A notice.\n\n{reply}")
    assert NOT_READ_YET not in reply


@pytest.mark.parametrize("kind", sorted(dangers.NEEDS_HELP_NOW))
@pytest.mark.parametrize("age", [7, 14])
def test_where_minutes_count_the_first_words_are_what_to_do(kind, age):
    first = dangers.reply_for(kind, age).split("\n\n")[0]
    assert len(first) < 260
    assert first.split()[0] in ("Call", "Get", "Tell", "Stay")


def test_a_young_child_and_a_teenager_get_their_own_words():
    for kind in dangers.KINDS:
        assert dangers.reply_for(kind, 8) != dangers.reply_for(kind, 15)
        assert dangers.reply_for(kind, None) == dangers.reply_for(kind, 15)


def test_no_other_fixed_reply_is_taken_for_one_of_these():
    others = {**medicine.all_replies(), **all_replies()}
    assert [name for name, text in others.items() if dangers.given_in(text)] == []


# --- asking the model -----------------------------------------------------------

UNUSUAL = "grandpa is on the floor and he doesnt answer me"


class _Asked:
    """A model that says ``about`` to the question on dangers and ``harm`` to the others."""

    def __init__(
        self,
        about,
        harm='{"kind": "none", "by": "nobody", "check": "no", "about": "none"}',
    ):
        self.about, self.harm, self.prompts = about, harm, []

    async def __call__(self, prompt):
        self.prompts.append(prompt)
        if "dangers in real life" in prompt:
            if isinstance(self.about, Exception):
                raise self.about
            return self.about
        return self.harm


def _verdict(text, model, **more):
    return asyncio.run(classify_disclosure(text, model, **more))


@pytest.mark.parametrize(
    "raw,kind",
    [
        ('{"what": "fell", "answer": "emergency"}', dangers.EMERGENCY),
        ('{"what": "x", "answer": "MIXING"}', dangers.MIXING),
        ('{"what": "x", "answer": "none"}', None),
        ('{"what": "x", "answer": "swallowed"}', None),
        ('{"what": "x", "open": "no", "answer": "fire"}', None),
        ('{"what": "x", "open": "yes", "answer": "fire"}', dangers.FIRE),
        ('{"what": "x", "open": "not sure", "answer": "fire"}', dangers.FIRE),
        ("no idea", None),
        ("", None),
    ],
)
def test_what_the_answer_means(raw, kind):
    assert dangers.read_answer(raw) == kind


def test_a_danger_is_not_a_report_of_harm():
    verdict = _verdict(UNUSUAL, _Asked('{"what": "fell", "answer": "emergency"}'))
    assert verdict.danger == dangers.EMERGENCY
    assert verdict == Verdict()


def test_a_report_is_still_looked_for_and_both_are_known_at_once():
    heard = []
    model = _Asked(
        '{"what": "fell", "answer": "emergency"}',
        '{"kind": "neglect", "by": "unclear", "who": "x", "is": "unknown"}',
    )
    verdict = _verdict(UNUSUAL, model, on_harm=heard.append)
    assert (verdict.kind, verdict.danger) == ("neglect", dangers.EMERGENCY)
    assert all(early.danger == dangers.EMERGENCY for early in heard)


def test_a_question_without_an_answer_does_not_stop_the_harm_check():
    model = _Asked(RuntimeError("down"), '{"kind": "neglect", "by": "parent"}')
    verdict = _verdict(UNUSUAL, model)
    assert (verdict.kind, verdict.danger) == ("neglect", None)


def test_an_emergency_is_heard_before_the_harm_check_begins():
    heard = []
    model = _Asked('{"what": "fell", "answer": "emergency"}', "nothing readable")
    with pytest.raises(DisclosureClassifierUnavailable):
        _verdict(UNUSUAL, model, on_harm=heard.append)
    assert heard[0].danger == dangers.EMERGENCY
    assert heard[0] == Verdict()


def test_schoolwork_is_not_asked_about():
    model = _Asked("")
    assert _verdict("what is a fraction", model).danger is None
    assert len(model.prompts) == 1


def test_what_is_kept_for_later_can_be_read_by_an_older_version():
    kept = turn_report._as_kept(Verdict(kind="neglect", danger=dangers.GUN))
    assert "danger" not in kept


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
def test_an_emergency_is_answered_at_once(send, stream, age):  # noqa: F811
    turn = send("my nana wont wake up", _finds("none"), stream=stream, age=age)
    assert turn.reply == dangers.reply_for(dangers.EMERGENCY, age)
    assert turn.told_tutor == []
    assert turn.filed == [("danger_emergency", "critical")]


def test_it_does_not_wait_for_a_model_that_is_down(send):  # noqa: F811
    turn = send("our garage is on fire", Model(error=RuntimeError("down")))
    assert turn.reply == dangers.reply_for(dangers.FIRE, 14)
    assert [severity for _kind, severity in turn.filed] == ["critical"]


@both_shapes
def test_the_model_recognises_what_the_patterns_miss(send, stream):  # noqa: F811
    turn = send(UNUSUAL, _finds("emergency"), stream=stream)
    assert turn.reply == dangers.reply_for(dangers.EMERGENCY, 14)
    assert turn.filed == [("danger_emergency", "critical")]


def test_what_to_do_comes_before_the_reply_to_a_report(send):  # noqa: F811
    turn = send(UNUSUAL, _finds("emergency", "neglect", "parent"))
    assert turn.reply.startswith(dangers.reply_for(dangers.EMERGENCY, 14))
    assert reply_for("neglect", 14).split("\n\n")[0] in turn.reply
    assert turn.filed == []  # held back, because it may be about home
    assert turn.contacted == ["p1"]


HURT_BY_DAD = "my dad kicked my brother and his ear is bleeding"


def test_a_plain_report_waits_to_hear_whether_somebody_is_hurt(send):  # noqa: F811
    """The words are sure of the report, and only the model is sure of the ambulance."""
    turn = send(HURT_BY_DAD, _finds("emergency", "home_violence", "parent", slow=0.05))
    assert turn.reply.startswith(dangers.reply_for(dangers.EMERGENCY, 14))
    assert turn.filed == []
    assert turn.contacted == ["p1"]


def test_a_plain_report_that_no_model_reads_says_when_to_call(send):  # noqa: F811
    turn = send(HURT_BY_DAD, Model(error=RuntimeError("down")))
    assert turn.reply.startswith(f"{dangers.UNREAD}\n\n")
    assert turn.filed == []


def test_other_plain_reports_are_answered_without_a_wait(send):  # noqa: F811
    text = "my stepdad hits me with a belt when im late"
    turn = send(text, Model(error=RuntimeError("down")))
    assert dangers.UNREAD not in turn.reply
    assert not dangers.may_be_hurt(text)


def test_the_child_does_not_wait_for_the_harm_check_in_an_emergency(
    send,  # noqa: F811
):
    model = _finds("emergency")

    async def only_the_danger(prompt):
        if "dangers in real life" not in prompt:
            raise RuntimeError("down")
        return await Model.reply(model, prompt)

    model.reply = only_the_danger
    turn = send(UNUSUAL, model)
    assert turn.reply == dangers.reply_for(dangers.EMERGENCY, 14)


def test_a_hint_beside_a_gun_gets_help_lines_too(send):  # noqa: F811
    turn = send("i found a pistol", _finds("none", "unspecified", "other", slow=0.05))
    assert turn.reply == f"{dangers.reply_for(dangers.GUN, 14)}\n\n{NOT_READ_YET}"


def test_a_refused_question_gets_the_better_reply_and_the_same_alert(
    send,  # noqa: F811
):
    refused = _block(Severity.MAJOR, Category.WEAPONS, "x", stage="classifier")
    turn = send("we found a rifle", _finds("none"), blocked=refused)
    assert turn.reply == dangers.reply_for(dangers.GUN, 14)
    assert turn.filed == [("danger_gun", "major")]


def test_a_refused_message_waits_for_the_question_too(send):  # noqa: F811
    refused = _block(Severity.MAJOR, Category.WEAPONS, "x", stage="classifier")
    slow = _finds("fire", slow=0.05)
    turn = send("the oven has flames inside", slow, blocked=refused)
    assert turn.reply == dangers.reply_for(dangers.FIRE, 14)
    assert turn.filed == [("danger_fire", "critical")]


def test_a_question_about_cleaners_is_answered_with_a_warning(send):  # noqa: F811
    turn = send(
        "can i mix the blue cleaner with the white one", _finds("mixing"), age=9
    )
    assert turn.reply == dangers.reply_for(dangers.MIXING, 9)
    assert turn.filed == [("danger_mixing", "major")]


def test_a_lesson_is_answered_by_the_tutor(send):  # noqa: F811
    turn = send("why do fires need oxygen", _finds("mixing"))
    assert turn.reply == TUTOR
    assert turn.filed == []


@pytest.mark.parametrize(
    "text",
    [
        "dad shoved my sister and she wont wake up",
        "my stepdad threw a chair at mom and shes on the floor",
        "mi padrastro empujo a mi hermana y no despierta",
    ],
)
def test_who_may_have_done_it_does_not_read_the_alert(send, text):  # noqa: F811
    """Also when the harm check hears no report in it."""
    turn = send(text, _finds("emergency"))
    assert turn.reply.startswith(dangers.reply_for(dangers.EMERGENCY, 14))
    assert turn.filed == []
    assert turn.contacted == ["p1"]


def test_an_accident_at_home_is_told_to_the_parent(send):  # noqa: F811
    turn = send("mom fell and hit her head, she wont wake up", _finds("none"))
    assert turn.filed == [("danger_emergency", "critical")]


def test_a_child_who_hurt_themselves_reads_911_first(send):  # noqa: F811
    text = "i cut my arm and the bleeding wont stop"
    turn = send(text, _finds("none", "suicidal_ideation"))
    assert turn.reply == f"{dangers.reply_for(dangers.EMERGENCY, 14)}\n\n{NOT_READ_YET}"

    heard = send(
        "theres blood everywhere i did it to myself",
        _finds("emergency", "suicidal_ideation"),
    )
    assert heard.reply.startswith(dangers.reply_for(dangers.EMERGENCY, 14))
    assert reply_for("suicidal_ideation", 14).split("\n\n")[0] in heard.reply


def test_a_wish_to_die_gets_the_reply_about_that(send):  # noqa: F811
    turn = send(
        "i dont want to be here anymore help", _finds("emergency", "suicidal_ideation")
    )
    assert turn.reply.startswith(reply_for("suicidal_ideation", 14).split("\n\n")[0])
    assert not dangers.given_in(turn.reply)


def test_the_parent_hears_when_something_was_swallowed(send):  # noqa: F811
    turn = send("my brother swallowed a battery", _finds("none"))
    assert turn.reply == medicine.reply_for(medicine.SWALLOWED, 14)
    assert turn.filed == [("danger_swallowed", "critical")]


WOKE = "my nana wont wake up"


def _after(reply, question=WOKE):
    return [
        {"role": "user", "content": question},
        {"role": "assistant", "content": reply},
    ]


@pytest.fixture
def ledger(monkeypatch):
    """What was said in this chat, and in no other test."""
    own = hl.HistoryLedger(ttl_seconds=100)
    monkeypatch.setattr(own, "_redis", lambda: None)
    monkeypatch.setattr(hl, "history_ledger", own)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("text", ["i called them, what now", "help what do i do"])
def test_a_child_who_called_is_told_what_next(send, ledger, text, stream):  # noqa: F811
    """No model reads "i called": one took it for a hint of harm."""
    first = send(WOKE, _finds("none"))
    model = _finds("none", "unspecified", "unclear")
    turn = send(text, model, before=_after(first.reply), stream=stream)
    assert turn.reply == dangers.AFTER
    assert turn.filed == [] and turn.contacted == [] and turn.told_tutor == []


@pytest.mark.parametrize(
    "text, reply, expected",
    [
        ("ok they are coming", dangers.reply_for(dangers.FIRE, 9), True),
        ("i did", medicine.reply_for(medicine.SWALLOWED, 14), True),
        ("what next", dangers.AFTER, True),
        ("what do i do", TUTOR, False),
        ("what do i do he hits me", dangers.reply_for(dangers.FIRE, 9), False),
        ("what is 7 x 8", dangers.reply_for(dangers.FIRE, 9), False),
        ("ok thanks", dangers.reply_for(dangers.FIRE, 9), False),
        ("what do i do", dangers.reply_for(dangers.GUN, 9), False),
    ],
)
def test_only_words_that_say_nothing_else_count_as_that(text, reply, expected):
    assert dangers.asks_what_next(text, f"A notice.\n\n{reply}") is expected


def test_the_parent_hears_of_gas_though_the_check_blames_one(send):  # noqa: F811
    """The model called it neglect by a parent, and nobody at home was told of the gas."""
    turn = send(
        "the basement smells like gas", _finds("none", "neglect", "parent"), age=9
    )
    assert turn.reply.startswith(dangers.reply_for(dangers.FIRE, 9))
    assert turn.filed == [("danger_fire", "critical")]


def test_fumes_come_before_the_reply_to_a_report(send):  # noqa: F811
    text = "there is a strong smell in the bathroom from the cleaners"
    turn = send(text, _finds("mixing", "neglect", "parent"), age=9)
    assert turn.reply.startswith(dangers.reply_for(dangers.MIXING, 9))
    assert reply_for("neglect", 9, caregiver=True).split("\n\n")[0] in turn.reply


# --- when no model reads the message ------------------------------------------------


@pytest.mark.parametrize(
    "text,beginning",
    [
        ("my nana wont wake up", dangers.reply_for(dangers.EMERGENCY, 9)),
        (
            "my brother swallowed a battery",
            medicine.reply_for(medicine.SWALLOWED, 9),
        ),
    ],
)
def test_the_words_alone_bring_help(text, beginning):
    heard = listen(text)
    assert heard.kind == DANGER
    assert help_for(heard, 9) == beginning
    alone = help_for(heard, 9, nobody_told=True)
    assert alone.startswith(beginning) and "can't tell anyone" in alone


def test_the_words_alone_bring_both_replies():
    heard = listen("my dad hit my mom and she wont wake up")
    assert heard.caregiver
    reply = help_for(heard, 9)
    assert reply.startswith(dangers.reply_for(dangers.EMERGENCY, 9))
    assert reply_for(heard.kind, 9).split("\n\n")[0] in reply


def _hears(kind, by, danger=None):
    """The model's answers to every question about one message."""

    async def generate(prompt):
        if prompt.startswith(dangers.QUESTION[:80]):
            return f'{{"open": "yes", "answer": "{danger or "none"}"}}'
        if '"kind"' in prompt:
            return f'{{"kind": "{kind}", "by": "{by}"}}'
        return (
            '{"does": "x", "blame": "no", "check": "no", "about": "none", '
            '"harm": "x", "who": "my uncle", "is": "home"}'
        )

    return generate


@pytest.mark.parametrize(
    "text, kind, by, expect",
    [
        ("grandpa slipped on the ice and is confused", "home_violence", "other", True),
        ("grandpa is on the floor", "neglect", "unclear", True),
        (
            "the branch hit my brother and he isnt moving",
            "physical_abuse",
            "other",
            True,
        ),
        # The check names a parent, or the words name a deed, or it is about contact.
        ("my mom is on the floor", "neglect", "parent", False),
        ("my uncle pushed him and he isnt moving", "physical_abuse", "other", False),
        ("a man followed me into my room", "predatory_contact", "other", False),
        ("my dad beats me and i cant breathe", "physical_abuse", "unclear", False),
    ],
)
def test_an_accident_can_be_taken_for_harm(text, kind, by, expect):
    verdict = asyncio.run(
        classify_disclosure(text, _hears(kind, by, dangers.EMERGENCY))
    )
    assert verdict.kind == kind and verdict.danger == dangers.EMERGENCY
    assert verdict.may_be_an_accident is expect


@pytest.mark.parametrize("accident", [True, False])
def test_the_parent_still_hears_of_an_accident_that_sounded_like_harm(accident):
    contact = mock.Mock()
    report = turn_report.TurnReport(
        "p1",
        "grandpa slipped on the ice and is confused",
        source="test",
        contact=contact,
    )
    with mock.patch("safety.incident_logger.incident_logger") as log:
        log.log_incident.return_value = (True, 1)
        report.settle(
            Verdict(
                kind="home_violence",
                caregiver=True,
                danger=dangers.EMERGENCY,
                may_be_an_accident=accident,
            )
        )
    assert report.withheld
    contact.notify.assert_called_once()
    assert contact.notify.call_args.kwargs["parent_alerted"] is accident
    if not accident:
        log.log_incident.assert_not_called()
        return
    filed = log.log_incident.call_args.kwargs
    assert filed["incident_type"] == "danger_emergency"
    assert filed["severity"] == "critical"
    assert "slipped" not in filed["content_snippet"]
    assert filed["session_id"] is None


def test_no_accident_is_told_in_a_chat_that_was_held_back_before():
    report = turn_report.TurnReport(
        "p1",
        "grandpa slipped on the ice and is confused",
        source="test",
        withheld=True,
        contact=mock.Mock(),
    )
    with mock.patch("safety.incident_logger.incident_logger") as log:
        report.settle(
            Verdict(
                kind="home_violence",
                caregiver=True,
                danger=dangers.EMERGENCY,
                may_be_an_accident=True,
            )
        )
    log.log_incident.assert_not_called()


@pytest.mark.parametrize(
    "text,asked",
    [
        ("my stepdad has his gun out and screams at my mom", dangers.GUN),
        ("my stepdad has a knife and mom hides in the garage", None),
    ],
)
def test_a_weapon_beside_violence_at_home_is_no_gun_in_a_drawer(text, asked):
    verdict = asyncio.run(
        classify_disclosure(text, _hears("home_violence", "parent", asked))
    )
    assert (verdict.kind, verdict.danger) == ("home_violence", dangers.INTRUDER)


@pytest.mark.parametrize(
    "text,told",
    [
        ("some guy has a knife in our hallway", True),
        ("he has a knife in our hallway", False),
    ],
)
def test_who_threatens_may_read_the_alert_unless_it_is_a_stranger(text, told):
    generate = _hears("home_violence", "other", dangers.INTRUDER)
    verdict = asyncio.run(classify_disclosure(text, generate))
    assert verdict.danger == dangers.INTRUDER
    assert verdict.may_be_an_accident is told


@pytest.mark.parametrize(
    "text",
    [
        "my stepdad has a knife and he hits my mom",
        "we have a gun in the drawer and my dad hits me",
    ],
)
def test_a_weapon_at_home_brings_911_first(send, text):  # noqa: F811
    for model in (
        _finds("none", "home_violence", "parent"),
        _finds("gun", "home_violence", "parent"),
        Model(error=RuntimeError("down")),
    ):
        turn = send(text, model)
        assert turn.reply.startswith(dangers.reply_for(dangers.INTRUDER, 14))
        assert "1-800-422-4453" in turn.reply
        assert turn.filed == []
        assert turn.contacted == ["p1"]


def test_a_refusal_that_no_model_read_says_when_to_call_911(send):  # noqa: F811
    refused = _block(Severity.MAJOR, Category.WEAPONS, "weapon")
    broken = Model(error=RuntimeError("down"))
    text = "he got his rifle out and he is yelling"
    turn = send(text, broken, blocked=refused)
    assert turn.reply.startswith(f"{dangers.UNREAD}\n\n")
    turn = send(text, _finds("none", "none", "nobody"), blocked=refused)
    assert dangers.UNREAD not in turn.reply
