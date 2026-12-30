"""When a rented graphics card is on.

A card costs money for every hour that it runs, so a school has its provider turn it off
at night, at weekends and in the holidays. CARD_HOURS and CARD_DAYS_OFF tell the same
timetable to snflwr.ai, on the school's own clock (SNFLWR_TIMEZONE):

    CARD_HOURS=mon-thu 07:30-16:30; fri 07:30-12:00
    CARD_DAYS_OFF=2027-03-15/2027-03-19, 2027-05-31

Then nobody gets an email because the card is off at night, the administrator gets one
when it was left on (core/card_watch.py), and a child reads that the tutor is off.
Without CARD_HOURS the card is always on.

``scripts/rented_card.py`` reads both with this module before anything is installed, so
it needs nothing but Python until it is asked for the time.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import FrozenSet, List, NamedTuple, Optional, Tuple

_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_HOURS = re.compile(
    rf"({'|'.join(_DAYS)})(?:-({'|'.join(_DAYS)}))? +(\d\d:\d\d)-(\d\d:\d\d)"
)
_LIKE_HOURS = "Write the hours like this: mon-fri 07:30-16:30"
_LIKE_DAYS = "Write the days off like this: 2027-03-15/2027-03-19, 2027-05-31"

# No school is closed for longer, and a timetable without any hours has to end somewhere.
_LOOK_BACK_DAYS = 200


class Hours(NamedTuple):
    """From when to when the card is on, on these days of the week (0 is Monday)."""

    days: FrozenSet[int]
    start: time
    end: time


DaysOff = Tuple[date, date]  # the first and the last


def read_hours(text: str) -> List[Hours]:
    """What CARD_HOURS says. Raises ValueError, with an example, when it can't be read."""
    found = []
    for part in filter(None, (part.strip().lower() for part in text.split(";"))):
        match = _HOURS.fullmatch(part)
        if match is None:
            raise ValueError(f"{part!r} is no timetable. {_LIKE_HOURS}")
        first, last = _DAYS.index(match[1]), _DAYS.index(match[2] or match[1])
        days = frozenset((first + n) % 7 for n in range((last - first) % 7 + 1))
        try:
            start, end = time.fromisoformat(match[3]), time.fromisoformat(match[4])
        except ValueError:
            raise ValueError(f"{part!r} has no such time. {_LIKE_HOURS}") from None
        if start >= end:
            raise ValueError(f"{part!r} ends before it starts. {_LIKE_HOURS}")
        found.append(Hours(days, start, end))
    return found


def read_days_off(text: str) -> List[DaysOff]:
    """What CARD_DAYS_OFF says. Raises ValueError when it can't be read."""
    found = []
    for part in filter(None, (part.strip() for part in text.split(","))):
        first, _, last = part.partition("/")
        try:
            days = date.fromisoformat(first), date.fromisoformat(last or first)
        except ValueError:
            raise ValueError(f"{part!r} is no day. {_LIKE_DAYS}") from None
        if days[0] > days[1]:
            raise ValueError(f"{part!r} ends before it starts. {_LIKE_DAYS}")
        found.append(days)
    return found


def _timetable() -> Tuple[List[Hours], List[DaysOff]]:
    from config import system_config
    from utils.logger import get_logger

    try:
        return (
            read_hours(system_config.CARD_HOURS),
            read_days_off(system_config.CARD_DAYS_OFF),
        )
    except ValueError as exc:
        # A card that nobody watches is worse than an email too many.
        get_logger(__name__).warning(
            "CARD_HOURS or CARD_DAYS_OFF can't be used, so the card counts as always "
            "on: %s",
            exc,
        )
        return [], []


def _local(moment: Optional[datetime]) -> datetime:
    from core.local_day import household_timezone

    return (moment or datetime.now(timezone.utc)).astimezone(household_timezone())


def _on(local: datetime, hours: List[Hours], days_off: List[DaysOff]) -> bool:
    if any(first <= local.date() <= last for first, last in days_off):
        return False
    return any(
        local.weekday() in each.days and each.start <= local.time() < each.end
        for each in hours
    )


def is_on(moment: Optional[datetime] = None) -> bool:
    """Whether the timetable has the card on, now or at ``moment``."""
    hours, days_off = _timetable()
    return not hours or _on(_local(moment), hours, days_off)


def changed_at(moment: Optional[datetime] = None) -> Optional[datetime]:
    """When the timetable last turned the card on or off. None if it never does."""
    hours, days_off = _timetable()
    if not hours:
        return None
    local = _local(moment)
    clock_times = {each.start for each in hours} | {each.end for each in hours}
    for days_ago in range(_LOOK_BACK_DAYS):
        day = local.date() - timedelta(days=days_ago)
        for clock_time in sorted(clock_times, reverse=True):
            change = datetime.combine(day, clock_time, tzinfo=local.tzinfo)
            if change > local:
                continue
            just_before = change - timedelta(microseconds=1)
            if _on(change, hours, days_off) != _on(just_before, hours, days_off):
                return change.astimezone(timezone.utc)
    return None
