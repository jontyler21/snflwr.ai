"""Changing the address of an account, once somebody has shown to read mail there.

Safety alerts, consent requests and password links go to that address, so a typing
mistake would send them to a stranger. The new address gets a code
(core/mailed_code.py), and nothing changes until it is typed.

The code is stored as a hash in ``auth_tokens``. That hash covers the account and the
address too, so a code is worthless for any other.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from core.email_crypto import get_email_crypto
from core.mailed_code import as_typed, new_code
from utils.logger import get_logger

logger = get_logger(__name__)

_PREFIX = "email_change_"  # tells these rows from other 'email_verification' tokens
_GOOD_FOR = timedelta(hours=1)


def end_mailed_links(db, user_id: str) -> None:
    """End every unused link and code that was emailed to this account.

    Called when its address changes. Whoever reads the old mailbox could otherwise still
    reset the password, give consent for a child, or confirm the new address.
    """
    db.execute_write(
        "UPDATE auth_tokens SET is_valid = FALSE WHERE user_id = ? "
        "AND token_type IN ('email_verification', 'password_reset') "
        "AND is_valid = TRUE",
        (user_id,),
    )


def _hash(user_id: str, new_email: str, code: str) -> str:
    address = get_email_crypto().hash_email(new_email)
    return hashlib.sha256(
        f"{_PREFIX}:{user_id}:{address}:{as_typed(code)}".encode()
    ).hexdigest()


class EmailChangeMixin:
    """Mixed into ``AuthenticationManager``. Database errors reach the caller."""

    def start_email_change(self, user_id: str, new_email: str) -> Optional[str]:
        """The code to send to ``new_email``, or None when it can't be used here.

        Ends the code of an earlier request.
        """
        if not self.email_is_free(user_id, new_email):
            return None
        code = new_code()
        now = datetime.now(timezone.utc)
        self.db.execute_write(
            "UPDATE auth_tokens SET is_valid = FALSE "
            "WHERE user_id = ? AND token_id LIKE ? AND is_valid = TRUE",
            (user_id, f"{_PREFIX}%"),
        )
        self.db.execute_write(
            "INSERT INTO auth_tokens "
            "(token_id, user_id, token_type, token_hash, created_at, expires_at) "
            "VALUES (?, ?, 'email_verification', ?, ?, ?)",
            (
                f"{_PREFIX}{secrets.token_hex(8)}",
                user_id,
                _hash(user_id, new_email, code),
                now.isoformat(),
                (now + _GOOD_FOR).isoformat(),
            ),
        )
        return code

    def finish_email_change(self, user_id: str, new_email: str, code: str) -> bool:
        """Change the address if ``code`` is the one that was sent there."""
        rows = self.db.execute_query(
            "SELECT expires_at FROM auth_tokens WHERE token_hash = ? "
            "AND user_id = ? AND token_type = 'email_verification' "
            "AND is_valid = TRUE",
            (_hash(user_id, new_email, code), user_id),
        )
        if not rows:
            return False
        expires_at = rows[0]["expires_at"]
        if isinstance(expires_at, str):
            expires_at = datetime.fromisoformat(expires_at)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < datetime.now(timezone.utc):
            return False
        return self.update_parent_email(user_id, new_email)
