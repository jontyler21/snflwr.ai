"""Which Ollama answers for the safety models, on a server with several graphics cards.

With one card there is one Ollama, and none of this does anything. With several, each
card has an Ollama of its own behind one address that spreads the messages
(scripts/several_cards.py sets it up). Children's messages use that address. Work on
one particular card, such as loading its models, names its server for a while:

    with asking("http://ollama-2:11434"):
        ...

Everything that is awaited or started inside asks that server.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, List, NamedTuple, Optional

from config import system_config

_asked: ContextVar[Optional[str]] = ContextVar("asked_ollama_server", default=None)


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
