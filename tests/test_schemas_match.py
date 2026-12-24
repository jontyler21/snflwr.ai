"""The home and school databases must have the same schema.

SQLite (home) and PostgreSQL (school) are described separately in
storage/schema.py, and a migration may treat them differently, so they can drift
apart without any SQLite test noticing. Two faults reached the school version that
way: a table that was never created, and an id that PostgreSQL did not fill in.

Each schema is read back from a real, fully migrated database and put in one common
form, so this compares what the server holds and not how the SQL was written.
"""

import re
from collections import defaultdict

import pytest

from database.migrations import runner
from storage.database import DatabaseManager

# Differences that are meant to be there, with the reason.
INTENDED = {
    # The runner's own bookkeeping. Nothing reads this value back.
    "schema_migrations.applied_at: type is text on SQLite, timestamp on PostgreSQL",
}

_TYPES = {
    "INTEGER": "integer",
    "BIGINT": "integer",
    "TEXT": "text",
    "REAL": "real",
    "DOUBLE PRECISION": "real",
    "BOOLEAN": "boolean",
    "TIMESTAMP": "timestamp",
    "TIMESTAMP WITHOUT TIME ZONE": "timestamp",
}


def _kind(declared):
    """The common name of a column type. An unknown one stays as it is written."""
    return _TYPES.get(declared.upper(), declared.lower())


def _literal(default):
    """A column default without the server's own spelling: 'x'::text is x."""
    if default is None:
        return None
    return re.sub(r"::[\w ]+$", "", default).strip("()'").lower()


def _condition(sql, columns):
    """What a CHECK or a partial index tests: its columns, values and comparisons.

    PostgreSQL rewrites conditions, for example IN (...) as = ANY (ARRAY[...]) and
    BETWEEN as >= and <=, so the text can't be compared.
    """
    if sql is None:
        return None
    text = re.sub(r"::[\w ]+(\[\])?", "", sql)
    values = re.findall(r"'([^']*)'", text)
    rest = re.sub(r"'[^']*'", " ", text)
    rest = re.sub(r"\bBETWEEN\b", " >= <= ", rest, flags=re.IGNORECASE)
    words = {w.lower() for w in re.findall(r"[A-Za-z_]\w*", rest)}
    return (
        frozenset(words & columns),
        frozenset(values),
        frozenset(re.findall(r"(?<!\w)-?\d+(?:\.\d+)?", rest)),
        frozenset(re.findall(r"<=|>=|<>|!=|<|>", rest)),
        frozenset(words & {"null", "not", "or", "like"}),
    )


def _checks_in(create_sql):
    """The condition of every CHECK (...) in a CREATE TABLE statement."""
    for found in re.finditer(r"\bCHECK\s*\(", create_sql, re.IGNORECASE):
        depth, end = 1, found.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(create_sql[end], 0)
            end += 1
        yield create_sql[found.end() : end - 1]


def _table():
    return {"columns": {}, "key": (), "links": set(), "unique": set(), "checks": set()}


def _sqlite_schema(db):
    def rows(sql):
        return [dict(r) for r in db.execute_query(sql)]

    schema = {"tables": {}, "indexes": {}, "other": set()}
    for item in rows("SELECT type, name, tbl_name, sql FROM sqlite_master"):
        name = item["name"]
        if name.startswith("sqlite_"):
            continue
        if item["type"] in ("trigger", "view"):
            schema["other"].add(f"{item['type']} {name}")
        if item["type"] != "table":
            continue

        table = schema["tables"][name] = _table()
        columns = rows(f"PRAGMA table_info({name})")
        table["key"] = tuple(
            c["name"] for c in sorted(columns, key=lambda c: c["pk"]) if c["pk"]
        )
        for column in columns:
            kind = _kind(column["type"])
            table["columns"][column["name"]] = {
                "type": kind,
                "required": bool(column["notnull"] or column["pk"]),
                "default": _literal(column["dflt_value"]),
                # SQLite fills in an integer key that stands alone.
                "filled in": table["key"] == (column["name"],) and kind == "integer",
            }
        for link in rows(f"PRAGMA foreign_key_list({name})"):
            table["links"].add(
                (link["from"], link["table"], link["to"], link["on_delete"])
            )
        table["checks"] = {
            _condition(c, set(table["columns"])) for c in _checks_in(item["sql"])
        }
        for index in rows(f"PRAGMA index_list({name})"):
            parts = [
                p for p in rows(f"PRAGMA index_xinfo({index['name']})") if p["key"]
            ]
            if index["origin"] == "u":
                table["unique"].add(tuple(p["name"] for p in parts))
            elif index["origin"] == "c":
                (made,) = rows(
                    f"SELECT sql FROM sqlite_master WHERE name = '{index['name']}'"
                )
                where = re.split(r"\bWHERE\b", made["sql"], flags=re.IGNORECASE)[1:]
                schema["indexes"][index["name"]] = {
                    "table": name,
                    "columns": tuple((p["name"], bool(p["desc"])) for p in parts),
                    "unique": bool(index["unique"]),
                    "where": _condition(
                        where[0] if where else None, set(table["columns"])
                    ),
                }
    return schema


def _postgres_schema(db):
    rows = db.execute_query
    schema = {"tables": defaultdict(_table), "indexes": {}, "other": set()}

    for c in rows("""
        SELECT c.relname AS "table", a.attname AS name, a.attnotnull AS required,
               format_type(a.atttypid, a.atttypmod) AS type,
               a.attidentity <> '' AS identity,
               pg_get_expr(d.adbin, d.adrelid) AS "default"
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid AND c.relkind = 'r'
        LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE c.relnamespace = 'public'::regnamespace
          AND a.attnum > 0 AND NOT a.attisdropped
        """):
        counted = (c["default"] or "").startswith("nextval(")
        schema["tables"][c["table"]]["columns"][c["name"]] = {
            "type": _kind(c["type"]),
            "required": c["required"],
            "default": None if counted else _literal(c["default"]),
            "filled in": counted or c["identity"],
        }

    for c in rows("""
        SELECT k.conrelid::regclass::text AS "table", k.contype AS kind,
               ARRAY(SELECT a.attname::text FROM unnest(k.conkey) WITH ORDINALITY u(n, i)
                     JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.n
                     ORDER BY u.i) AS columns,
               ARRAY(SELECT a.attname::text FROM unnest(k.confkey) WITH ORDINALITY u(n, i)
                     JOIN pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = u.n
                     ORDER BY u.i) AS targets,
               CASE WHEN k.confrelid <> 0 THEN k.confrelid::regclass::text END AS target,
               CASE k.confdeltype WHEN 'c' THEN 'CASCADE' WHEN 'n' THEN 'SET NULL'
                    WHEN 'd' THEN 'SET DEFAULT' WHEN 'r' THEN 'RESTRICT'
                    ELSE 'NO ACTION' END AS on_delete,
               pg_get_constraintdef(k.oid) AS definition
        FROM pg_constraint k
        WHERE k.connamespace = 'public'::regnamespace AND k.conrelid <> 0
        """):
        table = schema["tables"][c["table"]]
        if c["kind"] == "p":
            table["key"] = tuple(c["columns"])
        elif c["kind"] == "u":
            table["unique"].add(tuple(c["columns"]))
        elif c["kind"] == "f":
            for column, target in zip(c["columns"], c["targets"]):
                table["links"].add((column, c["target"], target, c["on_delete"]))
        elif c["kind"] == "c":
            (condition,) = _checks_in(c["definition"])
            table["checks"].add(_condition(condition, set(table["columns"])))

    for i in rows("""
        SELECT c.relname AS name, x.indrelid::regclass::text AS "table",
               x.indisunique AS "unique",
               ARRAY(SELECT a.attname::text FROM unnest(x.indkey) WITH ORDINALITY u(n, i)
                     LEFT JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = u.n
                     ORDER BY u.i) AS columns,
               ARRAY(SELECT (o & 1) = 1 FROM unnest(x.indoption) WITH ORDINALITY u(o, i)
                     ORDER BY u.i) AS descending,
               pg_get_expr(x.indpred, x.indrelid) AS "where"
        FROM pg_index x JOIN pg_class c ON c.oid = x.indexrelid
        WHERE c.relnamespace = 'public'::regnamespace
          AND NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = x.indexrelid
                          AND k.contype IN ('p', 'u'))
        """):
        schema["indexes"][i["name"]] = {
            "table": i["table"],
            "columns": tuple(zip(i["columns"], i["descending"])),
            "unique": i["unique"],
            "where": _condition(
                i["where"], set(schema["tables"][i["table"]]["columns"])
            ),
        }

    for kind, query in (
        (
            "trigger",
            "SELECT tgname AS name FROM pg_trigger WHERE NOT tgisinternal",
        ),
        ("view", "SELECT viewname AS name FROM pg_views WHERE schemaname = 'public'"),
    ):
        schema["other"] |= {f"{kind} {r['name']}" for r in rows(query)}
    schema["tables"] = dict(schema["tables"])
    return schema


def _missing(what, home, school):
    """Things only one side has, given two collections."""
    for name in sorted(set(home) - set(school), key=str):
        yield f"{what} {name} is missing on PostgreSQL"
    for name in sorted(set(school) - set(home), key=str):
        yield f"{what} {name} is missing on SQLite"


def _changed(what, home, school):
    """Properties that differ, given two dicts with the same keys."""
    for key in home:
        if home[key] != school[key]:
            yield (
                f"{what}: {key} is {home[key]} on SQLite, {school[key]} on PostgreSQL"
            )


def differences(home, school):
    found = [*_missing("", home["other"], school["other"])]
    found += _missing("table", home["tables"], school["tables"])
    found += _missing("index", home["indexes"], school["indexes"])
    for name in sorted(home["indexes"].keys() & school["indexes"].keys()):
        found += _changed(
            f"index {name}", home["indexes"][name], school["indexes"][name]
        )
    for name in sorted(home["tables"].keys() & school["tables"].keys()):
        a, b = home["tables"][name], school["tables"][name]
        found += _missing(f"{name}: column", a["columns"], b["columns"])
        for column in sorted(a["columns"].keys() & b["columns"].keys()):
            found += _changed(
                f"{name}.{column}", a["columns"][column], b["columns"][column]
            )
        if a["key"] != b["key"]:
            found += _changed(name, {"key": a["key"]}, {"key": b["key"]})
        found += _missing(f"{name}: foreign key", a["links"], b["links"])
        found += _missing(f"{name}: unique", a["unique"], b["unique"])
        found += _missing(f"{name}: check", a["checks"], b["checks"])
    return {" ".join(f.split()) for f in found}


@pytest.fixture
def home(tmp_path):
    manager = DatabaseManager(db_path=tmp_path / "home.db", db_type="sqlite")
    runner.upgrade(manager=manager)
    yield _sqlite_schema(manager)
    manager.adapter.close()
    DatabaseManager._instances.pop(f"sqlite:{tmp_path / 'home.db'}", None)


@pytest.fixture
def school(postgres_database):
    manager = DatabaseManager(db_path=postgres_database, db_type="postgresql")
    runner.upgrade(manager=manager)
    yield manager
    manager.adapter.shutdown_pool()
    DatabaseManager._instances.pop(f"postgresql:{postgres_database}", None)


def test_home_and_school_databases_have_the_same_schema(home, school):
    found = differences(home, _postgres_schema(school))
    assert found == INTENDED, (
        "The SQLite and PostgreSQL schemas differ. Add a migration that brings them "
        "together. List a difference in INTENDED only if it is harmless."
    )


@pytest.mark.parametrize(
    "drift, expected",
    [
        ("DROP TABLE usage_quotas", "table usage_quotas is missing on PostgreSQL"),
        ("CREATE TABLE extra (id INTEGER)", "table extra is missing on SQLite"),
        (
            "ALTER TABLE accounts DROP COLUMN phone",
            "accounts: column phone is missing on PostgreSQL",
        ),
        (
            "ALTER TABLE accounts ALTER COLUMN phone TYPE INTEGER USING 1",
            "accounts.phone: type is text on SQLite, integer on PostgreSQL",
        ),
        (
            "ALTER TABLE accounts ALTER COLUMN phone SET NOT NULL",
            "accounts.phone: required is False on SQLite, True on PostgreSQL",
        ),
        (
            "ALTER TABLE auth_tokens ALTER COLUMN is_valid SET DEFAULT FALSE",
            "auth_tokens.is_valid: default is true on SQLite, false on PostgreSQL",
        ),
        (
            "ALTER TABLE parent_alerts ALTER COLUMN alert_id DROP DEFAULT",
            "parent_alerts.alert_id: filled in is True on SQLite, False on PostgreSQL",
        ),
        (
            "ALTER TABLE parental_controls DROP CONSTRAINT parental_controls_profile_id_key",
            "parental_controls: unique ('profile_id',) is missing on PostgreSQL",
        ),
        (
            "ALTER TABLE usage_quotas DROP CONSTRAINT usage_quotas_profile_id_fkey",
            "usage_quotas: foreign key ('profile_id', 'child_profiles', 'profile_id',"
            " 'CASCADE') is missing on PostgreSQL",
        ),
        (
            "ALTER TABLE usage_quotas DROP CONSTRAINT usage_quotas_quota_type_check",
            "usage_quotas: check",
        ),
        (
            "DROP INDEX idx_audit_timestamp",
            "index idx_audit_timestamp is missing on PostgreSQL",
        ),
        (
            "DROP INDEX idx_child_profiles_owui_user_id; CREATE UNIQUE INDEX "
            "idx_child_profiles_owui_user_id ON child_profiles (owui_user_id)",
            "index idx_child_profiles_owui_user_id: where is",
        ),
    ],
)
def test_the_comparison_notices(home, school, drift, expected):
    before = differences(home, _postgres_schema(school))
    school.execute_write(drift)
    added = differences(home, _postgres_schema(school)) - before
    assert [d for d in added if d.startswith(expected)], added
