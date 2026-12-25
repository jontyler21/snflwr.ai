"""The chat page's sign-in token of an administrator, as kept in ``accounts``.

Open WebUI accepts it for up to four weeks, and whoever has it is an administrator of
the chat page. It is stored encrypted with the master key, because a dump of the
database goes into every backup, also into the copies that leave the server.
"""

from typing import Optional

from storage.encryption import ENCRYPTED_PREFIX, encryption_manager


def for_storage(token: str) -> str:
    return encryption_manager.encrypt_string(token)


def from_storage(stored: Optional[str]) -> str:
    """The token, or "" if there is none that can be read.

    Versions up to 1.4.0 stored it as it is. Such a token still works, and the next
    sign-in to the admin page replaces it.
    """
    if not stored:
        return ""
    if not stored.startswith(ENCRYPTED_PREFIX):
        return stored
    return encryption_manager.decrypt_string(stored) or ""
