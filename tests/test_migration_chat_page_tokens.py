"""0016 forgets the administrators' sign-ins to the chat page and nothing else."""

from database.migrations import runner


def test_stored_sign_ins_are_forgotten(each_database):
    db = each_database
    db.execute_write("DELETE FROM schema_migrations WHERE version = '0016'")
    for account, token in (("p1", "enc:abc"), ("p2", None)):
        db.execute_write(
            "INSERT INTO accounts (parent_id, username, password_hash, device_id, "
            "created_at, role, owui_token) VALUES (?, ?, 'hash', ?, ?, 'admin', ?)",
            (account, account, account, "2026-12-25T12:00:00+00:00", token),
        )

    assert "0016" in runner.upgrade(manager=db)

    rows = db.execute_query(
        "SELECT parent_id, password_hash, role, owui_token FROM accounts "
        "ORDER BY parent_id"
    )
    assert [tuple(dict(row).values()) for row in rows] == [
        ("p1", "hash", "admin", None),
        ("p2", "hash", "admin", None),
    ]
