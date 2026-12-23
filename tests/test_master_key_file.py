"""MASTER_KEY_FILE: one master key, provided from outside, shared by every process.

Without it each process creates a key in its own data directory. Where processes
do not share that directory (one Kubernetes pod per API copy), each would encrypt
children's data with a key the others do not have.
"""

import base64
import os

import pytest
from cryptography.fernet import Fernet

from config import system_config
from storage.encryption import EncryptionManager

# Contains both '-' and '_', so it exercises the URL-safe alphabet every time.
URLSAFE_KEY = base64.urlsafe_b64encode(b"\xfb\xff" * 16)


def _write_key(path, payload, mode=0o440):
    path.write_bytes(payload)
    path.chmod(mode)
    return path


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """The process's own data directory, where a key would be created by default."""
    directory = tmp_path / "data"
    directory.mkdir()
    monkeypatch.setattr(system_config, "APP_DATA_DIR", directory)
    monkeypatch.delenv("MASTER_KEY_FILE", raising=False)
    monkeypatch.delenv("MASTER_KEY_PASSPHRASE", raising=False)
    return directory


@pytest.fixture
def key_file(tmp_path, data_dir, monkeypatch):
    path = _write_key(tmp_path / "master-key", Fernet.generate_key())
    monkeypatch.setenv("MASTER_KEY_FILE", str(path))
    return path


def test_processes_with_separate_data_dirs_read_each_others_data(
    key_file, tmp_path, monkeypatch
):
    first = EncryptionManager()
    other_dir = tmp_path / "other-pod"
    other_dir.mkdir()
    monkeypatch.setattr(system_config, "APP_DATA_DIR", other_dir)
    second = EncryptionManager()

    assert second.decrypt_string(first.encrypt_string("Ada")) == "Ada"
    assert second.hmac_token("ada") == first.hmac_token("ada")


def test_no_key_is_created_in_the_data_dir(key_file, data_dir):
    EncryptionManager()
    assert list(data_dir.iterdir()) == []


def test_missing_file_stops_startup_and_is_not_created(
    data_dir, tmp_path, monkeypatch
):
    missing = tmp_path / "not-mounted"
    monkeypatch.setenv("MASTER_KEY_FILE", str(missing))

    with pytest.raises(RuntimeError, match="MASTER_KEY_FILE"):
        EncryptionManager()

    assert not missing.exists()
    assert list(data_dir.iterdir()) == []


@pytest.mark.parametrize(
    "payload",
    [b"", b"!" * 44, b"too-short", base64.b64encode(b"x" * 31)],
    ids=["empty", "not-base64", "too-short", "31-bytes"],
)
def test_invalid_key_stops_startup_and_is_left_untouched(key_file, payload):
    key_file.chmod(0o600)
    _write_key(key_file, payload)

    with pytest.raises(ValueError, match="Invalid master key format"):
        EncryptionManager()

    assert key_file.read_bytes() == payload


@pytest.mark.parametrize("mode", [0o400, 0o440, 0o600, 0o640])
def test_owner_and_group_readable_modes_are_accepted(key_file, mode):
    """Kubernetes grants a non-root pod access to a Secret through its group."""
    key_file.chmod(mode)
    assert EncryptionManager()._get_master_key().encode() == key_file.read_bytes()


@pytest.mark.parametrize("mode", [0o444, 0o460, 0o644, 0o660])
def test_world_access_or_group_write_is_refused(key_file, mode):
    key_file.chmod(mode)
    with pytest.raises(RuntimeError, match="permissive"):
        EncryptionManager()


def test_trailing_newline_is_ignored(key_file):
    original = EncryptionManager()
    key_file.chmod(0o600)
    _write_key(key_file, key_file.read_bytes() + b"\n")

    assert EncryptionManager().hmac_token("ada") == original.hmac_token("ada")


@pytest.mark.parametrize("passphrase", [None, "correct-horse-battery-staple"])
def test_key_from_an_existing_install_keeps_its_data_readable(
    data_dir, tmp_path, monkeypatch, passphrase
):
    if passphrase:
        monkeypatch.setenv("MASTER_KEY_PASSPHRASE", passphrase)
    before = EncryptionManager()
    stored = before.encrypt_string("Ada")
    local_key = data_dir / ".encryption_key"
    moved = _write_key(tmp_path / "moved", local_key.read_bytes())
    local_key.unlink()
    monkeypatch.setenv("MASTER_KEY_FILE", str(moved))

    after = EncryptionManager()

    assert after.decrypt_string(stored) == "Ada"
    assert after.hmac_token("ada") == before.hmac_token("ada")


def test_urlsafe_key_keeps_the_same_search_hashes_when_moved(
    data_dir, tmp_path, monkeypatch
):
    local_key = _write_key(data_dir / ".encryption_key", URLSAFE_KEY, 0o600)
    before = EncryptionManager()
    stored = before.encrypt_string("Ada")
    local_key.unlink()
    monkeypatch.setenv(
        "MASTER_KEY_FILE", str(_write_key(tmp_path / "moved", URLSAFE_KEY))
    )

    after = EncryptionManager()

    assert after.decrypt_string(stored) == "Ada"
    assert after.hmac_token("ada") == before.hmac_token("ada")


def test_explicit_key_dir_ignores_the_setting(key_file, tmp_path):
    own_dir = tmp_path / "own"
    manager = EncryptionManager(own_dir)
    assert manager.key_file == own_dir / ".encryption_key"
    assert manager._get_master_key().encode() != key_file.read_bytes()


@pytest.mark.parametrize("value", [None, "", "  "])
def test_unset_or_blank_setting_keeps_the_default_location(
    data_dir, monkeypatch, value
):
    if value is not None:
        monkeypatch.setenv("MASTER_KEY_FILE", value)
    manager = EncryptionManager()
    assert manager.key_file == data_dir / ".encryption_key"
    assert os.stat(manager.key_file).st_mode & 0o777 == 0o600


def test_key_file_reports_the_provided_path(key_file):
    assert EncryptionManager().key_file == key_file
