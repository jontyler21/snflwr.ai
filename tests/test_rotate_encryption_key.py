"""scripts/database/rotate_encryption_key.py, with real SQLCipher files."""

import os
import secrets
import stat
import subprocess
import sys

import pytest

pytest.importorskip("sqlcipher3")

from scripts.database import rotate_encryption_key as rotation
from scripts.database.encrypt_database import migrate_to_encrypted
from storage.encrypted_db_adapter import EncryptedSQLiteAdapter

ROWS = [(f"chat {n}",) for n in range(500)]


def _adapter(path, key):
    adapter = EncryptedSQLiteAdapter(
        db_path=path,
        encryption_key=key,
        kdf_iter=rotation.system_config.DB_KDF_ITERATIONS,
        require_encryption=True,
    )
    adapter.connect()
    return adapter


def _read(path, key):
    adapter = _adapter(path, key)
    try:
        rows = adapter.connection.execute("SELECT words FROM chats ORDER BY id")
        return [tuple(row) for row in rows]
    finally:
        adapter.close()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A database, its settings file and its key. The key is the kind that setup makes."""
    monkeypatch.delenv("DB_ENCRYPTION_KEY", raising=False)
    key = secrets.token_urlsafe(32)
    database, env_file = tmp_path / "snflwr.db", tmp_path / ".env"
    adapter = _adapter(database, key)
    adapter.connection.execute(
        "CREATE TABLE chats (id INTEGER PRIMARY KEY AUTOINCREMENT, words TEXT)"
    )
    adapter.connection.executemany("INSERT INTO chats (words) VALUES (?)", ROWS)
    adapter.connection.commit()
    adapter.close()
    env_file.write_text(f"API_PORT=39150\nDB_ENCRYPTION_KEY={key}\nSMTP_PORT=587\n")
    env_file.chmod(0o600)
    return database, env_file, key


def _assert_moved(database, env_file, old_key):
    new_key = rotation._key_in(env_file)
    assert new_key != old_key and len(new_key) >= 32
    assert _read(database, new_key) == ROWS
    with pytest.raises(ValueError):
        _adapter(database, old_key)
    assert env_file.read_text() == (
        f"API_PORT=39150\nDB_ENCRYPTION_KEY={new_key}\nSMTP_PORT=587\n"
    )
    # The way back, until somebody deletes it.
    assert _read(rotation._beside(database, rotation.OLD), old_key) == ROWS
    assert rotation._key_in(rotation._beside(env_file, rotation.OLD)) == old_key
    left = {p.name for p in database.parent.iterdir()}
    assert left == {"snflwr.db", "snflwr.db.old-key", ".env", ".env.old-key"}
    if os.name != "nt":
        for path in (env_file, rotation._beside(env_file, rotation.OLD)):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600


def _assert_untouched(database, env_file, key):
    assert rotation._key_in(env_file) == key
    assert _read(database, key) == ROWS
    assert not rotation._beside(env_file, rotation.NEW).exists()


def test_everything_moves_to_the_new_key(home):
    database, env_file, key = home
    rotation.rotate(database, env_file)
    _assert_moved(database, env_file, key)


@pytest.mark.parametrize("stopped_at", [1, 2, 3])
def test_a_second_run_finishes_after_a_power_cut(home, monkeypatch, stopped_at):
    """Stopped before each of the three exchanges."""
    database, env_file, key = home
    replace, calls = os.replace, []

    def replace_until(source, target):
        if not str(source).endswith(".unfinished"):
            calls.append(target)
            if len(calls) == stopped_at:
                raise OSError("power cut")
        replace(source, target)

    with monkeypatch.context() as patched:
        patched.setattr(rotation.os, "replace", replace_until)
        with pytest.raises(OSError, match="power cut"):
            rotation.rotate(database, env_file)

    rotation.rotate(database, env_file)
    _assert_moved(database, env_file, key)


def test_nothing_changes_while_somebody_uses_the_database(home):
    database, env_file, key = home
    running = _adapter(database, key)
    running.connection.execute("SELECT * FROM chats LIMIT 1").fetchone()
    try:
        with pytest.raises(rotation.RotationError, match="in use"):
            rotation.rotate(database, env_file)
    finally:
        running.close()
    _assert_untouched(database, env_file, key)


def test_nothing_changes_when_the_copy_is_wrong(home, monkeypatch):
    database, env_file, key = home
    counts = iter([{"chats": 500}, {"chats": 499}])
    monkeypatch.setattr(rotation, "_row_counts", lambda adapter: next(counts))
    with pytest.raises(rotation.RotationError, match="isn't the same"):
        rotation.rotate(database, env_file)
    _assert_untouched(database, env_file, key)
    assert not rotation._beside(database, rotation.NEW).exists()


def test_the_wrong_key_changes_nothing(home):
    database, env_file, key = home
    env_file.write_text(f"DB_ENCRYPTION_KEY={secrets.token_urlsafe(32)}\n")
    with pytest.raises(rotation.RotationError, match="doesn't open"):
        rotation.rotate(database, env_file)
    assert _read(database, key) == ROWS


def test_a_key_that_is_set_elsewhere_too_is_not_overlooked(home, monkeypatch):
    database, env_file, key = home
    monkeypatch.setenv("DB_ENCRYPTION_KEY", secrets.token_urlsafe(32))
    with pytest.raises(rotation.RotationError, match="also set outside"):
        rotation.rotate(database, env_file)
    _assert_untouched(database, env_file, key)


@pytest.mark.parametrize("lines", ["", "DB_ENCRYPTION_KEY=a\nDB_ENCRYPTION_KEY=b\n"])
def test_the_settings_file_must_have_one_key(home, lines):
    database, env_file, key = home
    env_file.write_text(lines)
    with pytest.raises(rotation.RotationError, match="exactly one"):
        rotation.rotate(database, env_file)
    assert _read(database, key) == ROWS


def test_an_earlier_way_back_is_never_overwritten(home):
    database, env_file, key = home
    rotation.rotate(database, env_file)
    second = rotation._key_in(env_file)
    with pytest.raises(rotation.RotationError, match="earlier change"):
        rotation.rotate(database, env_file)
    assert rotation._key_in(env_file) == second
    assert _read(rotation._beside(database, rotation.OLD), key) == ROWS


def test_the_command_as_the_guide_gives_it(home):
    database, env_file, key = home
    done = subprocess.run(
        [
            sys.executable,
            str(rotation.PROJECT_ROOT / "scripts/database/rotate_encryption_key.py"),
            f"--database={database}",
            f"--env-file={env_file}",
        ],
        input="y\n",
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "DB_ENCRYPTION_KEY": key,
            "SNFLWR_DATA_DIR": str(database.parent.parent / "other"),
        },
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert "The database has a new key." in done.stdout
    assert key not in done.stdout and rotation._key_in(env_file) not in done.stdout
    _assert_moved(database, env_file, key)


def test_an_unencrypted_database_gets_encrypted_with_the_installed_sqlcipher(tmp_path):
    """The other script of the guide looked only for a package that isn't installed."""
    import sqlite3

    database, key = tmp_path / "plain.db", secrets.token_urlsafe(32)
    plain = sqlite3.connect(database)
    plain.execute(
        "CREATE TABLE chats (id INTEGER PRIMARY KEY AUTOINCREMENT, words TEXT)"
    )
    plain.executemany("INSERT INTO chats (words) VALUES (?)", ROWS)
    plain.execute("INSERT INTO chats (words) VALUES ('deleted')")
    plain.execute("DELETE FROM chats WHERE words = 'deleted'")
    plain.commit()
    plain.close()

    assert migrate_to_encrypted(database, key, rotation.system_config.DB_KDF_ITERATIONS)
    assert _read(database, key) == ROWS
    adapter = _adapter(database, key)
    added = adapter.connection.execute("INSERT INTO chats (words) VALUES ('new')")
    assert added.lastrowid == len(ROWS) + 2, "no number is given out twice"
    adapter.close()
