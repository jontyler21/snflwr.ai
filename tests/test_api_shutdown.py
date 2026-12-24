"""Stopping the API: requests in progress finish, nothing keeps the process alive.

Docker and Kubernetes stop a container with SIGTERM and kill it when its grace
period ends. The server tests below run the real server and send it that signal.
"""

import asyncio
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

import api.lifecycle as lifecycle
from config import system_config
from safety.disclosure_queue import DisclosureQueue, _Job
from safety.disclosure_semantic import Verdict
from utils.celery_config import celery_app
from utils.email_alerts import EmailAlertSystem

REPO = Path(__file__).resolve().parent.parent

# Adds a route that holds a worker thread, as a chat turn waiting for the model
# does, and then starts the server the way the container does.
_SERVER = """
import asyncio, sys, time
import api.routes.websocket as websocket_route
import api.server as server
from core.authentication import AuthSession

@server.app.get("/api/internal/slow/{seconds}")
async def slow(seconds: float):
    print("SLOW REQUEST STARTED", flush=True)
    await asyncio.to_thread(time.sleep, seconds)
    return {"finished": True}

async def signed_in_parent(_token):
    return AuthSession("parent-1", "parent", "token", "parent@example.com")

websocket_route.authenticate_websocket = signed_in_parent
server.system_config.API_WORKERS = int(sys.argv[1])
server.main()
"""


class _Server:
    def __init__(self, tmp_path, workers, **env):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.log = tmp_path / "server.log"
        self._out = self.log.open("w")
        inherited = {
            name: value
            for name, value in os.environ.items()
            if name != "API_WORKERS" and not name.startswith("SENTRY_")
        }
        self.process = subprocess.Popen(
            [sys.executable, "-c", _SERVER, str(workers)],
            cwd=tmp_path,
            stdout=self._out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={
                **inherited,
                "PYTHONPATH": str(REPO),
                "SNFLWR_DATA_DIR": str(tmp_path / "data"),
                "LOG_PATH": str(tmp_path / "logs"),
                "ENVIRONMENT": "development",
                "DB_TYPE": "sqlite",
                "DB_ENCRYPTION_ENABLED": "false",
                "REDIS_ENABLED": "false",
                "API_HOST": "127.0.0.1",
                "API_PORT": str(port),
                "API_RELOAD": "false",
                "OLLAMA_BASE_URL": "http://127.0.0.1:9",
                **env,
            },
        )

    def wait_until(self, ready, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            assert self.process.poll() is None, self.log.read_text()[-3000:]
            if ready():
                return
            time.sleep(0.1)
        pytest.fail("server was not ready:\n" + self.log.read_text()[-3000:])

    def answers(self):
        try:
            return httpx.get(
                f"{self.url}/health", timeout=2, trust_env=False
            ).is_success
        except httpx.HTTPError:
            return False

    def seconds_to_stop(self, limit):
        started = time.monotonic()
        self.process.send_signal(signal.SIGTERM)
        try:
            self.process.wait(limit)
        except subprocess.TimeoutExpired:
            pytest.fail(f"still running {limit}s after SIGTERM")
        return time.monotonic() - started

    def close(self):
        # Its own session, so this reaches the workers and nothing else.
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.process.wait(10)
        self._out.close()


@pytest.fixture
def start_server(tmp_path):
    servers = []

    def start(workers, **env):
        server = _Server(tmp_path, workers, **env)
        servers.append(server)
        server.wait_until(server.answers)
        return server

    yield start
    for server in servers:
        server.close()


def _request_in_background(server, seconds):
    result = {}

    def send():
        try:
            result["response"] = httpx.get(
                f"{server.url}/api/internal/slow/{seconds}", timeout=60, trust_env=False
            )
        except httpx.HTTPError as exc:
            result["error"] = exc

    thread = threading.Thread(target=send)
    thread.start()
    server.wait_until(lambda: "SLOW REQUEST STARTED" in server.log.read_text())
    return thread, result


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
class TestStoppingTheServer:
    def test_every_worker_exits(self, start_server):
        server = start_server(workers=2)
        # The parent process waits for its workers, so its exit covers them.
        assert server.seconds_to_stop(limit=9) < 9
        assert server.process.returncode == 0

    def test_request_in_progress_is_answered_first(self, start_server):
        server = start_server(workers=1)
        thread, result = _request_in_background(server, seconds=3)
        assert server.seconds_to_stop(limit=15) >= 2
        thread.join(10)
        assert result["response"].json() == {"finished": True}
        assert "API Server Shutdown Complete" in server.log.read_text()

    def test_open_parent_dashboard_does_not_hold_it_open(self, start_server):
        server = start_server(workers=1)
        url = server.url.replace("http", "ws") + "/api/ws/monitor"
        with connect(url, proxy=None) as dashboard:
            dashboard.send('{"type": "auth", "token": "token"}')
            assert "connection_established" in dashboard.recv(timeout=10)
            assert server.seconds_to_stop(limit=9) < 9
            with pytest.raises(ConnectionClosed) as closed:
                dashboard.recv(timeout=5)
        # 1012 is "service restart", which tells the client to connect again.
        assert closed.value.rcvd.code == 1012

    def test_request_that_outlasts_the_limit_does_not_hold_it_open(self, start_server):
        server = start_server(workers=1, API_SHUTDOWN_TIMEOUT_SECONDS="1")
        thread, _ = _request_in_background(server, seconds=40)
        assert server.seconds_to_stop(limit=15) < 15
        # Zero, not -SIGTERM: as process 1 of a container the API cannot be ended
        # by the signal's default action, so it has to exit by itself.
        assert server.process.returncode == 0
        thread.join(10)


class TestWorkLeftInMemory:
    @pytest.mark.asyncio
    async def test_queued_disclosure_checks_are_recorded_before_stopping(self):
        recorded = []

        async def classify(_prompt):
            await asyncio.sleep(0.05)
            return "suicidal_ideation"

        queue = DisclosureQueue(classify)
        for number in range(3):
            queue.submit(
                _Job(
                    profile_id=f"p{number}",
                    child_text="a worrying message",
                    on_verdict=recorded.append,
                )
            )

        await queue.stop(drain_timeout=5)

        assert recorded == [Verdict(kind="suicidal_ideation")] * 3

    @pytest.mark.asyncio
    async def test_stuck_disclosure_check_is_abandoned_at_the_limit(self, caplog):
        async def never_answers(_prompt):
            await asyncio.sleep(60)

        queue = DisclosureQueue(never_answers)
        verdict = queue.new_verdict_future()
        queue.submit(_Job(profile_id="p", child_text="hello", verdict=verdict))
        waiting = queue.new_verdict_future()
        queue.submit(_Job(profile_id="q", child_text="hello", verdict=waiting))

        started = time.monotonic()
        await queue.stop(drain_timeout=0.2)

        assert time.monotonic() - started < 2
        assert verdict.done() and waiting.done()
        assert "2 disclosure check(s) unfinished" in caplog.text

    @pytest.mark.asyncio
    async def test_chats_are_saved_before_the_database_closes(self, monkeypatch):
        """A chat that must be withheld from a parent may be among them."""
        happened = []

        async def finish(timeout):
            happened.append("chats saved")

        adapter = SimpleNamespace(
            shutdown_pool=lambda: happened.append("database closed")
        )
        monkeypatch.setattr("core.chat_recorder.chat_recorder.finish", finish)
        monkeypatch.setattr("storage.database.db_manager._get_adapter", lambda: adapter)

        await lifecycle._shut_down(SimpleNamespace(state=SimpleNamespace()), {})

        assert happened == ["chats saved", "database closed"]

    def test_queued_emails_are_sent_before_stopping(self, monkeypatch):
        sent = []
        system = EmailAlertSystem()
        monkeypatch.setattr(
            system, "_send_email", lambda **email: sent.append(email["subject"]) or True
        )
        system.start_worker()
        for number in range(3):
            system.email_queue.put(
                {"to_email": "parent@example.com", "subject": number, "body": ""}
            )

        system.stop_worker(timeout=5)

        assert sent == [0, 1, 2]

    def test_unsent_emails_are_reported(self, monkeypatch, caplog):
        release = threading.Event()
        system = EmailAlertSystem()
        monkeypatch.setattr(system, "_send_email", lambda **_: release.wait(10))
        system.start_worker()
        for _ in range(3):
            system.email_queue.put(
                {"to_email": "parent@example.com", "subject": "s", "body": ""}
            )
        while system.email_queue.qsize() > 2:
            time.sleep(0.01)

        started = time.monotonic()
        system.stop_worker(timeout=0.2)

        assert time.monotonic() - started < 2
        assert "3 email(s) unsent" in caplog.text
        assert "parent@example.com" not in caplog.text
        release.set()
        system.worker_thread.join(5)


class TestGracePeriods:
    """Docker kills whatever is still running when the grace period ends."""

    @staticmethod
    def _grace_seconds(compose_file, service):
        text = (REPO / "docker" / "compose" / compose_file).read_text()
        grace = yaml.safe_load(text)["services"][service]["stop_grace_period"]
        minutes, seconds = re.fullmatch(r"(?:(\d+)m)?(?:(\d+)s)?", grace).groups("0")
        return int(minutes) * 60 + int(seconds)

    @pytest.mark.parametrize(
        "compose_file", ["docker-compose.yml", "docker-compose.home.yml"]
    )
    def test_api_has_time_for_requests_and_cleanup(self, compose_file):
        text = (REPO / "docker" / "compose" / compose_file).read_text()
        environment = yaml.safe_load(text)["services"]["snflwr-api"]["environment"]
        settings = dict(line.split("=", 1) for line in environment)
        for_requests = int(settings["API_SHUTDOWN_TIMEOUT_SECONDS"])
        # The certified tutor took 30 to 50 seconds per reply on a home machine.
        assert for_requests >= 60
        needed = for_requests + lifecycle._CLEANUP_SECONDS
        assert self._grace_seconds(compose_file, "snflwr-api") >= needed + 2

    def test_api_stops_within_the_kubernetes_default(self):
        assert (
            system_config.API_SHUTDOWN_TIMEOUT_SECONDS + lifecycle._CLEANUP_SECONDS < 30
        )

    def test_worker_has_time_for_the_longest_job(self):
        grace = self._grace_seconds("docker-compose.yml", "celery-worker")
        assert grace > celery_app.conf.task_time_limit
