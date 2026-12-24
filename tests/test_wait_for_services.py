"""The app decides once, while it starts, whether it has Redis and a database.

A pod that starts first keeps its sessions and rate limits to itself until it is
restarted, so Kubernetes pods wait for both before the app starts.
"""

import shutil
import socket
import subprocess
import threading
import time

import pytest

from utils import wait_for_services

REDIS_SERVER = shutil.which("redis-server")


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_retries_until_every_check_passes(capsys):
    answers = iter([RuntimeError("starting up"), None, None])

    def flaky():
        answer = next(answers)
        if answer:
            raise answer

    wait_for_services.wait({"PostgreSQL": flaky, "Redis": lambda: None}, pause=0)

    output = capsys.readouterr().out
    assert "Waiting for PostgreSQL: starting up" in output
    assert "PostgreSQL is ready" in output
    assert "Redis is ready" in output


def test_checks_follow_the_settings(monkeypatch):
    monkeypatch.setenv("REDIS_ENABLED", "false")
    monkeypatch.setattr(wait_for_services.system_config, "DATABASE_TYPE", "sqlite")
    assert wait_for_services.checks() == {}

    monkeypatch.setenv("REDIS_ENABLED", "true")
    monkeypatch.setattr(wait_for_services.system_config, "DATABASE_TYPE", "postgresql")
    assert set(wait_for_services.checks()) == {"PostgreSQL", "Redis"}


@pytest.mark.skipif(not REDIS_SERVER, reason="redis-server is not installed")
def test_waits_for_a_redis_that_starts_later(monkeypatch, tmp_path):
    port = _free_port()
    for name, value in {
        "REDIS_ENABLED": "true",
        "REDIS_HOST": "127.0.0.1",
        "REDIS_PORT": str(port),
        "REDIS_PASSWORD": "right-password",
        "REDIS_SENTINEL_ENABLED": "false",
    }.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ConnectionError):
        wait_for_services.check_redis()

    waiting = threading.Thread(
        target=wait_for_services.wait,
        args=({"Redis": wait_for_services.check_redis},),
        kwargs={"pause": 0.1},
        daemon=True,
    )
    waiting.start()
    time.sleep(0.3)
    assert waiting.is_alive()

    server = subprocess.Popen(
        [REDIS_SERVER, "--port", str(port), "--requirepass", "right-password"],
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
    )
    try:
        waiting.join(timeout=10)
        assert not waiting.is_alive()
    finally:
        server.terminate()
        server.wait(timeout=10)
