"""Whoever changes the consent email in a way that matters asks the parents again."""

import re
from pathlib import Path

import pytest
from database.migrations import runner

from core.consent_notice import NOTICE_VERSION

MIGRATIONS = Path(runner.__file__).parent


def test_each_new_version_of_the_notice_asks_again_once():
    asking = [
        path.name
        for path in sorted(MIGRATIONS.glob("0*.py"))
        if re.search(r"^    ask_again\(cursor\)$", path.read_text(), re.MULTILINE)
    ]
    assert len(asking) == NOTICE_VERSION - 1, asking


@pytest.fixture
def older(each_database):
    """A database of the version before, with one child of each kind."""
    db = each_database
    runner.downgrade("0014", manager=db)
    db.execute_write(
        "INSERT INTO accounts (parent_id, username, password_hash, device_id, "
        "created_at) VALUES ('ana', 'ana', 'x', 'd1', '2026-12-01')"
    )
    for key, age, given, verified in (
        ("consented", 9, True, True),
        ("waiting", 9, False, False),
        ("teenager", 14, False, True),
    ):
        db.execute_write(
            "INSERT INTO child_profiles (profile_id, parent_id, name, age, grade, "
            "created_at, parental_consent_given, coppa_verified) "
            "VALUES (?, 'ana', 'x', ?, '4th', '2026-12-01', ?, ?)",
            (key, age, given, verified),
        )
    for number, (kind, valid) in enumerate(
        (("email_verification", True), ("email_verification", False), ("session", True))
    ):
        db.execute_write(
            "INSERT INTO auth_tokens (token_id, user_id, token_type, token_hash, "
            "created_at, expires_at, is_valid) "
            "VALUES (?, 'ana', ?, ?, '2026-12-01', '2027-12-01', ?)",
            (f"t{number}", kind, f"h{number}", valid),
        )
    return db


def _children(db):
    return {
        row["profile_id"]: (
            bool(row["parental_consent_given"]),
            bool(row["coppa_verified"]),
        )
        for row in db.execute_query("SELECT * FROM child_profiles")
    }


def test_the_upgrade_closes_and_keeps_what_was_given(older):
    assert runner.upgrade("0015", manager=older) == ["0015"]

    assert _children(older) == {
        "consented": (True, False),
        "waiting": (False, False),
        "teenager": (False, False),
    }
    left = older.execute_query("SELECT token_id FROM auth_tokens ORDER BY token_id")
    assert [row["token_id"] for row in left] == ["t1", "t2"]
    assert runner.upgrade("0015", manager=older) == []


def test_going_back_opens_the_chats_again(older):
    runner.upgrade(manager=older)
    runner.downgrade("0014", manager=older)

    assert _children(older)["consented"] == (True, True)
    assert _children(older)["waiting"] == (False, False)
