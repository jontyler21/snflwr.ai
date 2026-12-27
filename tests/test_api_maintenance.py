"""The API runs the nightly jobs where nothing else does.

Installs started with start_snflwr have no Celery and no backup container, so no
retention period was ever applied there.
"""

import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from api import maintenance
from config import system_config


@pytest.fixture
def jobs(monkeypatch):
    """What the thread calls, recorded. ``jobs.now`` moves the clock of claims."""
    calls = []
    held = {}
    clock = SimpleNamespace(now=1_000_000.0, calls=calls, fail=None)

    def claim(key, ttl):
        if held.get(key, 0) > clock.now:
            return False
        held[key] = clock.now + ttl
        return True

    def run():
        calls.append("jobs")
        if clock.fail:
            raise clock.fail
        return 0

    monkeypatch.setattr(maintenance.once, "claim", claim)
    monkeypatch.setattr(maintenance, "_run_jobs", run)
    monkeypatch.setattr(maintenance, "_back_up", lambda: calls.append("backup"))
    monkeypatch.setattr(maintenance, "_delete_old_logs", lambda: calls.append("logs"))
    monkeypatch.setattr(system_config, "MAINTENANCE_IN_API", True)
    return clock


def test_one_of_several_processes_does_it_once_a_day(jobs):
    for _ in range(48):  # two days, with two processes that look every hour
        maintenance.tick()
        maintenance.tick()
        jobs.now += 3600
    assert sorted(jobs.calls) == ["jobs", "jobs", "jobs", "logs", "logs", "logs"]


def test_only_the_logs_where_something_else_runs_the_jobs(jobs, monkeypatch):
    monkeypatch.setattr(system_config, "MAINTENANCE_IN_API", False)
    maintenance.tick()
    assert jobs.calls == ["logs"]


def test_the_backup_comes_before_the_jobs_that_delete(jobs, monkeypatch):
    monkeypatch.setattr(system_config, "BACKUP_IN_API", True)
    maintenance.tick()
    maintenance.tick()
    assert jobs.calls == ["logs", "backup", "jobs"]


def test_data_that_is_too_old_is_deleted_also_without_a_backup(jobs, monkeypatch):
    def fail():
        raise RuntimeError("disk full")

    monkeypatch.setattr(system_config, "BACKUP_IN_API", True)
    monkeypatch.setattr(maintenance, "_back_up", fail)
    maintenance.tick()
    assert jobs.calls == ["logs", "jobs"]


@pytest.mark.parametrize("enabled, runs", [("true", 1), ("false", 0)])
def test_it_is_the_backup_of_every_other_install(
    enabled, runs, monkeypatch, tmp_path
):
    from scripts import backup_database

    done = []
    monkeypatch.setenv("BACKUP_ENABLED", enabled)
    monkeypatch.setenv("BACKUP_PATH", str(tmp_path))
    monkeypatch.setattr(
        backup_database.DatabaseBackup, "run_backup", lambda self: done.append(self)
    )
    maintenance._back_up()
    assert len(done) == runs


def test_a_crash_is_logged_and_tried_again_the_next_day(jobs, caplog):
    jobs.fail = RuntimeError("disk full")
    maintenance.tick()
    jobs.now += 86400
    jobs.fail = None
    maintenance.tick()
    assert jobs.calls.count("jobs") == 2


def test_the_thread_waits_after_the_start_and_stops_with_the_api(jobs, monkeypatch):
    monkeypatch.setattr(maintenance, "START_DELAY_SECONDS", 0.2)
    runner = maintenance.Maintenance()
    runner.start()
    assert jobs.calls == []
    deadline = time.time() + 5
    while len(jobs.calls) < 2 and time.time() < deadline:
        time.sleep(0.02)
    assert sorted(jobs.calls) == ["jobs", "logs"]
    runner.stop()
    runner.join(5)
    assert not runner.is_alive()


def test_the_jobs_are_the_scheduled_ones(monkeypatch):
    """The same function that the backup container calls."""
    from scripts import run_maintenance

    monkeypatch.setattr(run_maintenance, "run", lambda: 0)
    imported = []
    real = maintenance.importlib.import_module
    monkeypatch.setattr(
        maintenance.importlib,
        "import_module",
        lambda name: imported.append(name) or real(name),
    )
    maintenance._run_jobs()
    assert imported == ["scripts.run_maintenance"]


@pytest.mark.parametrize(
    "setting, redis, expected",
    [("", "false", "True"), ("", "true", "False"), ("true", "true", "True"),
     ("false", "false", "False")],
)
def test_it_is_on_where_there_is_no_broker(setting, redis, expected, tmp_path):
    code = "from config import system_config as c; print(c.MAINTENANCE_IN_API)"
    root = Path(__file__).resolve().parents[1]
    done = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", code],
        cwd=root,
        env={
            "PATH": "/usr/bin:/bin",
            "SNFLWR_DATA_DIR": str(tmp_path),
            "MAINTENANCE_IN_API": setting,
            "REDIS_ENABLED": redis,
        },
        capture_output=True,
        text=True,
    )
    assert done.stdout.strip().splitlines()[-1:] == [expected], done.stderr


def test_the_api_starts_and_stops_it(tmp_path):
    """In a process of its own: the end of the API closes connections for good."""
    code = """
import asyncio
from types import SimpleNamespace
from api import lifecycle, maintenance

class Recorded:
    def start(self):
        print("maintenance started")
    def stop(self):
        print("maintenance stopped")

maintenance.Maintenance = Recorded

async def run():
    async with lifecycle.lifespan(SimpleNamespace(state=SimpleNamespace())):
        print("serving")

asyncio.run(run())
"""
    done = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        env={
            "PATH": "/usr/bin:/bin",
            "SNFLWR_DATA_DIR": str(tmp_path),
            "DB_TYPE": "sqlite",
            "DB_ENCRYPTION_ENABLED": "false",
            "REDIS_ENABLED": "false",
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    lines = done.stdout.splitlines()
    events = [x for x in lines if x == "serving" or x.startswith("maintenance ")]
    assert events == [
        "maintenance started",
        "serving",
        "maintenance stopped",
    ], done.stderr
