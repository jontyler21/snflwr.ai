"""docker/open-webui/snflwr_chat_db.py: Open WebUI's chat database, encrypted.

Real SQLCipher files throughout. What matters most is that no path loses a
family's chats: every failure must leave the database as it was, and readable.
"""

import importlib.util
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("sqlcipher3")

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "docker" / "open-webui" / "snflwr_chat_db.py"
KEY = "ab" * 32
OTHER_KEY = "cd" * 32
SECRET = "my-secret-question"

_SPEC = importlib.util.spec_from_file_location("snflwr_chat_db_under_test", MODULE)
assert _SPEC is not None and _SPEC.loader is not None
db = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(db)


@pytest.fixture
def chat_db(tmp_path, monkeypatch):
    path = tmp_path / "webui.db"
    monkeypatch.setattr(db, "CHAT_DB", str(path))
    monkeypatch.setenv("CHAT_DB_ENCRYPTION_KEY", KEY)
    monkeypatch.delenv("CHAT_DB_ENCRYPTION_ENABLED", raising=False)
    return path


def _fill(path):
    """A database as Open WebUI leaves it: WAL mode, odd values, odd names."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA wal_autocheckpoint = 0")
    conn.execute("PRAGMA user_version = 7")
    conn.executescript("""
        CREATE TABLE chat (id TEXT PRIMARY KEY, body JSON, n INTEGER, x BLOB);
        CREATE TABLE "odd ""name" (id INTEGER PRIMARY KEY AUTOINCREMENT, v);
        CREATE TABLE pair (a TEXT, b TEXT, PRIMARY KEY (a, b)) WITHOUT ROWID;
        CREATE UNIQUE INDEX ix_chat_n ON chat (n);
        CREATE VIEW recent AS SELECT id FROM chat WHERE n > 5;
        CREATE TRIGGER t AFTER DELETE ON chat BEGIN DELETE FROM pair WHERE a = old.id; END;
        """)
    conn.executemany(
        "INSERT INTO chat VALUES (?, ?, ?, ?)",
        [
            (f"c{i}", f'{{"q": "{SECRET} é {i}"}}', i, bytes([i, 0, 255]))
            for i in range(250)
        ],
    )
    conn.execute("INSERT INTO chat VALUES ('null', NULL, NULL, NULL)")
    conn.execute("INSERT INTO chat VALUES ('bad', CAST(x'ff41' AS TEXT), -1, 1.5)")
    conn.execute('INSERT INTO "odd ""name" (v) VALUES (1), (2)')
    conn.execute('DELETE FROM "odd ""name" WHERE v = 2')
    conn.execute("INSERT INTO pair VALUES ('c1', 'z')")
    conn.commit()
    return conn


def _crash(conn, path):
    """Leave the files as a killed container does: rows only in the WAL."""
    files = {p.name: p.read_bytes() for p in path.parent.glob("webui.db*")}
    conn.close()
    for p in path.parent.glob("webui.db*"):
        p.unlink()
    for name, data in files.items():
        (path.parent / name).write_bytes(data)


def _rows(path):
    conn = db.connect(str(path))
    conn.text_factory = bytes
    try:
        return {
            "chat": conn.execute("SELECT * FROM chat ORDER BY id").fetchall(),
            "odd": conn.execute('SELECT * FROM "odd ""name"').fetchall(),
            "pair": conn.execute("SELECT * FROM pair").fetchall(),
            "sequence": conn.execute("SELECT * FROM sqlite_sequence").fetchall(),
            "schema": conn.execute(
                "SELECT type, name, sql FROM sqlite_master ORDER BY name"
            ).fetchall(),
            "version": conn.execute("PRAGMA user_version").fetchone(),
        }
    finally:
        conn.close()


def _files(path):
    return sorted(p.name for p in path.parent.iterdir())


@pytest.fixture
def plain(chat_db, tmp_path_factory):
    """An existing install's database, and what it holds."""
    _crash(_fill(chat_db), chat_db)
    assert (chat_db.parent / "webui.db-wal").stat().st_size > 0
    twin = tmp_path_factory.mktemp("twin")
    for file in chat_db.parent.glob("webui.db*"):
        shutil.copy(file, twin)
    return chat_db, _rows(twin / "webui.db")


# --- new and existing installs -----------------------------------------------


def test_a_new_database_is_encrypted_from_the_first_byte(chat_db):
    assert db.prepare() == "encrypted"
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(chat_db).execute("SELECT * FROM sqlite_master")
    conn = db.connect(str(chat_db))
    conn.execute("CREATE TABLE chat (body)")
    conn.execute("INSERT INTO chat VALUES (?)", (SECRET,))
    conn.commit()
    conn.close()
    assert SECRET.encode() not in chat_db.read_bytes()


def test_an_existing_database_keeps_every_row(plain):
    path, before = plain
    path.chmod(0o640)
    assert db.prepare() == "encrypted"
    assert _rows(path) == before
    assert _files(path) == ["webui.db"]
    assert SECRET.encode() not in path.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o640


def test_nothing_is_converted_twice(plain):
    path, _ = plain
    db.prepare()
    first = path.read_bytes()
    assert db.prepare() == "encrypted"
    assert path.read_bytes() == first


def test_the_replaced_file_is_blanked(plain):
    path, _ = plain
    os.link(path, path.parent / "old-blocks")
    db.prepare()
    assert set((path.parent / "old-blocks").read_bytes()) == {0}


def test_switching_encryption_off_gives_a_plain_database_back(plain, monkeypatch):
    path, before = plain
    db.prepare()
    monkeypatch.setenv("CHAT_DB_ENCRYPTION_ENABLED", "false")
    assert db.prepare() == "plain"
    conn = sqlite3.connect(path)  # what an older release does
    assert conn.execute("SELECT count(*) FROM chat").fetchone() == (252,)
    conn.close()
    assert _rows(path) == before
    assert db.prepare() == "plain"
    monkeypatch.delenv("CHAT_DB_ENCRYPTION_ENABLED")
    assert db.prepare() == "encrypted"
    assert _rows(path) == before


# --- failures ----------------------------------------------------------------


def _fail(name):
    def broken(*args, **kwargs):
        raise OSError(f"{name} failed")

    return broken


@pytest.mark.parametrize("step", ["_check", "_compare", "_sync", "_schema"])
def test_a_failed_conversion_leaves_the_chats_and_is_tried_again(
    plain, monkeypatch, capfd, step
):
    path, before = plain
    with monkeypatch.context() as patch:
        patch.setattr(db, step, _fail(step))
        assert db.prepare() == "plain"
    assert "NOT encrypted, and nothing was lost" in capfd.readouterr().err
    assert _rows(path) == before
    assert not [name for name in _files(path) if "converting" in name]
    assert db.prepare() == "encrypted"
    assert _rows(path) == before


def test_a_copy_that_differs_is_never_used(plain, monkeypatch):
    path, before = plain
    real = db._check

    def tamper(connection, encrypted, what):
        real(connection, encrypted, what)
        if what == "the copy":
            connection.execute("UPDATE chat SET body = 'lost' WHERE id = 'c200'")

    monkeypatch.setattr(db, "_check", tamper)
    assert db.prepare() == "plain"
    assert _rows(path) == before


def test_a_full_disk_leaves_the_chats(plain, monkeypatch, capfd):
    path, before = plain
    monkeypatch.setattr(
        db.shutil, "disk_usage", lambda _: type("Usage", (), {"free": 1024})
    )
    assert db.prepare() == "plain"
    assert "not enough free disk space" in capfd.readouterr().err
    assert _rows(path) == before


def test_a_database_in_use_is_not_converted(plain, capfd):
    path, before = plain
    other = db.connect(str(path))
    other.execute("BEGIN")
    other.execute("SELECT * FROM chat").fetchone()
    try:
        assert db.prepare() == "plain"
    finally:
        other.close()
    assert "NOT encrypted" in capfd.readouterr().err
    assert _rows(path) == before


def test_a_damaged_database_is_left_alone(chat_db, capfd):
    conn = _fill(chat_db)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    data = bytearray(chat_db.read_bytes())
    data[4096 * 3 : 4096 * 5] = b"\x55" * 8192
    chat_db.write_bytes(data)
    assert db.prepare() == "plain"
    assert "NOT encrypted" in capfd.readouterr().err
    assert chat_db.read_bytes()[4096:] == bytes(data[4096:])


def test_killed_in_the_middle_loses_nothing(plain):
    """The process dies at the worst moment: the copy is whole, not yet in place."""
    path, before = plain
    code = (
        "import os, sys, snflwr_chat_db as d\n"
        "d._sync = lambda p: os.kill(os.getpid(), 9)\n"
        "d.prepare()\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        env={
            **os.environ,
            "PYTHONPATH": str(MODULE.parent),
            "DATA_DIR": str(path.parent),
        },
        timeout=60,
    )
    assert result.returncode == -9
    assert "webui.db.converting" in _files(path)
    assert db.state(str(path)) == "plain"
    assert db.prepare() == "encrypted"
    assert _rows(path) == before
    assert _files(path) == ["webui.db"]


def test_a_failed_way_back_stays_encrypted_and_readable(plain, monkeypatch):
    path, before = plain
    db.prepare()
    monkeypatch.setenv("CHAT_DB_ENCRYPTION_ENABLED", "false")
    monkeypatch.setattr(db, "_compare", _fail("_compare"))
    assert db.prepare() == "encrypted"
    assert _rows(path) == before


# --- keys --------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, OTHER_KEY, "not-a-key", KEY[:-1]])
def test_a_missing_or_wrong_key_stops_and_changes_nothing(plain, monkeypatch, value):
    path, before = plain
    db.prepare()
    data = path.read_bytes()
    with monkeypatch.context() as patch:
        if value is None:
            patch.delenv("CHAT_DB_ENCRYPTION_KEY")
        else:
            patch.setenv("CHAT_DB_ENCRYPTION_KEY", value)
        with pytest.raises(db.ChatDatabaseError, match="CHAT_DB_ENCRYPTION_KEY") as err:
            db.prepare()
        assert value is None or value not in str(err.value)
    assert path.read_bytes() == data
    assert _rows(path) == before


def test_without_a_key_a_plain_database_is_not_opened_or_changed(plain, monkeypatch):
    path, before = plain
    monkeypatch.delenv("CHAT_DB_ENCRYPTION_KEY")
    with pytest.raises(db.ChatDatabaseError, match="deploy.sh"):
        db.prepare()
    assert _rows(path) == before


# --- the sqlite3 replacement -------------------------------------------------


def test_uri_and_other_databases(chat_db, tmp_path):
    db.prepare()
    conn = db.connect(f"file:{chat_db}?mode=ro", uri=True)
    assert conn.execute("SELECT count(*) FROM sqlite_master").fetchone() == (0,)
    conn.close()
    other = tmp_path / "chroma.sqlite3"
    conn = db.connect(str(other))
    conn.execute("CREATE TABLE t (x)")
    conn.close()
    assert db.state(str(other)) == "plain"
    db.connect(":memory:").execute("CREATE TABLE t (x)")


def _in_container(tmp_path, code, **env):
    """Run code the way every Python process in the container runs."""
    prelude = "import snflwr_chat_db; snflwr_chat_db.install()\n"
    return subprocess.run(
        [sys.executable, "-c", prelude + code],
        env={
            **os.environ,
            "PYTHONPATH": str(MODULE.parent),
            "DATA_DIR": str(tmp_path),
            "CHAT_DB_ENCRYPTION_KEY": KEY,
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_ordinary_code_reads_and_writes_the_encrypted_database(chat_db, tmp_path):
    db.prepare()
    result = _in_container(
        tmp_path,
        "import sqlite3\n"
        "from sqlite3 import dbapi2\n"
        "assert dbapi2.connect is sqlite3.connect\n"
        "sqlite3.SQLITE_LIMIT_SQL_LENGTH\n"
        f"c = sqlite3.connect({str(chat_db)!r}, check_same_thread=False)\n"
        "c.execute('CREATE TABLE chat (id PRIMARY KEY)')\n"
        "c.execute('INSERT INTO chat VALUES (1)'); c.commit()\n"
        "try:\n    c.execute('INSERT INTO chat VALUES (1)')\n"
        "except sqlite3.IntegrityError: print('mapped')\n",
    )
    assert result.stdout.strip() == "mapped", result.stderr
    assert db.state(str(chat_db)) == "encrypted"


@pytest.mark.parametrize("encrypted", [True, False])
def test_upgrade_snapshot_and_rollback(plain, tmp_path, encrypted):
    """scripts/owui_db_snapshot.py, as guarded_upgrade.sh runs it in the container."""
    path, before = plain
    if encrypted:
        db.prepare()
    backup = tmp_path / "elsewhere" / "webui.db.pre-upgrade"
    backup.parent.mkdir()
    script = ROOT / "scripts" / "owui_db_snapshot.py"
    run = (
        "import runpy, sys\n"
        f"sys.argv = ['x', {{}}]\nrunpy.run_path({str(script)!r}, run_name='__main__')"
    )
    result = _in_container(
        tmp_path, run.format(f"'snapshot', {str(path)!r}, {str(backup)!r}")
    )
    assert result.returncode == 0, result.stderr
    assert db.state(str(backup)) == ("encrypted" if encrypted else "plain")
    assert (SECRET.encode() in backup.read_bytes()) is not encrypted

    conn = db.connect(str(path))  # the newer version changes things
    conn.execute("DELETE FROM chat")
    conn.commit()
    conn.close()
    result = _in_container(
        tmp_path, run.format(f"'restore', {str(backup)!r}, {str(path)!r}")
    )
    assert result.returncode == 0, result.stderr
    assert _rows(path) == before


@pytest.mark.parametrize("key, code", [(KEY, 0), ("", 1)])
def test_entrypoint_starts_open_webui_only_when_the_database_is_ready(
    chat_db, tmp_path, key, code
):
    result = _in_container(
        tmp_path,
        "import sys\n"
        "sys.exit(snflwr_chat_db.main(['run', sys.executable, '-c', 'print(\"started\")']))",
        CHAT_DB_ENCRYPTION_KEY=key,
    )
    assert result.returncode == code
    assert ("started" in result.stdout) is (code == 0)
    assert chat_db.exists() is (code == 0)


# --- wiring ------------------------------------------------------------------


def test_the_home_stack_uses_it():
    import yaml

    compose = yaml.safe_load(
        (ROOT / "docker/compose/docker-compose.home.yml").read_text()
    )
    service = compose["services"]["open-webui"]
    context = ROOT / "docker/compose" / service["build"]["context"]
    assert (context / "Dockerfile").is_file()
    assert (
        "CHAT_DB_ENCRYPTION_KEY=${CHAT_DB_ENCRYPTION_KEY:-}" in service["environment"]
    )
    # The upgrader, the image name and the version all follow one setting.
    assert service["image"].endswith(service["build"]["args"]["OWU_IMAGE_TAG"])


def test_sqlcipher_is_the_version_the_api_uses():
    wanted = "sqlcipher3-binary==0.6.0"
    assert wanted in (ROOT / "docker/open-webui/requirements.txt").read_text()
    lock = (ROOT / "requirements.lock").read_text()
    assert wanted in lock
    for line in (ROOT / "docker/open-webui/requirements.txt").read_text().splitlines():
        if "--hash" in line:
            assert line.split("sha256:")[1].split()[0] in lock
