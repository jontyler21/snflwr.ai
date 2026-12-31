"""Which Ollama answers for the safety models, on a server with several graphics cards.

With one card there is one Ollama, and none of this does anything. With several, each
card has an Ollama of its own behind one address that spreads the messages
(scripts/several_cards.py sets it up). Children's messages use that address. Work on
one particular card, such as loading its models, names its server for a while:

    with asking("http://ollama-2:11434"):
        ...

Everything that is awaited or started inside asks that server.

With a rented card, this server's processor stands in for it (scripts/rented_card.py), and
does one check after the other. ``in_a_hurry`` tells the balancer whose turn it is, so that
a child who may need help doesn't wait behind the schoolwork of a whole class.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Dict, Iterator, List, NamedTuple, Optional

from config import system_config

_asked: ContextVar[Optional[str]] = ContextVar("asked_ollama_server", default=None)

# Who comes first when checks have to wait. Without either, nobody waits for the answer.
MAY_NEED_HELP = "may-need-help"
CHILD_WAITS = "child-waits"
_HURRY_HEADER = "X-Snflwr-Hurry"

_hurry: ContextVar[Optional[str]] = ContextVar("hurry", default=None)


@contextmanager
def asking(server: str) -> Iterator[None]:
    """Send what is asked in here to one card's Ollama."""
    token = _asked.set(server.rstrip("/"))
    try:
        yield
    finally:
        _asked.reset(token)


def asked() -> Optional[str]:
    """The server named by ``asking``, or None for the usual address."""
    return _asked.get()


@contextmanager
def in_a_hurry(why: Optional[str]) -> Iterator[None]:
    """Say why the checks in here can't wait. What was said further out stands."""
    token = _hurry.set(_hurry.get() or why)
    try:
        yield
    finally:
        _hurry.reset(token)


def hurry_header() -> Dict[str, str]:
    """For the balancer. It goes no further than that."""
    why = _hurry.get()
    if why is None or not system_config.SPARE_CHECK_SERVER:
        return {}
    return {_HURRY_HEADER: why}


class CheckServer(NamedTuple):
    """An Ollama that has the safety models loaded, and where it is."""

    url: str
    place: str


def check_servers() -> List[CheckServer]:
    """Every one of them by itself. Empty when there is only one."""
    found = [
        CheckServer(url, f"card {card}")
        for card, url in enumerate(system_config.CARD_CHECK_SERVERS, 1)
    ]
    if system_config.SPARE_CHECK_SERVER:
        found.append(CheckServer(system_config.SPARE_CHECK_SERVER, "this server"))
    return found


def ollama_url() -> str:
    """Where a question for Ollama goes."""
    return _asked.get() or system_config.OLLAMA_PROXY_TARGET.rstrip("/")
