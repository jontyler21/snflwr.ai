# storage/key_backup.py
"""
Backup and recovery of the master encryption key.

Names, birthdates, emails, chats and incident text are encrypted with a master key
that lives outside the database, so a database backup alone cannot be read on a new
server. The key is therefore backed up too, but only locked with
MASTER_KEY_PASSPHRASE: whoever holds the backups still cannot read them without a
passphrase that is never stored with them.

A locked copy is byte for byte the passphrase-wrapped key file that
EncryptionManager already reads, so it can be put back as the key file as it is.
"""

import base64
import os
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet

from config import system_config
from storage.encryption import (
    _WRAPPED_KEY_MAGIC,
    MASTER_KEY_FILE_ENV,
    EncryptionManager,
    _derive_kek_from_passphrase,
)
from utils.logger import get_logger

logger = get_logger(__name__)

# The copy leaves the server, so the passphrase is all that protects it there.
MIN_PASSPHRASE_LENGTH = 16
# How .env.production.example marks values that must be replaced.
_EXAMPLE_PREFIX = "CHANGE-THIS"

# Columns the application always encrypts, used to tell the right key from a wrong one.
_ENCRYPTED_COLUMNS = (
    ("accounts", "encrypted_email"),
    ("child_profiles", "encrypted_name"),
)
_SAMPLE_ROWS = 20


class KeyBackupError(Exception):
    """The master key could not be backed up or put back. Safe to show an operator."""


def _passphrase() -> str:
    passphrase = os.getenv("MASTER_KEY_PASSPHRASE", "")
    if not passphrase:
        raise KeyBackupError(
            "MASTER_KEY_PASSPHRASE is not set, so the encryption key is not in this "
            "backup and its encrypted data cannot be read on another server"
        )
    if passphrase.upper().startswith(_EXAMPLE_PREFIX):
        raise KeyBackupError(
            "MASTER_KEY_PASSPHRASE still has the example value, which is public. "
            "Generate one: python -c 'import secrets; print(secrets.token_urlsafe(32))'"
        )
    if len(passphrase) < MIN_PASSPHRASE_LENGTH:
        raise KeyBackupError(
            f"MASTER_KEY_PASSPHRASE is shorter than {MIN_PASSPHRASE_LENGTH} "
            "characters, which is too weak for a copy that leaves this server"
        )
    return passphrase


def _open_with_app(payload: bytes) -> str:
    """Open a locked key the way the application will, and return the key."""
    if not payload.startswith(_WRAPPED_KEY_MAGIC):
        raise KeyBackupError("this file is not a passphrase-locked encryption key")
    with tempfile.TemporaryDirectory(prefix="snflwr_key_") as tmp_dir:
        key_file = Path(tmp_dir) / ".encryption_key"
        _write_private(key_file, payload)
        try:
            return EncryptionManager(key_dir=Path(tmp_dir))._get_master_key()
        except (OSError, ValueError, RuntimeError) as exc:
            raise KeyBackupError(f"the locked key does not open: {exc}") from exc


def _write_private(path: Path, payload: bytes) -> None:
    """Write a new file that only its owner can read, from the first byte on."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())


def key_opens_data(manager: EncryptionManager) -> Optional[bool]:
    """Whether this key decrypts what is in the database. None if nothing is there.

    A process with its own data directory creates its own key, so having a key does
    not mean having the right one.
    """
    from storage.database import db_manager

    found = False
    for table, column in _ENCRYPTED_COLUMNS:
        rows = db_manager.execute_query(
            f"SELECT {column} AS value FROM {table} "  # nosec B608 - constants above
            f"WHERE {column} IS NOT NULL AND {column} <> '' LIMIT {_SAMPLE_ROWS}",
            (),
        )
        for row in rows:
            found = True
            if manager.decrypt_string(row["value"]) is not None:
                return True
    return False if found else None


def write_locked_key(destination: Path) -> None:
    """Write a passphrase-locked copy of the current master key to `destination`.

    The key in use is only read. The copy gets its final name after it has been
    opened again with the passphrase and gave back the same key.

    Raises:
        KeyBackupError: if no usable copy could be made; no file is left behind.
    """
    passphrase = _passphrase()
    try:
        manager = EncryptionManager()
    except (OSError, ValueError, RuntimeError) as exc:
        raise KeyBackupError(f"the encryption key cannot be loaded: {exc}") from exc
    if key_opens_data(manager) is False:
        raise KeyBackupError(
            f"the key in {manager.key_file} does not open the data in this database. "
            "The backup process must use the same key file as the API"
        )

    master_key = manager._get_master_key()
    salt = secrets.token_bytes(16)
    token = Fernet(_derive_kek_from_passphrase(passphrase, salt)).encrypt(
        master_key.encode("ascii")
    )
    payload = _WRAPPED_KEY_MAGIC + base64.b64encode(salt) + b":" + token

    partial = destination.with_name(f".{destination.name}.partial")
    try:
        _write_private(partial, payload)
        if _open_with_app(partial.read_bytes()) != master_key:
            raise KeyBackupError("the locked copy opened to a different key")
        partial.replace(destination)
    except OSError as exc:
        raise KeyBackupError(f"the locked key could not be written: {exc}") from exc
    finally:
        partial.unlink(missing_ok=True)


def restore_locked_key(source: Path) -> str:
    """Put a locked key back as this installation's key file. Returns what was done.

    A different key that is already there is moved aside, never deleted.

    Raises:
        KeyBackupError: if the copy does not open; the current key is untouched.
    """
    if os.getenv(MASTER_KEY_FILE_ENV, "").strip():
        raise KeyBackupError(
            f"{MASTER_KEY_FILE_ENV} is set, so this installation does not manage its "
            f"own key file. Put {source.name} where that setting points instead"
        )
    if not os.getenv("MASTER_KEY_PASSPHRASE"):
        raise KeyBackupError(
            "MASTER_KEY_PASSPHRASE is not set. Use the one from when the backup was made"
        )
    payload = source.read_bytes()
    master_key = _open_with_app(payload)

    target = Path(system_config.APP_DATA_DIR) / ".encryption_key"
    aside = None
    if target.exists():
        try:
            if EncryptionManager()._get_master_key() == master_key:
                return f"{target} already holds this key"
        except (OSError, ValueError, RuntimeError) as exc:
            logger.warning(f"The current key file cannot be opened: {exc}")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        aside = target.with_name(f"{target.name}.replaced-{stamp}")

    incoming = target.with_name(f"{target.name}.incoming")
    incoming.unlink(missing_ok=True)
    try:
        _write_private(incoming, payload)
        if aside is not None:
            _write_private(aside, target.read_bytes())
        incoming.replace(target)
    finally:
        incoming.unlink(missing_ok=True)

    if aside is not None:
        return f"key restored to {target}; the key that was there is now {aside.name}"
    return f"key restored to {target}"
