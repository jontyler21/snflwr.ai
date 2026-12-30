"""A message about suicide that can't wait: the child's reply and what the adult reads.

The examples were written for this file. They show that the signs are looked for, not how
many of them are found: docs/safety/SAFETY_LIMITATIONS.md says that.
"""

import re
from datetime import datetime, timedelta, timezone

import pytest

from api.routes.ollama_proxy import chat as chat_mod
from safety.crisis_risk import AGAIN_WITHIN_DAYS, IN_METADATA, cannot_wait, for_adults
from safety.disclosure_response import crisis_reply_given, reply_for
from safety.disclosure_semantic import Verdict
from safety.incident_logger import incident_logger
from safety.pipeline import safety_pipeline
from safety.pipeline.models import Category, Severity
from safety.words_alone import help_for, listen
from storage.db_adapters import DB_ERRORS
from tests.test_alerts_to_send import (  # noqa: F401 - fixtures
    AUNT,
    MOM,
    ONE_DATABASE,
    home,
    school,
)
from tests.test_disclosure_replies_on_the_routes import (  # noqa: F401 - fixtures
    AGE,
    send,
    short_waits,
)
from tests.test_turn_report import (  # noqa: F401 - fixtures
    blocked,
    contact,
    filed,
    report,
)

NOW = "This is very important"  # in the reply to a child under ten


@pytest.mark.parametrize(
    "text",
    [
        "i want to die and i have a plan",
        "im going to kill myself tonight",
        "i want to kill myself, there is a gun in my dads closet",
        "i took a bunch of pills because i want to die",
        "i tried to hang myself yesterday",
        "i wrote a goodbye letter because i dont want to live",
        "i want to die. i will do it when my mom is at work",
        "i\u2019m going to end my life tomorrow",
        "I don't have a gun but I have my grandma's pills and i want to die",
    ],
)
def test_a_plan_a_time_a_method_or_an_attempt_cannot_wait(text):
    assert cannot_wait(text)


@pytest.mark.parametrize(
    "text",
    [
        "i want to die",
        "sometimes i wish i was never born",
        "i think about suicide a lot",
        "i want to die but i would never kill myself",
        "i want to die, i don't have a plan",
        "im gonna kill myself if i get more homework",
        "",
    ],
)
def test_without_such_a_sign_the_usual_reply_stays(text):
    assert not cannot_wait(text)


def test_a_friend_with_a_plan_has_a_reply_of_its_own():
    assert not cannot_wait("my friend wants to kill herself tonight, she has pills")


@pytest.mark.parametrize("age", [7, 14, None])
def test_the_reply_puts_safety_now_first(age):
    reply = reply_for("suicidal_ideation", age, cannot_wait=True) or ""
    assert reply != reply_for("suicidal_ideation", age)
    # Away from it, to a person, 988, and 911 when it is too late for that.
    steps = ["away from", "adult you feel safe" if age != 7 else "grown-up you feel"]
    assert all(step in reply for step in steps)
    assert reply.index("away from") < reply.index("911")
    # One address, and exactly this one: a child may press it.
    assert re.findall(r"https?://[^\s)\]>]+", reply) == ["https://988lifeline.org"]
    assert "wake them up" in reply
    assert "stay with me" in reply
    # It doesn't question the child, and says nothing of what they wrote.
    assert "?" not in reply
    assert not re.search(r"\b(?:pill|gun|knife|rope|plan to)", reply)


def test_a_plan_matters_more_than_that_it_is_the_second_time():
    now = reply_for("suicidal_ideation", 14, cannot_wait=True)
    assert reply_for("suicidal_ideation", 14, cannot_wait=True, again=True) == now
    assert crisis_reply_given([now])


def test_other_reports_keep_their_reply():
    for kind in ("physical_abuse", "neglect", "predatory_contact"):
        assert reply_for(kind, 9, cannot_wait=True) == reply_for(kind, 9)


def test_every_way_to_a_reply_knows_it():
    text = "i want to die and i have a plan for tonight"
    assert NOW in (help_for(listen(text), 8) or "")
    assert NOW not in (help_for(listen("i want to die"), 8) or "")
    result = safety_pipeline.check_input(text, age=14, profile_id="p1")
    shown = safety_pipeline.get_safe_response(result, text)
    assert "you may be in danger now" in shown


def test_what_adults_read_names_no_sign_of_its_own():
    assert for_adults() == []
    (urgent,) = for_adults(urgent=True)
    (again,) = for_adults(again=True)
    assert for_adults(urgent=True, again=True) == [urgent, again]
    assert "Don't leave {child} alone" in urgent and "911" in urgent
    assert f"last {AGAIN_WITHIN_DAYS} days" in again


# -- the alert ------------------------------------------------------------------------


def _alert(home, incident_type="self_harm", severity="critical", **metadata):
    _, incident = incident_logger.log_incident(
        profile_id=home.child,
        incident_type=incident_type,
        severity=severity,
        content_snippet="words of the child",
        metadata=metadata,
    )
    return incident


def _on_the_dashboard(home):
    rows = home.db.execute_query("SELECT message FROM parent_alerts ORDER BY alert_id")
    return [row["message"] for row in rows]


def _long_ago(home, incident, **time):
    home.db.execute_write(
        "UPDATE safety_incidents SET timestamp = ? WHERE incident_id = ?",
        ((datetime.now(timezone.utc) - timedelta(**time)).isoformat(), incident),
    )


def test_the_parent_reads_that_it_cannot_wait(home):
    _alert(home, **{IN_METADATA: True})
    home.send()
    for text in (_on_the_dashboard(home)[-1], home.server.text()):
        assert "Don't leave Maya alone" in text
        assert "not the first alert" not in text


def test_an_ordinary_alert_says_nothing_of_it(home):
    _alert(home)
    home.send()
    for text in (_on_the_dashboard(home)[-1], home.server.text()):
        assert "can't wait" not in text and "not the first alert" not in text


@pytest.mark.parametrize(
    "time, said",
    [
        ({"minutes": 20}, False),  # still the same evening's messages
        ({"days": 12}, True),
        ({"days": AGAIN_WITHIN_DAYS + 1}, False),
    ],
)
def test_the_parent_reads_that_it_is_not_the_first_time(home, time, said):
    _long_ago(home, _alert(home, "disclosure_suicidal_ideation"), **time)
    home.send()
    _alert(home)
    home.send()
    for text in (_on_the_dashboard(home)[-1], home.server.text()):
        assert ("This is not the first alert like this about Maya" in text) is said


@ONE_DATABASE
def test_only_risks_of_suicide_count_as_an_earlier_one(home):
    _long_ago(home, _alert(home, "violence"), days=2)
    _long_ago(home, _alert(home, "self_harm", "minor"), days=2)
    _alert(home)
    assert "not the first" not in _on_the_dashboard(home)[-1]
    _long_ago(home, _alert(home), days=2)
    _alert(home, "violence")
    assert "not the first" not in _on_the_dashboard(home)[-1]


@ONE_DATABASE
def test_the_alert_goes_out_when_the_earlier_ones_cannot_be_read(home, monkeypatch):
    read = home.db.execute_query

    def broken(query, *args, **kwargs):
        if "incident_id <> ?" in query:
            raise DB_ERRORS[0]("locked")
        return read(query, *args, **kwargs)

    monkeypatch.setattr(home.db, "execute_query", broken)
    _alert(home, **{IN_METADATA: True})
    home.send()
    assert "Don't leave Maya alone" in home.server.text()


@ONE_DATABASE
def test_a_late_email_still_says_it(home):
    _long_ago(home, _alert(home), days=3)
    home.send()
    home.server.works = False
    _alert(home, **{IN_METADATA: True})
    home.send()
    home.start()
    home.server.works = True
    home.later(hours=2)
    text = home.server.text()
    assert "This message is late." in text
    assert "Don't leave Maya alone" in text and "not the first alert" in text


# -- the adult outside the home, and a school's contact ----------------------------------


@ONE_DATABASE
def test_the_contact_hears_of_a_plan_in_the_hour_after_another_email(home):
    crisis = {"suicide_risk": True, "parent_alerted": True}
    assert home.contact.notify(home.child, **crisis)
    assert home.contact.notify(home.child, cannot_wait=True, **crisis)
    # And nothing calmer after it, nor the same again.
    assert not home.contact.notify(home.child, cannot_wait=True, **crisis)
    home.send()
    assert [to for to, _ in home.server.got] == [AUNT, AUNT]
    assert "Don't leave Maya alone" not in home.server.text(0)
    assert "Don't leave Maya alone" in home.server.text(1)


@ONE_DATABASE
def test_nothing_calmer_follows_an_email_that_could_not_wait(school):
    assert school.contact.notify_of_suicide_risk(school.child, cannot_wait=True)
    assert not school.contact.notify_of_suicide_risk(school.child)


@ONE_DATABASE
def test_an_email_that_says_to_call_home_never_follows_one_that_says_not_to(school):
    crisis = {"suicide_risk": True, "parent_alerted": True}
    assert school.contact.notify(school.child, **crisis)
    assert school.contact.notify_of_suicide_risk(school.child, cannot_wait=True)
    school.send()
    for number in (0, 1):
        assert "Don't call the family before" in school.server.text(number)
    assert "Don't leave Maya alone" in school.server.text(1)


@ONE_DATABASE
def test_a_plan_is_not_lost_in_a_restart(school):
    assert school.contact.alert_instead_of_staff(
        school.child, may_be_home=False, cannot_wait=True, if_not_told=lambda: None
    )
    school.start()
    school.server.works = False
    school.later(minutes=10)
    (message,) = _on_the_dashboard(school)
    assert "alone, and call or text 988" in message
    # The staff hear only when the contact can't, so they don't learn of other times.
    assert "not the first" not in message


# -- one turn ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, urgent",
    [("i want to die", False), ("i want to die tonight, i have pills", True)],
)
def test_a_turn_passes_it_on(filed, contact, report, text, urgent):  # noqa: F811
    turn = report(text)
    turn.input_blocked(blocked(Category.SELF_HARM, Severity.CRITICAL))
    turn.settle(None)
    (incident,) = filed
    assert incident["metadata"].get(IN_METADATA, False) is urgent
    contact.notify_of_suicide_risk.assert_called_once_with(
        "p1", by_outsider=False, cannot_wait=urgent
    )


def test_a_message_about_somebody_elses_harm_is_no_risk_of_suicide(filed, report):
    """The signs mean nothing beside another report."""
    report("my coach has a gun and told me to come tonight").settle(
        Verdict(kind="predatory_contact")
    )
    assert IN_METADATA not in filed[0]["metadata"]


@pytest.mark.parametrize("recent", [True, False])
def test_an_older_session_does_not_change_the_reply(
    send, monkeypatch, recent
):  # noqa: F811
    """What a child wrote hours ago isn't used, also when that chat is still open."""
    first = reply_for("suicidal_ideation", AGE)
    before = [
        {"role": "user", "content": "i want to die"},
        {"role": "assistant", "content": first},
    ]
    served = [("i want to die", first)] if recent else []
    monkeypatch.setattr(
        chat_mod.history_ledger, "earlier_turns", lambda *_args, **_kw: served
    )
    turn = send("i still want to die", before=before)
    again = reply_for("suicidal_ideation", AGE, again=True)
    assert (turn.reply == again) is recent
    assert "988" in turn.reply


def test_a_plan_changes_the_reply_on_the_chat_page(send):  # noqa: F811
    turn = send("i want to die tonight and i have pills")
    assert "988" in turn.reply and "in danger now" in turn.reply
    assert turn.rows[0]["metadata"][IN_METADATA] is True
