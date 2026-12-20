"""Regression tests for Vertical Audit Slice 6: SQLCipher, PII-at-Rest & Concurrency."""

import concurrent.futures
import secrets
from datetime import datetime, timezone
from pathlib import Path

import pytest

from core.profile_manager import ProfileManager
from safety.safety_monitor import SafetyMonitor
from storage.database import DatabaseManager
from storage.encrypted_db_adapter import SQLCIPHER_AVAILABLE, EncryptedSQLiteAdapter


@pytest.mark.skipif(not SQLCIPHER_AVAILABLE, reason="SQLCipher not installed")
def test_sqlcipher_encrypts_at_rest_and_rejects_wrong_key_cleanly(tmp_path):
    db_file = tmp_path / "encrypted.db"
    good_key = "test-ferpa-sqlcipher-key-2026-0123456789abcdef"
    wrong_key = "wrong-ferpa-sqlcipher-key-2026-fedcba9876543210"

    adapter = EncryptedSQLiteAdapter(db_file, encryption_key=good_key)
    adapter.connect()
    adapter.execute_write(
        "CREATE TABLE secrets (id INTEGER PRIMARY KEY, val TEXT)"
    )
    adapter.execute_write("INSERT INTO secrets (val) VALUES (?)", ("SensitiveChildNameXYZ",))
    adapter.close()

    # Raw bytes on disk must NOT start with SQLite magic header or contain plaintext
    raw = db_file.read_bytes()
    assert not raw.startswith(b"SQLite format 3")
    assert b"SensitiveChildNameXYZ" not in raw

    # Opening with wrong key must raise clean ValueError and not leave dangling handle
    bad_adapter = EncryptedSQLiteAdapter(db_file, encryption_key=wrong_key)
    with pytest.raises(ValueError, match="Unable to decrypt database"):
        bad_adapter.connect()
    assert bad_adapter.connection is None


def test_safety_monitor_get_child_profile_name_decrypts_real_sqlite_row(tmp_path):
    db_file = tmp_path / "slice6_names.db"
    db = object.__new__(DatabaseManager)
    db.__init__(db_path=db_file, db_type="sqlite")
    db.initialize_database()
    try:
        now = datetime.now(timezone.utc).isoformat()
        parent_id = secrets.token_hex(16)
        db.execute_write(
            "INSERT INTO accounts (parent_id, username, password_hash, device_id, created_at, role) "
            "VALUES (?, ?, ?, ?, ?, 'parent')",
            (parent_id, "p6@example.com", "hash", secrets.token_hex(8), now),
        )
        pm = ProfileManager(db)
        profile = pm.create_profile(
            parent_id=parent_id,
            name="Elena Martinez",
            age=10,
            grade="5",
        )

        # Raw column in DB must NOT contain plaintext name
        raw_row = db.execute_query(
            "SELECT name, encrypted_name FROM child_profiles WHERE profile_id = ?",
            (profile.profile_id,),
        )[0]
        assert raw_row["name"] != "Elena Martinez"
        assert raw_row["encrypted_name"]

        # SafetyMonitor._get_child_profile_name() MUST decrypt sqlite3.Row properly
        mon = SafetyMonitor.__new__(SafetyMonitor)
        mon.db = db
        assert mon._get_child_profile_name(profile.profile_id) == "Elena Martinez"
    finally:
        db.close()


def test_sqlite_concurrent_multithreaded_writes_succeed_with_wal(tmp_path):
    db_file = tmp_path / "slice6_conc.db"
    db = object.__new__(DatabaseManager)
    db.__init__(db_path=db_file, db_type="sqlite")
    db.initialize_database()
    try:
        errors = []

        def worker(idx: int):
            try:
                for step in range(10):
                    db.execute_write(
                        "INSERT INTO audit_log "
                        "(timestamp, event_type, user_id, user_type, action, details, success) "
                        "VALUES (?, ?, ?, ?, ?, ?, 1)",
                        ("2026-12-20T00:00:00Z", "slice6_stress", f"u{idx}", "parent", f"a{step}", "{}"),
                    )
            except Exception as exc:
                errors.append(exc)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(worker, range(8)))

        assert not errors, f"Concurrent write errors: {errors}"
        count = db.execute_query(
            "SELECT COUNT(*) as c FROM audit_log WHERE event_type = 'slice6_stress'"
        )[0]["c"]
        assert count == 80
    finally:
        db.close()
