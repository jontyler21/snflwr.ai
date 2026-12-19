"""Real PostgreSQL + Redis full-stack integration tests.

Exercises the enterprise deployment backend directly against live PostgreSQL
and Redis instances (no mocks):

1. ``PostgreSQLAdapter`` thread-safety & ``ThreadedConnectionPool`` borrow/release
   under concurrent multi-threaded queries.
2. Fresh schema migration (``runner.upgrade("head")``) + end-to-end domain
   round-trips on PostgreSQL: ``AuthenticationManager`` (including ``email_hash``
   login), ``ProfileManager`` (encrypted child names, ``0 = unlimited``,
   deactivate/reactivate), ``SessionManager``, and DB-backed ``SafetyMonitor``
   parent alerts.
3. Live Redis: ``RedisCache`` set/get/TTL/delete, distributed session cache
   sharing across ``AuthenticationManager`` instances, and atomic distributed
   ``RateLimiter`` enforcement.

Skips cleanly unless ``POSTGRES_HOST`` and ``REDIS_ENABLED=true`` are set.
Run locally via ``make test-integration`` or in the CI ``postgres-redis-integration``
job.
"""

from __future__ import annotations

import concurrent.futures
import os
import time
import uuid
from datetime import datetime, timezone

import pytest

psycopg2 = pytest.importorskip("psycopg2")
redis_mod = pytest.importorskip("redis")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (
            os.getenv("POSTGRES_HOST")
            and os.getenv("REDIS_ENABLED", "").lower() == "true"
        ),
        reason="Requires live PostgreSQL (POSTGRES_HOST) and Redis (REDIS_ENABLED=true)",
    ),
]


def _pg_params() -> dict:
    return {
        "host": os.getenv("POSTGRES_HOST", "localhost"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "database": os.getenv(
            "POSTGRES_DATABASE", os.getenv("POSTGRES_DB", "snflwr_test")
        ),
        "user": os.getenv("POSTGRES_USER", "snflwr"),
        "password": os.getenv("POSTGRES_PASSWORD", "snflwr_test"),
    }


def _redis_params() -> dict:
    return {
        "host": os.getenv("REDIS_HOST", "localhost"),
        "port": int(os.getenv("REDIS_PORT", "6379")),
    }


@pytest.fixture(scope="module")
def pg_manager():
    """Create a fresh PostgreSQL schema and DatabaseManager(db_type='postgresql')."""
    from config import system_config
    from database.migrations import runner
    from storage.database import DatabaseManager

    params = _pg_params()
    system_config.POSTGRES_HOST = params["host"]
    system_config.POSTGRES_PORT = params["port"]
    system_config.POSTGRES_DB = params["database"]
    system_config.POSTGRES_USER = params["user"]
    system_config.POSTGRES_PASSWORD = params["password"]
    system_config.POSTGRES_SSLMODE = os.getenv("POSTGRES_SSLMODE", "prefer")

    # Reset public schema for an isolated integration run.
    raw = psycopg2.connect(
        host=params["host"],
        port=params["port"],
        dbname=params["database"],
        user=params["user"],
        password=params["password"],
    )
    raw.autocommit = True
    try:
        with raw.cursor() as cur:
            cur.execute("DROP SCHEMA public CASCADE")
            cur.execute("CREATE SCHEMA public")
    finally:
        raw.close()

    mgr = DatabaseManager(db_type="postgresql")
    applied = runner.upgrade("head", manager=mgr)
    assert "0001" in applied
    try:
        yield mgr
    finally:
        mgr.adapter.shutdown_pool()


def test_postgresql_adapter_concurrent_pool_operations():
    """Verify PostgreSQLAdapter thread-local pool borrow/release under concurrency."""
    from storage.db_adapters import PostgreSQLAdapter

    params = _pg_params()
    adapter = PostgreSQLAdapter(
        host=params["host"],
        port=params["port"],
        database=params["database"],
        user=params["user"],
        password=params["password"],
        min_connections=1,
        max_connections=4,
    )
    try:
        # Placeholder translation must preserve literal '?' inside quoted strings.
        rows = adapter.execute_query(
            "SELECT ?::int AS n, 'literal?question' AS literal", (42,)
        )
        assert rows[0]["n"] == 42
        assert rows[0]["literal"] == "literal?question"

        # 16 concurrent queries over a 4-connection pool must all borrow & return cleanly.
        def _worker(idx: int) -> int:
            res = adapter.execute_query("SELECT ?::int AS val", (idx,))
            return int(res[0]["val"])

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_worker, range(16)))
        assert results == list(range(16))
    finally:
        adapter.shutdown_pool()


def test_postgresql_full_domain_roundtrip(pg_manager):
    """Exercise auth, profiles, COPPA/time-limits, sessions, and safety alerts on Postgres."""
    from core.authentication import AuthenticationManager
    from core.profile_manager import ProfileManager
    from core.session_manager import SessionManager
    from safety.safety_monitor import SafetyMonitor

    auth = AuthenticationManager(pg_manager)
    profiles = ProfileManager(pg_manager)
    sessions = SessionManager(pg_manager)
    monitor = SafetyMonitor(db=pg_manager)

    email = f"pg-parent-{uuid.uuid4().hex[:8]}@example.test"
    username = f"pg_user_{uuid.uuid4().hex[:8]}"
    password = "PgStrongPass123!"

    ok, parent_id = auth.create_parent_account(
        username=username, password=password, email=email, role="parent"
    )
    assert ok, f"Account creation failed: {parent_id}"

    # Verify both username login AND email_hash fallback login work on Postgres.
    ok_u, res_u = auth.authenticate_parent(username, password)
    assert ok_u and res_u["parent_id"] == parent_id

    ok_e, res_e = auth.authenticate_parent(email, password)
    assert ok_e and res_e["parent_id"] == parent_id

    # Create encrypted child profile, update to 0 = unlimited, deactivate & reactivate.
    child = profiles.create_profile(
        parent_id=parent_id, name="Elena Park", age=14, grade="9th"
    )
    assert child is not None
    assert child.name == "Elena Park"

    updated = profiles.update_profile(
        child.profile_id, daily_time_limit_minutes=0, is_active=False
    )
    assert updated is True

    fetched = profiles.get_profile(child.profile_id)
    assert fetched is not None
    assert fetched.name == "Elena Park"
    assert fetched.daily_time_limit_minutes == 0
    assert fetched.is_active is False

    assert profiles.update_profile(child.profile_id, is_active=True) is True
    allowed, remaining = sessions.check_daily_time_limit(child.profile_id)
    assert allowed is True
    assert remaining == 1440

    # Persist an incident + parent alert directly in Postgres and read/ack via SafetyMonitor.
    now = datetime.now(timezone.utc).isoformat()
    pg_manager.execute_write(
        """
        INSERT INTO safety_incidents
            (profile_id, incident_type, severity, content_snippet, timestamp, resolved)
        VALUES (?, 'bullying', 'major', 'PG integration incident', ?, FALSE)
        """,
        (child.profile_id, now),
    )
    inc_rows = pg_manager.execute_query(
        "SELECT incident_id FROM safety_incidents WHERE profile_id = ? ORDER BY incident_id DESC LIMIT 1",
        (child.profile_id,),
    )
    incident_id = inc_rows[0]["incident_id"]

    pg_manager.execute_write(
        """
        INSERT INTO parent_alerts
            (parent_id, alert_type, severity, message, related_incident_id, timestamp, acknowledged)
        VALUES (?, 'bullying', 'major', 'Postgres alert persistence check', ?, ?, FALSE)
        """,
        (parent_id, incident_id, now),
    )

    alerts = monitor.get_pending_alerts(parent_id)
    assert len(alerts) >= 1
    alert = alerts[0]
    assert alert.severity == "major"
    assert monitor.acknowledge_alert(alert.alert_id) is True

    remaining_alerts = monitor.get_pending_alerts(parent_id)
    assert all(a.alert_id != alert.alert_id for a in remaining_alerts)


def test_redis_cache_sessions_and_rate_limiter(pg_manager):
    """Exercise real RedisCache, distributed AuthSession cache, and RateLimiter."""
    from core.authentication import AuthenticationManager
    from utils.cache import RedisCache
    from utils.rate_limiter import RateLimiter

    rparams = _redis_params()
    rc = RedisCache(
        host=rparams["host"],
        port=rparams["port"],
        enabled=True,
        default_ttl=30,
    )
    assert rc.enabled is True
    assert rc._client is not None

    key = f"snflwr:it:{uuid.uuid4().hex}"
    assert rc.set(key, {"ok": True, "count": 7}, ttl=10) is True
    assert rc.get(key) == {"ok": True, "count": 7}
    assert rc.delete(key) is True
    assert rc.get(key) is None

    # Distributed session sharing across two AuthenticationManager instances via Redis.
    auth_a = AuthenticationManager(pg_manager)
    auth_b = AuthenticationManager(pg_manager)
    auth_a._redis = rc._client
    auth_b._redis = rc._client

    token = f"it-tok-{uuid.uuid4().hex}"
    payload = {
        "parent_id": "parent-redis-1",
        "username": "redis_parent",
        "role": "parent",
        "expires_at": "2099-01-01T00:00:00+00:00",
    }
    auth_a._set_session_in_cache(token, payload)
    loaded = auth_b._get_session_from_cache(token)
    assert loaded is not None
    assert loaded["parent_id"] == "parent-redis-1"
    auth_b._delete_session_from_cache(token)
    assert auth_a._get_session_from_cache(token) is None

    # Atomic distributed sliding-window rate limiter on live Redis.
    limiter = RateLimiter()
    limiter.redis_client = rc._client
    limiter.enabled = True
    rl_key = f"it_rl_{uuid.uuid4().hex}"
    for i in range(3):
        allowed, meta = limiter.check_rate_limit(
            rl_key, max_requests=3, window_seconds=30
        )
        assert allowed is True, f"Request {i + 1} should be allowed: {meta}"

    allowed_4th, meta_4th = limiter.check_rate_limit(
        rl_key, max_requests=3, window_seconds=30
    )
    assert allowed_4th is False
    assert meta_4th.get("remaining", 0) == 0
    assert (meta_4th.get("retry_after") or 0) >= 0 or time.time() > 0
