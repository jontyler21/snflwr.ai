"""Let one process work while the others on this computer wait for it.

The lock is an exclusive transaction in an empty SQLite file. SQLite knows how to lock a
file on Linux, Mac and Windows, and the system ends the lock when a process dies.
"""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from utils.logger import get_logger

logger = get_logger(__name__)


@contextmanager
def file_lock(path: Path, wait_seconds: float) -> Iterator[None]:
    """Hold the lock ``path``, or raise ``TimeoutError`` after ``wait_seconds``.

    Without a lock file, such as on a disk that can't be written to, the work goes on
    without a lock: whether it can be done there shows by itself.
    """
    try:
        lock = sqlite3.connect(path, timeout=wait_seconds, isolation_level=None)
    except sqlite3.OperationalError as exc:
        logger.warning("Going on without the lock %s: %s", path.name, exc)
        yield
        return
    try:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                raise TimeoutError(
                    f"Another process has held {path.name} for {wait_seconds:.0f} seconds."
                ) from exc
            logger.warning("Going on without the lock %s: %s", path.name, exc)
        yield
    finally:
        lock.close()
