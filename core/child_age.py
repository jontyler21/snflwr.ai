"""Raise a child's age as time passes, and never too early.

The tutor's words, some safety rules and the consent rules for children under 13
follow ``child_profiles.age``. A parent enters that age once, as a number. Asking for
the birthday would make it exact, but would also collect one more fact about a child.
It isn't needed: a child who is 8 today is 9 at the latest in one year. So the age
goes up a whole year after it was entered. That is up to a year late and never early,
and a parent who corrects it on the birthday makes it exact.

``age_counted`` and ``age_counted_since`` hold the age that the count started from,
and the day. If ``age`` is another number, somebody has changed it since, and the
count starts again from today. So nothing that writes an age has to know about this.

Schools that import families give a date of birth. It is used as long as it agrees
with the age that the count started from. If it doesn't, a person has corrected the
age by hand, and that counts.

A child who has no parent's consent never becomes 13 here. That would open the tutor
only because time passed.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, NamedTuple, Optional

from core.age_verification import COPPA_AGE_THRESHOLD, calculate_age_from_birthdate
from core.profile_manager import field_crypto
from core.profile_manager.field_crypto import col
from utils.cache import forget_child_profile
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

OLDEST = 18  # valid_age in storage/schema.py
_ONE_DAY = timedelta(days=1)


class _Count(NamedTuple):
    """This child had this age on this day."""

    age: int
    since: date


def raise_ages(db: Any, today: date) -> int:
    """Raise every age that is certain to be too low. Returns how many went up."""
    rows = db.execute_query(
        "SELECT profile_id, age, age_counted, age_counted_since, created_at, "
        "birthdate, encrypted_birthdate, coppa_verified FROM child_profiles"
    )
    raised = 0
    for row in rows or []:
        count = _start(row, today)
        new = _next(row, count, today)
        if (new.age, new.since) == (row["age_counted"], _day(row["age_counted_since"])):
            continue
        # Only if nobody changed the age in the meantime.
        changed = db.execute_write(
            "UPDATE child_profiles SET age = ?, age_counted = ?, "
            "age_counted_since = ? WHERE profile_id = ? AND age = ?",
            (
                new.age,
                new.age,
                new.since.isoformat(),
                row["profile_id"],
                row["age"],
            ),
        )
        if changed and new.age > row["age"]:
            forget_child_profile(row["profile_id"])
            raised += 1
    return raised


def _start(row: Any, today: date) -> _Count:
    """What the count goes on from."""
    counted, since = row["age_counted"], _day(row["age_counted_since"])
    if since is not None and counted == row["age"]:
        return _Count(counted, since)
    created = _day(row["created_at"])
    if counted is None and created is not None:
        # The first run. An imported age that is still the one from that day was
        # never corrected, so the birthday can be trusted from then on.
        imported = _Count(row["age"], created)
        if _birthday_agrees(row, imported):
            return imported
    return _Count(row["age"], today)


def _next(row: Any, count: _Count, today: date) -> _Count:
    """The age that the child certainly has by now, and a day on which they had it."""
    oldest = OLDEST
    if count.age < COPPA_AGE_THRESHOLD and not row["coppa_verified"]:
        oldest = COPPA_AGE_THRESHOLD - 1

    if _birthday_agrees(row, count):
        # The server's day can be ahead of the family's, so a birthday counts from
        # the day after.
        yesterday = today - _ONE_DAY
        age = min(_age_on(row, yesterday) or 0, oldest)
        return _Count(age, yesterday) if age > count.age else count

    while count.age < oldest and today > _a_year_after(count.since):
        count = _Count(count.age + 1, _a_year_after(count.since))
    return count


def _birthday_agrees(row: Any, count: _Count) -> bool:
    return _age_on(row, count.since) == count.age


def _age_on(row: Any, day: date) -> Optional[int]:
    birthdate = field_crypto.decrypt_birthdate(
        col(row, "encrypted_birthdate"), col(row, "birthdate")
    )
    if not birthdate:
        return None
    try:
        return calculate_age_from_birthdate(birthdate, day)
    except ValueError:
        logger.warning(
            "The date of birth of profile %s can't be read; its age goes up by years",
            sanitize_log_value(row["profile_id"]),
        )
        return None


def _a_year_after(day: date) -> date:
    try:
        return day.replace(year=day.year + 1)
    except ValueError:  # 29 February
        return date(day.year + 1, 3, 1)


def _day(value: Any) -> Optional[date]:
    """The day of a stored date or time."""
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None
