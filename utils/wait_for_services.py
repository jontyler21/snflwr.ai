"""Wait until the database and Redis accept this installation's credentials.

    python -m utils.wait_for_services

The app decides once, while it starts, where to keep sessions and rate limits. A
copy that starts before Redis keeps them to itself until it is restarted, and one
that starts before the database exits. On Kubernetes nothing orders the start of
pods, for example after a power cut, so this runs in front of the app.

It waits without a limit and prints what it is waiting for: giving up would only
make Kubernetes start it again.
"""

import os
import time
from typing import Callable, Dict

from config import system_config

Check = Callable[[], None]


def check_postgres() -> None:
    """Raise unless the app's role can sign in to its database."""
    import psycopg2  # noqa: PLC0415 - not installed on home deployments

    psycopg2.connect(
        host=system_config.POSTGRES_HOST,
        port=system_config.POSTGRES_PORT,
        dbname=system_config.POSTGRES_DB,
        user=system_config.POSTGRES_USER,
        password=system_config.POSTGRES_PASSWORD,
        sslmode=system_config.POSTGRES_SSLMODE,
        connect_timeout=5,
    ).close()


def check_redis() -> None:
    """Raise unless the app's own client, with or without Sentinel, connects."""
    from utils.cache import RedisCache  # noqa: PLC0415 - connects on import

    if not RedisCache().enabled:
        raise ConnectionError("no connection yet, see the line above")


def checks() -> Dict[str, Check]:
    """The services that the current settings use."""
    needed: Dict[str, Check] = {}
    if system_config.DATABASE_TYPE.lower() == "postgresql":
        needed["PostgreSQL"] = check_postgres
    if os.getenv("REDIS_ENABLED", "false").lower() == "true":
        needed["Redis"] = check_redis
    return needed


def wait(needed: Dict[str, Check], pause: float = 3.0) -> None:
    """Return once every check has passed."""
    for name, check in needed.items():
        while True:
            try:
                check()
                break
            except Exception as exc:  # pylint: disable=broad-exception-caught
                print(f"Waiting for {name}: {str(exc).strip()}", flush=True)
                time.sleep(pause)
        print(f"{name} is ready", flush=True)


if __name__ == "__main__":
    wait(checks())
