"""Keeps Open WebUI's SQLite database, which holds every child's chats, encrypted.

Open WebUI has a ``sqlite+sqlcipher`` setting, but 0.11 stops at startup with it:
all its queries go through an async driver that only accepts plain SQLite. So
this module sits one level lower. In the image built from
``docker/open-webui/Dockerfile`` it takes the place of Python's ``sqlite3``
module, with SQLCipher (AES-256) underneath, and gives the key to every
connection that opens the chat database. Open WebUI's own code is unchanged.

``snflwr_chat_db.pth`` installs it in every Python process in the container, so
the scripts that ``deploy.sh`` and ``guarded_upgrade.sh`` run there with
``docker exec`` can read the database too.

Commands:

    run COMMAND...   make the database match the settings, then become COMMAND
    status           print "encrypted", "plain" or "missing"

``run`` is the container's entrypoint. It converts a database that is still
plain, and turns an encrypted one back into a plain one when encryption is
switched off, which an older release needs. A conversion writes a new file,
compares every row with the original, and only then replaces the original in one
step. If anything goes wrong the original is still there, untouched. A failed
encryption leaves Open WebUI running on the plain database, as it did before,
and is tried again at the next start.

Settings:

    CHAT_DB_ENCRYPTION_KEY       64 hexadecimal digits, written by deploy.sh
    CHAT_DB_ENCRYPTION_ENABLED   "false" switches encryption off
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3 as _stdlib_sqlite3
import sys
from typing import Any, Optional
from urllib.parse import unquote, urlparse

import sqlcipher3
from sqlcipher3 import dbapi2 as _cipher

DATA_DIR = os.getenv("DATA_DIR", "/app/backend/data")
CHAT_DB = os.path.join(DATA_DIR, "webui.db")

_PLAIN_HEADER = b"SQLite format 3\x00"
_KEY_RE = re.compile(r"[0-9a-fA-F]{64}")
_SIDECARS = ("-wal", "-shm", "-journal")
_open = _cipher.connect


class ChatDatabaseError(Exception):
    """A problem to show to the person who runs the server. Never holds the key."""


def _log(message: str) -> None:
    print(f"[chat-db] {message}", file=sys.stderr, flush=True)


# --- settings and state ------------------------------------------------------


def enabled() -> bool:
    return os.getenv("CHAT_DB_ENCRYPTION_ENABLED", "true").strip().lower() != "false"


def key() -> Optional[str]:
    """The key, or None if there is none. A malformed one is an error."""
    value = os.getenv("CHAT_DB_ENCRYPTION_KEY", "").strip()
    if not value:
        return None
    if not _KEY_RE.fullmatch(value):
        raise ChatDatabaseError(
            "CHAT_DB_ENCRYPTION_KEY must be 64 hexadecimal digits. Restore it from "
            "your copy of .env.home."
        )
    return value.lower()


def state(path: str) -> str:
    """ "encrypted", "plain" or "missing" (also for an empty file)."""
    try:
        with open(path, "rb") as handle:
            header = handle.read(len(_PLAIN_HEADER))
    except FileNotFoundError:
        return "missing"
    if not header:
        return "missing"
    return "plain" if header == _PLAIN_HEADER else "encrypted"


# --- the sqlite3 replacement -------------------------------------------------


def _file_of(database: Any, uri: bool) -> Optional[str]:
    """The file a connect() call opens, or None for an in-memory database."""
    name = os.fsdecode(database)
    if uri and name.startswith("file:"):
        parsed = urlparse(name)
        if "mode=memory" in parsed.query:
            return None
        name = unquote(parsed.path)
    if not name or name == ":memory:":
        return None
    return os.path.abspath(name)


def _needs_key(path: str) -> bool:
    current = state(path)
    if current != "missing":
        return current == "encrypted"
    chat_db = os.path.abspath(CHAT_DB)
    if path == chat_db:
        return enabled()
    # A new copy of the chat database, such as the one made before an upgrade,
    # is kept the way the original is.
    return (
        os.path.basename(path).startswith(os.path.basename(chat_db))
        and state(chat_db) == "encrypted"
    )


def _use_key(connection: Any, secret: str) -> None:
    # Given as raw bytes, so SQLCipher does not derive it again (a quarter of a
    # million hash rounds) for each of the many connections Open WebUI opens.
    connection.execute(f"PRAGMA key = \"x'{secret}'\"")


def connect(database: Any, *args: Any, **kwargs: Any) -> Any:
    """sqlite3.connect(), giving the key to a connection that needs it."""
    path = _file_of(database, bool(kwargs.get("uri", False)))
    needs_key = path is not None and _needs_key(path)
    secret = key() if needs_key else None
    if needs_key and secret is None:
        raise _cipher.OperationalError(
            "the chat database is encrypted and CHAT_DB_ENCRYPTION_KEY is not set"
        )
    connection = _open(database, *args, **kwargs)
    if secret is not None:
        try:
            _use_key(connection, secret)
        except Exception:
            connection.close()
            raise
    return connection


def install() -> None:
    """Make ``import sqlite3`` give this version, in this process."""
    for name in dir(_stdlib_sqlite3):
        # Constants the SQLCipher build does not name, such as SQLITE_LIMIT_*.
        if name.startswith("SQLITE_") and not hasattr(_cipher, name):
            setattr(_cipher, name, getattr(_stdlib_sqlite3, name))
            setattr(sqlcipher3, name, getattr(_stdlib_sqlite3, name))
    _cipher.connect = connect
    sqlcipher3.connect = connect
    sys.modules["sqlite3"] = sqlcipher3
    sys.modules["sqlite3.dbapi2"] = _cipher


def installed() -> bool:
    import sqlite3

    return sqlite3.connect is connect


# --- conversion --------------------------------------------------------------


def _connect_for_conversion(path: str, secret: Optional[str]) -> Any:
    connection = _open(path, isolation_level=None)
    if secret:
        _use_key(connection, secret)
    # Rows are compared as stored, so text that is not valid UTF-8 is no obstacle.
    connection.text_factory = bytes
    return connection


def _check(connection: Any, encrypted: bool, what: str) -> None:
    problems = [row[0] for row in connection.execute("PRAGMA integrity_check")]
    if problems != [b"ok"]:
        raise ChatDatabaseError(f"{what} is damaged: {problems[0]!r}")
    if encrypted and connection.execute("PRAGMA cipher_integrity_check").fetchall():
        raise ChatDatabaseError(f"{what} has pages that fail authentication")


def opens(path: str, secret: str) -> bool:
    connection = _connect_for_conversion(path, secret)
    try:
        connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        return True
    except _cipher.DatabaseError as exc:
        if "not a database" in str(exc):
            return False
        raise
    finally:
        connection.close()


def _schema(connection: Any) -> list:
    return connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_stat%' ORDER BY type, name"
    ).fetchall()


def _compare(original: Any, copy: Any) -> int:
    """Raise unless both hold the same schema and rows. Returns the row count."""
    schema = _schema(original)
    if schema != _schema(copy):
        raise ChatDatabaseError("the copy's tables differ from the original's")
    total = 0
    for kind, name, _, _ in schema:
        if kind != b"table":
            continue
        quoted = name.decode().replace('"', '""')
        query = f'SELECT * FROM "{quoted}" NOT INDEXED'
        left, right = original.execute(query), copy.execute(query)
        while True:
            rows = left.fetchmany(200)
            if rows != right.fetchmany(200):
                raise ChatDatabaseError(f"the copy of table {quoted} is not the same")
            if not rows:
                break
            total += len(rows)
    return total


def _discard(path: str) -> None:
    for name in (path, *(path + suffix for suffix in _SIDECARS)):
        try:
            os.remove(name)
        except FileNotFoundError:
            pass


def _sync(path: str) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _overwrite(handle: Any) -> None:
    """Blank the plain file that was replaced. SSDs may still keep old blocks."""
    size = os.fstat(handle.fileno()).st_size
    handle.seek(0)
    blank = bytes(1024 * 1024)
    while size > 0:
        size -= handle.write(blank[: min(size, len(blank))])
    handle.flush()
    os.fsync(handle.fileno())


def convert(path: str, secret: str, encrypt: bool) -> int:
    """Encrypt or decrypt the database in place. Returns the number of rows.

    Raises without changing ``path`` if anything at all goes wrong.
    """
    size = os.path.getsize(path)
    wal = path + "-wal"
    if os.path.exists(wal):
        size += os.path.getsize(wal)
    free = shutil.disk_usage(os.path.dirname(path)).free
    needed = size + size // 4 + 16 * 1024 * 1024
    if free < needed:
        raise ChatDatabaseError(
            f"not enough free disk space: {needed >> 20} MB needed, {free >> 20} MB free"
        )

    new = path + ".converting"
    _discard(new)
    try:
        original = _connect_for_conversion(path, None if encrypt else secret)
        try:
            # Fold in what is still in the write-ahead log and hold the file, so
            # nothing can be written to it that the copy would miss.
            mode = original.execute("PRAGMA journal_mode = DELETE").fetchone()[0]
            if mode != b"delete":
                raise ChatDatabaseError("the database is in use")
            original.execute("PRAGMA locking_mode = EXCLUSIVE")
            original.execute("BEGIN EXCLUSIVE")
            original.execute("COMMIT")
            _check(original, not encrypt, "the database")

            original.execute(
                "ATTACH DATABASE ? AS converted KEY ?",
                (new, f"x'{secret}'" if encrypt else ""),
            )
            original.execute("SELECT sqlcipher_export('converted')")
            for pragma in ("user_version", "application_id"):
                value = original.execute(f"PRAGMA main.{pragma}").fetchone()[0]
                original.execute(f"PRAGMA converted.{pragma} = {int(value)}")
            original.execute("DETACH DATABASE converted")

            if state(new) != ("encrypted" if encrypt else "plain"):
                raise ChatDatabaseError("the copy is not in the expected format")
            copy = _connect_for_conversion(new, secret if encrypt else None)
            try:
                _check(copy, encrypt, "the copy")
                rows = _compare(original, copy)
            finally:
                copy.close()
        finally:
            original.close()

        leftover = [path + s for s in _SIDECARS if os.path.exists(path + s)]
        if leftover:
            raise ChatDatabaseError(f"the database is in use ({leftover[0]} exists)")
        owner = os.stat(path)
        os.chown(new, owner.st_uid, owner.st_gid)
        os.chmod(new, owner.st_mode & 0o777)
        _sync(new)
    except BaseException:
        _discard(new)
        raise

    with open(path, "r+b", buffering=0) as replaced:
        os.replace(new, path)
        _sync(os.path.dirname(path))
        if encrypt:
            try:
                _overwrite(replaced)
            except OSError as exc:
                _log(f"could not overwrite the old unencrypted file: {exc}")
    return rows


def _create(path: str, secret: str) -> None:
    """Start a new database encrypted, so nothing can open it as a plain one."""
    connection = _open(path, isolation_level=None)
    try:
        _use_key(connection, secret)
        connection.execute("CREATE TABLE snflwr_new (x)")
        connection.execute("DROP TABLE snflwr_new")
    finally:
        connection.close()


def prepare(path: Optional[str] = None) -> str:
    """Make the database match the settings. Returns its resulting state.

    Raises ChatDatabaseError when Open WebUI must not start.
    """
    path = path or CHAT_DB
    secret = key()
    current = state(path)

    if current == "encrypted":
        if secret is None:
            raise ChatDatabaseError(
                "the chat database is encrypted and CHAT_DB_ENCRYPTION_KEY is not "
                "set. Restore it from your copy of .env.home. Nothing was changed."
            )
        if not opens(path, secret):
            raise ChatDatabaseError(
                "CHAT_DB_ENCRYPTION_KEY does not open the chat database, or the "
                "file is damaged. Restore the key from your copy of .env.home. "
                "Nothing was changed."
            )
        if enabled():
            return "encrypted"
        _log("encryption is switched off: converting the chat database back")
        try:
            rows = convert(path, secret, encrypt=False)
        except Exception as exc:
            _log(f"NOT converted, and nothing was lost: {exc}")
            return "encrypted"
        _log(f"the chat database is now unencrypted ({rows} rows checked)")
        return "plain"

    if not enabled():
        _log("encryption is switched off: chats are stored unencrypted")
        return current
    if secret is None:
        raise ChatDatabaseError(
            "CHAT_DB_ENCRYPTION_KEY is not set. Run ./deploy.sh, which creates it."
        )

    if current == "missing":
        _create(path, secret)
        return "encrypted"

    _log("encrypting the chat database; this can take a few minutes")
    try:
        rows = convert(path, secret, encrypt=True)
    except Exception as exc:
        _log(
            f"NOT encrypted, and nothing was lost: {exc}. Open WebUI starts on the "
            "unencrypted database; the next start tries again."
        )
        return "plain"
    _log(f"the chat database is now encrypted ({rows} rows checked)")
    return "encrypted"


def main(argv: list) -> int:
    if argv == ["status"]:
        print(state(CHAT_DB))
        return 0
    if len(argv) < 2 or argv[0] != "run":
        print(__doc__, file=sys.stderr)
        return 2
    try:
        if not installed():
            raise ChatDatabaseError("the encrypted database driver is not installed")
        prepare()
    except ChatDatabaseError as exc:
        _log(f"Open WebUI was not started: {exc}")
        return 1
    os.execvp(argv[1], argv[1:])


if __name__ == "__main__":
    # Under "python -m" this file is loaded a second time as __main__, after the
    # .pth line installed the first copy. Use that one.
    import snflwr_chat_db

    sys.exit(snflwr_chat_db.main(sys.argv[1:]))
