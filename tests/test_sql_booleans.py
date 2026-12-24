"""Statements must work on PostgreSQL as well as on SQLite.

SQLite stores booleans as integers and accepts 1. PostgreSQL rejects an integer in
a boolean column, so on the school version nobody could sign in as administrator
or create a student. TRUE and FALSE work on both.

This reads the numbers written in the SQL itself. Numbers passed as parameters are
caught by tests/test_routes_on_every_database.py, which runs the statements.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("api", "core", "safety", "storage", "tasks", "utils")

INSERT = re.compile(
    r"INSERT\s+INTO\s+(\w+)\s*\(([^()]*)\)\s*VALUES\s*\(([^()]*)\)", re.IGNORECASE
)
TABLE = re.compile(r"\b(?:FROM|JOIN|UPDATE|INTO)\s+(\w+)", re.IGNORECASE)
COMPARED_WITH_NUMBER = re.compile(r"\b(\w+)\s*(?:=|!=|<>)\s*[01]\b")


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


def _strings():
    """(place, text) of every string in the application, f-strings in pieces."""
    for folder in SOURCES:
        for path in sorted((ROOT / folder).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    yield f"{path.relative_to(ROOT)}:{node.lineno}", node.value


def _inserts():
    for where, text in _strings():
        for table, columns, values in INSERT.findall(text):
            yield (
                where,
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


def test_booleans_are_not_compared_with_integers():
    """Covers SET and WHERE. Applies to a table's column only where that table is
    named: error_tracking.resolved, for one, really is an integer."""
    booleans = _boolean_columns()
    wrong = []
    for where, text in _strings():
        tables = set(TABLE.findall(text))
        wrong += [
            f"{where} {column} compared with or set to a number"
            for column in COMPARED_WITH_NUMBER.findall(text)
            if any((table, column) in booleans for table in tables)
        ]
    assert not wrong, "\n".join(wrong)
