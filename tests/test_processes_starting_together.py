"""The API's processes start at the same moment, and each one updates the database.

One of them has to do it while the others wait. Windows has no ``fcntl``, so there the
lock was left out without a word: some processes failed, and with them the start.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from database.migrations import runner
from storage.db_adapters import DB_ERRORS, SQLCIPHER_AVAILABLE
from storage.encrypted_db_adapter import EncryptedSQLiteAdapter
from utils.file_lock import file_lock

_ROOT = Path(__file__).parent.parent
_KEY = "a-key-for-this-test-only-0123456789abcdef"
_PROCESSES = 8

# Each process waits for the file "go", so that they really start together.
_START = """
import sys, time
from pathlib import Path
from types import SimpleNamespace

path, windows, encrypted = Path(sys.argv[1]), sys.argv[2] == "windows", sys.argv[3] == "encrypted"
if windows:
    sys.modules["fcntl"] = None  # an import of it raises ImportError, as on Windows

import os
from storage import db_adapters, encrypted_db_adapter
from database.migrations import runner

if windows:
    for module in (db_adapters, encrypted_db_adapter):
        module.os = SimpleNamespace(name="nt", getenv=os.getenv)

adapter = (
    encrypted_db_adapter.EncryptedSQLiteAdapter(path, encryption_key=sys.argv[4])
    if encrypted
    else db_adapters.SQLiteAdapter(path)
)
manager = SimpleNamespace(db_type="sqlite", db_path=path, adapter=adapter)
runner.discover()
path.with_name(f"ready-{os.getpid()}").touch()
while not path.with_name("go").exists():
    time.sleep(0.005)
print("APPLIED", *runner.upgrade("head", manager=manager))
# What a process does next, while others still wait for their turn.
adapter.close()
for _ in range(5):
    assert len(adapter.execute_query("SELECT version FROM schema_migrations")) > 1
    adapter.close()
"""


@pytest.mark.parametrize("system", ["linux", "windows"])
@pytest.mark.parametrize(
    "kind",
    [
        "plain",
        pytest.param(
            "encrypted",
            marks=pytest.mark.skipif(not SQLCIPHER_AVAILABLE, reason="no SQLCipher"),
        ),
    ],
)
def test_one_process_updates_the_database_and_the_others_wait(tmp_path, system, kind):
    path = tmp_path / "snflwr.db"
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", _START, str(path), system, kind, _KEY],
            cwd=_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        for _ in range(_PROCESSES)
    ]
    try:
        while len(list(tmp_path.glob("ready-*"))) < _PROCESSES:
            assert all(process.poll() is None for process in processes)
        (tmp_path / "go").touch()
        outputs = [process.communicate(timeout=120)[0] for process in processes]
    finally:
        for process in processes:
            process.kill()

    failed = [o for p, o in zip(processes, outputs) if p.returncode != 0]
    assert not failed, failed[0][-1500:]
    applied = [
        line.split()[1:]
        for output in outputs
        for line in output.splitlines()
        if line.startswith("APPLIED")
    ]
    everything = [migration.revision for migration in runner.discover()]
    assert sorted(applied) == [[]] * (_PROCESSES - 1) + [everything]


def test_the_lock_is_free_again_after_an_error(tmp_path):
    with pytest.raises(RuntimeError, match="broken"):
        with file_lock(tmp_path / "lock", 1):
            raise RuntimeError("broken")
    with file_lock(tmp_path / "lock", 0):
        with pytest.raises(TimeoutError, match="lock"):
            with file_lock(tmp_path / "lock", 0.1):
                pytest.fail("two had the lock")


def test_without_a_lock_file_the_work_still_starts(tmp_path):
    started = False
    with file_lock(tmp_path / "no such folder" / "lock", 1):
        started = True
    assert started


@pytest.mark.skipif(not SQLCIPHER_AVAILABLE, reason="no SQLCipher")
def test_a_database_in_use_is_not_called_a_wrong_key(tmp_path):
    path = tmp_path / "snflwr.db"
    writer = EncryptedSQLiteAdapter(path, encryption_key=_KEY)
    connection = writer.connect()
    connection.execute("PRAGMA journal_mode = DELETE")
    connection.execute("CREATE TABLE t (word TEXT)")
    connection.commit()
    connection.execute("BEGIN EXCLUSIVE")

    other = EncryptedSQLiteAdapter(path, encryption_key=_KEY)
    with pytest.raises(DB_ERRORS, match="locked"):
        other.connect()
    assert other.connection is None

    connection.rollback()
    assert other.execute_query("SELECT word FROM t") == []
    other.close()
    writer.close()
