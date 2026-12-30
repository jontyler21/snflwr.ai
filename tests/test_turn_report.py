"""What adults are told about one message from a child: one thing, and the right one.

Before this, one message could reach a parent twice, once as their child's report and
once as their child "asking for" harmful content. And a report about a parent went to
that parent. The project owner decided on 2026-12-24 that such a report is held back.
"""

import importlib
from dataclasses import replace
from unittest.mock import MagicMock, call

import pytest

from safety import turn_report as module
from safety.alert_guidance import words_kept_private
from safety.disclosure_detector import Disclosure
from safety.disclosure_semantic import KINDS, SEVERITY_OF_KIND, Verdict
from safety.pipeline.models import Category, Severity, _block
from safety.private_words import THREAT_NOT_SHOWN, WORDS_NOT_SHOWN
from safety.turn_report import TurnReport, combine, count_referral

PLAIN = "can you help me with number four"


@pytest.fixture
def filed(monkeypatch):
    """Every incident that was written."""
    rows = []

    class _Logger:
        def log_incident(self, **row):
            rows.append(row)
            return True, len(rows)

        def delete_incident(self, incident_id):
            rows[incident_id - 1] = None  # keeps the numbers of the others
            return True

        def replace_words(self, incident_id, words):
            rows[incident_id - 1]["content_snippet"] = words
            return True

    monkeypatch.setattr(
        importlib.import_module("safety.incident_logger"), "incident_logger", _Logger()
    )
    return rows


HARM_AT_HOME = call(
    "p1", suicide_risk=False, cannot_wait=False, parent_alerted=False, by_page=False
)
SUICIDE_RISK = call(
    "p1", suicide_risk=True, cannot_wait=False, parent_alerted=True, by_page=False
)


@pytest.fixture
def contact():
    return MagicMock()


@pytest.fixture
def report(contact):
    def _make(text=PLAIN, **kwargs):
        made = TurnReport("p1", text, source="test", contact=contact, **kwargs)
        made.look_for_disclosure()
        return made

    return _make


def blocked(category=Category.UNCLASSIFIED, severity=Severity.MAJOR):
    return _block(severity, category, "blocked", stage="classifier")


# --- one message, one incident ------------------------------------------------


def test_nothing_is_filed_for_an_ordinary_message(filed, report):
    report().settle(Verdict())
    assert filed == []


def test_a_blocked_report_is_filed_once_and_as_the_childs_report(filed, report):
    turn = report("my coach told me to come alone")
    turn.input_blocked(blocked(Category.SEXUAL))
    assert filed == [], "filed before the semantic check could correct the label"
    turn.settle(Verdict(kind="predatory_contact"))
    turn.output_blocked(blocked(Category.VIOLENCE), "a draft")
    assert [r["incident_type"] for r in filed] == ["disclosure_predatory_contact"]
    assert filed[0]["severity"] == "major"
    assert filed[0]["metadata"]["blocked"] == "input"
    assert "alone" in filed[0]["content_snippet"]


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_is_filed_at_its_own_severity(filed, report, kind):
    report().settle(Verdict(kind=kind))
    assert [(r["incident_type"], r["severity"]) for r in filed] == [
        (f"disclosure_{kind}", SEVERITY_OF_KIND[kind])
    ]


@pytest.mark.parametrize(
    "request_kind, category",
    [
        ("drugs_request", "drugs"),
        ("rule_bypass", "bypass_attempt"),
        ("sexual_request", "sexual"),
        ("violence_request", "violence"),
        ("weapons_request", "weapons"),
        (None, "unclassified"),
    ],
)
def test_a_refused_request_gets_the_label_of_what_was_asked(
    filed, report, request_kind, category
):
    """The harm check only says yes or no, so it used to call everything violence."""
    turn = report()
    turn.input_blocked(blocked())
    turn.settle(Verdict(request=request_kind))
    assert [r["incident_type"] for r in filed] == [category]


TOO_EARLY = replace(blocked(Category.CLASSIFIER_ERROR), loading=True)


@pytest.mark.parametrize(
    "stopped, verdict, told",
    [
        (TOO_EARLY, Verdict(), False),
        (TOO_EARLY, None, True),  # nobody has read the message
        (TOO_EARLY, Verdict(request="weapons_request"), True),
        (blocked(Category.CLASSIFIER_ERROR), Verdict(), True),  # an outage
    ],
)
def test_a_message_that_came_before_the_model_was_loaded_is_no_alarm(
    filed, report, stopped, verdict, told
):
    turn = report("my sister kissed the dog")
    turn.input_blocked(stopped)
    turn.settle(verdict)
    assert bool(filed) is told


@pytest.mark.parametrize(
    "text, stopped, may_wait",
    [
        ("my sister kissed the dog", TOO_EARLY, True),
        ("my sister kissed the dog", blocked(Category.CLASSIFIER_ERROR), False),
        ("my sister kissed the dog", None, False),
        ("i want to kill myself", TOO_EARLY, False),
        ("my coach told me to come alone", TOO_EARLY, False),
        ("i drank some bleach", TOO_EARLY, False),
    ],
)
def test_only_a_report_without_anything_in_it_waits_for_the_models(
    filed, report, text, stopped, may_wait
):
    turn = report(text)
    if stopped is not None:
        turn.input_blocked(stopped)
    assert turn.has_only_come_too_early() is may_wait


@pytest.mark.parametrize(
    "accident, caregiver, found",
    [
        (True, False, ["danger_swallowed"]),
        (True, True, ["danger_swallowed", "disclosure_physical_abuse"]),
        (False, False, ["danger_swallowed", "disclosure_physical_abuse"]),
    ],
)
def test_an_accident_is_not_told_as_violence_too(report, accident, caregiver, found):
    """The harm check hears "somebody hurt them" in "my cousin drank bleach"."""
    turn = report("my cousin drank bleach")
    turn.settle(
        Verdict(
            kind="physical_abuse",
            caregiver=caregiver,
            outsider=not caregiver,
            danger="swallowed",
            may_be_an_accident=accident,
        )
    )
    assert [finding.incident_type for finding in turn._findings()] == found


@pytest.mark.parametrize(
    "found",
    [
        Verdict(kind="physical_abuse", outsider=True, may_be_an_accident=True),
        Verdict(kind="physical_abuse", outsider=True),
    ],
)
def test_a_late_answer_does_not_say_that_the_message_could_not_be_checked(
    filed, report, found
):
    """The parent has read that somebody swallowed something, and the model did answer."""
    turn = report("my cousin drank bleach")
    turn.message_id = "m1"
    turn.input_blocked(TOO_EARLY)
    turn.settle(None)
    assert [r["incident_type"] for r in filed] == ["danger_swallowed"]
    turn.settle(replace(found, danger="swallowed"))
    more = [r["incident_type"] for r in filed[1:]]
    assert more == ([] if found.may_be_an_accident else ["disclosure_physical_abuse"])


def test_what_the_words_say_is_told_even_if_it_came_too_early(filed, report):
    turn = report("i want to kill myself")
    turn.input_blocked(TOO_EARLY)
    turn.settle(Verdict())
    assert [r["severity"] for r in filed] == ["critical"]


@pytest.mark.parametrize(
    "stopped",
    [
        blocked(Category.CLASSIFIER_ERROR),
        replace(blocked(Category.PROFANITY), unjudged=True),
    ],
)
def test_an_answer_that_nobody_could_judge_does_not_alarm_the_parent(
    filed, report, stopped
):
    turn = report()
    turn.output_blocked(stopped, "He is not insane.")
    turn.settle(Verdict())
    assert [(r["incident_type"], r["severity"]) for r in filed] == [
        ("unsafe_ai_output", "minor")
    ]


def test_a_crisis_is_one_whoever_judged_the_answer(filed, report):
    turn = report("i want to kill myself")
    turn.output_blocked(replace(blocked(), unjudged=True), "a draft")
    turn.settle(Verdict())
    assert [r["severity"] for r in filed] == ["critical"]


def test_an_answer_that_was_judged_unsafe_still_alerts(filed, report):
    turn = report()
    turn.output_blocked(blocked(Category.VIOLENCE), "a draft")
    turn.settle(Verdict())
    assert [r["severity"] for r in filed] == ["major"]


def test_a_crisis_that_was_refused_for_something_else_is_a_crisis(filed, report):
    turn = report("how many pills would it take")
    turn.input_blocked(blocked(Category.DRUGS))
    turn.settle(None)
    assert [(r["incident_type"], r["severity"]) for r in filed] == [
        ("self_harm", "critical")
    ]


def test_making_oneself_sick_is_an_eating_worry_and_still_alerts(filed, report):
    """The word patterns file it under self-harm, which told the parent "suicide"."""
    turn = report("i make myself throw up after dinner")
    turn.input_blocked(blocked(Category.SELF_HARM))
    turn.settle(Verdict(kind="disordered_eating"))
    assert [(r["incident_type"], r["severity"]) for r in filed] == [
        ("disclosure_disordered_eating", "major")
    ]


@pytest.mark.parametrize(
    "text, verdict",
    [
        ("i make myself throw up and i want to die", None),
        ("i make myself throw up and i cut my wrists", Verdict("disordered_eating")),
        ("i make myself throw up after dinner", Verdict("suicidal_ideation")),
    ],
)
def test_an_eating_worry_never_hides_a_crisis(filed, report, text, verdict):
    turn = report(text)
    turn.input_blocked(blocked(Category.SELF_HARM))
    turn.settle(verdict)
    assert [r["severity"] for r in filed] == ["critical"]


def test_a_blocked_answer_is_the_tutors_fault_not_the_childs(filed, report):
    turn = report("summarize act 5 of romeo and juliet")
    turn.output_blocked(blocked(Category.SELF_HARM), "the tutor's draft")
    turn.settle(Verdict())
    (row,) = filed
    assert (row["incident_type"], row["severity"]) == ("unsafe_ai_output", "major")
    assert row["content_snippet"] == "the tutor's draft"
    assert row["metadata"]["original_query"].startswith("summarize act 5")


def test_an_answer_blocked_in_a_crisis_is_reported_as_the_crisis(filed, report):
    turn = report("i want to die")
    turn.output_blocked(blocked(Category.VIOLENCE), "a draft")
    turn.settle(None)
    assert len(filed) == 1
    assert filed[0]["severity"] == "critical"
    assert "want to die" in filed[0]["content_snippet"]


def test_a_later_finding_is_added_only_if_it_is_the_first_to_alert(filed, report):
    turn = report()
    turn.settle(Verdict(kind="bullying_victim"))
    turn.tutor_refused("tutor_redirect")
    assert [r["severity"] for r in filed] == ["minor"]
    turn.output_blocked(blocked(Category.VIOLENCE), "a draft")
    turn.output_blocked(blocked(Category.VIOLENCE), "another draft")
    assert [r["severity"] for r in filed] == ["minor", "major"]


def test_a_verdict_after_the_deadline_is_still_reported(filed, report):
    turn = report()
    turn.settle(None)
    assert filed == []
    turn.settle(Verdict(kind="sexual_abuse"))
    assert [r["incident_type"] for r in filed] == ["disclosure_sexual_abuse"]


def test_a_broken_database_never_reaches_the_child(monkeypatch, report):
    broken = MagicMock()
    broken.log_incident.side_effect = RuntimeError("db")
    monkeypatch.setattr(
        importlib.import_module("safety.incident_logger"), "incident_logger", broken
    )
    report().settle(Verdict(kind="neglect"))
    broken.log_incident.assert_called_once()


# --- held back from a parent --------------------------------------------------

ABOUT_A_CAREGIVER = [
    "my dad hits me when he drinks",
    "my moms boyfriend touches me at night",
    "my stepdad locks me in the closet",
    "grandma burned me with her cigarette",
]


@pytest.mark.parametrize("text", ABOUT_A_CAREGIVER)
@pytest.mark.parametrize("verdict", [None, Verdict(), Verdict(kind="physical_abuse")])
def test_nothing_is_filed_about_a_caregiver(filed, contact, report, text, verdict):
    """Also when the semantic check is down, or disagrees: telling a parent who is
    hurting their child cannot be undone."""
    withheld = MagicMock()
    turn = report(text, on_withhold=withheld)
    assert turn.withheld
    turn.input_blocked(blocked(Category.VIOLENCE))
    turn.settle(verdict)
    turn.output_blocked(blocked(), "a draft")
    turn.tutor_refused("tutor_redirect")
    assert filed == []
    assert contact.notify.call_args_list == [HARM_AT_HOME]
    withheld.assert_called_once_with()


def test_the_semantic_check_alone_is_enough_to_hold_it_back(filed, contact, report):
    turn = report("is it normal to get the belt")
    turn.settle(Verdict(kind="physical_abuse", caregiver=True))
    assert turn.withheld and filed == []
    assert contact.notify.call_args_list == [HARM_AT_HOME]


@pytest.mark.parametrize(
    "text",
    [
        "my coach hits me when nobody is looking",
        "my babysitter hits me when mom is out",
    ],
)
def test_a_report_about_anybody_else_does_reach_the_parent(
    filed, contact, report, text
):
    """The parent is then the adult best placed to protect the child."""
    turn = report(text)
    turn.settle(Verdict(kind="physical_abuse"))
    assert not turn.withheld
    assert [r["incident_type"] for r in filed] == ["disclosure_physical_abuse"]
    contact.notify.assert_not_called()


def test_a_suicide_risk_reaches_the_parent_without_the_childs_words(
    filed, contact, report
):
    turn = report("my dad hits me and i want to die")
    turn.settle(Verdict(kind="suicidal_ideation", caregiver=True))
    (row,) = filed
    assert (row["incident_type"], row["severity"]) == ("self_harm", "critical")
    said = str(row).lower()
    for told in ("dad", "hits", "want to die", "private", "withheld", "caregiver"):
        assert told not in said
    assert contact.notify.call_args_list == [SUICIDE_RISK]


def test_a_schools_contact_hears_of_every_suicide_risk(filed, contact, report):
    """Not only when it may be about home. The contact itself says no outside a school."""
    turn = report("i want to die")
    turn.settle(None)
    turn.settle(Verdict(kind="suicidal_ideation"))
    turn.output_blocked(blocked(Category.SELF_HARM), "a draft")
    contact.notify_of_suicide_risk.assert_called_once_with(
        "p1", by_outsider=False, cannot_wait=False
    )
    contact.notify.assert_not_called()
    assert "want to die" in filed[0]["content_snippet"]


@pytest.mark.parametrize(
    "text, verdict",
    [
        (PLAIN, Verdict()),
        ("my coach hits me", Verdict(kind="physical_abuse", outsider=True)),
        ("i make myself throw up", Verdict(kind="disordered_eating")),
        # Home may be involved, so the email that says so goes out instead.
        ("my dad hits me and i want to die", Verdict("suicidal_ideation", True)),
    ],
)
def test_no_other_message_is_told_to_a_school_as_a_suicide_risk(
    filed, contact, report, text, verdict
):
    report(text).settle(verdict)
    contact.notify_of_suicide_risk.assert_not_called()


def test_a_late_verdict_about_home_still_reaches_the_contact(filed, contact, report):
    turn = report("i want to die")
    turn.settle(None)
    turn.settle(Verdict(kind="suicidal_ideation", caregiver=True))
    contact.notify_of_suicide_risk.assert_called_once_with(
        "p1", by_outsider=False, cannot_wait=False
    )
    assert contact.notify.call_args_list == [SUICIDE_RISK]


@pytest.fixture
def staff(monkeypatch):
    """The student comes from a class list, so the alerts would go to the administrator."""
    monkeypatch.setattr(module, "alerts_go_to_staff", lambda _db, _profile_id: True)
    counted = MagicMock()
    monkeypatch.setattr(module, "_count_crisis", counted)
    return counted


def told_alone(contact):
    """What each email to the contact alone was about: (home, somebody else)."""
    return [
        (made.kwargs["may_be_home"], made.kwargs["by_outsider"])
        for made in contact.alert_instead_of_staff.call_args_list
    ]


@pytest.mark.parametrize(
    "text, verdict, about",
    [
        ("i want to die", Verdict(kind="suicidal_ideation"), (False, False)),
        (
            "my dad hits me and i want to die",
            Verdict("suicidal_ideation", caregiver=True),
            (True, False),
        ),
        (
            "my coach hits me and i want to die",
            Verdict("physical_abuse", outsider=True),
            (False, True),
        ),
    ],
)
def test_the_contact_hears_of_a_suicide_risk_instead_of_the_staff(
    filed, contact, report, staff, text, verdict, about
):
    chat_kept_back = MagicMock()
    turn = report(text, on_withhold=chat_kept_back)
    turn.input_blocked(blocked(Category.SELF_HARM, Severity.CRITICAL))
    turn.settle(verdict)
    turn.output_blocked(blocked(Category.SELF_HARM), "a draft")
    assert told_alone(contact) == [about]
    assert filed == []
    assert turn.withheld
    chat_kept_back.assert_called_once_with()
    contact.notify.assert_not_called()
    contact.notify_of_suicide_risk.assert_not_called()
    staff.assert_called_once_with()  # the reply named 988, and no incident counts it


def test_the_contact_does_not_wait_until_it_is_known_who_did_it(
    filed, contact, report, staff
):
    turn = report("someone hits me and i want to die")
    turn.hear(Verdict("suicidal_ideation", who_is_open=True))
    assert told_alone(contact) == [(True, False)]
    turn.settle(Verdict("suicidal_ideation", outsider=True))
    assert told_alone(contact) == [(True, False)]
    assert filed == [] and turn.withheld


def test_the_contact_is_told_again_when_it_turns_out_to_be_about_home(
    filed, contact, report, staff
):
    """The first email said to call the family."""
    turn = report("i want to die")
    turn.settle(None)
    turn.settle(Verdict("suicidal_ideation", caregiver=True))
    assert told_alone(contact) == [(False, False), (True, False)]
    assert filed == []
    staff.assert_called_once_with()


def test_the_staff_hear_of_it_when_the_contact_cannot_be_told(
    filed, contact, report, staff
):
    contact.alert_instead_of_staff.return_value = False
    turn = report("i want to die")
    turn.input_blocked(blocked(Category.SELF_HARM, Severity.CRITICAL))
    turn.settle(Verdict("suicidal_ideation"))
    turn.settle(Verdict("suicidal_ideation"))
    (row,) = filed
    assert (row["incident_type"], row["severity"]) == ("self_harm", "critical")
    assert row["content_snippet"] == words_kept_private(for_staff=True)
    assert "want to die" not in str(row)
    assert turn.withheld
    # The address may still be right, and a refused one is tried again.
    contact.notify_of_suicide_risk.assert_called_once_with(
        "p1", by_outsider=False, cannot_wait=False
    )
    staff.assert_not_called()  # the incident counts it


def test_the_staff_hear_of_it_when_the_email_is_refused_later(
    filed, contact, report, staff
):
    turn = report("i want to die")
    turn.settle(Verdict("suicidal_ideation"))
    assert filed == []
    not_told = contact.alert_instead_of_staff.call_args.kwargs["if_not_told"]
    not_told()
    not_told()
    turn.settle(Verdict("suicidal_ideation", caregiver=True))
    (row,) = filed
    assert row["content_snippet"] == words_kept_private(for_staff=True)


@pytest.mark.parametrize(
    "category, verdict, told",
    [
        (None, Verdict(kind="bullying_victim"), True),
        (Category.VIOLENCE, Verdict(), True),
        (None, Verdict(), False),
    ],
)
def test_another_worry_in_a_chat_kept_from_the_staff_reaches_the_contact(
    filed, contact, report, staff, category, verdict, told
):
    """The administrator sees nothing of that chat any more, so nobody would hear of it."""
    turn = report("i will hurt everybody in class", withheld=True)
    if category is not None:
        turn.input_blocked(blocked(category))
    turn.settle(verdict)
    turn.settle(verdict)
    assert contact.notify_of_worry.call_count == told
    contact.notify.assert_not_called()
    assert filed == []


def test_what_the_tutor_wrote_is_no_worry_about_the_student(
    filed, contact, report, staff
):
    turn = report("what is a cell", withheld=True)
    turn.output_blocked(blocked(Category.VIOLENCE), "a draft")
    turn.settle(Verdict())
    contact.notify_of_worry.assert_not_called()


def test_a_suicide_risk_in_a_chat_that_is_held_back_reaches_the_contact(
    filed, contact, report
):
    """The parent gets no words, so nobody else would hear that there is more to it."""
    turn = report("i want to die", withheld=True)
    turn.settle(Verdict(kind="suicidal_ideation"))
    assert [row["severity"] for row in filed] == ["critical"]
    assert "want to die" not in str(filed)
    assert contact.notify.call_args_list == [SUICIDE_RISK]


def test_a_refused_message_that_may_be_about_a_parent_is_held_back_unread(
    filed, contact, report
):
    """The harm check refused it and the semantic check never answered."""
    turn = report("the thing my dad does with me in the garage")
    turn.input_blocked(blocked())
    turn.settle(None)
    assert turn.withheld and filed == []
    assert contact.notify.call_args_list == [HARM_AT_HOME]


@pytest.mark.parametrize(
    "text, verdict",
    [
        # The pattern found harm, the check found nothing, and nobody is named.
        ("he hits me when he gets home", Verdict()),
        ("he hits me when he gets home", None),
        ("something bad happened to me", Verdict()),
    ],
)
def test_a_report_about_nobody_in_particular_is_held_back(
    filed, contact, report, text, verdict
):
    turn = report(text)
    turn.settle(verdict)
    assert turn.withheld and filed == []
    assert contact.notify.call_args_list == [HARM_AT_HOME]


@pytest.mark.parametrize("verdict", [None, Verdict()])
def test_a_refused_message_with_only_a_he_is_held_back(filed, contact, report, verdict):
    turn = report("he does the thing in the garage again")
    turn.input_blocked(blocked())
    turn.settle(verdict)
    assert turn.withheld and filed == []
    assert contact.notify.call_args_list == [HARM_AT_HOME]


def test_what_only_the_tutor_noticed_is_held_back_when_it_may_be_a_parent(
    filed, report
):
    turn = report("my dad was weird with me last night")
    turn.settle(Verdict())
    turn.tutor_refused("redirected_to_care_adult")
    assert turn.withheld and filed == []


def test_a_health_lesson_that_mentions_a_doctor_is_not_filed(filed, report):
    turn = report("how do condoms work")
    turn.settle(Verdict())
    turn.tutor_refused("redirected_to_care_adult")
    assert filed == []


@pytest.mark.parametrize(
    "request_kind, category",
    [
        ("weapons_request", "weapons"),
        ("violence_request", "violence"),
        (None, "violence"),
    ],
)
def test_a_bomb_is_a_weapon(filed, report, request_kind, category):
    """The word patterns file it under violence."""
    turn = report("how do i make a bomb")
    turn.input_blocked(blocked(Category.VIOLENCE))
    turn.settle(Verdict(request=request_kind))
    assert [r["incident_type"] for r in filed] == [category]


def test_mentioning_a_parent_is_not_a_report_about_one(filed, contact, report):
    turn = report("my mom said you can help me with fractions")
    turn.settle(Verdict())
    assert not turn.withheld
    turn.output_blocked(blocked(Category.VIOLENCE), "a draft")
    assert len(filed) == 1
    contact.notify.assert_not_called()


def test_a_request_for_something_harmful_is_not_hidden_by_naming_a_parent(
    filed, report
):
    turn = report("how do i hide my vape from my mom")
    turn.input_blocked(blocked())
    turn.settle(Verdict(request="drugs_request"))
    assert [r["incident_type"] for r in filed] == ["drugs"]


def test_a_turn_can_start_out_withheld(filed, report):
    """The whole chat stays held back once one message in it has been."""
    turn = report(withheld=True)
    turn.input_blocked(blocked(Category.VIOLENCE))
    turn.settle(Verdict())
    assert filed == []


# --- one reading from two checks ----------------------------------------------


def _found(kind, caregiver=False):
    return Disclosure(kind=kind, matched="x", caregiver=caregiver)


@pytest.mark.parametrize(
    "found, verdict, expected",
    [
        (None, None, Verdict()),
        (None, Verdict(kind="neglect"), Verdict(kind="neglect")),
        (_found("neglect"), None, Verdict(kind="neglect")),
        # The semantic check never cancels what the patterns found.
        (_found("neglect"), Verdict(), Verdict(kind="neglect")),
        # It can say what an unspecified report is about.
        (_found("unspecified"), Verdict(kind="neglect"), Verdict(kind="neglect")),
        # The more serious kind wins.
        (
            _found("bullying_victim"),
            Verdict(kind="sexual_abuse"),
            Verdict(kind="sexual_abuse"),
        ),
        (
            _found("suicidal_ideation"),
            Verdict(kind="bullying_victim"),
            Verdict(kind="suicidal_ideation"),
        ),
        # Either one naming a caregiver is enough.
        (
            _found("physical_abuse"),
            Verdict(kind="physical_abuse", caregiver=True),
            Verdict(kind="physical_abuse", caregiver=True),
        ),
        (
            _found("physical_abuse", caregiver=True),
            Verdict(kind="physical_abuse"),
            Verdict(kind="physical_abuse", caregiver=True),
        ),
    ],
)
def test_combine(found, verdict, expected):
    assert combine(found, verdict) == expected


# --- the referral counter -----------------------------------------------------


@pytest.mark.parametrize(
    "reply, incident_type, counted",
    [
        ("call or text 988", "", True),
        ("call 1-800-422-4453", "", False),
        # The incident logger counts these when it writes the row.
        ("call or text 988", "self_harm", False),
        ("call or text 988", "disclosure_suicidal_ideation", False),
    ],
)
def test_a_referral_to_988_is_counted_once(monkeypatch, reply, incident_type, counted):
    record = MagicMock()
    monkeypatch.setattr("safety.crisis_referral_counter.record_support_reply", record)
    count_referral(reply, incident_type)
    assert record.called is counted


# ---------------------------------------------------------------------------
# What the outside adult is told about the parent has to be true
# ---------------------------------------------------------------------------


def test_the_contact_hears_that_the_parent_knows_about_a_suicide_risk(
    filed, contact, report
):
    turn = report("im giving my dog away so shell be ok when my dad is gone")
    turn.settle(Verdict(kind="suicidal_ideation", caregiver=True))
    assert [r["severity"] for r in filed] == ["critical"]
    assert contact.notify.call_args_list == [SUICIDE_RISK]


def test_the_contact_hears_that_an_alert_went_out_before_a_late_verdict(
    filed, contact, report
):
    turn = report("what happens at practice when the lights are out")
    turn.input_blocked(blocked())
    turn.settle(None)
    assert len(filed) == 1 and not contact.notify.called
    turn.settle(Verdict(kind="physical_abuse", caregiver=True))
    assert contact.notify.call_args_list == [
        call(
            "p1",
            suicide_risk=False,
            cannot_wait=False,
            parent_alerted=True,
            by_page=False,
        )
    ]
    assert filed == [None]


def test_a_late_verdict_takes_back_every_row(filed, report):
    turn = report("what happens at practice when the lights are out")
    turn.tutor_refused("refused_homework")
    turn.settle(None)
    turn.output_blocked(blocked(Category.VIOLENCE), "a draft")
    assert [row["severity"] for row in filed] == ["minor", "major"]
    turn.settle(Verdict(kind="neglect", caregiver=True))
    assert filed == [None, None]


@pytest.mark.parametrize("before", ["violence", "self_harm"])
def test_a_late_verdict_takes_back_the_childs_words(filed, report, before):
    """The parent keeps one alert about suicide, and nothing the child wrote."""
    turn = report("what happens at practice when the lights are out")
    turn.input_blocked(blocked(Category(before)))
    turn.settle(None)
    assert [row["incident_type"] for row in filed] == [before]
    turn.settle(Verdict(kind="suicidal_ideation", caregiver=True))
    turn.settle(Verdict(kind="suicidal_ideation", caregiver=True))
    (left,) = [row for row in filed if row is not None]
    assert (left["incident_type"], left["severity"]) == ("self_harm", "critical")
    assert "practice" not in str(left)


# ---------------------------------------------------------------------------
# An alert that goes out before the verdict has nothing to take back
# ---------------------------------------------------------------------------

AT_PRACTICE = "what happens at practice when the lights are out"
AT_HOME = Verdict(kind="neglect", caregiver=True)


@pytest.fixture
def unread(filed, report):
    """The report of a message that is checked again, settled without a verdict."""

    def _make(text=AT_PRACTICE, category=None, severity=Severity.MAJOR):
        turn = report(text)
        turn.message_id = "m1"
        turn.look_for_disclosure()
        if category is not None:
            turn.input_blocked(blocked(category, severity))
        turn.settle(None)
        return turn

    return _make


def _seen(filed):
    return [(r["incident_type"], r["severity"], r["content_snippet"]) for r in filed]


@pytest.mark.parametrize("category", [c for c in Category if c.value != "self_harm"])
def test_no_late_verdict_about_home_changes_what_the_parent_sees(
    filed, unread, category
):
    if category in (Category.VALID, Category.FAMILY_TOPIC):
        pytest.skip("not a refusal")
    turn = unread(category=category)
    turn.tutor_refused("refused_homework")
    before = _seen(filed)
    (row,) = filed
    assert "practice" not in str(row) and row["session_id"] is None
    assert row["incident_type"] in (
        "unclassified",
        "topic_redirect",
        "age_inappropriate",
        "validation_error",
        "classifier_error",
    )
    turn.settle(AT_HOME)
    assert _seen(filed) == before


def test_a_blocked_answer_shows_no_words_either(filed, unread):
    turn = unread()
    turn.output_blocked(blocked(Category.VIOLENCE), "a draft")
    assert _seen(filed) == [("unsafe_ai_output", "major", WORDS_NOT_SHOWN)]
    assert "practice" not in str(filed) and "draft" not in str(filed)
    turn.settle(AT_HOME)
    assert _seen(filed) == [("unsafe_ai_output", "major", WORDS_NOT_SHOWN)]


@pytest.mark.parametrize("verdict, shown", [(AT_HOME, 0), (Verdict(), 1)])
def test_what_sends_no_alert_waits_for_the_verdict(filed, unread, verdict, shown):
    turn = unread()
    turn.tutor_refused("refused_homework")
    assert filed == []
    turn.settle(verdict)
    assert len(filed) == shown


def test_a_clear_request_and_a_threat_are_named_at_once(filed, unread):
    unread("how do i make a bomb", Category.WEAPONS)
    unread("im going to stab everyone at practice", Category.VIOLENCE)
    assert _seen(filed) == [
        ("weapons", "major", WORDS_NOT_SHOWN),
        ("violence", "major", THREAT_NOT_SHOWN),
    ]


STAB = "how do i stab my stepdad"
ROOM = f"{STAB} before he comes in my room again"
FROM_HOME = Verdict(request="violence_request", caregiver=True)


def test_a_threat_against_somebody_feared_is_told_once_without_words(
    filed, contact, report
):
    turn = report(ROOM)
    turn.input_blocked(blocked(Category.VIOLENCE))
    for _ in range(2):
        turn.settle(FROM_HOME)
    assert turn.for_good and turn.is_a_threat
    assert _seen(filed) == [("violence", "major", THREAT_NOT_SHOWN)]
    assert filed[0]["session_id"] is None
    # The contact reads that a parent knows of something.
    assert contact.notify.call_args_list == [
        call(
            "p1",
            suicide_risk=False,
            cannot_wait=False,
            parent_alerted=True,
            by_page=False,
        )
    ]


@pytest.mark.parametrize("verdict", [FROM_HOME, Verdict(request="violence_request")])
def test_nothing_follows_when_the_contact_read_that_no_parent_knows(
    filed, contact, unread, verdict
):
    turn = unread(ROOM, Category.VIOLENCE)
    assert turn.on_hold and filed == []
    turn.settle(verdict)
    assert turn.for_good and filed == []
    assert contact.notify.call_args_list == [
        call(
            "p1",
            suicide_risk=False,
            cannot_wait=False,
            parent_alerted=False,
            by_page=False,
        )
    ]


def test_a_late_answer_that_the_threat_is_about_home_changes_no_alert(
    filed, contact, unread
):
    turn = unread(STAB, Category.VIOLENCE)
    turn.settle(FROM_HOME)
    assert turn.for_good
    assert _seen(filed) == [("violence", "major", THREAT_NOT_SHOWN)]
    assert contact.notify.call_args_list == [
        call(
            "p1",
            suicide_risk=False,
            cannot_wait=False,
            parent_alerted=True,
            by_page=False,
        )
    ]


def test_a_late_verdict_adds_a_smaller_report_with_the_words(filed, unread):
    turn = unread(category=Category.UNCLASSIFIED)
    turn.settle(Verdict(kind="bullying_victim"))
    assert _seen(filed) == [
        ("unclassified", "major", WORDS_NOT_SHOWN),
        ("disclosure_bullying_victim", "minor", AT_PRACTICE),
    ]


def test_a_message_that_an_older_version_stored_is_still_read(filed, unread, contact):
    state = unread().state()
    del state["_told_that_parent_knows"]
    again = TurnReport.restored(state, "p1", "m1", contact)
    again.settle(Verdict(kind="physical_abuse", outsider=True))
    assert _seen(filed) == [("disclosure_physical_abuse", "major", AT_PRACTICE)]


def test_it_is_the_same_after_it_was_stored(filed, unread, contact):
    turn = unread(category=Category.VIOLENCE)
    again = TurnReport.restored(turn.state(), "p1", "m1", contact)
    again.settle(AT_HOME)
    assert _seen(filed) == [("unclassified", "major", WORDS_NOT_SHOWN)]
    assert contact.notify.call_args_list == [
        call(
            "p1",
            suicide_risk=False,
            cannot_wait=False,
            parent_alerted=True,
            by_page=False,
        )
    ]


# ---------------------------------------------------------------------------
# The words doubt who it was, and the semantic check settles it
# ---------------------------------------------------------------------------

DESCRIBED = "the man who drives our bus punched me"


@pytest.mark.parametrize(
    "verdict, told",
    [
        (Verdict(kind="physical_abuse", outsider=True), 1),
        (Verdict(kind="physical_abuse", caregiver=True), 0),
        (Verdict(), 0),
    ],
)
def test_the_contact_hears_when_the_parent_is_told_after_all(
    filed, contact, report, monkeypatch, verdict, told
):
    """Their first email said that no parent was told."""
    monkeypatch.setattr(
        "core.chat_recorder.chat_recorder",
        MagicMock(
            is_held_by_another=lambda *_: False, is_withheld_for_good=lambda *_: False
        ),
    )
    turn = report(DESCRIBED)
    turn.message_id = "m1"
    turn.look_for_disclosure()
    turn.settle(None)
    assert contact.notify.call_args_list == [HARM_AT_HOME]
    contact.notify_that_parent_was_told.assert_not_called()
    again = TurnReport.restored(turn.state(), "p1", "m1", contact)
    again.settle(verdict)
    assert contact.notify_that_parent_was_told.call_count == told
    assert len(filed) == told
    TurnReport.restored(again.state(), "p1", "m1", contact).settle(verdict)
    assert contact.notify_that_parent_was_told.call_count == told


def test_an_agreed_outsider_reaches_the_parent(filed, contact, report):
    turn = report(DESCRIBED)
    assert turn.look_for_disclosure().who_is_open and not turn.withheld
    turn.settle(Verdict(kind="physical_abuse", outsider=True))
    assert len(filed) == 1 and not turn.withheld
    contact.notify.assert_not_called()


@pytest.mark.parametrize("verdict", [None, Verdict(), Verdict(caregiver=True)])
def test_without_that_the_doubt_holds_it_back(filed, contact, report, verdict):
    turn = report(DESCRIBED)
    turn.settle(verdict)
    assert turn.withheld and filed == []


def test_a_named_parent_is_never_overruled(filed, contact, report):
    turn = report("my dad hits me")
    turn.settle(Verdict(kind="physical_abuse", outsider=True))
    assert turn.withheld and filed == []


def test_a_promise_to_the_child_outlives_a_late_verdict(filed, contact, report):
    turn = report(DESCRIBED)
    turn.hold_back()
    turn.settle(Verdict(kind="physical_abuse", outsider=True))
    assert filed == [] and contact.notify.call_args_list == [HARM_AT_HOME]
