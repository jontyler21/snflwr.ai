"""A forked process must not share its parent's PostgreSQL connections.

Celery imports the app, which connects, and then forks its worker processes. Two
processes on one connection read each other's results and share one transaction.
"""

import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor

import pytest

pytest.importorskip("psycopg2")

from storage.db_adapters import PostgreSQLAdapter  # noqa: E402

pytestmark = [
    pytest.mark.skipif(
        not os.getenv("POSTGRES_HOST"),
        reason="POSTGRES_HOST not set - postgres-tier test",
    ),
    pytest.mark.skipif(not hasattr(os, "fork"), reason="this system cannot fork"),
]


def _open_adapter() -> PostgreSQLAdapter:
    return PostgreSQLAdapter(
        host=os.environ["POSTGRES_HOST"],
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv(
            "POSTGRES_DATABASE", os.getenv("POSTGRES_DB", "snflwr_test")
        ),
        user=os.getenv("POSTGRES_USER", "snflwr"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
        min_connections=1,
        max_connections=2,
    )


def _in_a_new_interpreter(scenario):
    """Run ``scenario`` as Celery's parent process would: with no other threads.

    Forking the test run itself could copy a lock that one of its threads holds, and
    the copy would wait for that lock forever.
    """
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=1, mp_context=context) as pool:
        return pool.submit(scenario).result(timeout=60)


def _in_a_forked_child(work) -> str:
    """Run ``work`` in a forked process and return its answer as text."""
    reader, writer = os.pipe()
    child = os.fork()
    if child == 0:
        try:
            os.write(writer, str(work()).encode())
        except BaseException as exc:  # noqa: BLE001 - reported to the parent
            os.write(writer, repr(exc).encode())
        finally:
            os._exit(0)
    os.close(writer)
    with os.fdopen(reader) as answer:
        text = answer.read()
    os.waitpid(child, 0)
    return text


def _server_process(adapter) -> str:
    """The server process that answers this connection."""
    return str(adapter.execute_query("SELECT pg_backend_pid() AS pid")[0]["pid"])


def _fork_after_a_query():
    adapter = _open_adapter()
    before = _server_process(adapter)
    child = _in_a_forked_child(lambda: _server_process(adapter))
    return before, child, _server_process(adapter)


def _fork_during_a_session():
    adapter = _open_adapter()
    adapter.connect()
    adapter.execute_write("CREATE TEMP TABLE only_in_parent (id INT)")
    child = _in_a_forked_child(
        lambda: adapter.execute_query(
            "SELECT to_regclass('pg_temp.only_in_parent') IS NULL AS hidden"
        )[0]["hidden"]
    )
    rows = adapter.execute_query("SELECT count(*) AS n FROM only_in_parent")
    return child, rows[0]["n"]


def _fork_with_a_connection_taken():
    adapter = _open_adapter()
    adapter.connect()
    return _in_a_forked_child(
        lambda: sum(adapter._pool_sem.acquire(blocking=False) for _ in range(3))
    )


def test_a_child_opens_its_own_connection():
    before, child, after = _in_a_new_interpreter(_fork_after_a_query)
    assert child.isdigit(), child
    assert child != before
    # The child's end must not have ended the parent's session.
    assert after == before


def test_a_child_does_not_join_a_session_the_parent_is_using():
    hidden_from_child, rows_in_parent = _in_a_new_interpreter(_fork_during_a_session)
    assert hidden_from_child == "True"
    assert rows_in_parent == 0


def test_a_child_gets_a_full_pool_when_the_parent_was_busy():
    """Places the parent had taken at the fork would never be given back."""
    assert _in_a_new_interpreter(_fork_with_a_connection_taken) == "2"
