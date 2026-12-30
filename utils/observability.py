"""How a child is named in the server's log: by an age group and a one-way code.

Nothing about a child's turn is sent to another program. Up to 1.6.1 a school could turn
on a store for usage records of each child; it kept them past the deletion schedule.
"""

import hashlib
import hmac
from typing import Any, Optional

from config import system_config


def age_band(age: Any) -> str:
    """Bucket an exact age into a coarse band (privacy-preserving)."""
    if not isinstance(age, int):
        return "unknown"
    if age < 13:
        return "<13"
    if age < 18:
        return "13-17"
    return "18+"


def hash_profile(profile_id: Optional[str]) -> str:
    """One-way HMAC-SHA256 of an id. The same id always gives the same code here."""
    if not profile_id:
        return "anon"
    key = system_config.JWT_SECRET_KEY.encode()
    return hmac.new(key, str(profile_id).encode(), hashlib.sha256).hexdigest()[:32]
