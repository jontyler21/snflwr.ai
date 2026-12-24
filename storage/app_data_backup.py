# storage/app_data_backup.py
"""
Backup and restore of children's data that is not in snflwr.ai's own database.

- Open WebUI's `webui.db` on home installs: chat logins and saved chats.
- Files uploaded to Open WebUI.
- The Study Vault's notes.

scripts/backup_database.py runs these next to the database backup, with the same
retention and off-host copy. What is readable where it lives is sealed in the backup
(storage/sealed_file.py). An encrypted `webui.db` keeps its own encryption, with
CHAT_DB_ENCRYPTION_KEY.

A restore replaces what is there. The replaced data is first saved, sealed, as
`snflwr_replaced_*` in the backup folder, where it expires like any backup.
"""

import gzip
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import zlib
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple, Type

from storage import encrypted_db_adapter as sqlcipher_support
from storage.encryption import EncryptionManager
from storage.key_backup import key_opens_data
from storage.sealed_file import (
    SUFFIX,
    SealedFileError,
    SealedReader,
    SealedWriter,
    check_sealed_file,
)
from utils.logger import get_logger

logger = get_logger(__name__)

CHAT_DB_KEY_ENV = "CHAT_DB_ENCRYPTION_KEY"

_READABLE_HEADER = b"SQLite format 3\x00"
_SIDECARS = ("-wal", "-shm", "-journal")
_STAGING = ".snflwr-restore"
# Notes and the database are in use during a backup, so a file can change under it.
_ATTEMPTS = 3
_READ_ERRORS: Tuple[Type[Exception], ...] = (
    SealedFileError,
    OSError,
    EOFError,
    zlib.error,
    tarfile.TarError,
)
# SQLCipher's library has its own exception classes.
_DATABASE_ERRORS: Tuple[Type[Exception], ...] = (sqlite3.Error,)
if sqlcipher_support.SQLCIPHER_AVAILABLE:
    _DATABASE_ERRORS += (sqlcipher_support.sqlcipher.Error,)


class AppDataBackupError(Exception):
    """Something could not be backed up or restored. Safe to show an operator."""


def sealing_key() -> str:
    """The master key, once it is known to be the one the application uses.

    A process with its own data directory creates its own key. Sealing with that
    would make a backup that nothing opens.
    """
    try:
        manager = EncryptionManager()
        matches = key_opens_data(manager)
    except (OSError, ValueError, RuntimeError) as exc:
        raise AppDataBackupError(f"the encryption key cannot be loaded: {exc}") from exc
    except Exception as exc:  # any database error: the key itself loaded
        logger.warning(
            f"Could not check the encryption key against the database: {exc}"
        )
        matches = None
    if matches is False:
        raise AppDataBackupError(
            f"the key in {manager.key_file} does not open the data in this database. "
            "The backup process must use the same key file as the API"
        )
    return manager._get_master_key()


def _opening_key() -> str:
    try:
        return EncryptionManager()._get_master_key()
    except (OSError, ValueError, RuntimeError) as exc:
        raise AppDataBackupError(f"the encryption key cannot be loaded: {exc}") from exc


def _partial(final: Path) -> Path:
    """A hidden name that listings, restores and off-host copies ignore."""
    path = final.with_name(f".{final.name}.partial")
    path.unlink(missing_ok=True)
    return path


# ---------------------------------------------------------------------------
# Open WebUI's SQLite database
# ---------------------------------------------------------------------------


def _is_readable(db: Path) -> bool:
    with open(db, "rb") as f:
        return f.read(len(_READABLE_HEADER)) == _READABLE_HEADER


def _connect(db: Path, encrypted: bool, options: str = "", name: str = "") -> Any:
    """Open Open WebUI's database, with its raw SQLCipher key when it is encrypted."""
    uri = f"{db.absolute().as_uri()}{options}"
    if not encrypted:
        return sqlite3.connect(uri, uri=True, timeout=30)

    name = name or db.name
    key = os.getenv(CHAT_DB_KEY_ENV, "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{64}", key):
        raise AppDataBackupError(
            f"{name} is encrypted, and {CHAT_DB_KEY_ENV} is missing or is not 64 "
            "hexadecimal digits"
        )
    if not sqlcipher_support.SQLCIPHER_AVAILABLE:
        raise AppDataBackupError(f"{name} is encrypted, and SQLCipher is missing")

    connection = sqlcipher_support.sqlcipher.connect(uri, uri=True, timeout=30)
    connection.execute(f"PRAGMA key = \"x'{key}'\"")
    return connection


def _check(connection: Any, name: str) -> None:
    rows = connection.execute("PRAGMA quick_check").fetchall()
    if [row[0] for row in rows] != ["ok"]:
        raise AppDataBackupError(f"{name} is damaged: {rows[0][0]}")
    tables = connection.execute(
        "SELECT count(*) FROM sqlite_master WHERE type = 'table'"
    ).fetchone()[0]
    if not tables:
        raise AppDataBackupError(f"{name} has no tables")


def _copy_live(source: Path, destination: Path, encrypted: bool) -> None:
    """Copy a database that may be in use, including what is still in its -wal file.

    The source is only read, so its folder can be mounted read-only. SQLite then
    needs the -wal and -shm files that Open WebUI keeps while it runs. After a clean
    stop there are none, everything is in the main file, and nothing else writes to
    it: that is what `immutable` promises, so it is only used without a -wal file.
    """
    wal = Path(f"{source}-wal")
    for _ in range(_ATTEMPTS):
        stopped = not wal.exists()
        before = source.stat().st_mtime_ns
        problem: Optional[Exception] = None
        destination.unlink(missing_ok=True)
        # Created first, so that it is private from the first byte on.
        os.close(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        reader = writer = None
        try:
            reader = _connect(
                source, encrypted, "?immutable=1" if stopped else "?mode=ro"
            )
            writer = _connect(destination, encrypted)
            reader.backup(writer)
            _check(writer, source.name)
        except _DATABASE_ERRORS as exc:
            problem = AppDataBackupError(f"{source.name} cannot be read: {exc}")
        except AppDataBackupError as exc:
            problem = exc
        finally:
            for connection in (writer, reader):
                if connection is not None:
                    connection.close()
            for suffix in _SIDECARS:
                Path(f"{destination}{suffix}").unlink(missing_ok=True)

        # Neither a result nor a problem counts if Open WebUI started or stopped
        # meanwhile.
        steady = wal.exists() is not stopped
        if stopped and source.stat().st_mtime_ns != before:
            steady = False
        if steady:
            if problem is not None:
                raise problem
            return
    raise AppDataBackupError(f"{source.name} kept changing while it was copied")


def backup_chat_database(db: Path, stem: Path, master_key: Callable[[], str]) -> Path:
    """Save `webui.db` as `<stem>.db`, or sealed as `<stem>.db.gz.sealed`."""
    if not db.is_file():
        raise AppDataBackupError(f"{db} not found")
    encrypted = not _is_readable(db)
    copy = _partial(stem.with_name(f"{stem.name}.db"))
    sealed = _partial(stem.with_name(f"{stem.name}.db.gz{SUFFIX}"))
    try:
        _copy_live(db, copy, encrypted)
        if encrypted:
            return copy.replace(stem.with_name(f"{stem.name}.db"))
        key = master_key()
        with SealedWriter(sealed, key) as out:
            with gzip.GzipFile(fileobj=out, mode="wb") as packed:
                with open(copy, "rb") as plain:
                    shutil.copyfileobj(plain, packed)
        check_sealed_file(sealed, key)
        return sealed.replace(stem.with_name(f"{stem.name}.db.gz{SUFFIX}"))
    except _READ_ERRORS as exc:
        raise AppDataBackupError(f"{db.name} could not be saved: {exc}") from exc
    finally:
        copy.unlink(missing_ok=True)
        sealed.unlink(missing_ok=True)


def _unpack_database(backup: Path, destination: Path) -> None:
    """Write the database in `backup` to `destination` and check that it opens."""
    if ".tar" in backup.suffixes:
        # What an earlier restore replaced: the file as it was, with its -wal.
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp_dir:
            _extract(backup, Path(tmp_dir), _opening_key())
            db = Path(tmp_dir) / "webui.db"
            _copy_live(db, destination, not _is_readable(db))
        return
    destination.unlink(missing_ok=True)
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as plain:
        if backup.suffix == SUFFIX:
            with SealedReader(backup, _opening_key()) as sealed:
                with gzip.GzipFile(fileobj=sealed, mode="rb") as packed:
                    shutil.copyfileobj(packed, plain)
                sealed.finish()
        else:
            with open(backup, "rb") as saved:
                shutil.copyfileobj(saved, plain)
        plain.flush()
        os.fsync(plain.fileno())

    connection = None
    try:
        connection = _connect(
            destination, not _is_readable(destination), "?immutable=1", backup.name
        )
        _check(connection, backup.name)
    except _DATABASE_ERRORS as exc:
        raise AppDataBackupError(
            f"{backup.name} does not open. If it is encrypted, {CHAT_DB_KEY_ENV} must "
            f"be the one from when the backup was made: {exc}"
        ) from exc
    finally:
        if connection is not None:
            connection.close()


def restore_chat_database(backup: Path, db: Path, replaced: Path) -> None:
    """Replace `webui.db`. Open WebUI must be stopped."""
    incoming = db.with_name(f"{db.name}.restore")
    try:
        _unpack_database(backup, incoming)
        current = [p for p in _with_sidecars(db) if p.exists()]
        if current:
            _write_archive(current, db.parent, replaced, _opening_key())
        owner = (db if db.exists() else db.parent).stat()
        # A -wal belongs to the file it was written for. Next to another one it
        # would be replayed onto it and damage it.
        for sidecar in _with_sidecars(db)[1:]:
            sidecar.unlink(missing_ok=True)
        incoming.replace(db)
        db.chmod(0o644)
        _give_to([db], owner)
    except _READ_ERRORS as exc:
        raise AppDataBackupError(str(exc)) from exc
    finally:
        incoming.unlink(missing_ok=True)


def _with_sidecars(db: Path) -> List[Path]:
    return [db, *(Path(f"{db}{suffix}") for suffix in _SIDECARS)]


# ---------------------------------------------------------------------------
# Folders: uploads and Study Vault notes
# ---------------------------------------------------------------------------


def has_files(root: Path) -> bool:
    """Whether there is anything to save. Raises OSError for an unreadable folder."""

    def fail(error: OSError) -> None:
        raise error

    return any(
        not os.path.islink(os.path.join(folder, name))
        for folder, _, names in os.walk(root, onerror=fail)
        for name in names
    )


def _write_archive(paths: List[Path], root: Path, final: Path, key: str) -> None:
    """Seal an archive of `paths`, named relative to `root`. Links are left out."""

    def plain_only(member: tarfile.TarInfo) -> Optional[tarfile.TarInfo]:
        return member if member.isfile() or member.isdir() else None

    partial = _partial(final)
    try:
        with SealedWriter(partial, key) as out:
            with tarfile.open(fileobj=out, mode="w|gz") as archive:
                for path in paths:
                    archive.add(path, str(path.relative_to(root)), filter=plain_only)
        check_sealed_file(partial, key)
        partial.replace(final)
    finally:
        partial.unlink(missing_ok=True)


def _extract(backup: Path, destination: Path, key: str) -> None:
    with SealedReader(backup, key) as sealed:
        with tarfile.open(fileobj=sealed, mode="r|gz") as archive:
            archive.extractall(destination, filter="data")
        sealed.finish()


def _contents(root: Path) -> List[Path]:
    return sorted(p for p in root.iterdir() if p.name != _STAGING)


def backup_folder(root: Path, stem: Path, master_key: Callable[[], str]) -> Path:
    """Save everything in `root` as `<stem>.tar.gz.sealed`."""
    final = stem.with_name(f"{stem.name}.tar.gz{SUFFIX}")
    key = master_key()
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            _write_archive(_contents(root), root, final, key)
            return final
        except _READ_ERRORS as exc:
            # A note was edited or deleted while it was read.
            if attempt == _ATTEMPTS:
                raise AppDataBackupError(f"{root} could not be saved: {exc}") from exc
            logger.warning(f"Reading {root} again: {exc}")
    raise AssertionError("unreachable")


def restore_folder(backup: Path, root: Path, replaced: Path) -> None:
    """Replace everything in `root`. Whatever writes there must be stopped."""
    staging = root / _STAGING
    try:
        root.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(mode=0o700)
        key = _opening_key()
        _extract(backup, staging, key)
        current = _contents(root)
        if has_files(root) and current:
            _write_archive(current, root, replaced, key)
        for path in current:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        _give_to(staging.rglob("*"), root.stat())
        for path in sorted(staging.iterdir()):
            path.replace(root / path.name)
    except _READ_ERRORS as exc:
        raise AppDataBackupError(str(exc)) from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _give_to(paths: Any, owner: os.stat_result) -> None:
    """Restores run as root; the files belong to whoever owned the place before."""
    # Windows has no such user, and gives new files to whoever makes them.
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        for path in paths:
            os.chown(path, owner.st_uid, owner.st_gid)


# ---------------------------------------------------------------------------


def verify(backup: Path) -> Tuple[bool, str]:
    """Read a backup made by this module from start to end."""
    try:
        if ".tar" in backup.suffixes:
            with SealedReader(backup, _opening_key()) as sealed:
                with tarfile.open(fileobj=sealed, mode="r|gz") as archive:
                    count = sum(1 for member in archive if member.isfile())
                sealed.finish()
            return True, f"OK — {count} files readable ({backup.name})"
        with tempfile.TemporaryDirectory(prefix="snflwr_verify_") as tmp_dir:
            _unpack_database(backup, Path(tmp_dir) / "webui.db")
        return True, f"OK — the database opens and is intact ({backup.name})"
    except (AppDataBackupError,) + _READ_ERRORS as exc:
        return False, str(exc)
