#!/usr/bin/env python3
"""Move the encrypted home database to a new key.

For installs without Docker, whose settings are in ``.env``. Stop snflwr.ai first:

    python scripts/database/rotate_encryption_key.py

1. A copy of the database gets the new key, and is compared with the original.
2. The settings file and the database are then exchanged for the new ones.

The old ones stay beside them, with the ending ``.old-key``. Nothing is changed before the
copy is known to be good. If the computer stops in the middle of step 2, run this again: it
finishes what was begun.
"""

import argparse
import os
import re
import secrets
import shutil
import sys
from pathlib import Path
from typing import Dict, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from config import system_config
from storage.db_adapters import DB_ERRORS, SQLCIPHER_AVAILABLE
from storage.encrypted_db_adapter import EncryptedSQLiteAdapter

NEW = ".new-key"
OLD = ".old-key"
_KEY_LINE = re.compile(r"^(?P<name>DB_ENCRYPTION_KEY=)(?P<key>.*)$", re.MULTILINE)


class RotationError(Exception):
    """The key was not changed. The text says why, for the person at the screen."""


def _beside(path: Path, ending: str) -> Path:
    return path.with_name(path.name + ending)


def _default_env_file() -> Path:
    """The file that config.py reads first."""
    production = PROJECT_ROOT / ".env.production"
    return production if production.exists() else PROJECT_ROOT / ".env"


def _key_in(env_file: Path) -> str:
    try:
        found = list(_KEY_LINE.finditer(env_file.read_text(encoding="utf-8")))
    except OSError as e:
        raise RotationError(f"Can't read {env_file}: {e.strerror}.") from e
    if len(found) != 1:
        raise RotationError(
            f"{env_file} has {len(found)} lines that start with DB_ENCRYPTION_KEY=, and "
            "there must be exactly one. If the key is in another file, name that file "
            "with --env-file."
        )
    key = found[0]["key"].strip()
    if len(key) > 1 and key[0] == key[-1] and key[0] in "\"'":
        key = key[1:-1]
    return key


def _write_private(path: Path, text: str) -> None:
    """Write a file that only its owner can read, and wait until it is on the disk."""
    unfinished = _beside(path, ".unfinished")
    unfinished.unlink(missing_ok=True)
    fd = os.open(unfinished, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(unfinished, path)


def _open(database: Path, key: str) -> EncryptedSQLiteAdapter:
    adapter = EncryptedSQLiteAdapter(
        db_path=database,
        encryption_key=key,
        timeout=5.0,
        kdf_iter=system_config.DB_KDF_ITERATIONS,
        require_encryption=True,
    )
    adapter.connect()
    return adapter


def _opens(database: Path, key: str) -> bool:
    try:
        _open(database, key).close()
    except ValueError:
        return False
    return True


def _one_file(adapter: EncryptedSQLiteAdapter) -> None:
    """Move everything from the write-ahead log into the database file itself."""
    in_use = RotationError("The database is in use. Stop snflwr.ai and try again.")
    try:
        mode = adapter.connection.execute("PRAGMA journal_mode = DELETE").fetchone()[0]
    except DB_ERRORS as e:
        raise (in_use if "locked" in str(e) else e) from e
    if mode != "delete":
        raise in_use


def _row_counts(adapter: EncryptedSQLiteAdapter) -> Dict[str, int]:
    tables = adapter.connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    ).fetchall()
    return {
        name: adapter.connection.execute(
            'SELECT COUNT(*) FROM "{}"'.format(name.replace('"', '""'))
        ).fetchone()[0]
        for (name,) in tables
    }


def _damage(adapter: EncryptedSQLiteAdapter) -> Optional[str]:
    """What SQLCipher and SQLite find wrong with a database, or None."""
    wrong = adapter.connection.execute("PRAGMA cipher_integrity_check").fetchall()
    if wrong:
        return str(wrong[0][0])
    result = adapter.connection.execute("PRAGMA integrity_check").fetchone()[0]
    return None if result == "ok" else str(result)


def _copy_with_new_key(database: Path, old_key: str, new_key: str) -> Path:
    copy = _beside(database, NEW)
    copy.unlink(missing_ok=True)

    original = _open(database, old_key)
    try:
        _one_file(original)
        # Nobody else can write until the copy is made.
        original.connection.execute("BEGIN EXCLUSIVE")
        damage = _damage(original)
        if damage:
            raise RotationError(f"The database is damaged ({damage}).")
        rows = _row_counts(original)
        shutil.copy2(database, copy)
        original.connection.rollback()
    finally:
        original.close()

    try:
        changed = _open(copy, old_key)
        try:
            _one_file(changed)
            # As a quoted string, the way the adapter sends the key.
            changed.connection.execute(
                "PRAGMA rekey = '{}'".format(new_key.replace("'", "''"))
            )
        finally:
            changed.close()

        renewed = _open(copy, new_key)
        try:
            _one_file(renewed)
            damage = _damage(renewed)
            if damage or _row_counts(renewed) != rows:
                raise RotationError("The copy isn't the same as the original.")
        finally:
            renewed.close()
        with open(copy, "rb+") as f:
            os.fsync(f.fileno())
    except BaseException:
        copy.unlink(missing_ok=True)
        raise
    return copy


def _exchange(database: Path, env_file: Path) -> None:
    """Put the new files in place of the old ones, the settings file last.

    ``.env.new-key`` exists until everything is done. It says that this was begun.
    """
    copy, new_env = _beside(database, NEW), _beside(env_file, NEW)
    if copy.exists():
        if database.exists():
            os.replace(database, _beside(database, OLD))
        os.replace(copy, database)
    _write_private(_beside(env_file, OLD), env_file.read_text(encoding="utf-8"))
    shutil.copymode(env_file, new_env)
    os.replace(new_env, env_file)


def _finish_what_was_begun(database: Path, env_file: Path) -> bool:
    """Finish an exchange that was interrupted. Returns whether there was one."""
    new_env, copy = _beside(env_file, NEW), _beside(database, NEW)
    if not new_env.exists():
        return False
    new_key = _key_in(new_env)
    ready = copy if copy.exists() else database
    if not ready.exists() or not _opens(ready, new_key):
        raise RotationError(
            f"An earlier try left {new_env}, and its key doesn't open {ready}. Nothing "
            "was changed now. Keep both files and ask for help."
        )
    _exchange(database, env_file)
    return True


def rotate(database: Path, env_file: Path) -> None:
    """Give ``database`` a new random key and write it into ``env_file``."""
    if not SQLCIPHER_AVAILABLE:
        raise RotationError("SQLCipher is not installed, so nothing is encrypted here.")
    if _finish_what_was_begun(database, env_file):
        return
    if not database.exists():
        raise RotationError(f"There is no database at {database}.")

    for path in (database, env_file):
        if _beside(path, OLD).exists():
            raise RotationError(
                f"{_beside(path, OLD)} is left from an earlier change. Move it to a safe "
                "place, or delete it if snflwr.ai works, and try again."
            )
    old_key = _key_in(env_file)
    in_environment = os.environ.get("DB_ENCRYPTION_KEY")
    if in_environment and in_environment != old_key:
        raise RotationError(
            f"DB_ENCRYPTION_KEY is also set outside of {env_file}, with another value, and "
            "that one counts. Remove it there first."
        )
    if not _opens(database, old_key):
        raise RotationError(f"The key in {env_file} doesn't open {database}.")

    new_key = secrets.token_urlsafe(32)
    _copy_with_new_key(database, old_key, new_key)
    _write_private(
        _beside(env_file, NEW),
        _KEY_LINE.sub(
            lambda line: line["name"] + new_key, env_file.read_text(encoding="utf-8")
        ),
    )
    _exchange(database, env_file)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Move the encrypted home database to a new key."
    )
    parser.add_argument("--database", type=Path, default=Path(system_config.DB_PATH))
    parser.add_argument("--env-file", type=Path, default=_default_env_file())
    parser.add_argument(
        "--yes", action="store_true", help="don't ask whether snflwr.ai is stopped"
    )
    args = parser.parse_args()

    if not args.yes:
        print(
            f"This gives {args.database} a new key and writes it into {args.env_file}."
        )
        if input("Is snflwr.ai stopped? (y/n): ").strip().lower() != "y":
            print("Stop it first. Nothing was changed.")
            return 1
    try:
        rotate(args.database, args.env_file)
    except (RotationError, OSError, *DB_ERRORS) as e:
        print(f"\nThe key was not changed. {e}", file=sys.stderr)
        if _beside(args.env_file, NEW).exists():
            print("Run this again to finish it.", file=sys.stderr)
        return 1

    print(
        f"""
The database has a new key.

1. Copy {args.env_file} to a safe place now. Without its key nobody can open the data.
2. Start snflwr.ai and look at a child's chats.
3. When all is well, make a new backup. Then delete the files that open with the old key:
     {_beside(args.database, OLD)}
     {_beside(args.env_file, OLD)}
   Older backups also need the old key. Delete them too if somebody else may know it."""
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
