"""Every email has what mail servers look for before they trust it."""

import inspect
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import pytest

from utils.email_alerts import EmailTemplate, _with_delay
from utils.mail_message import build_message, text_of


def _message(**parts):
    return build_message(
        from_name="Familie Müller, snflwr.ai",
        from_email="noreply@example.com",
        to_email="mom@example.com",
        subject="Hello",
        **parts,
    )


def test_an_email_has_a_date_an_id_and_plain_text():
    message = _message(html_body="<html><body><p>Hi &amp; hello</p></body></html>")
    age = datetime.now(timezone.utc) - parsedate_to_datetime(message["Date"])
    assert abs(age) < timedelta(minutes=1)
    assert message["Message-ID"].endswith("@example.com>")
    plain, page = message.get_payload()
    assert plain.get_content_type() == "text/plain"
    assert plain.get_payload(decode=True).decode() == "Hi & hello\n"
    assert page.get_content_type() == "text/html"
    message.as_bytes()


def test_a_text_that_is_given_is_not_replaced():
    plain, _page = _message(html_body="<p>a</p>", text_body="b").get_payload()
    assert plain.get_payload(decode=True) == b"b"
    (only,) = _message(text_body="c").get_payload()
    assert only.get_content_type() == "text/plain"


def test_a_line_break_in_a_name_adds_no_header():
    message = _message(html_body="<p>a</p>")
    message.replace_header("Subject", "x\nBcc: someone@example.com")
    with pytest.raises(Exception, match="(?i)header"):
        message.as_string()


def test_the_text_keeps_lists_and_links_and_drops_what_nobody_reads():
    text = text_of(
        "<head><title>T</title><style>p {color: red}</style></head>"
        "<p>One\n   line</p><ul><li>first</li><li>second</li></ul>"
        '<a href="https://example.com/dashboard">Open it</a>'
    )
    assert text == (
        "One line\n\n- first\n\n- second\n\nOpen it <https://example.com/dashboard>\n"
    )


@pytest.mark.parametrize(
    "address, says",
    [
        ("https://192.168.1.50:3444", "opens only on the network"),
        ("https://family.local", "opens only on the network"),
        ("https://homeserver:3444", "opens only on the network"),
        ("http://localhost:39150", "opens only on the computer"),
        ("http://[::1]:39150", "opens only on the computer"),
        ("https://tutor.school.edu", None),
        ("https://8.8.8.8", None),
    ],
)
def test_an_email_says_where_its_links_open(address, says):
    page = (
        '<p>See <a href="https://988lifeline.org/">help</a>.</p>'
        f'<p><a href="{address}/a?b=1&amp;c=2">Open</a></p><p><a href="{address}">Again</a></p>'
    )
    plain, html = (
        part.get_payload(decode=True).decode()
        for part in _message(html_body=page).get_payload()
    )
    for text in (plain, html):
        assert text.count("This link opens only") == (1 if says else 0)
        assert not says or says in text
    assert not says or html.index("Open</a>") < html.index(says) < html.index("Again")


def test_an_answer_can_go_elsewhere_than_to_the_sender():
    assert _message(text_body="a")["Reply-To"] is None
    assert _message(text_body="a", reply_to="x@example.org")["Reply-To"] == "x@example.org"


@pytest.mark.parametrize(
    "name",
    [
        name
        for name, member in inspect.getmembers(EmailTemplate, inspect.isfunction)
        if not name.startswith("_")
    ],
)
def test_every_email_can_say_that_it_is_late(name):
    template = getattr(EmailTemplate, name)
    wanted = [
        p
        for p in inspect.signature(template).parameters.values()
        if p.default is p.empty and p.kind is not p.VAR_KEYWORD
    ]
    _subject, body = template(*({} if "data" in p.name else "7" for p in wanted))
    now = datetime.now(timezone.utc)
    assert _with_delay(body, now) == body
    assert _with_delay(body, now - timedelta(hours=1)).count("This message is late") == 1
