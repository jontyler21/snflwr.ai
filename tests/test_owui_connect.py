"""Tests for scripts/owui_connect.py — dialect-aware Open WebUI config seeder.

Coverage:
  1. sqlite path — real in-memory/temp sqlite; asserts ollama block written with
     correct proxy URL + key, rc=0; re-run → rc=2 (already-correct short-circuit).
  2. Postgres dialect — mocked psycopg2; asserts %s placeholders used (not ?),
     correct JSON upserted, rc=0; re-run with same data → rc=2.
  3. Key from INTERNAL_API_KEY env var when stdin is empty.
  4. Proxy URL from SNFLWR_PROXY_URL env var.

Run with:
    DB_TYPE=sqlite DB_ENCRYPTION_ENABLED=false pytest tests/test_owui_connect.py -v
"""

import importlib
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import types
import uuid
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, call, patch
from urllib.parse import quote

import pytest

# ---------------------------------------------------------------------------
# Helper: load owui_connect from its file path (not a package import).
# ---------------------------------------------------------------------------


def _load_owui_connect():
    """Load scripts/owui_connect.py as a module without relying on sys.path."""
    repo_root = Path(__file__).parent.parent
    spec = importlib.util.spec_from_file_location(
        "owui_connect", repo_root / "scripts" / "owui_connect.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def owui_connect():
    return _load_owui_connect()


# ---------------------------------------------------------------------------
# Helper: build a temp sqlite DB with a `config` table.
# ---------------------------------------------------------------------------


def _make_sqlite_db(tmp_path: Path, initial_data: dict | None = None) -> Path:
    db_path = tmp_path / "webui.db"
    con = sqlite3.connect(str(db_path))
    con.execute(
        "CREATE TABLE config (id INTEGER PRIMARY KEY, data TEXT, version INTEGER)"
    )
    if initial_data is not None:
        con.execute(
            "INSERT INTO config (data, version) VALUES (?, 0)",
            (json.dumps(initial_data),),
        )
    con.commit()
    con.close()
    return db_path


# ===========================================================================
# Part 1 — sqlite path
# ===========================================================================


class TestSqlitePath:
    def test_fresh_db_inserts_ollama_block_and_returns_0(
        self, owui_connect, tmp_path, monkeypatch
    ):
        """Fresh DB (no config row) → INSERT → rc=0; ollama block is correct."""
        db_path = _make_sqlite_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "test-key-123")
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        rc = owui_connect.main()
        assert rc == 0

        con = sqlite3.connect(str(db_path))
        row = con.execute("SELECT data FROM config").fetchone()
        con.close()
        config = json.loads(row[0])
        ollama = config["ollama"]
        assert ollama["enable"] is True
        assert ollama["base_urls"] == ["http://snflwr-api:39150"]
        assert ollama["api_configs"]["0"]["key"] == "test-key-123"
        assert ollama["api_configs"]["0"]["enable"] is True

    def test_fresh_db_seeds_disclosure_banner(
        self, owui_connect, tmp_path, monkeypatch
    ):
        """Seeding also installs the required non-dismissible disclosure banner."""
        db_path = _make_sqlite_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "test-key-123")
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        assert owui_connect.main() == 0

        con = sqlite3.connect(str(db_path))
        config = json.loads(con.execute("SELECT data FROM config").fetchone()[0])
        con.close()
        banners = config["ui"]["banners"]
        banner = next(b for b in banners if b["id"] == "snflwr-disclosure")
        assert banner["dismissible"] is False
        assert "988" in banner["content"]  # crisis line
        assert "AI" in banner["content"]  # AI-content line
        # idempotent: no duplicate banner is added on re-run
        assert owui_connect.main() == 2
        con = sqlite3.connect(str(db_path))
        config = json.loads(con.execute("SELECT data FROM config").fetchone()[0])
        con.close()
        ids = [b["id"] for b in config["ui"]["banners"]]
        assert ids.count("snflwr-disclosure") == 1

    def test_existing_row_updates_and_returns_0(
        self, owui_connect, tmp_path, monkeypatch
    ):
        """Existing config row with different key → UPDATE → rc=0."""
        existing = {
            "version": 0,
            "ui": {},
            "ollama": {"enable": False, "base_urls": []},
        }
        db_path = _make_sqlite_db(tmp_path, initial_data=existing)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "new-key-abc")
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        rc = owui_connect.main()
        assert rc == 0

        con = sqlite3.connect(str(db_path))
        row = con.execute("SELECT data FROM config").fetchone()
        con.close()
        config = json.loads(row[0])
        assert config["ollama"]["api_configs"]["0"]["key"] == "new-key-abc"

    def test_already_correct_returns_2(self, owui_connect, tmp_path, monkeypatch):
        """Config already has correct key+URL → no-op → rc=2."""
        proxy = "http://snflwr-api:39150"
        key = "stable-key"
        existing = {
            "version": 0,
            "ui": {},
            "ollama": {
                "enable": True,
                "base_urls": [proxy],
                "api_configs": {"0": {"enable": True, "key": key}},
            },
        }
        # "Already correct" requires the disclosure banner AND background task
        # generation as it should be (owner decision 2026-09-24).
        owui_connect._apply_ui_settings(existing)
        db_path = _make_sqlite_db(tmp_path, initial_data=existing)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", key)
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        rc = owui_connect.main()
        assert rc == 2

    def test_re_run_returns_2(self, owui_connect, tmp_path, monkeypatch):
        """Running twice with the same key: first rc=0, second rc=2."""
        db_path = _make_sqlite_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "idempotent-key")
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        rc1 = owui_connect.main()
        rc2 = owui_connect.main()
        assert rc1 == 0
        assert rc2 == 2

    def test_custom_proxy_url_from_env(self, owui_connect, tmp_path, monkeypatch):
        """SNFLWR_PROXY_URL env var overrides the default proxy URL."""
        db_path = _make_sqlite_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "key-xyz")
        monkeypatch.setenv("SNFLWR_PROXY_URL", "http://snflwr-api-service:8000")

        rc = owui_connect.main()
        assert rc == 0

        con = sqlite3.connect(str(db_path))
        row = con.execute("SELECT data FROM config").fetchone()
        con.close()
        config = json.loads(row[0])
        assert config["ollama"]["base_urls"] == ["http://snflwr-api-service:8000"]


# ===========================================================================
# Part 2 — Postgres dialect (mocked psycopg2)
# ===========================================================================


def _make_pg_mock(initial_row=None):
    """Return a mock psycopg2 module with a fake connection."""
    mock_cur = MagicMock()
    mock_con = MagicMock()
    mock_con.cursor.return_value = mock_cur

    # Simulate SELECT id, data FROM config → initial_row or None
    mock_cur.fetchone.return_value = initial_row

    mock_psycopg2 = MagicMock()
    mock_psycopg2.connect.return_value = mock_con
    return mock_psycopg2, mock_con, mock_cur


class TestPostgresPath:
    def _run_with_pg_mock(
        self, owui_connect, monkeypatch, initial_row, key, proxy_url=None
    ):
        """Run main() with DATABASE_URL set + mocked psycopg2; return (rc, cur)."""
        mock_pg, mock_con, mock_cur = _make_pg_mock(initial_row=initial_row)

        monkeypatch.setenv(
            "DATABASE_URL", "postgresql://owui:pw@snflwr-pg-rw:5432/openwebui"
        )
        monkeypatch.setenv("INTERNAL_API_KEY", key)
        if proxy_url:
            monkeypatch.setenv("SNFLWR_PROXY_URL", proxy_url)
        else:
            monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        # Patch psycopg2 inside owui_connect's _postgres_path scope
        with patch.dict(sys.modules, {"psycopg2": mock_pg}):
            rc = owui_connect.main()

        return rc, mock_cur

    def test_fresh_pg_db_inserts_with_percent_s_placeholders(
        self, owui_connect, monkeypatch
    ):
        """Fresh Postgres DB (no row) → INSERT with %s placeholders → rc=0."""
        rc, mock_cur = self._run_with_pg_mock(
            owui_connect, monkeypatch, initial_row=None, key="pg-key-fresh"
        )
        assert rc == 0

        # Must use %s (Postgres) placeholders, NOT ? (sqlite)
        insert_calls = [
            c for c in mock_cur.execute.call_args_list if "INSERT" in str(c)
        ]
        assert insert_calls, "No INSERT call found"
        insert_sql = insert_calls[0][0][0]
        assert "%s" in insert_sql, f"Expected %s placeholder, got: {insert_sql!r}"
        assert (
            "?" not in insert_sql
        ), f"sqlite ? placeholder leaked into Postgres path: {insert_sql!r}"

        # The JSON payload should contain the correct ollama block
        insert_args = insert_calls[0][0][1]
        data_json = insert_args[0]
        config = json.loads(data_json)
        assert config["ollama"]["api_configs"]["0"]["key"] == "pg-key-fresh"
        assert config["ollama"]["base_urls"] == ["http://snflwr-api:39150"]

    def test_existing_pg_row_updates_with_percent_s(self, owui_connect, monkeypatch):
        """Existing Postgres row → UPDATE with %s placeholders → rc=0."""
        initial_config = {"version": 0, "ui": {}}
        initial_row = (42, json.dumps(initial_config))  # (id, data_str)

        rc, mock_cur = self._run_with_pg_mock(
            owui_connect, monkeypatch, initial_row=initial_row, key="pg-key-update"
        )
        assert rc == 0

        update_calls = [
            c for c in mock_cur.execute.call_args_list if "UPDATE" in str(c)
        ]
        assert update_calls, "No UPDATE call found"
        update_sql = update_calls[0][0][0]
        assert "%s" in update_sql
        assert "?" not in update_sql

        update_args = update_calls[0][0][1]
        data_json, row_id = update_args
        assert row_id == 42
        config = json.loads(data_json)
        assert config["ollama"]["api_configs"]["0"]["key"] == "pg-key-update"

    def test_pg_already_correct_returns_2(self, owui_connect, monkeypatch):
        """Postgres row already has correct key → rc=2 (no-op)."""
        proxy = "http://snflwr-api:39150"
        key = "pg-stable-key"
        existing = {
            "version": 0,
            "ui": {},
            "ollama": {
                "enable": True,
                "base_urls": [proxy],
                "api_configs": {"0": {"enable": True, "key": key}},
            },
        }
        # "Already correct" requires the disclosure banner AND background task
        # generation as it should be (owner decision 2026-09-24).
        owui_connect._apply_ui_settings(existing)
        initial_row = (7, json.dumps(existing))

        rc, mock_cur = self._run_with_pg_mock(
            owui_connect, monkeypatch, initial_row=initial_row, key=key
        )
        assert rc == 2

        # No INSERT or UPDATE should have been called
        write_calls = [
            c
            for c in mock_cur.execute.call_args_list
            if "INSERT" in str(c) or "UPDATE" in str(c)
        ]
        assert not write_calls, f"Unexpected write calls: {write_calls}"

    def test_pg_path_selected_when_database_url_set(self, owui_connect, monkeypatch):
        """When DATABASE_URL=postgresql://..., psycopg2.connect is called (not sqlite)."""
        mock_pg, mock_con, mock_cur = _make_pg_mock(initial_row=None)
        monkeypatch.setenv("DATABASE_URL", "postgresql://owui:pw@host:5432/openwebui")
        monkeypatch.setenv("INTERNAL_API_KEY", "dialect-test-key")
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        with patch.dict(sys.modules, {"psycopg2": mock_pg}):
            rc = owui_connect.main()

        mock_pg.connect.assert_called_once_with(
            "postgresql://owui:pw@host:5432/openwebui"
        )
        assert rc == 0

    def test_sqlite_path_selected_when_database_url_absent(
        self, owui_connect, tmp_path, monkeypatch
    ):
        """When DATABASE_URL is unset, the sqlite path is taken (not psycopg2)."""
        db_path = _make_sqlite_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "sqlite-dialect-key")
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        mock_pg = MagicMock()

        with patch.dict(sys.modules, {"psycopg2": mock_pg}):
            rc = owui_connect.main()

        # psycopg2.connect must NOT have been called
        mock_pg.connect.assert_not_called()
        assert rc == 0


# ===========================================================================
# Part 3 — Key source: INTERNAL_API_KEY env var vs stdin fallback
# ===========================================================================


class TestKeySource:
    def test_key_from_env_var(self, owui_connect, tmp_path, monkeypatch):
        """INTERNAL_API_KEY env var is used when set; stdin is not consulted."""
        db_path = _make_sqlite_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "env-provided-key")
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        # Provide a DIFFERENT key on stdin — env var should win
        with patch("sys.stdin", StringIO("stdin-key-should-not-be-used")):
            rc = owui_connect.main()

        assert rc == 0
        con = sqlite3.connect(str(db_path))
        row = con.execute("SELECT data FROM config").fetchone()
        con.close()
        config = json.loads(row[0])
        assert config["ollama"]["api_configs"]["0"]["key"] == "env-provided-key"

    def test_key_from_stdin_when_env_unset(self, owui_connect, tmp_path, monkeypatch):
        """When INTERNAL_API_KEY is unset, key is read from stdin (home flow)."""
        db_path = _make_sqlite_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("INTERNAL_API_KEY", raising=False)
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        with patch("sys.stdin", StringIO("stdin-provided-key\n")):
            rc = owui_connect.main()

        assert rc == 0
        con = sqlite3.connect(str(db_path))
        row = con.execute("SELECT data FROM config").fetchone()
        con.close()
        config = json.loads(row[0])
        assert config["ollama"]["api_configs"]["0"]["key"] == "stdin-provided-key"

    def test_empty_key_returns_error(self, owui_connect, monkeypatch):
        """Both env and stdin empty → rc=1."""
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("INTERNAL_API_KEY", raising=False)
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        with patch("sys.stdin", StringIO("")):
            rc = owui_connect.main()

        assert rc == 1

    def test_env_key_whitespace_stripped(self, owui_connect, tmp_path, monkeypatch):
        """INTERNAL_API_KEY with surrounding whitespace is stripped."""
        db_path = _make_sqlite_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "  padded-key  ")
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

        rc = owui_connect.main()
        assert rc == 0

        con = sqlite3.connect(str(db_path))
        row = con.execute("SELECT data FROM config").fetchone()
        con.close()
        config = json.loads(row[0])
        assert config["ollama"]["api_configs"]["0"]["key"] == "padded-key"


# ===========================================================================
# Part 3 — Open WebUI 0.10+ key-value config schema (sqlite)
# ===========================================================================


def _make_kv_db(tmp_path: Path, rows: dict | None = None) -> Path:
    """Build the 0.10+ schema as OWUI has it since 0.10."""
    db_path = tmp_path / "webui.db"
    con = sqlite3.connect(str(db_path))
    con.execute(
        'CREATE TABLE config ("key" TEXT NOT NULL, value JSON NOT NULL, '
        'updated_at BIGINT, PRIMARY KEY ("key"))'
    )
    for k, v in (rows or {}).items():
        con.execute(
            "INSERT INTO config (key, value, updated_at) VALUES (?, ?, 0)",
            (k, json.dumps(v)),
        )
    con.commit()
    con.close()
    return db_path


def _kv(db_path: Path) -> dict:
    con = sqlite3.connect(str(db_path))
    rows = dict(con.execute("SELECT key, value FROM config").fetchall())
    con.close()
    return {k: json.loads(v) for k, v in rows.items()}


class TestKeyValueSchema:
    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)

    def test_rotated_key_replaces_the_stale_one(
        self, owui_connect, tmp_path, monkeypatch
    ):
        """The 2026-09-19 incident: OWUI kept the OLD key after a rotation."""
        db_path = _make_kv_db(
            tmp_path,
            {
                "ollama.enable": True,
                "ollama.base_urls": ["http://snflwr-api:39150"],
                "ollama.api_configs": {"0": {"enable": True, "key": "old-key"}},
                "ui.banners": [],
                "rag.ollama.base_url": "http://elsewhere:1",
            },
        )
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.setenv("INTERNAL_API_KEY", "new-key")

        assert owui_connect.main() == 0
        kv = _kv(db_path)
        assert kv["ollama.api_configs"]["0"]["key"] == "new-key"
        assert kv["ollama.enable"] is True
        assert kv["ollama.base_urls"] == ["http://snflwr-api:39150"]
        # Settings this script does not manage are untouched.
        assert kv["rag.ollama.base_url"] == "http://elsewhere:1"

    def test_seeds_non_dismissible_banner_and_keeps_other_banners(
        self, owui_connect, tmp_path, monkeypatch
    ):
        other = {"id": "admin-note", "type": "warning", "content": "hi"}
        db_path = _make_kv_db(tmp_path, {"ui.banners": [other]})
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.setenv("INTERNAL_API_KEY", "k")

        assert owui_connect.main() == 0
        banners = _kv(db_path)["ui.banners"]
        assert banners[0]["id"] == owui_connect._DISCLOSURE_BANNER_ID
        assert banners[0]["dismissible"] is False
        assert "988" in banners[0]["content"]
        # SB 243 §22604 suitability notice rides on the same banner.
        assert "may not be suitable for some minors" in banners[0]["content"]
        assert other in banners

    def test_fresh_kv_table_inserts_rows(self, owui_connect, tmp_path, monkeypatch):
        db_path = _make_kv_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.setenv("INTERNAL_API_KEY", "k")

        assert owui_connect.main() == 0
        assert set(_kv(db_path)) == set(owui_connect._KV_KEYS)

    def test_second_run_is_a_no_op(self, owui_connect, tmp_path, monkeypatch):
        db_path = _make_kv_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        monkeypatch.setenv("INTERNAL_API_KEY", "k")

        assert owui_connect.main() == 0
        before = _kv(db_path)
        assert owui_connect.main() == 2
        assert _kv(db_path) == before


@pytest.mark.skipif(
    not os.getenv("POSTGRES_HOST"),
    reason="POSTGRES_HOST not set — postgres-tier test",
)
class TestKeyValueSchemaOnPostgres:
    """A school's chat page. psycopg2 decodes a json column, sqlite3 does not."""

    @pytest.fixture
    def config_table(self, monkeypatch):
        """OWUI's config table in a schema of its own, with main() pointed at it."""
        psycopg2 = pytest.importorskip("psycopg2")
        schema = f"owui_{uuid.uuid4().hex}"
        user = quote(os.getenv("POSTGRES_USER", "snflwr"), safe="")
        password = quote(os.getenv("POSTGRES_PASSWORD", ""), safe="")
        host = os.environ["POSTGRES_HOST"]
        port = os.getenv("POSTGRES_PORT", "5432")
        name = os.getenv("POSTGRES_DATABASE", os.getenv("POSTGRES_DB", "snflwr_test"))
        url = f"postgresql://{user}:{password}@{host}:{port}/{name}"
        con = psycopg2.connect(url)
        con.autocommit = True
        cur = con.cursor()
        # A run that failed can still hold the table: report that, don't wait for it.
        cur.execute("SET lock_timeout = '5s'")
        cur.execute(f"CREATE SCHEMA {schema}")
        cur.execute(
            f'CREATE TABLE {schema}.config ("key" text PRIMARY KEY, '
            "value json NOT NULL, updated_at bigint)"
        )
        monkeypatch.setenv("DATABASE_URL", f"{url}?options=-csearch_path%3D{schema}")
        monkeypatch.setenv("INTERNAL_API_KEY", "k")
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)
        try:
            yield cur, f"{schema}.config"
        finally:
            cur.execute(f"DROP SCHEMA {schema} CASCADE")
            con.close()

    def test_the_chat_page_starts_a_second_time(
        self, owui_connect, config_table, monkeypatch
    ):
        cur, table = config_table

        def saved():
            cur.execute(f'SELECT "key", value FROM {table}')
            return dict(cur.fetchall())

        assert owui_connect.main() == 0
        first = saved()
        assert set(first) == set(owui_connect._KV_KEYS)
        assert isinstance(first["system_model.title.prompt_template"], str)

        assert owui_connect.main() == 2
        assert saved() == first

        # A rotated key reaches a page that has run before.
        monkeypatch.setenv("INTERNAL_API_KEY", "new-key")
        assert owui_connect.main() == 0
        assert saved()["ollama.api_configs"]["0"]["key"] == "new-key"


class TestBackgroundTasksOff:
    """OWUI title/tags/follow-up generation ran as full tutor turns under the
    child's identity and took the single inference slot after every reply, so a
    quick reply got "busy" (2026-09-24). Owner decision: all three off. Titles are on
    again since 2026-12-24 with a prompt that the proxy answers without a model."""

    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "k")

    def test_kv_schema_keeps_the_tutor_out_of_background_tasks(
        self, owui_connect, tmp_path, monkeypatch
    ):
        db_path = _make_kv_db(
            tmp_path,
            {
                "system_model.title.enable": True,
                "system_model.tags.enable": True,
                "system_model.follow_up.enable": True,
                "system_model.autocomplete.enable": False,
            },
        )
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        assert owui_connect.main() == 0
        kv = _kv(db_path)
        assert kv["system_model.title.enable"] is True
        assert kv["system_model.title.prompt_template"].startswith("[snflwr.ai]")
        assert kv["system_model.tags.enable"] is False
        assert kv["system_model.follow_up.enable"] is False
        assert kv["system_model.autocomplete.enable"] is False  # unmanaged, untouched

    def test_banner_present_but_tasks_on_is_not_already_ok(
        self, owui_connect, tmp_path, monkeypatch
    ):
        db_path = _make_kv_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        assert owui_connect.main() == 0  # seeds everything
        con = sqlite3.connect(str(db_path))
        con.execute(
            "UPDATE config SET value = 'true' WHERE key = 'system_model.tags.enable'"
        )
        con.commit()
        con.close()
        assert owui_connect.main() == 0  # re-applies, does not report "already ok"
        assert _kv(db_path)["system_model.tags.enable"] is False
        assert owui_connect.main() == 2  # now genuinely already ok


class TestRatingsOff:
    """A rated answer is stored with its whole chat, where the owner can read it. A
    child's report about someone at home must not end up there."""

    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "k")

    @pytest.mark.parametrize("before", [{}, {"ui.enable_message_rating": True}])
    def test_ratings_are_turned_off(self, owui_connect, tmp_path, monkeypatch, before):
        db_path = _make_kv_db(tmp_path, before)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        assert owui_connect.main() == 0
        assert _kv(db_path)["ui.enable_message_rating"] is False
        assert owui_connect.main() == 2

    def test_turned_back_on_is_corrected_by_the_next_run(
        self, owui_connect, tmp_path, monkeypatch
    ):
        db_path = _make_kv_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        assert owui_connect.main() == 0
        con = sqlite3.connect(str(db_path))
        con.execute(
            "UPDATE config SET value = 'true' WHERE key = 'ui.enable_message_rating'"
        )
        con.commit()
        con.close()
        assert owui_connect.main() == 0
        assert _kv(db_path)["ui.enable_message_rating"] is False


class TestProxyIsTheOnlyModelProvider:
    """The safety pipeline runs in the snflwr-api proxy. Open WebUI's own OpenAI
    connection (on by default) and per-user direct connections go around it, and
    Open WebUI ignores their environment variables once its database exists."""

    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("SNFLWR_PROXY_URL", raising=False)
        monkeypatch.setenv("INTERNAL_API_KEY", "k")

    def test_existing_install_with_a_saved_key_is_cut_off_and_told(
        self, owui_connect, tmp_path, monkeypatch, capsys
    ):
        db_path = _make_kv_db(
            tmp_path,
            {
                "openai.enable": True,
                "openai.api_keys": ["sk-family"],
                "tether.enable": True,
            },
        )
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))

        assert owui_connect.main() == 0
        kv = _kv(db_path)
        assert kv["openai.enable"] is False
        assert kv["tether.enable"] is False
        assert kv["openai.api_keys"] == ["sk-family"]  # the family's, not ours
        out = capsys.readouterr().out
        assert "Turned off Open WebUI's OpenAI connection" in out
        assert "sk-family" not in out

    def test_unused_default_connection_is_turned_off_quietly(
        self, owui_connect, tmp_path, monkeypatch, capsys
    ):
        """What every install before this change holds: enabled, empty key."""
        db_path = _make_kv_db(
            tmp_path, {"openai.enable": True, "openai.api_keys": [""]}
        )
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))

        assert owui_connect.main() == 0
        assert _kv(db_path)["openai.enable"] is False
        assert "Turned off" not in capsys.readouterr().out

    @pytest.mark.parametrize("setting", ["openai.enable", "tether.enable"])
    def test_turned_back_on_is_corrected_by_the_next_run(
        self, owui_connect, tmp_path, monkeypatch, setting
    ):
        db_path = _make_kv_db(tmp_path)
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))
        assert owui_connect.main() == 0
        con = sqlite3.connect(str(db_path))
        con.execute("UPDATE config SET value = 'true' WHERE key = ?", (setting,))
        con.commit()
        con.close()

        assert owui_connect.main() == 0
        assert _kv(db_path)[setting] is False
        assert owui_connect.main() == 2

    def test_blob_schema_is_covered_too(self, owui_connect, tmp_path, monkeypatch):
        db_path = _make_sqlite_db(
            tmp_path,
            initial_data={
                "version": 0,
                "ui": {},
                "openai": {"enable": True, "api_keys": ["sk-family"]},
            },
        )
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))

        assert owui_connect.main() == 0
        con = sqlite3.connect(str(db_path))
        config = json.loads(con.execute("SELECT data FROM config").fetchone()[0])
        con.close()
        assert config["openai"] == {"enable": False, "api_keys": ["sk-family"]}
        assert config["tether"]["enable"] is False


class TestDisclosureWording:
    """Every place a student or parent is told this is an AI says the same thing."""

    ROOT = Path(__file__).resolve().parents[1]

    def test_banner_says_it_is_not_human(self, owui_connect):
        # Washington HB 2225 and Colorado HB 26-1263: "artificially generated and
        # not human", shown for as long as the chat is on screen.
        banner = owui_connect._DISCLOSURE_BANNER
        assert "not a human" in banner["content"]
        assert "artificially generated" in banner["content"]
        assert banner["dismissible"] is False

    @pytest.mark.parametrize(
        "compose_file",
        [
            "frontend/open-webui/docker-compose.yaml",  # start_snflwr.sh and Windows
            "docker/compose/docker-compose.yml",  # school
        ],
    )
    def test_stacks_without_the_seeder_show_the_same_banner(
        self, owui_connect, compose_file
    ):
        """Nothing runs owui_connect.py against these, so the banner has to come from
        the environment."""
        import yaml

        compose = yaml.safe_load((self.ROOT / compose_file).read_text())
        env = dict(
            line.split("=", 1)
            for line in compose["services"]["open-webui"]["environment"]
        )
        assert json.loads(env["WEBUI_BANNERS"]) == [owui_connect._DISCLOSURE_BANNER]
        assert env["PENDING_USER_OVERLAY_TITLE"] == owui_connect._WAITING_TITLE
        assert env["PENDING_USER_OVERLAY_CONTENT"] == owui_connect._WAITING_TEXT

    def test_a_child_who_waits_for_consent_sees_where_to_get_help(self, owui_connect):
        config = owui_connect._apply_ui_settings({})
        assert owui_connect._ui_settings_ok(config)
        text = config["ui"]["pending_user_overlay_content"]
        assert "parent" in text
        for line in ("988", "1-800-422-4453", "911"):
            assert line in text

    def test_dashboard_says_it_is_not_human(self):
        source = (
            self.ROOT / "api/static/dashboard/components/disclosures.js"
        ).read_text()
        notice = source.split("const AI_NOTICE =")[1].split(";")[0]
        assert "not a human" in notice
        assert "artificially generated" in notice


class TestEasyToSee:
    """Open WebUI's own mode with darker text, for everybody from the start."""

    def test_it_is_switched_on_beside_other_settings(self, owui_connect):
        config = {"ui": {"default_interface_settings": {"widescreenMode": True}}}
        assert not owui_connect._easy_to_see(config)
        assert owui_connect._apply_easy_to_see(config)["ui"][
            "default_interface_settings"
        ] == {"highContrastMode": True, "widescreenMode": True}

    def test_an_administrator_can_switch_it_off_for_good(self, owui_connect):
        config = {"ui": {"default_interface_settings": {"highContrastMode": False}}}
        assert owui_connect._easy_to_see(config)
        kept = owui_connect._apply_easy_to_see(config)
        assert kept["ui"]["default_interface_settings"] == {"highContrastMode": False}


class TestPromptSuggestions:
    """Open WebUI suggests exam vocabulary, options trading and what to do with
    "my kids' art" on a new chat. A child should see things a child would ask."""

    ROOT = Path(__file__).resolve().parent.parent
    STOCK = [
        {
            "title": ["Help me study", "vocabulary for a college entrance exam"],
            "content": "Help me study vocabulary: write a sentence for me",
        },
        {
            "title": ["Give me ideas", "for what to do with my kids' art"],
            "content": "What are 5 creative things I could do with my kids' art?",
        },
    ]

    @pytest.fixture(autouse=True)
    def _key(self, monkeypatch):
        monkeypatch.setenv("INTERNAL_API_KEY", "k")

    def test_existing_install_gets_ours(self, owui_connect, tmp_path, monkeypatch):
        db_path = _make_kv_db(tmp_path, {"ui.prompt_suggestions": self.STOCK})
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))

        assert owui_connect.main() == 0
        assert _kv(db_path)["ui.prompt_suggestions"] == owui_connect._PROMPT_SUGGESTIONS
        assert owui_connect.main() == 2

    def test_an_update_adds_the_students_settings(
        self, owui_connect, tmp_path, monkeypatch
    ):
        older = owui_connect._OLDER_SUGGESTIONS
        assert older[-1]["title"] == ["Help me write", "a story of my own"]
        db_path = _make_kv_db(tmp_path, {"ui.prompt_suggestions": older})
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))

        assert owui_connect.main() == 0
        assert _kv(db_path)["ui.prompt_suggestions"][-1]["content"] == "my settings"

    def test_the_settings_are_offered_in_words_that_work(self, owui_connect):
        from core.student_settings import Command, command_in

        words = owui_connect._PROMPT_SUGGESTIONS[-1]["content"]
        assert command_in(words) == Command("show")
        assert f"write: {words}." in owui_connect._DISCLOSURE_BANNER_CONTENT

    def test_a_family_keeps_its_own(self, owui_connect, tmp_path, monkeypatch):
        own = {"title": ["Practice", "piano notes"], "content": "Quiz me on notes"}
        db_path = _make_kv_db(tmp_path, {"ui.prompt_suggestions": [own]})
        monkeypatch.setattr(owui_connect, "DB_PATH", str(db_path))

        assert owui_connect.main() == 0
        assert _kv(db_path)["ui.prompt_suggestions"] == [own]

    @pytest.mark.parametrize(
        "compose_file",
        [
            "frontend/open-webui/docker-compose.yaml",
            "docker/compose/docker-compose.yml",
            "docker/compose/docker-compose.home.yml",
        ],
    )
    def test_new_installs_start_with_ours(self, owui_connect, compose_file):
        import yaml

        compose = yaml.safe_load((self.ROOT / compose_file).read_text())
        service = next(
            s
            for s in compose["services"].values()
            if any(
                "ENABLE_ADMIN_CHAT_ACCESS" in str(e) for e in s.get("environment", [])
            )
        )
        env = dict(line.split("=", 1) for line in service["environment"])
        assert (
            json.loads(env["DEFAULT_PROMPT_SUGGESTIONS"])
            == owui_connect._PROMPT_SUGGESTIONS
        )

    def test_kubernetes_starts_with_ours(self, owui_connect):
        import yaml

        docs = yaml.safe_load_all(
            (self.ROOT / "enterprise/k8s/open-webui-deployment.yaml").read_text()
        )
        deployment = next(d for d in docs if d["kind"] == "Deployment")
        env = {
            e["name"]: e.get("value")
            for e in deployment["spec"]["template"]["spec"]["containers"][0]["env"]
        }
        assert (
            json.loads(env["DEFAULT_PROMPT_SUGGESTIONS"])
            == owui_connect._PROMPT_SUGGESTIONS
        )
