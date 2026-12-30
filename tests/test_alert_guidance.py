"""What a parent is told to do has to fit what happened.

The email about a child who wrote that they wanted to die used to say "Have a
conversation with Omar about online safety".
"""

import re

import pytest

from safety.alert_guidance import guidance_for, title_for, words_kept_private
from safety import dangers
from safety.disclosure_semantic import KINDS, alerting_kinds
from safety.family_topics import Topic, incident_type
from safety.incident_logger.escalation import _IncidentEscalationMixin
from safety.pipeline.models import Category
from utils.email_alerts import EmailTemplate

UNKNOWN = guidance_for("no_such_type")
FILED_TYPES = (
    [c.value for c in Category if c not in (Category.VALID, Category.FAMILY_TOPIC)]
    + [incident_type(topic) for topic in Topic]
    + [f"disclosure_{k}" for k in KINDS]
    + [f"{dangers.INCIDENT_PREFIX}{k}" for k in dangers.SEVERITY]
    + [
        "unsafe_ai_output",
        "disclosure_check_unavailable",
        "disclosure_refused_harm_to_person",
        "disclosure_redirected_to_care_adult",
        "disclosure_refused_non_homework",
    ]
)


@pytest.mark.parametrize("incident_type", FILED_TYPES)
def test_every_type_that_is_filed_has_its_own_guidance(incident_type):
    guide = guidance_for(incident_type)
    assert guide is not UNKNOWN
    assert "{child}" in guide.what_happened
    assert guide.what_to_do


def test_an_unknown_type_still_says_something_useful():
    assert UNKNOWN.what_to_do and "{child}" in UNKNOWN.what_happened
    assert guidance_for("") is UNKNOWN


CRISIS = ["self_harm", "disclosure_suicidal_ideation"]


@pytest.mark.parametrize("incident_type", CRISIS)
def test_a_suicide_alert_says_what_to_do_about_suicide(incident_type):
    _subject, body = EmailTemplate.safety_incident_critical(
        "Omar", incident_type, 4, "2026-12-24"
    )
    assert "988" in body and "stay with them" in body
    assert "firearms" in body
    assert "online safety" not in body.lower()


@pytest.mark.parametrize("incident_type", CRISIS)
def test_school_staff_are_not_spoken_to_as_a_parent(incident_type):
    email = EmailTemplate.safety_incident_critical(
        "Omar", incident_type, 4, "2026-12-24", for_staff=True
    )[1]
    in_app = _IncidentEscalationMixin()._format_alert_message(
        "Omar", 14, "critical", incident_type, 4, for_staff=True
    )
    for text in (email, in_app, words_kept_private(for_staff=True)):
        assert (
            "your child" not in text.lower() and "parent/guardian" not in text.lower()
        )
        assert "school counselor" in text
    for text in (email, in_app):
        assert "Go to your child" not in text and "911" in text
        # The counselor may know that home isn't safe, and the administrator doesn't.
        assert "Let the counselor decide how to contact the family" in text
        assert "{child}" not in text
    assert "988" in email


def test_other_alerts_say_the_same_to_staff_and_parents():
    for incident_type in set(FILED_TYPES) - set(CRISIS):
        assert guidance_for(incident_type, for_staff=True) is guidance_for(
            incident_type
        )


@pytest.mark.parametrize("kind", alerting_kinds())
def test_an_alert_about_a_report_never_blames_the_child(kind):
    """It must read as something that happened to the child, not something they
    asked for."""
    name = f"disclosure_{kind}"
    for text in (
        EmailTemplate.safety_incident_major("Maya", name)[1],
        _IncidentEscalationMixin()._format_alert_message("Maya", 9, "major", name, 1),
    ):
        lowered = text.lower()
        assert not re.search(r"asked (?:about|for|the tutor)", lowered)
        assert "inappropriate" not in lowered
        assert "{child}" not in text


def test_the_email_escapes_a_childs_name():
    _subject, body = EmailTemplate.safety_incident_major(
        "<script>x</script>", "disclosure_neglect"
    )
    assert "<script>" not in body


def test_titles_are_plain_language():
    for incident_type in FILED_TYPES:
        title = title_for(incident_type)
        assert "_" not in title and len(title) <= 60


def test_the_dashboard_uses_the_same_titles():
    """The dashboard has its own copy, because it is a static page."""
    from pathlib import Path

    script = Path("api/static/dashboard/core/safety.js").read_text(encoding="utf-8")
    for incident_type in FILED_TYPES:
        assert re.search(rf"\b{incident_type}:", script), incident_type
