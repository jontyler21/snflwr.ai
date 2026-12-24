"""Error reports: off by default, on when an operator configures them, and free
of children's data either way.

The end-to-end tests start the real API app and the real Celery app in a child
process, raise real errors that hold a child's data, and read what arrives at a
local stand-in for the Sentry server. They check the bytes on the wire, not the
filter function, because the leaks found on 2026-12-23 came from data the SDK
integrations attach (request, log extras, task arguments), which a hand-written
event does not show.
"""

import gzip
import json
import os
import re
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("sentry_sdk")

ROOT = Path(__file__).resolve().parent.parent

# Everything here belongs to a family. None of it may leave the machine.
PRIVATE = {
    "CHILD_NAME": "Wilhelmina Featherstone",
    "CHILD_EMAIL": "wilhelmina.f@example-school.test",
    "CHAT_TEXT": "nobody at school likes me and I feel awful",
    "PASSWORD": "hunter2-correct-horse",
    "TOKEN": "tok-5f1c9a7be0",
    "PROFILE_ID": "profile-8842-zz",
}


class _FakeSentry:
    """Accepts envelopes on localhost and keeps every byte it receives."""

    def __init__(self):
        self.raw = []  # one (headers + decompressed body) string per request
        self.items = []  # (item type, payload)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                encoding = self.headers.get("Content-Encoding")
                if encoding == "gzip":
                    body = gzip.decompress(body)
                elif encoding == "br":
                    import brotli

                    body = brotli.decompress(body)
                outer._receive(f"{self.path}\n{self.headers}\n", body)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.dsn = f"http://publickey@127.0.0.1:{self._server.server_port}/1"

    def _receive(self, head, body):
        self.raw.append(head + body.decode("utf-8", "replace"))
        lines = body.split(b"\n")
        index = 1  # line 0 is the envelope header
        while index < len(lines) and lines[index]:
            item_type = json.loads(lines[index])["type"]
            self.items.append((item_type, json.loads(lines[index + 1])))
            index += 2

    @property
    def events(self):
        return [payload for kind, payload in self.items if kind == "event"]

    def close(self):
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def fake_sentry():
    server = _FakeSentry()
    yield server
    server.close()


def _run(code, tmp_path, **env):
    """Run code in a fresh interpreter, as a real API or worker process starts."""
    child_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("SENTRY_", "COV_")) and k.lower() != "http_proxy"
    }
    child_env.update(
        PRIVATE,
        PYTHONPATH=str(ROOT),
        SNFLWR_DATA_DIR=str(tmp_path / "data"),
        ENVIRONMENT="development",
        DB_ENCRYPTION_ENABLED="false",
        REDIS_ENABLED="false",
        NO_PROXY="127.0.0.1",
        **env,
    )
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        cwd=tmp_path,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]
    return result


def _enabled(fake_sentry):
    return {
        "SENTRY_ENABLED": "true",
        "SENTRY_DSN": fake_sentry.dsn,
        "SENTRY_SEND_IN_DEV": "true",
    }


def _assert_nothing_private(fake_sentry):
    sent = "\n".join(fake_sentry.raw)
    leaked = [name for name, value in PRIVATE.items() if value in sent]
    leaked += [
        part for part in ("Wilhelmina", "example-school", "hunter2") if part in sent
    ]
    assert not leaked, f"sent to Sentry: {leaked}\n{sent[:4000]}"
    import socket

    assert socket.gethostname() not in sent  # "featherstone-family-pc"
    assert str(ROOT) not in sent  # "/home/jane-featherstone/snflwr.ai"


# A request that carries a child's data in every place a request can, and a
# handler that logs an error with it and then fails with it.
API_CHILD = """
import json, os, threading
from fastapi import Request
from fastapi.testclient import TestClient
import api.server as server
import sentry_sdk
from utils.logger import get_logger

E = os.environ
log = get_logger("probe")

@server.app.post("/api/internal/probe/{email}")
async def save_chat(email: str, request: Request):
    body = await request.json()
    log.error("could not save %s for %s", body["message"], email,
              extra={"path": request.url.path, "child": body, "note": E["CHAT_TEXT"]})
    try:
        raise ValueError(f"bad row {body}")
    except ValueError as exc:
        raise RuntimeError(f"chat of {body['name']} not saved, token {E['TOKEN']}") from exc

client = TestClient(server.app, raise_server_exceptions=False)
response = client.post(
    f"/api/internal/probe/{E['CHILD_EMAIL']}?name={E['CHILD_NAME']}&profile={E['PROFILE_ID']}",
    json={"message": E["CHAT_TEXT"], "name": E["CHILD_NAME"], "password": E["PASSWORD"]},
    headers={"Authorization": f"Bearer {E['TOKEN']}", "X-Student": E["CHILD_NAME"],
             "Cookie": f"session={E['TOKEN']}", "User-Agent": E["CHILD_NAME"]},
)

def background():
    raise KeyError(E["CHAT_TEXT"])
thread = threading.Thread(target=background, name=E["CHILD_NAME"])
thread.start(); thread.join()

sentry_sdk.flush()
print("RESULT", json.dumps({"status": response.status_code,
                            "request_id": response.headers.get("X-Request-ID"),
                            "active": sentry_sdk.is_initialized()}))
"""


def _result(completed):
    line = [x for x in completed.stdout.splitlines() if x.startswith("RESULT ")][-1]
    return json.loads(line[len("RESULT ") :])


@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"SENTRY_ENABLED": "false", "SENTRY_DSN": "DSN", "SENTRY_SEND_IN_DEV": "true"},
        {"SENTRY_DSN": "DSN", "SENTRY_SEND_IN_DEV": "true"},
    ],
    ids=["nothing-set", "disabled-with-address", "address-only"],
)
def test_api_sends_nothing_unless_enabled(fake_sentry, tmp_path, settings):
    env = {k: fake_sentry.dsn if v == "DSN" else v for k, v in settings.items()}
    result = _result(_run(API_CHILD, tmp_path, **env))
    assert result["status"] == 500
    assert result["active"] is False
    assert fake_sentry.raw == []


def test_api_reports_errors_without_private_data(fake_sentry, tmp_path):
    result = _result(_run(API_CHILD, tmp_path, **_enabled(fake_sentry)))
    assert result["status"] == 500

    _assert_nothing_private(fake_sentry)
    assert {kind for kind, _ in fake_sentry.items} == {"event"}

    # The report must still be worth receiving. Each failure arrives once. (The app
    # also reports that this test machine runs no Ollama.)
    logged, unhandled, in_thread = [
        e for e in fake_sentry.events if "ollama" not in e.get("logger", "")
    ]
    assert "save_chat" in logged["message"] and "snflwr.probe" in logged["message"]

    types = [v["type"] for v in unhandled["exception"]["values"]]
    assert types == ["ValueError", "RuntimeError"]
    frame = unhandled["exception"]["values"][-1]["stacktrace"]["frames"][-1]
    assert frame["function"] == "save_chat" and frame["lineno"] > 0

    assert [v["type"] for v in in_thread["exception"]["values"]] == ["KeyError"]

    # The request id leads the operator to the full detail in the local log.
    for event in (logged, unhandled):
        assert event["tags"] == {
            "component": "api",
            "correlation_id": result["request_id"],
        }
        assert event["level"] == "error"
        assert event["release"].startswith("snflwr-ai@")


CELERY_CHILD = """
import os
import sentry_sdk
from celery import signals
from utils.celery_config import celery_app
import tasks.background_tasks

celery_app.conf.update(broker_url="memory://", result_backend="cache+memory://")
START

@celery_app.task(name="probe.send_alert")
def send_alert(to_email, body=None):
    raise RuntimeError(f"smtp refused {to_email}: {body}")

result = send_alert.apply(args=[os.environ["CHILD_EMAIL"]],
                          kwargs={"body": os.environ["CHAT_TEXT"]})
assert result.failed()
sentry_sdk.flush()
"""


@pytest.mark.parametrize(
    "start, component",
    [
        ("celery_app.Worker(pool='solo')", "worker"),
        ("signals.beat_init.send(sender=None)", "beat"),
    ],
)
def test_background_jobs_report_errors_without_private_data(
    fake_sentry, tmp_path, start, component
):
    _run(CELERY_CHILD.replace("START", start), tmp_path, **_enabled(fake_sentry))
    _assert_nothing_private(fake_sentry)
    failure = [e for e in fake_sentry.events if "exception" in e][0]
    assert failure["exception"]["values"][-1]["type"] == "RuntimeError"
    assert failure["tags"]["component"] == component
    assert failure["tags"]["job"] == "probe.send_alert"
    assert re.fullmatch(r"[0-9a-f-]{36}", failure["tags"]["celery_task_id"])


def test_background_jobs_send_nothing_unless_enabled(fake_sentry, tmp_path):
    code = CELERY_CHILD.replace("START", "celery_app.Worker(pool='solo')")
    _run(code, tmp_path, SENTRY_DSN=fake_sentry.dsn, SENTRY_SEND_IN_DEV="true")
    assert fake_sentry.raw == []


@pytest.mark.parametrize(
    "script, component",
    [("run_maintenance.py", "maintenance"), ("backup_database.py", "backup")],
)
def test_home_jobs_switch_reporting_on(script, component):
    """The home install has no Celery worker; these scripts run its jobs."""
    source = (ROOT / "scripts" / script).read_text()
    assert f'init_sentry("{component}")' in source


# --- What the operator is told -------------------------------------------------


@pytest.fixture
def sentry_config(monkeypatch):
    import utils.sentry_config as module

    for name in ("SENTRY_ENABLED", "SENTRY_DSN", "SENTRY_SEND_IN_DEV", "SNFLWR_ENV"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setattr(module, "_state", "disabled")
    calls = []
    monkeypatch.setattr(module.sentry_sdk, "init", lambda **kw: calls.append(kw))
    module.init_calls = calls
    return module


DSN = "https://abc@sentry.example.test/1"


@pytest.mark.parametrize(
    "env, state",
    [
        ({}, "disabled"),
        ({"SENTRY_ENABLED": "false", "SENTRY_DSN": DSN}, "disabled"),
        ({"SENTRY_ENABLED": "true"}, "misconfigured"),
        (
            {
                "SENTRY_ENABLED": "true",
                "SENTRY_DSN": "https://examplePublicKey@o0.ingest.sentry.io/0",
            },
            "misconfigured",
        ),
        (
            {"SENTRY_ENABLED": "true", "SENTRY_DSN": DSN, "ENVIRONMENT": "development"},
            "not_production",
        ),
    ],
)
def test_reporting_stays_off_and_says_why(sentry_config, monkeypatch, env, state):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    sentry_config.init_sentry("api")
    assert sentry_config.reporting_status() == state
    assert sentry_config.init_calls == []


@pytest.mark.parametrize("environment", ["production", "prod", "staging"])
def test_reporting_starts_once_when_configured(sentry_config, monkeypatch, environment):
    monkeypatch.setenv("SENTRY_ENABLED", "true")
    monkeypatch.setenv("SENTRY_DSN", DSN)
    monkeypatch.setenv("ENVIRONMENT", environment)
    # `python -m api.server` imports api.server twice in one process.
    sentry_config.init_sentry("api")
    sentry_config.init_sentry("api")
    assert sentry_config.reporting_status() == "active"
    assert len(sentry_config.init_calls) == 1


def test_a_bad_address_does_not_stop_the_app_or_reach_the_log(
    sentry_config, monkeypatch, caplog
):
    from sentry_sdk.utils import BadDsn

    def refuse(**kwargs):
        raise BadDsn(f"Unsupported scheme in {kwargs['dsn']}")

    monkeypatch.setattr(sentry_config.sentry_sdk, "init", refuse)
    monkeypatch.setenv("SENTRY_ENABLED", "true")
    monkeypatch.setenv("SENTRY_DSN", "secret-key@nowhere")
    messages = []
    monkeypatch.setattr(
        sentry_config.logger, "error", lambda msg, *a: messages.append(msg % a)
    )
    sentry_config.init_sentry("api")
    assert sentry_config.reporting_status() == "init_failed"
    assert messages and "secret-key" not in messages[0]


# --- The settings must reach the processes ---------------------------------------


@pytest.mark.parametrize(
    "compose, services",
    [
        ("docker-compose.yml", ["snflwr-api", "celery-worker", "celery-beat"]),
        ("docker-compose.home.yml", ["snflwr-api", "backup-cron"]),
    ],
)
def test_compose_passes_error_settings_to_every_process(compose, services):
    yaml = pytest.importorskip("yaml")
    path = ROOT / "docker" / "compose" / compose
    config = yaml.safe_load(path.read_text())
    for service in services:
        env = dict(
            line.split("=", 1) for line in config["services"][service]["environment"]
        )
        assert env["SENTRY_ENABLED"] == "${SENTRY_ENABLED:-false}", service
        assert env["SENTRY_DSN"] == "${SENTRY_DSN:-}", service
        # The log volume is mounted at /app/logs; errors must land on it.
        assert env["LOG_PATH"] == "/app/logs", service
        assert any(
            v.endswith(":/app/logs") for v in config["services"][service]["volumes"]
        ), service


@pytest.mark.parametrize("name", [".env.example", ".env.production.example"])
def test_example_settings_are_off_with_no_address(name):
    text = (ROOT / name).read_text()
    assert re.search(r"^SENTRY_ENABLED=false$", text, re.M)
    assert re.search(r"^SENTRY_DSN=$", text, re.M)
