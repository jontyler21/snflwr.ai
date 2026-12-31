"""Tell the administrator when one of several graphics cards stops working.

The address in front of the cards passes over one that is gone or hangs, so students don't
notice it and neither does anybody else: the server only gets slower, until the last
card stops too. So one API process looks at every card's servers by themselves
(CARD_TUTOR_SERVERS and CARD_CHECK_SERVERS), and this module

* emails ADMIN_EMAIL when a card has been away for longer than a restart takes, and
  when it is back,
* reports each card for ``/health/detailed`` and ``/metrics``.

A server with one card sets neither list, and nothing here runs.

A rented card (scripts/rented_card.py) stands somewhere else, and this server does the
safety checks when it is slow, off or gone. Then this module

* watches this server's own models too, which nobody would miss before the card is gone,
* takes a card that is off by its timetable (core/card_hours.py) for what it is, and
  writes when one was left on, because every hour costs money,
* writes before the keys of the line end, and when both sides have other safety models.

There can be two rented cards, where the second is only on while the first is gone. Both
count as one here.
"""

from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timezone
from typing import Any, Dict, List, NamedTuple, Optional, Union

import httpx

from config import safety_config, system_config
from core import card_hours
from utils import once, shared_state
from utils.logger import get_logger

logger = get_logger(__name__)

LOOK_EVERY_S = 30.0
_ANSWER_WITHIN_S = 10.0
# For one word, also when a full class is writing.
_WRITE_WITHIN_S = 20.0
# The same on this server's processor, which reads one message after the other.
_WRITE_WITHIN_S_HERE = 120.0

# A restart of one card's servers takes a few minutes, most of them for reading the
# tutor from the disk.
TELL_AFTER_S = 10 * 60.0

# The first start downloads the tutor, which is over 30 GB.
FIRST_START_S = 2 * 3600.0

# When a rented card is taken back, another one starts, which takes up to a quarter of
# an hour. That happens with cheap ones, and nobody has to do anything.
TELL_OF_A_RENTED_CARD_AFTER_S = 20 * 60.0
# The provider's timetable may be a little later than this one, and a new computer is on
# for longer because it downloads the models.
LEFT_ON_AFTER_S = 2 * 3600.0
_DAY_S = 24 * 3600
_KEYS_END_SOON_DAYS = 30
_GUIDE = "docs/deployment/RENTED_CARD.md"

_NAMESPACE = "cards"
_KEPT_S = 30 * 24 * 3600
# When nobody has looked for this long, nobody knows.
_STATE_KEPT_S = 300
_UP, _DOWN, _OFF = "up", "down", "off"

TUTOR = "tutor"
CHECKS = "safety models"


# The number of this server's own Ollama, which has no card.
_HERE = 0


class CardServer(NamedTuple):
    """One of the programs that run on one card."""

    card: int
    part: str
    url: str

    @property
    def says(self) -> str:
        return "the tutor doesn't" if self.part == TUTOR else "the safety models don't"

    @property
    def place(self) -> str:
        if system_config.CARD_IS_RENTED:
            return "The rented graphics card"
        return f"Graphics card {self.card}"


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
    if system_config.SPARE_CHECK_SERVER:
        found.append(CardServer(_HERE, CHECKS, system_config.SPARE_CHECK_SERVER))
    # This server's own comes last.
    return sorted(found, key=lambda server: (server.card == _HERE, server.card))


def _reported() -> List[CardServer]:
    """The same, with the rented cards as one."""
    if not system_config.CARD_IS_RENTED:
        return servers()
    return [server for server in servers() if server.card in (1, _HERE)]


def _as_one(
    faults: Dict[CardServer, Optional[str]],
) -> Dict[CardServer, Optional[str]]:
    """The faults of the rented cards as those of one, which works if any does."""
    found: Dict[CardServer, Optional[str]] = {}
    for server in _reported():
        same = [
            fault
            for other, fault in faults.items()
            if other.part == server.part
            and (other.card == _HERE) == (server.card == _HERE)
        ]
        if same:
            found[server] = None if None in same else same[0]
    return found


def _now() -> float:
    return time.time()


def _moment() -> datetime:
    return datetime.fromtimestamp(_now(), timezone.utc)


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


async def _fault_of_the_checks(
    client: httpx.AsyncClient, url: str, on_a_card: bool = True
) -> Optional[str]:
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
        if on_a_card and wanted.get(name) and not model.get("size_vram"):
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
    return await _fault_in_writing(
        client,
        f"{url}/api/generate",
        question,
        _WRITE_WITHIN_S if on_a_card else _WRITE_WITHIN_S_HERE,
    )


async def _fault_of_the_tutor(client: httpx.AsyncClient, url: str) -> Optional[str]:
    (await client.get(f"{url}/health")).raise_for_status()
    question = {
        "model": system_config.OLLAMA_DEFAULT_MODEL,
        "messages": [{"role": "user", "content": "Hello"}],
        "max_tokens": 1,
    }
    return await _fault_in_writing(client, f"{url}/v1/chat/completions", question)


async def _fault_in_writing(
    client: httpx.AsyncClient,
    address: str,
    question: Dict[str, Any],
    within_s: float = _WRITE_WITHIN_S,
) -> Optional[str]:
    """Have one word written. A program whose card hangs says that it is healthy."""
    try:
        reply = await client.post(address, json=question, timeout=within_s)
    except httpx.ReadTimeout:
        return f"it takes questions and writes no answer within {within_s:.0f} seconds"
    reply.raise_for_status()
    return None


async def _fault(server: CardServer) -> Optional[str]:
    """What is wrong with this server, or None. Never raises."""
    url = server.url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=_ANSWER_WITHIN_S) as client:
            if server.part == CHECKS:
                return await _fault_of_the_checks(client, url, server.card != _HERE)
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


def _without_the_rented_card(
    server: CardServer, faults: Dict[CardServer, Optional[str]]
) -> str:
    if server.part == TUTOR:
        return (
            "Until it is back, students are told that the tutor is away. What they "
            "write is still checked."
        )
    others = [fault for other, fault in faults.items() if other.part == CHECKS]
    if None not in others:
        return (
            "Neither the rented card nor this server does the safety checks, so "
            "messages that only the models could clear are refused, and alerts about "
            "children can come late."
        )
    if server.card == _HERE:
        return (
            "The rented card does the safety checks. But when it is off or gone, nobody "
            "will."
        )
    return (
        "This server does the safety checks until it is back. When many write at once, "
        "that takes longer."
    )


def _what_is_left(server: CardServer, faults: Dict[CardServer, Optional[str]]) -> str:
    if system_config.CARD_IS_RENTED:
        return _without_the_rented_card(server, faults)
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


def _patience(server: CardServer) -> float:
    """How long something may be away before anybody hears of it."""
    if not _get(f"seen:{server.url}"):
        return FIRST_START_S
    if system_config.CARD_IS_RENTED and server.card != _HERE:
        return TELL_OF_A_RENTED_CARD_AFTER_S
    return TELL_AFTER_S


def _subject(server: CardServer, answers: bool) -> str:
    if server.card == _HERE:
        verb = "answer again" if answers else "don't answer"
        return f"This server's own safety models {verb}"
    if answers:
        verb = "answers" if server.part == TUTOR else "answer"
        return f"{server.place}: the {server.part} {verb} again"
    return f"{server.place}: {server.says} answer"


def _where_to_look(server: CardServer) -> str:
    if server.card == _HERE:
        return "The log of the service ollama says more."
    if system_config.CARD_IS_RENTED:
        return (
            "Look in the provider's portal whether the rented computer runs. "
            f"{_GUIDE} says what else to look at."
        )
    return (
        f"'nvidia-smi' lists the cards that the server still sees, and the log of the "
        f"service {httpx.URL(server.url).host} says more."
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
                _alert(
                    _subject(server, answers=True),
                    (
                        "Students' messages go there again."
                        if server.card != _HERE
                        else "It can do the safety checks again."
                    ),
                )
            continue
        _set(f"reason:{server.url}", fault)
        since = _get(since_key)
        if since is None:
            logger.warning("card %d, %s: %s", server.card, server.part, fault)
            _set(since_key, _now())
            continue
        if _now() - float(since) < _patience(server) or _get(told_key):
            continue
        _set(told_key, "1")
        logger.error(
            "OPERATOR_ALERT card_down card=%d part=%s reason=%s",
            server.card,
            server.part,
            fault,
        )
        _alert(
            _subject(server, answers=False),
            f"{_what_is_left(server, faults)} What was seen: {fault}. "
            f"{_where_to_look(server)}",
        )


def _off_by_the_timetable() -> None:
    """Nothing is missing. An outage before the end of the day doesn't go on, either."""
    for server in _reported():
        if server.card != _HERE:
            _set(f"state:{server.url}", _OFF, _STATE_KEPT_S)
            _forget(f"since:{server.url}")
            _forget(f"reason:{server.url}")


async def _is_any_card_on() -> bool:
    """Whether a gateway answers. It does, also when the models behind it don't."""

    async def answers(url: str) -> bool:
        try:
            async with httpx.AsyncClient(timeout=_ANSWER_WITHIN_S) as client:
                return (await client.get(f"{url.rstrip('/')}/on")).is_success
        except httpx.HTTPError:
            return False

    cards = system_config.CARD_CHECK_SERVERS
    return any(await asyncio.gather(*map(answers, cards)))


def _tell_that_it_was_left_on() -> None:
    off_since = card_hours.changed_at(_moment())
    if off_since is None or _now() - off_since.timestamp() < LEFT_ON_AFTER_S:
        return
    if _get("told:left_on"):
        return
    _set("told:left_on", "1", _DAY_S)
    logger.error("OPERATOR_ALERT card_left_on since=%s", off_since.isoformat())
    _alert(
        "The rented graphics card is still on",
        "By its timetable it should be off by now, and every hour costs money. Open the "
        "rented computers in the Azure portal and press Stop. They are only free of "
        f"charge when Azure shows 'Stopped (deallocated)'. {_GUIDE} says why this can "
        "happen.",
    )


async def _models_of(url: str) -> Dict[str, str]:
    """Which safety models are there, by name, and exactly which each is."""
    async with httpx.AsyncClient(timeout=_ANSWER_WITHIN_S) as client:
        listed = (await client.get(f"{url.rstrip('/')}/api/tags")).raise_for_status()
    wanted = {_full_name(name) for name in await asyncio.to_thread(_layers_on_the_card)}
    return {
        str(model.get("name", "")): str(model.get("digest", ""))
        for model in listed.json().get("models") or []
        if model.get("name") in wanted
    }


async def _tell_of_other_models(works: List[CardServer]) -> None:
    """A name can mean a newer model at one side, which judges messages differently."""
    checks = [server for server in works if server.part == CHECKS]
    here = [server for server in checks if server.card == _HERE]
    if not here or len(checks) == 1:
        return
    try:
        own = await _models_of(here[0].url)
        others = [await _models_of(s.url) for s in checks if s.card != _HERE]
    except (httpx.HTTPError, ValueError):
        return  # the next look tells whether it is gone
    different = sorted(
        {name for at in others for name in at if at[name] != own.get(name)}
    )
    told = await asyncio.to_thread(_get, "told:other_models")
    if told or not different:
        return
    await asyncio.to_thread(_set, "told:other_models", "1", 7 * _DAY_S)
    await asyncio.to_thread(
        _alert,
        "The rented graphics card has other safety models",
        f"This server and the card have different versions of {', '.join(different)}, "
        "so the same message can be judged differently. Download them again on both "
        f"sides, as in {_GUIDE}.",
    )


def _tell_before_the_keys_end() -> None:
    try:
        last_day = date.fromisoformat(system_config.CARD_KEYS_END)
    except ValueError:
        return
    if (last_day - _moment().date()).days > _KEYS_END_SOON_DAYS:
        return
    if _get("told:keys_end"):
        return
    _set("told:keys_end", "1", 7 * _DAY_S)
    _alert(
        f"The keys of the rented graphics card end on {last_day}",
        "After that day, this server and the card don't trust each other any more, and "
        "the tutor is away. Make new ones by running the script for the rented card "
        f"again with --new-keys, as in {_GUIDE}.",
    )


async def look() -> None:
    """Look at every card once."""
    watched = servers()
    rented = system_config.CARD_IS_RENTED
    off = rented and not card_hours.is_on(_moment())
    if off:
        watched = [server for server in watched if server.card == _HERE]
    faults = dict(
        zip(watched, await asyncio.gather(*(_fault(server) for server in watched)))
    )
    await asyncio.to_thread(_record, _as_one(faults) if rented else faults)
    if not rented:
        return
    if off:
        await asyncio.to_thread(_off_by_the_timetable)
        if await _is_any_card_on():
            await asyncio.to_thread(_tell_that_it_was_left_on)
    await _tell_of_other_models([s for s, fault in faults.items() if fault is None])
    await asyncio.to_thread(_tell_before_the_keys_end)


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
    for server in _reported():
        state = _get(f"state:{server.url}")
        reason: Optional[str] = None
        if state == _DOWN:
            reason = _get(f"reason:{server.url}")
        elif state == _OFF:
            reason = "off by its timetable"
        card: Union[int, str] = server.card if server.card != _HERE else "school"
        seen.append(
            {
                "card": card,
                "part": server.part,
                "up": None if state in (None, _OFF) else state == _UP,
                "reason": reason,
            }
        )
    return seen
