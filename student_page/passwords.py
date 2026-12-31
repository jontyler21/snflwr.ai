"""Passwords, kept as Argon2id hashes only."""

import logging
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

logger = logging.getLogger(__name__)

SHORTEST, LONGEST = 8, 200

# 19 MB for each check, as OWASP advises for sign-ins. The library's own setting takes
# 64 MB, too much where a whole class signs in at once.
_hasher = PasswordHasher(time_cost=2, memory_cost=19_456, parallelism=1)

# The hash of a password that nobody has. It makes a name that doesn't exist take as long
# as one that does, so the time doesn't tell which names there are.
_NOBODYS = (
    "$argon2id$v=19$m=19456,t=2,p=1$c25mbHdyLm5vYm9keQ$"
    "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY"
)


def check_new(password: str) -> None:
    """Raise ValueError for a password that nobody may be given."""
    if not SHORTEST <= len(password) <= LONGEST:
        raise ValueError(f"a password needs {SHORTEST} to {LONGEST} characters")


def hash_of(password: str) -> str:
    return _hasher.hash(password)


def as_handed_out(typed: str) -> str:
    """How snflwr.ai would have written this password."""
    return "".join(typed.split()).lower()


def is_right(typed: str, stored: Optional[str]) -> bool:
    """Whether ``typed`` is the password. ``stored`` is None when nobody has the name.

    A tablet likes to begin a word with a capital and to put a space after it. The
    passwords that snflwr.ai hands out are small letters without spaces, so that spelling
    is tried too.
    """
    plain = as_handed_out(typed)
    right = _fits(typed, stored or _NOBODYS) or (
        plain != typed and _fits(plain, stored or _NOBODYS)
    )
    return right and stored is not None


def _fits(password: str, stored: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except InvalidHashError:
        logger.error("a stored password hash is damaged")
        return False
    except Argon2Error:
        return False
