#!/usr/bin/env python3
"""Move a home database (SQLite, encrypted or not) to the school version (PostgreSQL).

    python database/migrate_to_postgresql.py --source /path/to/snflwr.db

Everything is moved, or nothing is and the reason is printed. The home database is
only ever copied: the copy is brought up to date and read, and then deleted.

One thing changes on the way: whoever runs snflwr.ai at home arrives as an ordinary
parent. An administrator of the school sees every student, so the school makes its own.

Settings, from the environment as for the app:

* POSTGRES_*          the school database. It must hold no data yet.
* DB_ENCRYPTION_KEY   the password of the home database, if it is encrypted.
* The home version's .encryption_key file, in the data directory (or named by
  MASTER_KEY_FILE), and MASTER_KEY_PASSPHRASE if one was set. The names, emails and
  messages in the database are encrypted with it, and stay so while they are moved.

Open WebUI keeps its own database with the chat logins, which this does not move.
Stop the home version first. See docs/deployment/POSTGRESQL_DEPLOYMENT.md.
"""

import argparse
import hashlib
import math
import os
import shutil
import struct
import sys
import tempfile
from collections import defaultdict
from graphlib import TopologicalSorter
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, Iterator, List, NamedTuple, Tuple

sys.path.insert(0, str(Path(__file__).parent.parent))

try:
    import psycopg2
    import psycopg2.errors
    from psycopg2 import sql
    from psycopg2.extras import RealDictCursor, execute_values
except ImportError:
    print("Error: psycopg2 is not installed")
    print("Install with: pip install psycopg2-binary")
    sys.exit(1)

from config import system_config

# The app's storage code is imported inside functions, never here: loading it creates
# an encryption key if there is none, and main() has to notice a missing key first.

_BATCH = 500

# How long to wait for others to finish with the school database.
_LOCK_TIMEOUT = "10s"

# What can sit next to a SQLite file and hold changes that are not in it yet.
_SIDE_FILES = ("", "-wal", "-journal")

# Each side keeps its own record of schema versions.
_NOT_MOVED = {"schema_migrations"}


class MoveError(Exception):
    """The move can't go on. The text is for the person who started it."""


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def _to_text(value: Any) -> str:
    if isinstance(value, bytes) or "\x00" in str(value):
        raise ValueError("text")
    return str(value)


def _to_integer(value: Any) -> int:
    if isinstance(value, bytes) or int(value) != float(value):
        raise ValueError("a whole number")
    return int(value)


def _to_boolean(value: Any) -> bool:
    if value not in (0, 1):
        raise ValueError("true or false")
    return bool(value)


def _to_real(value: Any) -> float:
    if isinstance(value, bytes) or not math.isfinite(float(value)):
        raise ValueError("a number")
    return float(value)


# PostgreSQL type: how to convert to it, and what to call it.
_CONVERT: Dict[str, Tuple[Callable[[Any], Any], str]] = {
    "text": (_to_text, "text"),
    "integer": (_to_integer, "a whole number"),
    "bigint": (_to_integer, "a whole number"),
    "boolean": (_to_boolean, "true or false"),
    "real": (_to_real, "a number"),
    "double precision": (_to_real, "a number"),
}


class Column(NamedTuple):
    table: str
    name: str
    type: str

    def convert(self, value: Any) -> Any:
        """The value as it is saved at the school.

        SQLite accepts any value in any column. PostgreSQL does not.
        """
        if value is None:
            return None
        if (self.table, self.name, value) == ("accounts", "role", "admin"):
            return "parent"
        convert, wanted = _CONVERT[self.type]
        try:
            return convert(value)
        except (ValueError, OverflowError, TypeError):
            # The value itself could be something a child wrote, so it is not shown.
            raise MoveError(
                f"{self.table}.{self.name} holds a value that is not {wanted}."
            ) from None


class Contents:
    """The number of rows, and a sum over them that ignores their order."""

    def __init__(self, columns: List[Column]):
        self.rows = 0
        self.sum = 0
        self._short = [i for i, c in enumerate(columns) if c.type == "real"]

    def add(self, row: Iterable[Any]) -> None:
        values = list(row)
        for i in self._short:  # this type keeps about seven digits
            if values[i] is not None:
                values[i] = struct.pack("f", values[i])
        digest = hashlib.sha256(repr(values).encode("utf-8", "surrogatepass")).digest()
        self.rows += 1
        self.sum = (self.sum + int.from_bytes(digest, "big")) % (1 << 256)


# ---------------------------------------------------------------------------
# The home database
# ---------------------------------------------------------------------------


def _copy_source(source: Path, folder: Path) -> Path:
    """Copy the database, and any changes still waiting next to it."""

    def state() -> list:
        found = []
        for suffix in _SIDE_FILES:
            path = Path(f"{source}{suffix}")
            if path.exists():
                info = path.stat()
                found.append((path, suffix, info.st_size, info.st_mtime_ns))
        return found

    before = state()
    copy = folder / "home.db"
    for path, suffix, *_ in before:
        shutil.copyfile(path, f"{copy}{suffix}")
    if state() != before:
        raise MoveError(
            "The home database changed while it was being read. Stop the home "
            "version, then try again."
        )
    return copy


def _open_copy(copy: Path) -> Any:
    from storage.db_adapters import SQLiteAdapter, _sqlite_file_is_plaintext

    if _sqlite_file_is_plaintext(copy):
        return SQLiteAdapter(db_path=copy)

    from storage.encrypted_db_adapter import EncryptedSQLiteAdapter

    try:
        adapter = EncryptedSQLiteAdapter(
            db_path=copy,
            encryption_key=system_config.DB_ENCRYPTION_KEY,
            kdf_iter=system_config.DB_KDF_ITERATIONS,
            require_encryption=True,
        )
        adapter.connect()
        return adapter
    except (ValueError, RuntimeError) as exc:
        raise MoveError(
            "The home database is encrypted and could not be opened. Set "
            f"DB_ENCRYPTION_KEY to the value the home version uses. ({exc})"
        ) from exc


class Home:
    """Reads the copy of the home database."""

    def __init__(self, connection: Any):
        self._connection = connection

    def rows(self, query: str) -> Iterator[tuple]:
        cursor = self._connection.cursor()
        try:
            cursor.execute(query)
            while batch := cursor.fetchmany(_BATCH):
                yield from (tuple(row) for row in batch)
        finally:
            cursor.close()

    def tables(self) -> List[str]:
        return [
            name
            for (name,) in self.rows(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
                " AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name"
            )
            if name not in _NOT_MOVED
        ]

    def columns(self, table: str) -> List[str]:
        return [row[1] for row in self.rows(f"PRAGMA table_info({_quote(table)})")]

    def holds(self, table: str, condition: str = "1") -> bool:
        query = f"SELECT 1 FROM {_quote(table)} WHERE {condition} LIMIT 1"  # nosec B608
        return bool(list(self.rows(query)))

    def check_file(self) -> None:
        if [row[0] for row in self.rows("PRAGMA quick_check(1)")] != ["ok"]:
            raise MoveError(
                "The home database is damaged, or was in use while it was copied. "
                "Stop the home version and try again, or restore a backup first."
            )
        if "accounts" not in self.tables():
            raise MoveError("This is not a snflwr.ai database: it has no accounts.")

    def check_links(self) -> None:
        """PostgreSQL refuses rows that belong to something that was deleted."""
        lost: Dict[Tuple[str, str], int] = defaultdict(int)
        for table, _, parent, _ in self.rows("PRAGMA foreign_key_check"):
            if table not in _NOT_MOVED:
                lost[table, parent] += 1
        if lost:
            raise MoveError(
                "Some rows belong to rows that no longer exist:\n"
                + "\n".join(
                    f"  {count} in {table}, which refer to {parent}"
                    for (table, parent), count in sorted(lost.items())
                )
            )


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _require_encryption_key() -> Path:
    """The key file must be there before storage.encryption, which would create it."""
    provided = os.getenv("MASTER_KEY_FILE", "").strip()
    path = Path(provided or Path(system_config.APP_DATA_DIR) / ".encryption_key")
    if not path.is_file():
        raise MoveError(
            f"There is no encryption key at {path}. Copy the file .encryption_key from "
            "the home version's data directory to that place. Without it nobody can "
            "read the names, emails and chats that are moved."
        )
    return path


def _check_encryption_key(home: Home, key_file: Path) -> int:
    """Stop if the key does not fit. Returns how many values it can't read."""
    from storage.encryption import ENCRYPTED_PREFIX, encryption_manager

    readable = unreadable = 0
    for table in home.tables():
        for column in home.columns(table):
            name = _quote(column)
            for (value,) in home.rows(
                f"SELECT {name} FROM {_quote(table)}"  # nosec B608
                f" WHERE typeof({name}) = 'text' AND {name} GLOB '{ENCRYPTED_PREFIX}*'"
            ):
                if encryption_manager.decrypt_string(value) is None:
                    unreadable += 1
                else:
                    readable += 1
    if unreadable and not readable:
        raise MoveError(
            f"The encryption key {key_file} does not fit this database. Use the "
            ".encryption_key file from the home version that this database is from."
        )
    return unreadable


# ---------------------------------------------------------------------------
# The school database
# ---------------------------------------------------------------------------


def _connect_school() -> Any:
    try:
        return psycopg2.connect(
            host=system_config.POSTGRES_HOST,
            port=system_config.POSTGRES_PORT,
            dbname=system_config.POSTGRES_DB,
            user=system_config.POSTGRES_USER,
            password=system_config.POSTGRES_PASSWORD,
            sslmode=system_config.POSTGRES_SSLMODE,
        )
    except psycopg2.OperationalError as exc:
        raise MoveError(
            f"Could not connect to the school database: {str(exc).strip()}\n"
            "If the database does not exist yet, run: "
            "python database/init_db_postgresql.py"
        ) from exc


class School:
    """Writes the school database, in one transaction."""

    def __init__(self, connection: Any):
        self.connection = connection
        self.cursor = connection.cursor()

    def _query(self, query: Any, params: tuple = ()) -> List[tuple]:
        self.cursor.execute(query, params)
        return self.cursor.fetchall()

    def tables(self) -> Dict[str, Dict[str, Column]]:
        """The columns of each table. Tables come after the ones they refer to."""
        columns: Dict[str, Dict[str, Column]] = defaultdict(dict)
        for table, name, kind in self._query("""
            SELECT c.relname, a.attname, format_type(a.atttypid, NULL)
            FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
            WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace
              AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY c.relname, a.attnum
            """):
            if table not in _NOT_MOVED:
                columns[table][name] = Column(table, name, kind)

        before: Dict[str, set] = {table: set() for table in columns}
        for table, parent in self._query("""
            SELECT t.relname, p.relname FROM pg_constraint k
            JOIN pg_class t ON t.oid = k.conrelid JOIN pg_class p ON p.oid = k.confrelid
            WHERE k.contype = 'f' AND k.connamespace = 'public'::regnamespace
              AND k.conrelid <> k.confrelid
            """):
            before[table].add(parent)
        return {t: columns[t] for t in TopologicalSorter(before).static_order()}

    def reserve(self, tables: Iterable[str]) -> None:
        """Keep everyone else out until the end, and make sure nothing is there."""
        names = [sql.Identifier(t) for t in tables]
        self.cursor.execute("SET LOCAL lock_timeout = %s", (_LOCK_TIMEOUT,))
        try:
            self.cursor.execute(
                sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(
                    sql.SQL(", ").join(names)
                )
            )
        except psycopg2.errors.LockNotAvailable as exc:
            raise MoveError(
                "The school database is in use. Stop the school version, but leave "
                "its PostgreSQL running, then try again."
            ) from exc
        used = [
            table
            for table, name in zip(tables, names)
            if self._query(sql.SQL("SELECT 1 FROM {} LIMIT 1").format(name))
        ]
        if used:
            raise MoveError(
                "The school database already holds data, in: "
                f"{', '.join(sorted(used))}. Use a new, empty database."
            )

    def write(self, columns: List[Column], rows: Iterable[list]) -> None:
        query = sql.SQL("INSERT INTO {} ({}) VALUES %s").format(
            sql.Identifier(columns[0].table),
            sql.SQL(", ").join(sql.Identifier(c.name) for c in columns),
        )
        execute_values(self.cursor, query, rows, page_size=_BATCH)

    def read_back(self, columns: List[Column]) -> Contents:
        contents = Contents(columns)
        with self.connection.cursor(name="read_back") as cursor:
            cursor.itersize = _BATCH
            cursor.execute(
                sql.SQL("SELECT {} FROM {}").format(
                    sql.SQL(", ").join(sql.Identifier(c.name) for c in columns),
                    sql.Identifier(columns[0].table),
                )
            )
            for row in cursor:
                contents.add(row)
        return contents

    def continue_numbering(self) -> None:
        """New rows must be numbered after the ones that were moved."""
        for table, column, sequence in self._query("""
            SELECT c.relname, a.attname,
                   pg_get_serial_sequence(quote_ident(c.relname), a.attname)
            FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
            WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace
              AND a.attnum > 0 AND NOT a.attisdropped
              AND pg_get_serial_sequence(quote_ident(c.relname), a.attname) IS NOT NULL
            """):
            self.cursor.execute(
                sql.SQL(
                    "SELECT setval(%s, MAX({0})) FROM {1} HAVING MAX({0}) > 0"
                ).format(sql.Identifier(column), sql.Identifier(table)),
                (sequence,),
            )


# ---------------------------------------------------------------------------
# The move
# ---------------------------------------------------------------------------


def _bring_up_to_date(db_type: str, connection: Any, path: Any = None) -> None:
    """Give both sides the schema of this release."""
    from database.migrations import runner

    cursor = connection.cursor()
    if runner.core_tables_exist(cursor, runner.dialect_for(db_type)):
        runner.ensure_version_table(cursor, runner.dialect_for(db_type))
        unknown = runner.applied_versions(cursor) - {
            m.revision for m in runner.discover()
        }
        if unknown:
            raise MoveError(
                f"The {db_type} database was made by a newer release of snflwr.ai "
                f"(schema {max(unknown)}). Use that release to move it."
            )
    runner.upgrade(
        manager=SimpleNamespace(
            db_type=db_type,
            db_path=path,
            adapter=SimpleNamespace(connect=lambda: connection),
        )
    )


def _plan(home: Home, school: Dict[str, Dict[str, Column]]) -> Dict[str, List[Column]]:
    """The columns to copy per table. Data with no place to go stops the move."""
    homeless, plan = [], {}
    for table in home.tables():
        if table not in school:
            if home.holds(table):
                homeless.append(table)
            continue
        columns = []
        for name in home.columns(table):
            if name in school[table]:
                columns.append(school[table][name])
            elif home.holds(table, f"{_quote(name)} IS NOT NULL"):
                homeless.append(f"{table}.{name}")
        plan[table] = columns
    if homeless:
        raise MoveError(
            f"The school version has no place for this data: {', '.join(homeless)}."
        )
    unknown = {c.type for cs in plan.values() for c in cs} - _CONVERT.keys()
    if unknown:
        raise MoveError(f"Cannot convert to these column types: {sorted(unknown)}.")
    return {table: plan[table] for table in school if table in plan}


def _copy_table(home: Home, school: School, columns: List[Column]) -> Tuple[int, int]:
    """Copy one table and compare what arrived. Returns both row counts."""
    table = columns[0].table
    sent = Contents(columns)

    def converted() -> Iterator[list]:
        names = ", ".join(_quote(c.name) for c in columns)
        for row in home.rows(f"SELECT {names} FROM {_quote(table)}"):  # nosec B608
            values = [c.convert(v) for c, v in zip(columns, row)]
            sent.add(values)
            yield values

    try:
        school.write(columns, converted())
        arrived = school.read_back(columns)
    except psycopg2.Error as exc:
        # The full message can quote the row, which may be about a child.
        where = exc.diag.constraint_name or exc.diag.column_name
        raise MoveError(
            f"PostgreSQL refused a row of {table}: {type(exc).__name__}"
            + (f" ({where})" if where else "")
        ) from exc
    if arrived.rows != sent.rows:
        raise MoveError(
            f"{table}: {sent.rows} rows were sent, but {arrived.rows} arrived."
        )
    if arrived.sum != sent.sum:
        raise MoveError(f"{table}: the rows that arrived differ from those sent.")
    return sent.rows, arrived.rows


def move(source: Path) -> Dict[str, Tuple[int, int]]:
    """Move everything. Returns the rows of each table, sent and arrived."""
    if not source.is_file() or source.stat().st_size == 0:
        raise MoveError(f"There is no home database at {source}.")
    key_file = _require_encryption_key()

    with tempfile.TemporaryDirectory(prefix="snflwr-move-") as folder:
        copy = _copy_source(source, Path(folder))
        adapter = _open_copy(copy)
        try:
            home = Home(adapter.connect())
            home.check_file()
            unreadable = _check_encryption_key(home, key_file)
            if unreadable:
                print(
                    f"[WARN] {unreadable} values can't be decrypted at home either. "
                    "They are moved as they are."
                )
            _bring_up_to_date("sqlite", adapter.connect(), copy)
            home.check_links()
            return _write_school(home)
        finally:
            adapter.close()


def _write_school(home: Home) -> Dict[str, Tuple[int, int]]:
    connection = _connect_school()
    try:
        # The migrations read rows by column name, as the app does.
        connection.cursor_factory = RealDictCursor
        _bring_up_to_date("postgresql", connection)
        connection.cursor_factory = None

        school = School(connection)
        tables = school.tables()
        plan = _plan(home, tables)
        school.reserve(list(tables))
        counts = {
            table: _copy_table(home, school, columns) for table, columns in plan.items()
        }
        school.continue_numbering()
        connection.commit()
        return counts
    finally:
        connection.close()  # undoes everything that was not committed


def main(arguments: List[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Move a home database to the school version (PostgreSQL)."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(system_config.DB_PATH),
        help="the home database file (default: %(default)s)",
    )
    parser.add_argument("--yes", action="store_true", help="do not ask to confirm")
    options = parser.parse_args(arguments)

    print(f"From: {options.source}")
    print(
        f"To:   {system_config.POSTGRES_DB} on "
        f"{system_config.POSTGRES_HOST}:{system_config.POSTGRES_PORT}"
    )
    print("Stop the home version before you go on. Its database is not changed.")
    if not options.yes and input("Move the data? (yes/no): ").strip().lower() != "yes":
        print("Cancelled. Nothing was moved.")
        return 1

    try:
        counts = move(options.source)
    except MoveError as exc:
        print(f"\n[FAIL] {exc}\n\nNothing was moved.")
        return 1
    except Exception as exc:  # the text could quote someone's data
        print(f"\n[FAIL] Unexpected error: {type(exc).__name__}\n\nNothing was moved.")
        return 1

    print(f"\n{'Table':<28}{'Home':>10}{'School':>10}")
    for table, (sent, arrived) in sorted(counts.items()):
        print(f"{table:<28}{sent:>10}{arrived:>10}")
    print(
        "\n[OK] Everything was moved, and every row was compared.\n"
        "The administrator at home is an ordinary parent at the school, who sees only "
        "their own children. Create the school's administrator with "
        "scripts/bootstrap_admin.py and another email address. If the parent dashboard "
        "refuses the parent's password from home, they choose a new one with "
        '"Forgot password".\n'
        "Chat logins are in Open WebUI's own database and were not moved. Keep the "
        "home database and its .encryption_key until you have checked the school "
        "version."
    )
    return 0


if __name__ == "__main__":
    # Loading the app's storage code opens the configured database for writing. In a
    # home installation that is the very database that must not change.
    system_config.DB_TYPE = "postgresql"
    os.environ["REDIS_ENABLED"] = "false"  # not needed, and it may not be running
    sys.exit(main(sys.argv[1:]))
