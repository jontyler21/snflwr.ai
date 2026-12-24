"""After a database failover the pool is full of connections to a dead server.

Runs against a real PostgreSQL (POSTGRES_HOST, set in CI): the server ends the
connections, which is what a failover looks like to the app.
"""

import os

import pytest

psycopg2 = pytest.importorskip("psycopg2")

from storage.db_adapters import PostgreSQLAdapter  # noqa: E402

pytestmark = pytest.mark.skipif(
    not os.getenv("POSTGRES_HOST"),
    reason="POSTGRES_HOST not set - postgres-tier test",
)

MAX_CONNECTIONS = 2


@pytest.fixture
def server():
    return {
        "host": os.getenv("POSTGRES_HOST"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "user": os.getenv("POSTGRES_USER", "snflwr"),
        "password": os.getenv("POSTGRES_PASSWORD", ""),
    }


@pytest.fixture
def adapter(server):
    adapter = PostgreSQLAdapter(
        database=os.getenv("POSTGRES_DATABASE", "snflwr_test"),
        min_connections=MAX_CONNECTIONS,
        max_connections=MAX_CONNECTIONS,
        **server,
    )
    yield adapter
    adapter.shutdown_pool()


def _end_connections(server, adapter):
    """End every connection in the adapter's pool from the server's side."""
    pids = [c.get_backend_pid() for c in adapter.pool._pool]
    assert pids
    admin = psycopg2.connect(
        dbname=os.getenv("POSTGRES_DATABASE", "snflwr_test"), **server
    )
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(
            "SELECT pg_terminate_backend(pid, 5000) FROM unnest(%s) pid", (pids,)
        )
    admin.close()


def test_the_first_request_after_a_failover_succeeds(server, adapter):
    adapter.execute_query("SELECT 1 AS one")
    _end_connections(server, adapter)
    assert adapter.execute_query("SELECT 1 AS one")[0]["one"] == 1


def test_a_write_after_a_failover_succeeds(server, adapter):
    adapter.execute_query("SELECT 1 AS one")
    _end_connections(server, adapter)
    with adapter.transaction():
        adapter.execute_write("CREATE TEMP TABLE t (id INT)", auto_commit=False)


def test_the_pool_survives_many_failovers(server, adapter):
    # Each dead connection used to keep its place in the pool, which was then
    # exhausted for good.
    for _ in range(MAX_CONNECTIONS + 2):
        adapter.execute_query("SELECT 1 AS one")
        _end_connections(server, adapter)
    assert adapter.execute_query("SELECT 1 AS one")[0]["one"] == 1


def test_a_connection_that_dies_in_use_gives_its_place_back(adapter):
    for _ in range(MAX_CONNECTIONS + 2):
        with pytest.raises(psycopg2.Error):
            adapter.execute_query("SELECT pg_terminate_backend(pg_backend_pid())")
    assert adapter.execute_query("SELECT 1 AS one")[0]["one"] == 1
