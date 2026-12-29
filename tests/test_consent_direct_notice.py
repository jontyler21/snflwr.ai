"""The parental-consent email is COPPA's "direct notice" (16 CFR §312.4(c)(1),
as amended; compliance date 2026-04-22). It must tell the parent what will be
collected from the child, how it will be used, who else receives it and why,
that consent is required, and link the online privacy notice. It must not make
claims the product cannot back (the old footer said "COPPA Compliant" and
"Offline Operation", neither of which the email can promise)."""

import re
from datetime import datetime, timezone
from html import unescape
from unittest.mock import patch

import pytest

from core.consent_notice import WHAT_IS_NEW


@pytest.fixture
def svc():
    with patch("core.email_service.system_config") as cfg, patch(
        "core.email_service.db_manager"
    ), patch("core.email_service.get_email_crypto"):
        cfg.SMTP_ENABLED = True
        cfg.SMTP_HOST = "smtp.test"
        cfg.SMTP_PORT = 587
        cfg.SMTP_USE_TLS = False
        cfg.SMTP_USE_SSL = False
        cfg.SMTP_USERNAME = ""
        cfg.SMTP_PASSWORD = ""
        cfg.SMTP_FROM_EMAIL = "f@test"
        cfg.SMTP_FROM_NAME = "t"
        cfg.PRIVACY_POLICY_URL = "https://snflwr.example/privacy"
        cfg.BACKUP_RETENTION_DAYS = 30
        from core.email_service import EmailService

        s = EmailService()
        yield s, cfg


async def _render(service, **more):
    with patch.object(service, "_send_email", return_value=(True, None)) as send:
        ok = await service.send_parental_consent_request(
            to_email="p@test",
            parent_name="Pat",
            child_name="Sam",
            child_age=9,
            consent_url="https://snflwr.example/consent?token=t",
            **more,
        )
    assert ok is True
    return send.call_args.kwargs["html_body"]


@pytest.mark.asyncio
async def test_notice_states_collection_use_and_recipients(svc):
    html = await _render(svc[0])
    assert "What we collect from Sam" in html
    assert "questions Sam asks" in html
    assert "Who else receives it" in html
    assert "never" in html and "train or develop AI models" in html
    assert "separate consent" in html
    assert "you can refuse that and still use the tutor" in _words(html)  # (iv)
    assert "Your consent is required" in html


def _words(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


@pytest.mark.asyncio
async def test_notice_says_how_long_everything_is_kept(svc):
    """The two copies of a chat count from different moments (312.4(c)(1))."""
    text = _words(await _render(svc[0]))
    assert "the copy in your parent dashboard 180 days after each message" in text
    assert "the copy in the chat page 180 days after the chat was last used" in text
    assert "stored encrypted until a safety check has read it" in text
    assert "usually takes seconds, and 180 days at the longest" in text
    assert "90 days after they are resolved, or after 365 days" in text
    assert "study notes 365 days after they were last changed" in text
    assert "learning activity 180 days after each session was last used" in text
    assert "total numbers of sessions and questions stay with the profile" in text
    assert "730" not in text
    assert "Backup copies are deleted after another 30 days" in text


@pytest.mark.asyncio
async def test_notice_says_that_the_profile_goes_without_consent(svc, monkeypatch):
    """312.4(c)(1)(vii). It used to say only that the profile stays inactive."""
    text = _words(await _render(svc[0]))
    assert text.count("30 days after this email") == 2
    assert "remain inactive" not in text
    monkeypatch.setattr("core.email_service.safety_config.CONSENT_WAIT_DAYS", 14)
    assert "14 days after this email" in _words(await _render(svc[0]))


@pytest.mark.asyncio
async def test_notice_shows_the_periods_that_are_set(svc, monkeypatch):
    config = "core.email_service.safety_config."
    monkeypatch.setattr(config + "SAFETY_LOG_RETENTION_DAYS", 60)
    monkeypatch.setattr(config + "OPEN_INCIDENT_RETENTION_DAYS", 200)
    monkeypatch.setattr(config + "STUDY_NOTE_RETENTION_DAYS", 100)
    monkeypatch.setattr(config + "SESSION_RETENTION_DAYS", 45)
    svc[1].BACKUP_RETENTION_DAYS = 7
    text = _words(await _render(svc[0]))
    assert "60 days after they are resolved, or after 200 days" in text
    assert "study notes 100 days after" in text
    assert "learning activity 45 days after" in text
    assert "after another 7 days" in text


@pytest.mark.asyncio
async def test_notice_links_privacy_policy_when_configured(svc):
    html = await _render(svc[0])
    assert 'href="https://snflwr.example/privacy"' in html


@pytest.mark.asyncio
async def test_notice_omits_link_when_policy_unpublished(svc):
    service, cfg = svc
    cfg.PRIVACY_POLICY_URL = ""
    html = await _render(service)
    assert "privacy notice:" not in html


@pytest.mark.asyncio
async def test_unbacked_claims_are_gone(svc):
    html = await _render(svc[0])
    for claim in (
        "COPPA Compliant",
        "Offline Operation",
        "no cloud sharing",
        "4-layer",
    ):
        assert claim not in html


@pytest.mark.asyncio
async def test_notice_lists_everything_that_is_stored(svc):
    """312.4(c)(1): the notice must name the information to be collected."""
    html = " ".join((await _render(svc[0])).split())
    for item in (
        "date of birth",
        "time spent, number of questions and subjects",
        "Study notes",
        "private topics",
        "sign-in cookies",
        "IP address and browser",  # the parent's own consent record
    ):
        assert item in html
    # There are no published terms to review yet.
    assert "terms of service" not in html.lower()


@pytest.mark.asyncio
async def test_notice_says_what_the_parent_will_not_see(svc):
    """A parent decides on what the notice says, so it can't be learned only later."""
    text = _words(await _render(svc[0]))
    assert "What your dashboard will not show you" in text
    assert "adult at home may be hurting them" in text
    assert "It is the same for every family" in text
    # Anything that says when a note stays out would let a parent guess at a report.
    assert "leave out the note" not in text


@pytest.mark.asyncio
async def test_notice_names_everybody_who_can_receive_it(svc):
    """312.4(c)(1)(iv): the categories of recipients and why each gets it."""
    text = _words(await _render(svc[0]))
    for recipient in (
        "email provider",
        "safety contact",
        "off-site backups",
        "error reports",
        "web search",
    ):
        assert recipient in text
    assert "never what Sam wrote" in text


@pytest.mark.asyncio
async def test_notice_does_not_say_that_the_tutor_writes_notes(svc):
    text = _words(await _render(svc[0]))
    assert "study notes the tutor saves" not in text
    assert "that you or an administrator write" in text


async def _confirm(service, **overrides):
    details = {
        "to_email": "p@test",
        "child_name": "Sam",
        "signature": "Pat Doe",
        "consented_at": datetime(2026, 12, 23, 17, 5, tzinfo=timezone.utc),
        **overrides,
    }
    with patch.object(service, "_send_email", return_value=(True, None)) as send:
        ok = await service.send_parental_consent_confirmation(**details)
    assert ok is True
    return send.call_args.kwargs


@pytest.mark.asyncio
async def test_confirmation_says_what_was_agreed_and_how_to_withdraw(svc):
    service, cfg = svc
    cfg.BASE_URL = "https://snflwr.example"
    sent = await _confirm(service)
    html = " ".join(sent["html_body"].split())
    assert sent["to_email"] == "p@test"
    assert "Sam" in html and "Pat Doe" in html
    assert re.search(r"2026-12-2\d \d\d:\d\d [A-Z+-]", html)  # as on the family's clock
    assert "withdraw your consent at any time" in html
    assert "Delete All Data" in html  # the button's own label
    assert "Backup copies are deleted after another 30 days" in html
    assert 'href="https://snflwr.example/dashboard#/children"' in html
    assert "did not give this consent" in html


@pytest.mark.asyncio
async def test_confirmation_escapes_what_people_typed(svc):
    service, cfg = svc
    cfg.BASE_URL = "https://snflwr.example"
    sent = await _confirm(
        service, child_name="Sam\r\nBcc: x@test", signature="<b>Pat</b>"
    )
    assert "<b>Pat" not in sent["html_body"]
    assert "\n" not in sent["subject"] and "\r" not in sent["subject"]


@pytest.mark.asyncio
async def test_confirmation_reports_failure(svc):
    service, _ = svc
    when = datetime(2026, 12, 23, tzinfo=timezone.utc)
    args = dict(to_email="p@test", child_name="S", signature="P", consented_at=when)
    # An unreachable mail server is a network error, not an SMTP one.
    with patch("smtplib.SMTP", side_effect=ConnectionRefusedError("refused")):
        assert await service.send_parental_consent_confirmation(**args) is False
    service.enabled = False
    assert await service.send_parental_consent_confirmation(**args) is False


@pytest.mark.asyncio
async def test_a_parent_who_consented_earlier_reads_what_is_new(svc):
    first = _words(await _render(svc[0]))
    again = unescape(_words(await _render(svc[0], consented_before=True)))
    for item in WHAT_IS_NEW:
        assert item in again and item not in first
    # The whole notice follows, not only the news (312.4(c)(1)).
    for part in ("What we collect from Sam", "Who else receives it", "Your consent is"):
        assert part in again and part in first
    # These children are not cleaned up, so the email must not say that they are.
    assert "deleted 30 days after this email" in first
    assert "days after this email" not in again
    assert "the chat stays closed" in again
    # A parent must not read the news as news about this child.
    assert "says nothing about what Sam has written" in again


def test_the_news_never_says_what_silence_can_mean():
    """A parent could conclude that a child reported them."""
    assert not [i for i in WHAT_IS_NEW if re.search(r"\bstop|no longer|paus", i)]


# -- speaking instead of typing ------------------------------------------------------


@pytest.mark.asyncio
async def test_notice_offers_speaking_as_a_choice_of_its_own(svc):
    text = _words(await _render(svc[0]))
    assert "Speaking instead of typing, only if you allow it" in text
    assert "has a separate box for this" in text
    assert "is turned into text there, and is deleted at once" in text
    # The parent has to know what the safety checks lose.
    assert "a safety check can miss something that Sam said" in text


async def _voice_email(service, name, **values):
    with patch.object(service, "_send_email", return_value=(True, None)) as send:
        assert await getattr(service, name)(to_email="p@test", **values) is True
    sent = send.call_args.kwargs
    return sent["subject"], sent["html_body"]


@pytest.mark.asyncio
async def test_a_parent_is_asked_before_a_child_speaks(svc):
    subject, html = await _voice_email(
        svc[0],
        "send_voice_consent_request",
        parent_name="Pat",
        child_name="<b>Sam</b>\r\nBcc: x@test",
        consent_url="https://snflwr.example/voice?token=t&profile_id=p",
    )
    assert "\n" not in subject and "\r" not in subject
    assert "<b>Sam" not in html
    assert "https://snflwr.example/voice?token=t&amp;profile_id=p" in html
    assert 'href="https://snflwr.example/privacy"' in html
    text = _words(html)
    for said in (
        "is under 13",
        "It is not saved and not sent to anybody else",
        "It is off unless you allow it",
        "can use the tutor without it",
        "the IP address and browser you used",
    ):
        assert said in text


@pytest.mark.asyncio
async def test_a_second_email_says_how_to_switch_speaking_off(svc):
    svc[1].BASE_URL = "https://snflwr.example"
    subject, html = await _voice_email(
        svc[0],
        "send_voice_consent_confirmation",
        child_name="Sam",
        signature="<i>Pat</i>",
        consented_at=datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc),
    )
    assert subject == "Sam can now speak to the tutor"
    assert "<i>Pat" not in html
    assert "https://snflwr.example/dashboard#/children" in html
    # As on the button in the dashboard.
    assert "Turn Off Speaking" in _words(html)


@pytest.mark.asyncio
async def test_a_lost_email_about_speaking_is_reported(svc):
    service, _ = svc
    values = {
        "to_email": "p@test",
        "parent_name": "Pat",
        "child_name": "Sam",
        "consent_url": "https://snflwr.example/voice",
    }
    with patch.object(service, "_send_email", return_value=(False, "refused")):
        assert await service.send_voice_consent_request(**values) is False
    service.enabled = False
    with patch.object(service, "_send_email") as send:
        assert await service.send_voice_consent_request(**values) is False
    send.assert_not_called()
