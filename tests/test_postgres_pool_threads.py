"""Many threads share a small PostgreSQL pool.

FastAPI runs its plain endpoints in up to 40 threads for each process, and starts
new ones all the time. A thread that kept a connection after its work was done took
it away from the others for good.
"""

import os
import threading

import pytest

pytest.importorskip("psycopg2")

from config import system_config  # noqa: E402
from storage.database import DatabaseManager  # noqa: E402

pytestmark = pytest.mark.skipif(
    not os.getenv("POSTGRES_HOST"),
    reason="POSTGRES_HOST not set - postgres-tier test",
)

MAX_CONNECTIONS = 2


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setenv("POSTGRES_POOL_TIMEOUT", "2")
    monkeypatch.setattr(system_config, "POSTGRES_MIN_CONNECTIONS", 1)
    monkeypatch.setattr(system_config, "POSTGRES_MAX_CONNECTIONS", MAX_CONNECTIONS)
    key = "pool-threads"
    manager = DatabaseManager(db_path=key, db_type="postgresql")
    yield manager
    manager.adapter.shutdown_pool()
    DatabaseManager._instances.pop(f"postgresql:{key}", None)


def _free_places(manager):
    semaphore = manager.adapter._pool_sem
    taken = 0
    while semaphore.acquire(blocking=False):
        taken += 1
    for _ in range(taken):
        semaphore.release()
    return taken


def _in_a_thread(work):
    failures = []

    def run():
        try:
            work()
        except Exception as exc:  # noqa: BLE001 - reported by the test
            failures.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    return failures


def test_threads_give_their_connection_back(manager):
    for _ in range(MAX_CONNECTIONS + 2):
        assert not _in_a_thread(lambda: manager.execute_query("SELECT 1 AS one"))
    assert _free_places(manager) == MAX_CONNECTIONS


def test_an_explicit_transaction_gives_its_connection_back(manager):
    def commit():
        manager.begin_transaction()
        manager.execute_write("CREATE TEMP TABLE IF NOT EXISTS kept (id INT)")
        manager.commit_transaction()

    def roll_back():
        manager.begin_transaction()
        manager.execute_write("CREATE TEMP TABLE IF NOT EXISTS dropped (id INT)")
        manager.rollback_transaction()

    for work in (commit, roll_back) * MAX_CONNECTIONS:
        assert not _in_a_thread(work)
    assert _free_places(manager) == MAX_CONNECTIONS


def test_the_readiness_probe_does_not_keep_a_connection(manager, monkeypatch):
    import asyncio

    import storage.database
    from api.routes.health import readiness_check

    monkeypatch.setattr(storage.database, "db_manager", manager)
    assert asyncio.run(readiness_check()) == {"status": "ready"}
    assert _free_places(manager) == MAX_CONNECTIONS


def test_an_explicit_transaction_uses_one_connection_from_the_start(manager):
    """A read before the first write must belong to the transaction as well."""

    def transaction_id():
        return manager.execute_query("SELECT pg_backend_pid() AS pid, now() AS t")[0]

    manager.begin_transaction()
    first = transaction_id()
    manager.execute_write("CREATE TEMP TABLE IF NOT EXISTS started (id INT)")
    assert transaction_id() == first
    manager.commit_transaction()
    assert transaction_id()["t"] != first["t"]


def test_the_app_keeps_one_pool_after_the_startup_migration(monkeypatch):
    """Migrating closes the shared manager, which the app goes on using.

    A second manager would come with a second pool, and each API process could then
    open twice the connections it is meant to.
    """
    monkeypatch.setattr(system_config, "DB_TYPE", "postgresql")
    monkeypatch.setattr(DatabaseManager, "_instances", {})
    shared = DatabaseManager()
    try:
        shared.initialize_database()

        assert DatabaseManager() is shared
        assert shared.execute_query("SELECT 1 AS one")[0]["one"] == 1
    finally:
        shared.adapter.shutdown_pool()
