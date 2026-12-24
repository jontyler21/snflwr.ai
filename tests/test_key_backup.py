"""The master key travels with every backup, locked, and can be put back.

A database backup has names, emails and chats only as ciphertext. The key was in no
backup, so after losing the server a perfect restore could not be read by anyone.
"""

import gzip
import stat
from pathlib import Path

import pytest

import storage.encryption as enc
from storage.encryption import EncryptionManager
from storage.key_backup import KeyBackupError, restore_locked_key, write_locked_key

PASSPHRASE = "correct horse battery staple"


@pytest.fixture(autouse=True)
def install(tmp_path, monkeypatch):
    """An installation with an empty data directory and an empty database."""
    from config import system_config
    from storage.database import DatabaseManager

    # The KDF is slow by design and not under test here.
    monkeypatch.setattr(enc, "_WRAPPED_KEY_KDF_ITERATIONS", 1000)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(system_config, "APP_DATA_DIR", data)
    monkeypatch.setattr(system_config, "DB_PATH", data / "snflwr.db")
    monkeypatch.delenv("MASTER_KEY_FILE", raising=False)
    monkeypatch.delenv("MASTER_KEY_PASSPHRASE", raising=False)
    db = DatabaseManager(data / "snflwr.db")
    db.initialize_database()
    monkeypatch.setattr("storage.database.db_manager", db)
    yield db
    db.close()


def _add_account(db, manager):
    db.execute_write(
        "INSERT INTO accounts (parent_id, username, password_hash, device_id, "
        "created_at, encrypted_email) VALUES (?, ?, ?, ?, ?, ?)",
        ("p", "p", "x", "d", "2026-01-01", manager.encrypt_string("p@example.org")),
    )


def _key(path):
    return EncryptionManager(key_dir=path.parent)._get_master_key()


@pytest.fixture
def locked(install, tmp_path, monkeypatch):
    """A locked copy made on an older install, whose own key file is not locked."""
    manager = EncryptionManager()
    _add_account(install, manager)
    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", PASSPHRASE)
    copy = tmp_path / "snflwr_key_x.locked"
    write_locked_key(copy)
    return copy, manager


# --- making the copy -------------------------------------------------------


def test_copy_opens_with_the_passphrase_and_nothing_else(locked, tmp_path, monkeypatch):
    copy, manager = locked
    as_key_file = tmp_path / "elsewhere" / ".encryption_key"
    as_key_file.parent.mkdir()
    as_key_file.write_bytes(copy.read_bytes())
    as_key_file.chmod(0o600)
    assert _key(as_key_file) == manager._get_master_key()

    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", "some other passphrase")
    with pytest.raises(RuntimeError, match="wrong MASTER_KEY_PASSPHRASE"):
        _key(as_key_file)


def test_copy_holds_neither_key_nor_passphrase_and_is_private(locked):
    copy, manager = locked
    content = copy.read_bytes()
    assert manager._get_master_key().encode() not in content
    assert PASSPHRASE.encode() not in content
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600


def test_key_in_use_is_not_touched(install, tmp_path, monkeypatch):
    manager = EncryptionManager()
    before = manager.key_file.read_bytes()
    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", PASSPHRASE)
    write_locked_key(tmp_path / "copy.locked")
    assert manager.key_file.read_bytes() == before


def test_provided_key_file_is_the_one_backed_up(install, tmp_path, monkeypatch):
    provided = tmp_path / "secret" / ".encryption_key"
    provided.parent.mkdir()
    expected = EncryptionManager(key_dir=provided.parent)._get_master_key()
    monkeypatch.setenv("MASTER_KEY_FILE", str(provided))
    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", PASSPHRASE)
    copy = tmp_path / "copy.locked"
    write_locked_key(copy)
    monkeypatch.setenv("MASTER_KEY_FILE", str(copy))
    assert EncryptionManager()._get_master_key() == expected


def _example_passphrase():
    """What an operator who copied the example file and changed nothing would have."""
    example = Path(__file__).parents[1] / ".env.production.example"
    (line,) = [
        line
        for line in example.read_text().splitlines()
        if line.startswith("MASTER_KEY_PASSPHRASE=")
    ]
    return line.partition("=")[2]


@pytest.mark.parametrize(
    "passphrase,reason",
    [("", "not set"), ("short", "too weak"), (_example_passphrase(), "is public")],
)
def test_no_copy_without_a_usable_passphrase(
    install, tmp_path, monkeypatch, passphrase, reason
):
    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", passphrase)
    with pytest.raises(KeyBackupError, match=reason):
        write_locked_key(tmp_path / "copy.locked")


def test_a_key_that_does_not_open_the_data_is_refused(install, tmp_path, monkeypatch):
    """A worker without the API's data volume creates a key of its own."""
    other = tmp_path / "api"
    other.mkdir()
    _add_account(install, EncryptionManager(key_dir=other))
    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", PASSPHRASE)
    copy = tmp_path / "copy.locked"
    with pytest.raises(KeyBackupError, match="does not open the data"):
        write_locked_key(copy)
    assert not copy.exists()


def test_a_copy_that_does_not_open_leaves_no_file(install, tmp_path, monkeypatch):
    import storage.key_backup as kb

    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", PASSPHRASE)
    monkeypatch.setattr(kb, "_open_with_app", lambda payload: "another key")
    folder = tmp_path / "backups"
    folder.mkdir()
    with pytest.raises(KeyBackupError, match="different key"):
        write_locked_key(folder / "copy.locked")
    assert list(folder.iterdir()) == []


# --- putting it back -------------------------------------------------------


@pytest.fixture
def new_server(locked, tmp_path, monkeypatch):
    from config import system_config

    data = tmp_path / "new"
    data.mkdir()
    monkeypatch.setattr(system_config, "APP_DATA_DIR", data)
    return locked[0], data / ".encryption_key", locked[1]._get_master_key()


def test_restored_key_is_the_original(new_server):
    copy, target, original = new_server
    assert "restored" in restore_locked_key(copy)
    assert _key(target) == original
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_restoring_twice_changes_nothing(new_server):
    copy, target, _ = new_server
    restore_locked_key(copy)
    assert "already holds this key" in restore_locked_key(copy)
    assert [p.name for p in target.parent.iterdir()] == [target.name]


@pytest.mark.parametrize("current_passphrase", [PASSPHRASE, "a passphrase nobody has"])
def test_a_different_key_is_moved_aside_not_deleted(
    new_server, monkeypatch, current_passphrase
):
    copy, target, original = new_server
    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", current_passphrase)
    EncryptionManager()
    replaced = target.read_bytes()
    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", PASSPHRASE)

    restore_locked_key(copy)
    assert _key(target) == original
    (aside,) = target.parent.glob(".encryption_key.replaced-*")
    assert aside.read_bytes() == replaced


@pytest.mark.parametrize(
    "problem", ["wrong passphrase", "no passphrase", "damaged", "raw"]
)
def test_a_copy_that_does_not_open_changes_nothing(new_server, monkeypatch, problem):
    copy, target, _ = new_server
    EncryptionManager()
    before = target.read_bytes()
    if problem == "wrong passphrase":
        monkeypatch.setenv("MASTER_KEY_PASSPHRASE", "some other passphrase")
    elif problem == "no passphrase":
        monkeypatch.delenv("MASTER_KEY_PASSPHRASE")
    elif problem == "damaged":
        copy.write_bytes(copy.read_bytes()[:-20])
    else:
        copy.write_bytes(b"A" * 44)
    with pytest.raises(KeyBackupError):
        restore_locked_key(copy)
    assert [p.name for p in target.parent.iterdir()] == [target.name]
    assert target.read_bytes() == before


def test_a_provided_key_file_is_never_written(new_server, monkeypatch):
    copy, target, _ = new_server
    monkeypatch.setenv("MASTER_KEY_FILE", "/run/secrets/master-key")
    with pytest.raises(KeyBackupError, match="MASTER_KEY_FILE is set"):
        restore_locked_key(copy)
    assert not target.exists()


# --- the backup run --------------------------------------------------------


@pytest.fixture
def run(install, tmp_path, monkeypatch):
    from scripts.backup_database import DatabaseBackup

    monkeypatch.setenv("BACKUP_PATH", str(tmp_path / "backups"))
    monkeypatch.setenv("OFFHOST_BACKUP_ENABLED", "true")
    alerts, uploaded = [], []
    monkeypatch.setattr(
        DatabaseBackup, "_alert_operator_failure", lambda self, why: alerts.append(why)
    )
    monkeypatch.setattr(
        DatabaseBackup,
        "upload_offhost",
        lambda self, *files: (uploaded.extend(files) or True, "uploaded"),
    )
    monkeypatch.setattr(DatabaseBackup, "prune_offhost", lambda self, keep: (True, ""))
    return lambda: DatabaseBackup().run_backup(), alerts, uploaded


def test_run_sends_the_locked_key_off_host(run, monkeypatch):
    start, alerts, uploaded = run
    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", PASSPHRASE)
    assert start() is True and alerts == []
    assert [f for f in uploaded if f.endswith(".locked")]
    for name in uploaded:
        data = (
            gzip.open(name).read() if name.endswith(".gz") else open(name, "rb").read()
        )
        assert PASSPHRASE.encode() not in data


def test_run_without_a_passphrase_saves_the_data_but_fails(run):
    start, alerts, uploaded = run
    assert start() is False
    assert "MASTER_KEY_PASSPHRASE is not set" in alerts[0]
    assert [f for f in uploaded if f.endswith(".db.gz")]


def test_run_succeeds_without_the_key_only_when_told_to(run, monkeypatch):
    start, alerts, uploaded = run
    monkeypatch.setenv("KEY_BACKUP_ENABLED", "false")
    assert start() is True and alerts == []
    assert not [f for f in uploaded if f.endswith(".locked")]


def test_cli_restore_recognises_a_locked_key(new_server, monkeypatch):
    import scripts.backup_database as bd

    copy, target, original = new_server
    named = copy.with_name("snflwr_key_20260101_000000.locked")
    copy.rename(named)
    monkeypatch.setattr(
        "sys.argv", ["backup_database.py", "restore", "--file", str(named)]
    )
    with pytest.raises(SystemExit) as exit_info:
        bd.main()
    assert exit_info.value.code == 0
    assert _key(target) == original
