import os
import sys
import uuid
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Test database: run on plain SQLite, not SQLCipher.
# ---------------------------------------------------------------------------
# Production defaults DB_ENCRYPTION_ENABLED=true, and sqlcipher3-binary ships in
# requirements.txt, so without this the entire unit suite would run against the
# encrypted adapter. The unit tests target plain-sqlite3 semantics (exception
# types, PRAGMA results, backup/restore of a readable file) and many already try
# to opt out via monkeypatch.setenv — but system_config reads this value once at
# import time, so a per-test setenv lands too late. Set it here, before config is
# imported, so the opt-out actually takes effect. setdefault means an explicit
# DB_ENCRYPTION_ENABLED in the environment still wins. The encrypted adapter is
# covered directly by tests/test_encrypted_db_adapter.py, and the real encrypted
# init path is covered by the config-validation CI job (init_db.py).
os.environ.setdefault("DB_ENCRYPTION_ENABLED", "false")
# Rate-limit counters default to a shared SQLite file in production; keep test
# sessions hermetic (tests that need the shared store pass an explicit path).
os.environ.setdefault("SNFLWR_RATE_LIMIT_DB", "memory")
os.environ.setdefault("SNFLWR_SHARED_STATE_DB", "memory")

# ---------------------------------------------------------------------------
# Serving plan: give the suite a deployment that is allowed to tutor.
# ---------------------------------------------------------------------------
# core.serving_plan refuses to tutor unless the model that will be SERVED is one
# a sealed run certified, and it reads the card with nvidia-smi. CI has no GPU
# and no configured model, so every proxy test would otherwise receive the
# "tutor unavailable" block instead of a tutoring turn -- 61 of them did, which
# is how this fixture came to exist.
#
# Declaring the card is enough: with no model pinned, the floor selects the
# largest certified backbone that fits, which is the certified reference
# deployment. Deliberately NOT setting OLLAMA_DEFAULT_MODEL -- that value also
# drives which models a student may see and which model the reveal confirm
# resolves to, and pinning it here broke four unrelated tests.
# The floor itself is exercised directly, with its own stubs, in
# tests/test_serving_plan.py and tests/test_proxy_admission.py.
os.environ.setdefault("INFERENCE_VRAM_GB", "24")

# The homework answer check is on in every install and asks two models on each turn.
# Tests about something else would have to fake both, so it is off here. Its own tests
# (test_pedagogy_*.py) switch it on, and test_homework_check_is_on.py holds the default.
os.environ.setdefault("GUIDANCE_ENFORCEMENT_ENABLED", "false")
os.environ.setdefault("GUIDANCE_GATE_MODEL", "none")


# ---------------------------------------------------------------------------
# Optional dependency detection for skip markers
# ---------------------------------------------------------------------------
def _can_import(module_name: str) -> bool:
    try:
        __import__(module_name)
        return True
    except ImportError:
        return False


has_redis = _can_import("redis")
has_httpx = _can_import("httpx")
has_pydantic = _can_import("pydantic")
has_schedule = _can_import("schedule")

requires_redis = pytest.mark.skipif(not has_redis, reason="redis package not installed")
requires_httpx = pytest.mark.skipif(not has_httpx, reason="httpx package not installed")
requires_pydantic = pytest.mark.skipif(
    not has_pydantic, reason="pydantic package not installed"
)
requires_schedule = pytest.mark.skipif(
    not has_schedule, reason="schedule package not installed"
)


@pytest.fixture(autouse=True)
def _alerts_are_not_remembered_between_tests(monkeypatch):
    """Give each test its own record of outages and of the warnings already sent.

    It lives in Redis or a shared file, where one test's outage would silence the
    next test's alert.
    """
    from utils import shared_state

    store = shared_state.ProcessState()
    monkeypatch.setattr(shared_state, "process_state", store)
    monkeypatch.setattr(shared_state, "widest_store", lambda: store)


@pytest.fixture(autouse=True)
def _children_have_already_been_told_it_is_an_ai(monkeypatch):
    """Put every child in the middle of a chat, so that a test sees the reply alone.

    Whether the notice leads a reply would otherwise depend on which test chatted as
    the same child before. Tests of the notice use a clock of their own.
    """
    import time

    from api.routes.ollama_proxy import break_reminder as br

    clock = br.BreakReminder(use_shared=False)
    started = time.time()
    monkeypatch.setattr(
        clock, "_load", lambda profile_id: {"last": started, "seen": started}
    )
    monkeypatch.setattr(br, "break_reminder", clock)


@pytest.fixture(autouse=True)
def _no_test_asks_the_internet_for_a_newer_version(monkeypatch):
    """The job that does is one of those that tests run all together."""
    monkeypatch.setattr("config.system_config.UPDATE_CHECK_ENABLED", False)


@pytest.fixture(autouse=True)
def later(monkeypatch):
    """What utils.try_again plans for later: pairs of the wait and the call.

    Nothing runs by itself, because it would run in the middle of another test.
    """
    planned = []
    monkeypatch.setattr(
        "utils.try_again._after", lambda seconds, run: planned.append((seconds, run))
    )
    return planned


# ---------------------------------------------------------------------------
# Real databases
# ---------------------------------------------------------------------------
@pytest.fixture
def postgres_database(monkeypatch):
    """The name of a new, empty PostgreSQL database, dropped afterwards.

    Needs POSTGRES_HOST (set in CI). Touches no other database on that server.
    """
    if not os.getenv("POSTGRES_HOST"):
        pytest.skip("POSTGRES_HOST not set - postgres-tier test")
    psycopg2 = pytest.importorskip("psycopg2")

    from config import system_config

    server = {
        "host": os.getenv("POSTGRES_HOST"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "user": os.getenv("POSTGRES_USER", "snflwr"),
        "password": os.getenv("POSTGRES_PASSWORD", ""),
    }
    admin = psycopg2.connect(
        dbname=os.getenv("POSTGRES_DATABASE", os.getenv("POSTGRES_DB", "snflwr_test")),
        **server,
    )
    admin.autocommit = True
    name = f"snflwr_test_{uuid.uuid4().hex}"
    with admin.cursor() as cur:
        cur.execute(f"CREATE DATABASE {name}")

    monkeypatch.setattr(system_config, "POSTGRES_HOST", server["host"])
    monkeypatch.setattr(system_config, "POSTGRES_PORT", server["port"])
    monkeypatch.setattr(system_config, "POSTGRES_USER", server["user"])
    monkeypatch.setattr(system_config, "POSTGRES_PASSWORD", server["password"])
    monkeypatch.setattr(system_config, "POSTGRES_DB", name)
    monkeypatch.setattr(
        system_config, "POSTGRES_SSLMODE", os.getenv("POSTGRES_SSLMODE", "prefer")
    )
    try:
        yield name
    finally:
        with admin.cursor() as cur:
            cur.execute(f"DROP DATABASE {name} WITH (FORCE)")
        admin.close()


@pytest.fixture(params=["sqlite", "sqlcipher", "postgres"])
def each_database(request, tmp_path, monkeypatch):
    """A migrated, throwaway database of each kind that is deployed.

    * sqlite     plain SQLite
    * sqlcipher  encrypted SQLite, what the home version runs
    * postgres   PostgreSQL, what the school version runs
    """
    from config import system_config
    from storage.database import DatabaseManager

    # Closing a PostgreSQL manager drops the app's own one from this register.
    monkeypatch.setattr(DatabaseManager, "_instances", dict(DatabaseManager._instances))
    if request.param == "postgres":
        path = Path(request.getfixturevalue("postgres_database"))
        manager = DatabaseManager(db_path=path, db_type="postgresql")
    else:
        if request.param == "sqlcipher":
            pytest.importorskip("sqlcipher3")
            monkeypatch.setattr(system_config, "DB_ENCRYPTION_ENABLED", True)
            monkeypatch.setattr(system_config, "DB_ENCRYPTION_KEY", "ab" * 32)
        path = tmp_path / "test.db"
        manager = DatabaseManager(db_path=path, db_type="sqlite")

    manager.initialize_database()
    try:
        yield manager
    finally:
        if manager.db_type == "postgresql":
            manager.adapter.shutdown_pool()
        else:
            manager.adapter.close()
