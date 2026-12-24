"""Processes that start together on an empty data directory share one key.

The API and the background workers start at the same moment on a new
installation. If each kept a key of its own, whatever the losing process had
encrypted could never be read again.
"""

import errno
import multiprocessing
import os
import stat

import pytest

from storage import encryption
from storage.encryption import EncryptionManager

PROCESSES = 4
TIMEOUT_S = 60


def _start_and_encrypt(key_dir, barrier, results):
    barrier.wait(TIMEOUT_S)
    try:
        manager = EncryptionManager(key_dir=key_dir)
        results.put((manager._get_master_key(), manager.encrypt_string("hello")))
    except Exception as exc:  # reported to the parent process, which fails the test
        results.put((f"error: {exc!r}", ""))


@pytest.mark.parametrize("passphrase", ["", "a passphrase"])
def test_processes_starting_together_share_one_key(tmp_path, monkeypatch, passphrase):
    key_dir = tmp_path / "shared"
    key_dir.mkdir()
    monkeypatch.setenv("MASTER_KEY_PASSPHRASE", passphrase)
    # Importing the app creates a key too. Keep it away from the one tested here.
    monkeypatch.setenv("SNFLWR_DATA_DIR", str(tmp_path / "import"))
    # New interpreters, as in a real start. A fork of this process could inherit a
    # lock that one of its threads holds, and wait for it forever.
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(PROCESSES)
    results = context.Queue()
    processes = [
        context.Process(target=_start_and_encrypt, args=(key_dir, barrier, results))
        for _ in range(PROCESSES)
    ]
    for process in processes:
        process.start()
    outcomes = [results.get(timeout=TIMEOUT_S) for _ in processes]
    for process in processes:
        process.join(TIMEOUT_S)

    assert len({key for key, _ in outcomes}) == 1, outcomes
    later = EncryptionManager(key_dir=key_dir)
    assert [later.decrypt_string(token) for _, token in outcomes] == [
        "hello"
    ] * PROCESSES


def _another_process_wins(monkeypatch, key_dir):
    """Have a second process store its key just before this one stores its own."""
    winner = {}
    original = EncryptionManager._save_master_key

    def save(self):
        if not winner:
            winner["manager"] = None  # the nested manager saves normally
            winner["manager"] = EncryptionManager(key_dir=key_dir)
        original(self)

    monkeypatch.setattr(EncryptionManager, "_save_master_key", save)
    return winner


@pytest.mark.parametrize("hard_links", [True, False])
def test_an_existing_key_is_never_replaced(tmp_path, monkeypatch, hard_links):
    if not hard_links:

        def unsupported(*_args, **_kwargs):
            raise OSError(errno.EPERM, "hard links are not supported")

        monkeypatch.setattr(encryption.os, "link", unsupported)
    winner = _another_process_wins(monkeypatch, tmp_path)

    loser = EncryptionManager(key_dir=tmp_path)

    assert loser._get_master_key() == winner["manager"]._get_master_key()
    assert [path.name for path in tmp_path.iterdir()] == [".encryption_key"]


def test_the_key_file_is_complete_and_private_when_it_appears(tmp_path, monkeypatch):
    seen = []
    original = os.link

    def link(source, target, **kwargs):
        seen.append((os.path.getsize(source), stat.S_IMODE(os.stat(source).st_mode)))
        original(source, target, **kwargs)

    monkeypatch.setattr(encryption.os, "link", link)
    monkeypatch.delenv("MASTER_KEY_PASSPHRASE", raising=False)

    EncryptionManager(key_dir=tmp_path)

    assert seen == [(44, 0o600)]
