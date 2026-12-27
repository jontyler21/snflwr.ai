"""The clock of the family or school this install serves: when "today" starts there, and
how an email says when something happened.

A daily limit has to turn over at the household's midnight. Timestamps are stored
in UTC, and containers run in UTC, so counting by the UTC date gave a child in New
York a fresh allowance at 7 PM in winter.

SNFLWR_TIMEZONE names the zone (an IANA name such as America/New_York). Without
it, the clock of the machine running the server decides, which is right for an
install that runs directly on the family's computer.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from config import system_config
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

_warned: set = set()


def household_timezone() -> Optional[ZoneInfo]:
    """The configured zone, or None to use this machine's own."""
    name = (system_config.HOUSEHOLD_TIMEZONE or "").strip()
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (KeyError, OSError, ValueError):  # unknown name, bad path, bad name
        pass
    if name not in _warned:
        _warned.add(name)
        logger.warning(
            "SNFLWR_TIMEZONE=%r is not a time zone this machine knows. Daily limits "
            "will follow this machine's clock instead.",
            sanitize_log_value(name),
        )
    return None


def day_start(now: Optional[datetime] = None) -> datetime:
    """The most recent local midnight, as an aware UTC datetime."""
    now = now or datetime.now(timezone.utc)
    zone = household_timezone()
    local = now.astimezone(zone)  # None means this machine's zone
    # Built from the date, not by subtracting hours, so a day with a clock change
    # still starts at its own midnight.
    midnight = datetime(local.year, local.month, local.day, tzinfo=zone)
    return midnight.astimezone(timezone.utc)


def say_when(moment: datetime) -> str:
    """A moment as a person there reads it off their clock: "2026-12-27 05:41 CST"."""
    return moment.astimezone(household_timezone()).strftime("%Y-%m-%d %H:%M %Z")
