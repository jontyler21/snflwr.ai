"""Moving a home database to the school version, with real databases on both sides.

The rule under test: everything arrives, or nothing does and the reason is given.
The home database is never changed.
"""

import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from database.migrations import runner

from config import system_config
from database import migrate_to_postgresql as tool
from storage.conversation_store import ConversationStore
from storage.database import DatabaseManager
from storage.encryption import encryption_manager
from tests.test_schemas_match import _sqlite_schema

ROOT = Path(__file__).parent.parent
DB_KEY = "ab" * 32

# Written by the app in encrypted form, so the copy must still be readable.
ENCRYPTED = {
    ("accounts", "encrypted_email"),
    ("child_profiles", "encrypted_name"),
    ("child_profiles", "encrypted_birthdate"),
    ("messages", "content"),
    ("safety_incidents", "content_snippet"),
    ("safety_incidents", "metadata"),
    ("safety_false_positives", "message_text"),
}


def _fill(db):
    """Two rows in every table there is, so a table added later is covered too."""
    schema = _sqlite_schema(db)["tables"]
    schema.pop("schema_migrations")
    keys = {}
    while schema:
        for table, shape in list(schema.items()):
            parents = {link[1] for link in shape["links"]} - {table}
            if parents & schema.keys():
                continue
            for number in (1, 2):
                row = {
                    column: _value(table, column, spec, shape, keys, number)
                    for column, spec in shape["columns"].items()
                }
                keys.setdefault(table, []).append(row)
                db.execute_write(
                    f"INSERT INTO {table} ({', '.join(row)})"
                    f" VALUES ({', '.join('?' * len(row))})",
                    tuple(row.values()),
                )
            del schema[table]


def _value(table, column, spec, shape, keys, number):
    for source, parent, target, _ in shape["links"]:
        if source == column:
            return keys[parent][number - 1][target]
    if (table, column) in ENCRYPTED:
        return encryption_manager.encrypt_string(f"{column} número {number}")
    for columns, values, numbers, *_ in shape["checks"]:
        if column in columns:
            return sorted(values)[0] if values else int(max(numbers, key=int)) - 1
    if column.endswith("_at"):
        return f"2026-12-0{number}T08:00:00+00:00"
    return {
        "text": f"{table}.{column} {number}",
        # Far apart, so ids given out afterwards must continue after the highest.
        "integer": number * 40,
        "boolean": number - 1,
        "real": number / 3,
    }[spec["type"]]


def _rows(db, table, columns):
    names = sorted(columns)
    found = db.execute_query(f"SELECT {', '.join(names)} FROM {table}")
    return sorted(
        repr([_plain(row[n], columns[n]["type"]) for n in names]) for row in found
    )


def _plain(value, kind):
    if value is None:
        return None
    if kind == "real":
        return round(value, 5)
    return bool(value) if kind == "boolean" else value


def _files(folder):
    return {
        p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in folder.iterdir()
    }


def _make_home(folder, encrypted, monkeypatch, revision="head"):
    folder.mkdir()
    path = folder / "snflwr.db"
    monkeypatch.setattr(system_config, "DB_ENCRYPTION_ENABLED", encrypted)
    monkeypatch.setattr(system_config, "DB_ENCRYPTION_KEY", DB_KEY if encrypted else "")
    manager = DatabaseManager(db_path=path, db_type="sqlite")
    runner.upgrade(revision, manager=manager)
    manager.adapter.close()  # the upgrade can leave foreign keys off
    return manager


@pytest.fixture(autouse=True)
def register(monkeypatch):
    monkeypatch.setattr(DatabaseManager, "_instances", dict(DatabaseManager._instances))
    monkeypatch.setattr(
        system_config, "APP_DATA_DIR", encryption_manager.key_file.parent
    )


@pytest.fixture(params=["plain", "sqlcipher"])
def home(request, tmp_path, monkeypatch):
    """A home database with data in every table."""
    if request.param == "sqlcipher":
        pytest.importorskip("sqlcipher3")
    manager = _make_home(tmp_path / "home", request.param == "sqlcipher", monkeypatch)
    _fill(manager)
    manager.adapter.close()
    return manager


@pytest.fixture
def plain_home(tmp_path, monkeypatch):
    manager = _make_home(tmp_path / "home", False, monkeypatch)
    _fill(manager)
    manager.adapter.close()
    return manager


@pytest.fixture
def school(postgres_database):
    manager = DatabaseManager(db_path=postgres_database, db_type="postgresql")
    yield manager
    manager.adapter.shutdown_pool()


def _prepare(school):
    """An empty school database, as init_db_postgresql.py leaves it."""
    runner.upgrade(manager=school)
    school.adapter.close()


def _move(manager, *extra):
    return tool.main(["--source", str(manager.db_path), "--yes", *extra])


def _school_rows(school):
    """How many rows the school has in all, or 0 if it has no tables yet."""
    tables = school.execute_query(
        "SELECT tablename AS t FROM pg_tables WHERE schemaname = 'public'"
        " AND tablename <> 'schema_migrations'"
    )
    return sum(
        school.execute_query(f"SELECT COUNT(*) AS n FROM {r['t']}")[0]["n"]
        for r in tables
    )


def _refused(manager, school, capsys, *reasons):
    """The move stopped, gave the reasons, and left both sides as they were."""
    folder = Path(manager.db_path).parent
    before, rows = _files(folder), _school_rows(school)
    assert _move(manager) == 1
    said = capsys.readouterr().out
    for reason in reasons:
        assert reason in said
    assert "Nothing was moved" in said
    assert _files(folder) == before
    assert _school_rows(school) == rows


# ---------------------------------------------------------------------------
# Everything arrives
# ---------------------------------------------------------------------------


def test_every_row_of_every_table_arrives(home, school, capsys):
    before = _files(Path(home.db_path).parent)
    assert _move(home) == 0
    assert _files(Path(home.db_path).parent) == before

    said = capsys.readouterr().out
    tables = _sqlite_schema(home)["tables"]
    tables.pop("schema_migrations")
    assert {"messages", "parental_consent_log", "safety_incidents"} <= tables.keys()
    for table, shape in tables.items():
        moved = _rows(school, table, shape["columns"])
        assert len(moved) == 2
        assert moved == _rows(home, table, shape["columns"])
        assert f"{table:<28}{2:>10}{2:>10}" in said


def test_the_home_administrator_arrives_as_an_ordinary_parent(home, school, capsys):
    """At the school an administrator sees every student, not only their own."""
    home.execute_write("UPDATE accounts SET role = 'admin' WHERE name LIKE '%1'")
    columns = _sqlite_schema(home)["tables"]["accounts"]["columns"]
    others = {name: spec for name, spec in columns.items() if name != "role"}
    sent = _rows(home, "accounts", others)
    roles = home.execute_query("SELECT parent_id, role FROM accounts")
    assert "admin" in [r["role"] for r in roles]
    home.adapter.close()

    assert _move(home) == 0
    said = " ".join(capsys.readouterr().out.split())
    assert "administrator at home is an ordinary parent at the school" in said
    arrived = school.execute_query("SELECT parent_id, role FROM accounts")
    assert {r["parent_id"]: r["role"] for r in arrived} == {
        r["parent_id"]: "parent" if r["role"] == "admin" else r["role"] for r in roles
    }
    assert _rows(school, "accounts", others) == sent


def test_encrypted_fields_are_still_readable(home, school):
    _move(home)
    for table, column in ENCRYPTED:
        rows = school.execute_query(f"SELECT {column} AS v FROM {table}")
        assert {encryption_manager.decrypt_string(r["v"]) for r in rows} == {
            f"{column} número 1",
            f"{column} número 2",
        }


def test_the_school_version_carries_on_from_the_moved_data(plain_home, school):
    _move(plain_home)
    # New rows are numbered after the ones that were moved.
    (child,) = school.execute_query("SELECT profile_id FROM child_profiles LIMIT 1")
    assert school.insert_false_positive(child["profile_id"], "x", "y", "[]") == 81

    (talk,) = school.execute_query(
        "SELECT conversation_id, profile_id FROM conversations LIMIT 1"
    )
    store = ConversationStore(school)
    store.add_message(talk["conversation_id"], "user", "volcano")
    found = store.search_conversations(talk["profile_id"], "volcano")
    assert [c.conversation_id for c in found] == [talk["conversation_id"]]


def test_a_database_from_an_older_release_is_brought_up_to_date(
    tmp_path, school, monkeypatch
):
    old = _make_home(tmp_path / "home", False, monkeypatch, revision="0003")
    old.execute_write(
        "INSERT INTO accounts (parent_id, username, password_hash, device_id, created_at)"
        " VALUES ('p1', 'ana', 'x', 'd1', '2026-01-01')"
    )
    old.execute_write(
        "INSERT INTO child_profiles (profile_id, parent_id, name, age, grade, created_at)"
        " VALUES ('c1', 'p1', 'Elena', 9, '4th', '2026-01-01')"
    )
    old.adapter.close()
    before = _files(tmp_path / "home")

    assert _move(old) == 0

    (child,) = school.execute_query("SELECT name, encrypted_name FROM child_profiles")
    assert child["name"] != "Elena"
    assert encryption_manager.decrypt_string(child["encrypted_name"]) == "Elena"
    assert _files(tmp_path / "home") == before


def test_changes_still_in_the_write_ahead_log_arrive(plain_home, school):
    """After a power cut the newest changes are only in the -wal file."""
    live = sqlite3.connect(plain_home.db_path)
    live.execute("UPDATE messages SET model_used = 'newest'")
    live.commit()
    folder = Path(plain_home.db_path).parent
    crashed = folder.parent / "crashed"
    shutil.copytree(folder, crashed)
    live.close()
    assert (crashed / "snflwr.db-wal").stat().st_size > 0

    assert tool.main(["--source", str(crashed / "snflwr.db"), "--yes"]) == 0
    names = school.execute_query("SELECT DISTINCT model_used FROM messages")
    assert [r["model_used"] for r in names] == ["newest"]


def test_the_command_does_not_touch_a_home_folder_it_runs_in(plain_home, school):
    """Loading the app's storage code opens the configured database for writing."""
    folder = Path(plain_home.db_path).parent
    shutil.copy(encryption_manager.key_file, folder / ".encryption_key")
    old = sqlite3.connect(plain_home.db_path)
    old.execute("DROP INDEX idx_search_token")
    old.commit()
    old.close()
    before = _files(folder)
    result = subprocess.run(
        [sys.executable, str(ROOT / "database/migrate_to_postgresql.py"), "--yes"],
        env={
            **os.environ,
            "DB_TYPE": "sqlite",
            "SNFLWR_DATA_DIR": str(folder),
            "LOG_PATH": str(folder.parent / "logs"),
            "DB_ENCRYPTION_ENABLED": "false",
            "POSTGRES_DB": system_config.POSTGRES_DB,
            "POSTGRES_DATABASE": system_config.POSTGRES_DB,
            "POSTGRES_SSLMODE": system_config.POSTGRES_SSLMODE,
        },
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _school_rows(school) > 0
    assert _files(folder) == before


# ---------------------------------------------------------------------------
# Or nothing does
# ---------------------------------------------------------------------------


def _change_home(manager, *statements):
    """Changes that the app itself would refuse."""
    db = sqlite3.connect(manager.db_path)
    db.execute("PRAGMA foreign_keys = OFF")
    for statement in statements:
        db.execute(statement)
    db.commit()
    db.close()


def test_a_school_database_in_use_is_refused(plain_home, school, capsys):
    _prepare(school)
    school.execute_write(
        "INSERT INTO accounts (parent_id, username, password_hash, device_id, created_at)"
        " VALUES ('p9', 'head', 'x', 'd9', '2026-01-01')"
    )
    _refused(plain_home, school, capsys, "already holds data", "accounts")


def test_a_school_version_that_is_running_is_noticed(
    plain_home, school, capsys, monkeypatch
):
    _prepare(school)
    monkeypatch.setattr(tool, "_LOCK_TIMEOUT", "100ms")
    with school.adapter.transaction() as connection:
        connection.cursor().execute("SELECT * FROM accounts")
        assert _move(plain_home) == 1
    assert "Stop the school version" in capsys.readouterr().out
    assert _school_rows(school) == 0


def test_running_it_twice_is_refused(plain_home, school, capsys):
    assert _move(plain_home) == 0
    _refused(plain_home, school, capsys, "already holds data")


@pytest.mark.parametrize(
    "statement, reasons",
    [
        (
            "DELETE FROM conversations",
            ("messages", "conversations", "no longer exist"),
        ),
        ("CREATE TABLE keepsakes AS SELECT 1 AS id", ("keepsakes",)),
        (
            "ALTER TABLE accounts ADD COLUMN nickname TEXT DEFAULT 'x'",
            ("accounts.nickname",),
        ),
        ("UPDATE accounts SET is_active = 7", ("accounts.is_active", "true or false")),
        (
            "UPDATE sessions SET duration_minutes = 'long'",
            ("sessions.duration_minutes", "whole number"),
        ),
        (
            "UPDATE messages SET content = 'a' || char(0) || 'b'",
            ("messages.content", "text"),
        ),
        (
            "UPDATE messages SET content = x'ff00'",
            ("messages.content", "text"),
        ),
        (
            "INSERT INTO schema_migrations VALUES ('9999', 'future', '2026-01-01')",
            ("9999", "newer"),
        ),
        # Only PostgreSQL finds this one, when most tables are already copied.
        (
            "UPDATE safety_incidents SET incident_id = 5000000000 WHERE rowid ="
            " (SELECT MAX(rowid) FROM safety_incidents)",
            ("safety_incidents",),
        ),
    ],
)
def test_data_that_cannot_be_moved_stops_the_move(
    plain_home, school, capsys, statement, reasons
):
    _change_home(plain_home, statement)
    _refused(plain_home, school, capsys, *reasons)


def test_an_error_does_not_print_what_people_wrote(plain_home, school, capsys):
    _change_home(plain_home, "UPDATE sessions SET duration_minutes = 'Elena Rivera'")
    assert _move(plain_home) == 1
    printed = capsys.readouterr()
    assert "Elena" not in printed.out + printed.err


def test_empty_leftovers_of_older_releases_are_no_obstacle(plain_home, school):
    _change_home(
        plain_home,
        "CREATE TABLE keepsakes (id INTEGER)",
        "ALTER TABLE accounts ADD COLUMN nickname TEXT",
    )
    assert _move(plain_home) == 0


def test_a_database_encrypted_with_another_key_is_refused(
    plain_home, school, capsys, monkeypatch
):
    from cryptography.fernet import Fernet

    monkeypatch.setattr(encryption_manager, "_fernet", Fernet(Fernet.generate_key()))
    _refused(plain_home, school, capsys, ".encryption_key")


def test_a_missing_encryption_key_is_not_replaced_by_a_new_one(
    plain_home, school, capsys, monkeypatch, tmp_path
):
    empty = tmp_path / "school-data"
    empty.mkdir()
    monkeypatch.setattr(system_config, "APP_DATA_DIR", empty)
    _refused(plain_home, school, capsys, ".encryption_key")
    assert list(empty.iterdir()) == []


@pytest.mark.parametrize("key", ["", "cd" * 32], ids=["none", "wrong"])
def test_an_encrypted_home_database_needs_its_password(
    tmp_path, school, capsys, monkeypatch, key
):
    pytest.importorskip("sqlcipher3")
    manager = _make_home(tmp_path / "home", True, monkeypatch)
    manager.adapter.close()
    monkeypatch.setattr(system_config, "DB_ENCRYPTION_KEY", key)
    _refused(manager, school, capsys, "DB_ENCRYPTION_KEY")


def test_a_missing_home_database_is_reported_and_not_created(tmp_path, school, capsys):
    path = tmp_path / "nowhere.db"
    assert tool.main(["--source", str(path), "--yes"]) == 1
    assert str(path) in capsys.readouterr().out
    assert not path.exists()


@pytest.mark.parametrize("statement", [None, "CREATE TABLE photos (id INTEGER)"])
def test_a_file_that_is_something_else_is_refused(tmp_path, school, capsys, statement):
    path = tmp_path / "other.db"
    path.touch()
    if statement:
        with sqlite3.connect(path) as other:
            other.execute(statement)
        other.close()
    assert tool.main(["--source", str(path), "--yes"]) == 1
    assert "database" in capsys.readouterr().out
    assert _school_rows(school) == 0


def test_a_school_database_that_does_not_exist_is_reported(
    plain_home, postgres_database, capsys, monkeypatch
):
    monkeypatch.setattr(system_config, "POSTGRES_DB", "no_such_database")
    assert _move(plain_home) == 1
    assert "init_db_postgresql.py" in capsys.readouterr().out


def test_a_value_that_changed_on_the_way_undoes_the_move(plain_home, school, capsys):
    _prepare(school)
    school.execute_write("""
        CREATE FUNCTION shorten() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN NEW.content := 'x'; RETURN NEW; END $$
        """)
    school.execute_write(
        "CREATE TRIGGER shorten BEFORE INSERT ON messages"
        " FOR EACH ROW EXECUTE FUNCTION shorten()"
    )
    _refused(plain_home, school, capsys, "messages", "differ")


def test_a_row_lost_on_the_way_undoes_the_move(plain_home, school, capsys):
    _prepare(school)
    school.execute_write("""
        CREATE FUNCTION lose() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN RETURN NULL; END $$
        """)
    school.execute_write(
        "CREATE TRIGGER lose BEFORE INSERT ON parental_consent_log"
        " FOR EACH ROW EXECUTE FUNCTION lose()"
    )
    _refused(plain_home, school, capsys, "parental_consent_log")


def test_a_home_app_that_is_still_running_is_noticed(
    plain_home, school, capsys, monkeypatch
):
    copy = shutil.copyfile

    def busy(source, target):
        copy(source, target)
        _change_home(plain_home, "UPDATE messages SET model_used = 'later'")

    monkeypatch.setattr(tool.shutil, "copyfile", busy)
    assert _move(plain_home) == 1
    assert "Stop the home version" in capsys.readouterr().out
    assert _school_rows(school) == 0


@pytest.mark.parametrize("answer, code", [("no", 1), ("", 1), ("yes", 0)])
def test_it_asks_first(plain_home, school, monkeypatch, answer, code):
    monkeypatch.setattr("builtins.input", lambda _: answer)
    assert tool.main(["--source", str(plain_home.db_path)]) == code
    assert bool(_school_rows(school)) is (code == 0)


def test_the_copy_of_the_home_database_is_deleted(
    plain_home, school, monkeypatch, tmp_path
):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(scratch))
    assert _move(plain_home) == 0
    _change_home(plain_home, "UPDATE accounts SET is_active = 7")
    assert _move(plain_home) == 1
    assert list(scratch.iterdir()) == []
