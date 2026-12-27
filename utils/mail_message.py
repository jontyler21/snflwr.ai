"""Put an email together the way mail servers expect it.

Mail without a date, an id of its own or a plain-text part is often taken for spam. For an
alert about a child that is the same as not sending it.
"""

from __future__ import annotations

import re
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from html.parser import HTMLParser
from typing import List, Optional, Tuple

_BLOCKS = frozenset(
    ("br", "div", "h1", "h2", "h3", "h4", "hr", "li", "ol", "p", "table", "tr", "ul")
)
_NOT_READ = frozenset(("head", "style", "script", "title"))


class _TextOf(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skipped = 0
        self._link: Optional[str] = None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag in _NOT_READ:
            self._skipped += 1
        elif tag in _BLOCKS:
            self.parts.append("\n- " if tag == "li" else "\n")
        elif tag == "td":
            self.parts.append(" ")
        elif tag == "a":
            self._link = dict(attrs).get("href")

    def handle_endtag(self, tag: str) -> None:
        if tag in _NOT_READ:
            self._skipped = max(0, self._skipped - 1)
        elif tag in _BLOCKS:
            self.parts.append("\n")
        elif tag == "a" and self._link:
            # Not in round brackets: some programs take the closing one for a part of
            # the link, and a link to confirm something then doesn't work.
            self.parts.append(f" <{self._link}>")
            self._link = None

    def handle_data(self, data: str) -> None:
        if not self._skipped:
            self.parts.append(re.sub(r"\s+", " ", data))


def text_of(html_body: str) -> str:
    """What the page says, for programs and people that read plain text."""
    parser = _TextOf()
    parser.feed(html_body)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


def build_message(
    *,
    from_name: str,
    from_email: str,
    to_email: str,
    subject: str,
    html_body: Optional[str] = None,
    text_body: Optional[str] = None,
) -> MIMEMultipart:
    """An email with ``html_body``, ``text_body`` or both. The text is made when missing."""
    message = MIMEMultipart("alternative")
    message["From"] = formataddr((from_name, from_email))
    message["To"] = to_email
    message["Subject"] = subject
    message["Date"] = formatdate(usegmt=True)
    # Not the name of this computer, which is what make_msgid would take.
    domain = from_email.rpartition("@")[2] or "localhost"
    message["Message-ID"] = make_msgid(domain=domain)
    # Keeps "I'm away" replies out of the mailbox, which at home can be a parent's.
    message["Auto-Submitted"] = "auto-generated"
    if text_body is None and html_body is not None:
        text_body = text_of(html_body)
    # The preferred part comes last.
    for body, kind in ((text_body, "plain"), (html_body, "html")):
        if body is not None:
            message.attach(MIMEText(body, kind, "utf-8"))
    return message
