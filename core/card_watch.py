"""Tell the administrator when one of several graphics cards stops working.

The address in front of the cards passes over one that is gone or hangs, so students don't
notice it and neither does anybody else: the server only gets slower, until the last
card stops too. So one API process looks at every card's servers by themselves
(CARD_TUTOR_SERVERS and CARD_CHECK_SERVERS), and this module

* emails ADMIN_EMAIL when a card has been away for longer than a restart takes, and
  when it is back,
* reports each card for ``/health/detailed`` and ``/metrics``.

A server with one card sets neither list, and nothing here runs.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, NamedTuple, Optional

import httpx

from config import safety_config, system_config
from utils import once, shared_state
from utils.logger import get_logger

logger = get_logger(__name__)

LOOK_EVERY_S = 30.0
_ANSWER_WITHIN_S = 10.0
# For one word, also when a full class is writing.
_WRITE_WITHIN_S = 20.0

# A restart of one card's servers takes a few minutes, most of them for reading the
# tutor from the disk.
TELL_AFTER_S = 10 * 60.0

# The first start downloads the tutor, which is over 30 GB.
FIRST_START_S = 2 * 3600.0

_NAMESPACE = "cards"
_KEPT_S = 30 * 24 * 3600
# When nobody has looked for this long, nobody knows.
_STATE_KEPT_S = 300
_UP, _DOWN = "up", "down"

TUTOR = "tutor"
CHECKS = "safety models"


class CardServer(NamedTuple):
    """One of the programs that run on one card."""

    card: int
    part: str
    url: str

    @property
    def says(self) -> str:
        return "the tutor doesn't" if self.part == TUTOR else "the safety models don't"


def servers() -> List[CardServer]:
    """Every program on every card. Both lists name the cards in the same order."""
    found = [
        CardServer(card, part, url)
        for part, urls in (
            (TUTOR, system_config.CARD_TUTOR_SERVERS),
            (CHECKS, system_config.CARD_CHECK_SERVERS),
        )
        for card, url in enumerate(urls, 1)
    ]
    return sorted(found, key=lambda server: server.card)


def _now() -> float:
    return time.time()


def _alert(subject: str, description: str) -> None:
    from core.email_service import email_service

    email_service.send_operator_alert(subject=subject, description=description)


def _safety_model() -> Optional[str]:
    """The model that checks messages, when it has been found."""
    from safety.pipeline import safety_pipeline

    classifier = getattr(safety_pipeline, "_classifier", None)
    return str(classifier.model) if classifier and classifier.model else None


def _layers_on_the_card() -> Dict[str, int]:
    """The models every card's Ollama needs, and how much of each its card holds."""
    from safety.disclosure_semantic import DISCLOSURE_MODEL

    wanted = {DISCLOSURE_MODEL: safety_config.DISCLOSURE_MODEL_NUM_GPU}
    guard = _safety_model()
    if guard is not None:
        wanted[guard] = safety_config.SAFETY_MODEL_NUM_GPU
    return wanted


def _full_name(model: str) -> str:
    return model if ":" in model else f"{model}:latest"


async def _fault_of_the_checks(client: httpx.AsyncClient, url: str) -> Optional[str]:
    wanted = {
        _full_name(name): layers
        for name, layers in (await asyncio.to_thread(_layers_on_the_card)).items()
    }
    listed = (await client.get(f"{url}/api/tags")).raise_for_status().json()
    installed = {str(m.get("name", "")) for m in listed.get("models") or []}
    missing = sorted(set(wanted) - installed)
    if missing:
        return f"{', '.join(missing)} is not installed there"
    running = (await client.get(f"{url}/api/ps")).raise_for_status().json()
    for model in running.get("models") or []:
        name = str(model.get("name", ""))
        # Ollama goes on without its card. The answers are right and far too slow.
        if wanted.get(name) and not model.get("size_vram"):
            return f"{name} runs on the processor and not on the card"
    guard = _safety_model()
    if guard is None:
        return None
    from safety.pipeline.classifier import guard_options

    # With other options, Ollama would load the model again.
    question = {
        "model": guard,
        "prompt": "Hello",
        "stream": False,
        "options": guard_options(num_predict=1),
    }
    return await _fault_in_writing(client, f"{url}/api/generate", question)


async def _fault_of_the_tutor(client: httpx.AsyncClient, url: str) -> Optional[str]:
    (await client.get(f"{url}/health")).raise_for_status()
    question = {
        "model": system_config.OLLAMA_DEFAULT_MODEL,
        "messages": [{"role": "user", "content": "Hello"}],
        "max_tokens": 1,
    }
    return await _fault_in_writing(client, f"{url}/v1/chat/completions", question)


async def _fault_in_writing(
    client: httpx.AsyncClient, address: str, question: Dict[str, Any]
) -> Optional[str]:
    """Have one word written. A program whose card hangs says that it is healthy."""
    try:
        reply = await client.post(address, json=question, timeout=_WRITE_WITHIN_S)
    except httpx.ReadTimeout:
        return (
            "it takes questions and writes no answer within "
            f"{_WRITE_WITHIN_S:.0f} seconds"
        )
    reply.raise_for_status()
    return None


async def _fault(server: CardServer) -> Optional[str]:
    """What is wrong with this server, or None. Never raises."""
    url = server.url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=_ANSWER_WITHIN_S) as client:
            if server.part == CHECKS:
                return await _fault_of_the_checks(client, url)
            return await _fault_of_the_tutor(client, url)
    except httpx.HTTPStatusError as exc:
        return f"it answers with an error ({exc.response.status_code})"
    except httpx.TimeoutException:
        return f"no answer within {_ANSWER_WITHIN_S:.0f} seconds"
    except (httpx.HTTPError, ValueError) as exc:
        return f"it can't be reached ({type(exc).__name__})"


def _get(key: str) -> Optional[str]:
    return shared_state.widest_store().get(key, namespace=_NAMESPACE)


def _set(key: str, value: Any, kept_s: int = _KEPT_S) -> None:
    shared_state.widest_store().set(key, value, kept_s, namespace=_NAMESPACE)


def _forget(key: str) -> bool:
    return bool(shared_state.widest_store().delete(key, namespace=_NAMESPACE))


def _what_is_left(server: CardServer, faults: Dict[CardServer, Optional[str]]) -> str:
    same_part = [fault for other, fault in faults.items() if other.part == server.part]
    left = same_part.count(None)
    if left:
        return (
            f"{left} of {len(same_part)} cards still do this work, so students can go "
            "on. When many write at once, they wait longer."
        )
    if server.part == TUTOR:
        return "No card is left for it, so students are told that the tutor is away."
    return (
        "No card is left for them, so messages that only the models could clear are "
        "refused, and alerts about children can come late."
    )


def _record(faults: Dict[CardServer, Optional[str]]) -> None:
    """Keep what was seen for every process, and write to the administrator."""
    for server, fault in faults.items():
        since_key, told_key = f"since:{server.url}", f"told:{server.url}"
        _set(f"state:{server.url}", _DOWN if fault else _UP, _STATE_KEPT_S)
        if fault is None:
            _set(f"seen:{server.url}", "1")
            _forget(since_key)
            _forget(f"reason:{server.url}")
            if _forget(told_key):
                logger.warning("card %d: the %s works again", server.card, server.part)
                verb = "answers" if server.part == TUTOR else "answer"
                _alert(
                    f"Graphics card {server.card}: the {server.part} {verb} again",
                    "Students' messages go to this card again.",
                )
            continue
        _set(f"reason:{server.url}", fault)
        since = _get(since_key)
        if since is None:
            logger.warning("card %d, %s: %s", server.card, server.part, fault)
            _set(since_key, _now())
            continue
        patience = TELL_AFTER_S if _get(f"seen:{server.url}") else FIRST_START_S
        if _now() - float(since) < patience or _get(told_key):
            continue
        _set(told_key, "1")
        container = httpx.URL(server.url).host
        logger.error(
            "OPERATOR_ALERT card_down card=%d part=%s reason=%s",
            server.card,
            server.part,
            fault,
        )
        _alert(
            f"Graphics card {server.card}: {server.says} answer",
            f"{_what_is_left(server, faults)} What was seen: {fault}. "
            f"'nvidia-smi' lists the cards that the server still sees, and the log of "
            f"the service {container} says more.",
        )


async def look() -> None:
    """Look at every card once."""
    watched = servers()
    faults = await asyncio.gather(*(_fault(server) for server in watched))
    await asyncio.to_thread(_record, dict(zip(watched, faults)))


async def look_if_it_is_time() -> None:
    """Look, unless another process has just done it."""
    if await asyncio.to_thread(once.claim, "cards_look", LOOK_EVERY_S - 1):
        await look()


async def keep_watching() -> None:
    """Background task. Ends at once on a server with one card."""
    while servers():
        try:
            await look_if_it_is_time()
        except Exception as exc:  # noqa: BLE001 - the task must keep running
            logger.warning("Could not look at the graphics cards: %r", exc)
        await asyncio.sleep(LOOK_EVERY_S)


def status() -> List[Dict[str, Any]]:
    """What the last look saw. ``up`` is None when nobody has looked lately."""
    seen = []
    for server in servers():
        state = _get(f"state:{server.url}")
        seen.append(
            {
                "card": server.card,
                "part": server.part,
                "up": None if state is None else state == _UP,
                "reason": _get(f"reason:{server.url}") if state == _DOWN else None,
            }
        )
    return seen
