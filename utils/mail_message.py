"""Put an email together the way mail servers expect it.

Mail without a date, an id of its own or a plain-text part is often taken for spam. For an
alert about a child that is the same as not sending it.
"""

from __future__ import annotations

import html
import re
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from html.parser import HTMLParser
from typing import List, Optional, Tuple

from config import links_open_on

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


_LINK_NOTES = {
    "this computer": "This link opens only on the computer that runs snflwr.ai.",
    "this network": (
        "This link opens only on the network of the computer that runs snflwr.ai (at home, "
        "your Wi-Fi), and only on a device that has been set up for it."
    ),
}


def _with_link_note(html_body: str) -> str:
    """The page, saying below its first link into the home where that link opens.

    At home it is an address inside the home. A parent who reads an alert at work would
    otherwise see a page that never loads, and take it for a fault.
    """
    for link in re.finditer(r'href="(https?://[^"]+)"', html_body):
        note = _LINK_NOTES.get(links_open_on(html.unescape(link.group(1))))
        if note:
            break
    else:
        return html_body
    end = re.compile(r"</(?:p|div|ul)>").search(html_body, link.end())
    if end is None:
        return html_body
    return (
        f'{html_body[:end.end()]}\n<p style="font-size: 13px; color: #666;">{note}</p>'
        f"{html_body[end.end():]}"
    )


def _for_a_screen_reader(html_body: str, subject: str) -> str:
    """The page with its language and a title, which every page has to name.

    Without the language, a screen reader reads English with whatever voice the reader uses
    for the rest of the day.
    """
    page = re.compile(r"<html(?P<attributes>[^>]*)>", re.IGNORECASE)
    start = page.search(html_body)
    if start is None:
        return html_body
    attributes = start["attributes"]
    if not re.search(r"\blang\s*=", attributes, re.IGNORECASE):
        attributes += ' lang="en"'
    before = html_body[: start.start()].strip() or "<!DOCTYPE html>"
    after = html_body[start.end() :]
    if not re.search(r"<title\b", after, re.IGNORECASE):
        title = f"<title>{html.escape(subject)}</title>"
        head = re.search(r"<head\b[^>]*>", after, re.IGNORECASE)
        if head:
            after = f"{after[:head.end()]}\n{title}{after[head.end():]}"
        else:
            after = f'\n<head>\n<meta charset="UTF-8">\n{title}\n</head>{after}'
    return f"{before}\n<html{attributes}>{after}"


def build_message(
    *,
    from_name: str,
    from_email: str,
    to_email: str,
    subject: str,
    html_body: Optional[str] = None,
    text_body: Optional[str] = None,
    reply_to: Optional[str] = None,
) -> MIMEMultipart:
    """An email with ``html_body``, ``text_body`` or both. The text is made when missing.

    ``reply_to`` is where an answer goes, if not to ``from_email``.
    """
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
    if reply_to:
        message["Reply-To"] = reply_to
    if html_body is not None:
        html_body = _for_a_screen_reader(_with_link_note(html_body), subject)
    if text_body is None and html_body is not None:
        text_body = text_of(html_body)
    # The preferred part comes last.
    for body, kind in ((text_body, "plain"), (html_body, "html")):
        if body is not None:
            message.attach(MIMEText(body, kind, "utf-8"))
    return message
