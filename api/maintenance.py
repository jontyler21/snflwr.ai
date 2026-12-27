"""Nightly jobs for installs where the API is the only process.

At a school Celery runs them (utils/celery_config.py), and the home install with Docker
has the backup container (scripts/run_maintenance.py). An install started with
start_snflwr has neither, so data was kept for good there and nothing was backed up.
This thread runs the same jobs once a day while the API is up. MAINTENANCE_IN_API turns
it on or off, and BACKUP_IN_API the backup that comes first.

Old log files are deleted here in every install, because each container can have a log
folder of its own.
"""

from __future__ import annotations

import importlib
import threading

from config import safety_config, system_config
from utils import once
from utils.logger import get_logger, logger_manager

logger = get_logger(__name__)

# A family's computer may be on for an hour a day, so it does not wait for a time of
# day. It does wait until the start, which loads the models, is over.
START_DELAY_SECONDS = 300.0
_CHECK_SECONDS = 3600.0
# Slightly under a day, or the run would move an hour later every day.
_ONCE_A_DAY = 23 * 3600.0


class Maintenance(threading.Thread):
    """Looks every hour whether today's run is due.

    A thread of its own, because a run can take minutes. It is a daemon, so it never
    holds up the end of the API: each job is safe to stop and is run again.
    """

    def __init__(self) -> None:
        super().__init__(name="maintenance", daemon=True)
        self._stopping = threading.Event()

    def run(self) -> None:
        delay = START_DELAY_SECONDS
        while not self._stopping.wait(delay):
            tick()
            delay = _CHECK_SECONDS

    def stop(self) -> None:
        self._stopping.set()


def tick() -> None:
    """Do what is due, in one of the API's processes."""
    if once.claim("old-log-files", _ONCE_A_DAY):
        try:
            _delete_old_logs()
        except Exception as exc:
            logger.exception("Old log files were not deleted: %s", exc)
    # First, so that what the jobs delete for good is in a backup for a while.
    if system_config.BACKUP_IN_API and once.claim("backup", _ONCE_A_DAY):
        try:
            _back_up()
        except Exception as exc:
            logger.exception("No backup was made: %s", exc)
    if system_config.MAINTENANCE_IN_API and once.claim("nightly-jobs", _ONCE_A_DAY):
        try:
            _run_jobs()
        except Exception as exc:
            logger.exception("The nightly jobs stopped: %s", exc)


def _delete_old_logs() -> None:
    logger_manager.delete_old_logs(safety_config.LOG_FILE_RETENTION_DAYS)


def _back_up() -> None:
    # It logs its result, and emails the operator when something was not saved.
    manager = importlib.import_module("scripts.backup_database").DatabaseBackup()
    if manager.backup_enabled:
        manager.run_backup()


def _run_jobs() -> None:
    # It logs each job, and emails the operator when one failed. Imported by name for
    # the reason given in run_maintenance.run.
    importlib.import_module("scripts.run_maintenance").run()
