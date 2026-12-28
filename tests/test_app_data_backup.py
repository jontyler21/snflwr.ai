"""Chats, chat logins, uploads and Study Vault notes are backed up and come back.

They are not in snflwr.ai's own database, so a backup of that alone would lose them.
Everything here is a real file: a live WAL database, real archives, the real script.
"""

import gzip
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
import yaml

import scripts.backup_database as bd
from config import system_config
from storage import app_data_backup as app_data
from storage import encrypted_db_adapter

ROOT = Path(__file__).parent.parent
CHAT_KEY = "ab" * 32
SECRET = "my dog is called Biscuit"

needs_sqlcipher = pytest.mark.skipif(
    not encrypted_db_adapter.SQLCIPHER_AVAILABLE, reason="SQLCipher is not installed"
)
both_kinds = pytest.mark.parametrize(
    "encrypted", [False, pytest.param(True, marks=needs_sqlcipher)]
)


def _open_chats(path, encrypted):
    if not encrypted:
        return sqlite3.connect(path)
    db = encrypted_db_adapter.sqlcipher.connect(str(path))
    db.execute(f"PRAGMA key = \"x'{CHAT_KEY}'\"")
    return db


def _make_chats(path, encrypted=False):
    """A database that is in use, with everything still in its -wal file."""
    db = _open_chats(path, encrypted)
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA wal_autocheckpoint = 0")
    db.execute("CREATE TABLE chat (id INTEGER PRIMARY KEY, chat TEXT)")
    db.execute("INSERT INTO chat (chat) VALUES (?)", (SECRET,))
    db.commit()
    return db


def _chats(path, encrypted=False):
    db = _open_chats(path, encrypted)
    try:
        return [row[0] for row in db.execute("SELECT chat FROM chat ORDER BY id")]
    finally:
        db.close()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home install: its own database, Open WebUI's data and the Study Vault."""
    data, chat, vault = tmp_path / "data", tmp_path / "chat", tmp_path / "vault"
    for folder in (data, chat, vault):
        folder.mkdir()
    monkeypatch.setattr(system_config, "APP_DATA_DIR", data)
    monkeypatch.setattr(system_config, "DB_PATH", data / "snflwr.db")
    monkeypatch.setattr(system_config, "DATABASE_TYPE", "sqlite")
    monkeypatch.setattr(system_config, "DB_ENCRYPTION_ENABLED", False)
    for name, value in {
        "BACKUP_PATH": str(tmp_path / "backups"),
        "KEY_BACKUP_ENABLED": "true",
        "MASTER_KEY_PASSPHRASE": "a passphrase for the tests",
        "OWUI_BACKUP_ENABLED": "true",
        "OWUI_DATA_PATH": str(chat),
        "VAULT_PATH": str(vault),
        "CHAT_DB_ENCRYPTION_KEY": CHAT_KEY,
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("MASTER_KEY_FILE", "OWUI_PG_BACKUP_ENABLED", "OFFHOST_BACKUP_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(app_data, "key_opens_data", lambda manager: True)
    monkeypatch.setattr("storage.key_backup.key_opens_data", lambda manager: True)

    db = sqlite3.connect(data / "snflwr.db")
    db.execute("CREATE TABLE accounts (id INTEGER)")
    db.commit()
    db.close()
    (vault / "mia").mkdir()
    (vault / "mia" / "fractions.md").write_text(f"# Fractions\n{SECRET}")
    (vault / "index.md").write_text("welcome")
    return tmp_path


def _saved(home, kind):
    return sorted((home / "backups").glob(f"snflwr_{kind}_[0-9]*"))


def _wipe(folder):
    subprocess.run(["find", str(folder), "-mindepth", "1", "-delete"], check=True)


# ---------------------------------------------------------------------------
# the whole run
# ---------------------------------------------------------------------------


@both_kinds
def test_everything_comes_back_after_losing_the_computer(home, encrypted):
    live = _make_chats(home / "chat" / "webui.db", encrypted)
    (home / "chat" / "uploads").mkdir()
    (home / "chat" / "uploads" / "worksheet.pdf").write_bytes(b"%PDF" + b"\x00\xff" * 9)

    assert bd.DatabaseBackup().run_backup() is True
    live.close()
    [key] = _saved(home, "key")
    stamp = key.name.split("_", 2)[2].split(".")[0]

    for folder in ("data", "chat", "vault"):
        _wipe(home / folder)
    assert bd.restore_run(bd.DatabaseBackup(), stamp) is True

    assert (home / "data" / "snflwr.db").exists()
    assert _chats(home / "chat" / "webui.db", encrypted) == [SECRET]
    assert (home / "chat" / "uploads" / "worksheet.pdf").read_bytes()[-1] == 0xFF
    assert SECRET in (home / "vault" / "mia" / "fractions.md").read_text()
    assert (home / "vault" / "index.md").read_text() == "welcome"
    assert not list(home.rglob("*.restore")) + list(home.rglob(".snflwr*"))


@both_kinds
def test_nothing_readable_is_in_the_backups(home, encrypted):
    live = _make_chats(home / "chat" / "webui.db", encrypted)
    assert bd.DatabaseBackup().run_backup() is True
    live.close()
    files = [p for p in (home / "backups").iterdir()]
    assert {bd._kind(p) for p in files} == {"sqlite", "key", "webui", "vault"}
    for path in files:
        content = path.read_bytes()
        assert SECRET.encode() not in content
        if bd._kind(path) in ("webui", "vault"):
            # Compressed is not encrypted: neither format may be recognisable.
            assert not content.startswith((b"SQLite format 3", b"\x1f\x8b"))
            assert path.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("missing", ["database", "folder"])
def test_missing_chats_fail_the_run_but_not_the_rest(home, monkeypatch, missing):
    if missing == "folder":
        monkeypatch.setenv("OWUI_DATA_PATH", str(home / "nowhere"))
    manager = bd.DatabaseBackup()
    alerts = []
    monkeypatch.setattr(manager, "_alert_operator_failure", alerts.append)
    assert manager.run_backup() is False
    assert "Open WebUI chats" in alerts[0]
    assert _saved(home, "sqlite") and _saved(home, "vault") and _saved(home, "key")


def test_a_vault_that_is_not_mounted_is_reported(home, monkeypatch):
    monkeypatch.setenv("VAULT_PATH", str(home / "nowhere"))
    ok, reason = bd.DatabaseBackup().backup_study_vault()
    assert not ok and "does not exist here" in reason


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_a_folder_that_cannot_be_read_is_not_taken_for_empty(home):
    _wipe(home / "vault")
    (home / "vault" / "mia").mkdir(mode=0)
    ok, reason = bd.DatabaseBackup().backup_study_vault()
    assert not ok and "Permission denied" in reason


def test_an_unexpected_error_does_not_stop_the_rest(home, monkeypatch):
    def broken(*args):
        raise RuntimeError("surprise")

    monkeypatch.setattr(app_data, "backup_chat_database", broken)
    assert bd.DatabaseBackup().run_backup() is False
    assert _saved(home, "vault") and _saved(home, "key")


def test_an_empty_vault_is_not_a_failure(home):
    _wipe(home / "vault")
    assert bd.DatabaseBackup().backup_study_vault() is None


def test_a_key_that_is_not_the_apps_is_never_used(home, monkeypatch):
    """A worker without the API's data folder makes a key that would open nothing."""
    monkeypatch.setattr(app_data, "key_opens_data", lambda manager: False)
    ok, reason = bd.DatabaseBackup().backup_study_vault()
    assert not ok and "must use the same key file" in reason
    assert not _saved(home, "vault")


def test_a_broken_main_database_does_not_stop_the_chats_from_being_saved(
    home, monkeypatch
):
    def broken(manager):
        raise sqlite3.DatabaseError("malformed")

    monkeypatch.setattr(app_data, "key_opens_data", broken)
    (home / "data" / "snflwr.db").write_bytes(b"SQLite format 3\x00" + b"x" * 5000)
    live = _make_chats(home / "chat" / "webui.db")
    assert bd.DatabaseBackup().run_backup() is False
    live.close()
    assert _saved(home, "webui") and _saved(home, "vault")
    assert not _saved(home, "sqlite")


# ---------------------------------------------------------------------------
# webui.db
# ---------------------------------------------------------------------------


@both_kinds
def test_database_of_a_stopped_open_webui_is_saved(home, encrypted):
    """After a clean stop there is no -wal file, and the folder is read-only."""
    chat = home / "chat"
    _make_chats(chat / "webui.db", encrypted).close()
    assert os.listdir(chat) == ["webui.db"]
    assert bd.DatabaseBackup().backup_open_webui()["webui"][0] is True
    assert os.listdir(chat) == ["webui.db"]


def test_a_damaged_database_is_not_saved(home):
    live = _make_chats(home / "chat" / "webui.db")
    live.executemany("INSERT INTO chat (chat) VALUES (?)", [("x" * 900,)] * 200)
    live.commit()
    live.close()
    with open(home / "chat" / "webui.db", "r+b") as f:
        f.seek(3 * 4096)
        f.write(b"\xff" * 8192)
    ok, reason = bd.DatabaseBackup().backup_open_webui()["webui"]
    assert not ok and "webui.db" in reason
    assert not list((home / "backups").iterdir())


@needs_sqlcipher
@pytest.mark.parametrize("key", ["", "not hex", "cd" * 32])
def test_an_encrypted_database_needs_its_key(home, monkeypatch, key):
    live = _make_chats(home / "chat" / "webui.db", encrypted=True)
    monkeypatch.setenv("CHAT_DB_ENCRYPTION_KEY", key)
    ok, reason = bd.DatabaseBackup().backup_open_webui()["webui"]
    live.close()
    assert not ok and reason
    assert not list((home / "backups").iterdir())


def test_on_postgres_a_leftover_webui_db_is_ignored(home, monkeypatch):
    monkeypatch.setenv("OWUI_PG_BACKUP_ENABLED", "true")
    (home / "chat" / "webui.db").write_bytes(b"left behind by the move")
    assert bd.DatabaseBackup().backup_open_webui() == {}


def test_a_restore_can_be_undone_with_chats_that_were_only_in_the_wal(
    home, monkeypatch
):
    target = home / "chat" / "webui.db"
    _make_chats(target).close()
    manager = bd.DatabaseBackup()
    _, saved = manager.backup_open_webui()["webui"]

    live = _open_chats(target, False)
    live.execute("PRAGMA wal_autocheckpoint = 0")
    live.execute("INSERT INTO chat (chat) VALUES ('written later')")
    live.commit()
    # As after a crash: the newest chat is only in the -wal file.
    stale = {p.name: p.read_bytes() for p in (home / "chat").iterdir()}
    live.close()
    for name, content in stale.items():
        (home / "chat" / name).write_bytes(content)

    assert bd.restore_file(manager, Path(saved)) is True
    assert os.listdir(home / "chat") == ["webui.db"]
    assert _chats(target) == [SECRET]

    [aside] = _saved(home, "replaced_webui")
    monkeypatch.setattr(manager, "_stamp", lambda: "20990101_000000")
    assert bd.restore_file(manager, aside) is True
    assert os.listdir(home / "chat") == ["webui.db"]
    assert _chats(target) == [SECRET, "written later"]


@needs_sqlcipher
def test_a_backup_that_does_not_open_changes_nothing(home, monkeypatch):
    target = home / "chat" / "webui.db"
    _make_chats(target, encrypted=True).close()
    manager = bd.DatabaseBackup()
    _, saved = manager.backup_open_webui()["webui"]
    before = target.read_bytes()
    monkeypatch.setenv("CHAT_DB_ENCRYPTION_KEY", "cd" * 32)
    assert bd.restore_file(manager, Path(saved)) is False
    assert target.read_bytes() == before and os.listdir(home / "chat") == ["webui.db"]


# ---------------------------------------------------------------------------
# folders
# ---------------------------------------------------------------------------


def test_restoring_notes_replaces_them_and_keeps_the_old_ones(home):
    manager = bd.DatabaseBackup()
    _, saved = manager.backup_study_vault()
    (home / "vault" / "mia" / "fractions.md").write_text("changed")
    (home / "vault" / "leo").mkdir()
    (home / "vault" / "leo" / "new.md").write_text("newer note")

    assert bd.restore_file(manager, Path(saved)) is True
    assert SECRET in (home / "vault" / "mia" / "fractions.md").read_text()
    assert not (home / "vault" / "leo").exists()
    assert bd.DatabaseBackup().verify_backup(saved) == (
        True,
        f"OK — 2 files readable ({Path(saved).name})",
    )

    [aside] = _saved(home, "replaced_vault")
    assert bd.DatabaseBackup().verify_backup(aside)[0] is True
    assert bd.restore_file(manager, aside) is True
    assert (home / "vault" / "leo" / "new.md").read_text() == "newer note"


def test_an_archive_from_an_older_version_is_not_taken_for_the_database(home):
    old = _expired(home, "snflwr_owui_20250101_000000.tar.gz")
    before = (home / "data" / "snflwr.db").read_bytes()
    assert bd.restore_file(bd.DatabaseBackup(), old) is False
    assert (home / "data" / "snflwr.db").read_bytes() == before


def test_a_damaged_archive_changes_nothing(home):
    manager = bd.DatabaseBackup()
    _, saved = manager.backup_study_vault()
    Path(saved).write_bytes(Path(saved).read_bytes()[:-5])
    assert manager.verify_backup(saved)[0] is False
    assert bd.restore_file(manager, Path(saved)) is False
    assert sorted(os.listdir(home / "vault")) == ["index.md", "mia"]
    assert not _saved(home, "replaced_vault")


def test_links_are_left_out(home):
    """A link in the vault must not pull other files into the backup."""
    (home / "outside.txt").write_text("not a note")
    (home / "vault" / "link.md").symlink_to(home / "outside.txt")
    manager = bd.DatabaseBackup()
    _, saved = manager.backup_study_vault()
    assert bd.restore_file(manager, Path(saved)) is True
    assert not (home / "vault" / "link.md").is_symlink()


def test_a_note_deleted_during_the_backup_is_retried(home, monkeypatch):
    real, calls = app_data._write_archive, []

    def first_fails(*args):
        calls.append(args)
        if len(calls) == 1:
            raise FileNotFoundError("fractions.md")
        real(*args)

    monkeypatch.setattr(app_data, "_write_archive", first_fails)
    assert bd.DatabaseBackup().backup_study_vault()[0] is True


# ---------------------------------------------------------------------------
# expiry: deleted children must disappear from the backups too
# ---------------------------------------------------------------------------


def _expired(home, name):
    path = home / "backups" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("old")
    os.utime(path, (0, 0))
    return path


def test_every_kind_expires_also_after_it_was_turned_off(home, monkeypatch):
    monkeypatch.setenv("OWUI_BACKUP_ENABLED", "false")
    old = [
        _expired(home, f"snflwr_{name}")
        for name in (
            "webui_20200101_000000.db",
            "uploads_20200101_000000.tar.gz.sealed",
            "vault_20200101_000000.tar.gz.sealed",
            "replaced_vault_20200101_000000.tar.gz.sealed",
            "owui_20200101_000000.tar.gz",
        )
    ]
    aside = home / "data" / "snflwr.db.pre-restore"
    aside.write_text("old")
    os.utime(aside, (0, 0))
    assert bd.DatabaseBackup().run_backup() is True
    assert not [p for p in (*old, aside) if p.exists()]


def test_only_the_newest_of_a_failing_kind_outlives_its_time(home, monkeypatch):
    """webui.db is missing, so its last backup may be the only copy left."""
    older = _expired(home, "snflwr_webui_20200101_000000.db")
    newest = _expired(home, "snflwr_webui_20200102_000000.db")
    vault = _expired(home, "snflwr_vault_20200102_000000.tar.gz.sealed")
    monkeypatch.setenv("OFFHOST_BACKUP_ENABLED", "true")
    monkeypatch.setenv("RCLONE_REMOTE", "b2:backups")
    commands = []
    monkeypatch.setattr(bd.shutil, "which", lambda name: name)
    monkeypatch.setattr(
        bd.subprocess,
        "run",
        lambda cmd, **kw: commands.append(cmd) or subprocess.CompletedProcess(cmd, 0),
    )
    assert bd.DatabaseBackup().run_backup() is False
    assert newest.exists() and not older.exists() and not vault.exists()
    [prune] = [cmd for cmd in commands if cmd[1] == "delete"]
    assert newest.name in prune and older.name not in prune


def test_a_replaced_database_is_kept_from_the_restore_on(home):
    manager = bd.DatabaseBackup()
    ok, saved = manager.backup_sqlite()
    assert ok
    os.utime(home / "data" / "snflwr.db", (0, 0))  # not written to for a long time
    assert bd.restore_sqlite(Path(saved))
    manager.cleanup_old_backups()
    assert (home / "data" / "snflwr.db.pre-restore").exists()


def test_a_damaged_backup_leaves_the_live_database_as_it_was(home):
    """The app stopped without emptying the WAL, which holds the newest rows."""
    live = home / "data" / "snflwr.db"
    running = home / "running.db"
    with closing(sqlite3.connect(running)) as app:
        app.execute("PRAGMA journal_mode=WAL")
        app.execute("CREATE TABLE newest (name TEXT)")
        app.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        app.execute("INSERT INTO newest VALUES ('Ada')")
        app.commit()
        for suffix in ("", "-wal"):
            shutil.copy(f"{running}{suffix}", f"{live}{suffix}")

    backup = home / "snflwr_sqlite_20260131_030000.db.gz"
    backup.write_bytes(gzip.compress(b"a database" * 1000)[:-20])
    assert bd.restore_sqlite(backup) is False
    assert not list(home.glob(".*.partial"))
    with closing(sqlite3.connect(live)) as after:
        assert after.execute("SELECT name FROM newest").fetchall() == [("Ada",)]


# ---------------------------------------------------------------------------
# one run, as a set
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("stamp", ["", "*", "../x", "20200101_000000"])
def test_restore_run_refuses_a_time_without_a_backup(home, stamp):
    assert bd.restore_run(bd.DatabaseBackup(), stamp) is False


def test_restore_run_stops_at_the_first_failure(home, monkeypatch):
    live = _make_chats(home / "chat" / "webui.db")
    assert bd.DatabaseBackup().run_backup() is True
    live.close()
    order = []

    def restore(manager, path):
        order.append(bd._kind(path))
        return bd._kind(path) != "webui"

    monkeypatch.setattr(bd, "restore_file", restore)
    stamp = _saved(home, "key")[0].name.split("_", 2)[2].split(".")[0]
    assert bd.restore_run(bd.DatabaseBackup(), stamp) is False
    assert order == ["key", "sqlite", "webui"]


def test_pull_run_reports_when_nothing_was_there(home, monkeypatch):
    monkeypatch.setenv("RCLONE_REMOTE", "b2:backups")
    monkeypatch.setattr(bd.shutil, "which", lambda name: name)
    monkeypatch.setattr(
        bd.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)
    )
    ok, reason = bd.DatabaseBackup().pull_offhost_run("20200101_000000")
    assert not ok and "nothing from 20200101_000000" in reason


# ---------------------------------------------------------------------------
# the shipped stacks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "file,service", [("home", "backup-cron"), ("", "celery-worker")]
)
def test_compose_gives_the_backup_everything_it_has_to_save(file, service):
    name = f"docker-compose{'.' + file if file else ''}.yml"
    services = yaml.safe_load((ROOT / "docker/compose" / name).read_text())["services"]
    backup, restore = services[service], services["restore"]
    env = dict(item.split("=", 1) for item in backup["environment"])
    assert env["VAULT_PATH"] == "/app/data/vault"
    assert env["OWUI_BACKUP_ENABLED"] == "${OWUI_BACKUP_ENABLED:-true}"
    # It sends the daily digest too, whose times are the family's.
    assert env["SNFLWR_TIMEZONE"] == "${SNFLWR_TIMEZONE:-}"
    assert "snflwr-vault-data:/app/data/vault" in backup["volumes"]
    # Read-only for the nightly job, writable only for the restore service.
    assert "open-webui-data:/open-webui-data:ro" in backup["volumes"]
    assert restore["extends"] == {"service": service}
    assert restore["profiles"] == ["restore"]
    assert "open-webui-data:/open-webui-data" in restore["volumes"]
