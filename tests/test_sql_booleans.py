"""INSERT statements must work on PostgreSQL as well as on SQLite.

SQLite stores booleans as integers and accepts 1. PostgreSQL rejects an integer in
a boolean column, so on the school version nobody could sign in as administrator
or create a student. TRUE and FALSE work on both.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("api", "core", "safety", "storage", "tasks", "utils")

INSERT = re.compile(
    r"INSERT\s+INTO\s+(\w+)\s*\(([^()]*)\)\s*VALUES\s*\(([^()]*)\)", re.IGNORECASE
)


def _boolean_columns():
    """{(table, column)} declared BOOLEAN in the schema."""
    schema = (ROOT / "storage/schema.py").read_text(encoding="utf-8")
    found = set()
    for table, body in re.findall(
        r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\s*\)", schema, re.DOTALL
    ):
        found |= {
            (table, column) for column in re.findall(r"(?m)^\s*(\w+) BOOLEAN", body)
        }
    return found


def _inserts():
    for folder in SOURCES:
        for path in sorted((ROOT / folder).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    for table, columns, values in INSERT.findall(node.value):
                        yield (
                            f"{path.relative_to(ROOT)}:{node.lineno}",
                            table,
                            [c.strip() for c in columns.split(",")],
                            [v.strip() for v in values.split(",")],
                        )


def test_booleans_are_not_inserted_as_integers():
    booleans = _boolean_columns()
    assert ("accounts", "is_active") in booleans  # the schema was understood
    wrong = [
        f"{where} {table}.{column} = {value}"
        for where, table, columns, values in _inserts()
        for column, value in zip(columns, values)
        if (table, column) in booleans and value in {"0", "1"}
    ]
    assert not wrong, "\n".join(wrong)
