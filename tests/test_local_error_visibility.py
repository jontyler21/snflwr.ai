"""An operator without Sentry must find a serious failure on their own machine."""

import json
import logging
import sys
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _records(path: Path):
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def fresh_logging(tmp_path, monkeypatch):
    """A new LoggerManager writing to tmp_path, with global logging restored."""
    import utils.logger as module

    names = (None, "snflwr")
    saved = [
        (
            logging.getLogger(n),
            logging.getLogger(n).handlers[:],
            logging.getLogger(n).level,
        )
        for n in names
    ]
    propagate = logging.getLogger("snflwr").propagate

    def build(log_dir=tmp_path / "logs", data_dir=tmp_path / "data"):
        for logger, _, _ in saved:
            logger.handlers = []
        monkeypatch.setattr(module.system_config, "LOG_DIR", log_dir)
        monkeypatch.setattr(module.system_config, "APP_DATA_DIR", data_dir)
        manager = object.__new__(module.LoggerManager)
        manager.__init__()
        return manager

    yield build
    for logger, handlers, level in saved:
        for handler in logger.handlers:
            if handler not in handlers:
                handler.close()
        logger.handlers = handlers
        logger.setLevel(level)
    logging.getLogger("snflwr").propagate = propagate


def test_log_path_setting_is_honoured(monkeypatch, tmp_path):
    import subprocess

    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "from config import system_config as c; print(c.LOG_DIR)",
        ],
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
            "DB_ENCRYPTION_ENABLED": "false",
            "LOG_PATH": str(tmp_path / "here"),
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip().splitlines()[-1] == str(tmp_path / "here")


def test_an_unusable_log_path_falls_back_instead_of_stopping_the_app(
    fresh_logging, tmp_path
):
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    manager = fresh_logging(log_dir=blocker / "logs")
    assert manager.log_dir == tmp_path / "data" / "logs"
    manager.get_logger("x").error("still recorded")
    assert "still recorded" in (manager.log_dir / "errors.log").read_text()


def test_errors_from_libraries_reach_the_error_log_without_their_extras(
    fresh_logging,
):
    manager = fresh_logging()
    for name in ("redis.sentinel", "asyncio"):
        logging.getLogger(name).error(
            "Task %s raised unexpected",
            "send_email",
            extra={
                "data": {"args": "['mia@example.test']", "kwargs": "{'body': 'sad'}"}
            },
        )
    logging.getLogger("asyncio").info("routine")
    records = _records(manager.log_dir / "errors.log")
    assert [r["logger"] for r in records] == ["redis.sentinel", "asyncio"]
    assert all("extra" not in r for r in records)


def test_a_failed_background_job_leaves_its_traceback_but_not_its_arguments(tmp_path):
    """In a Celery worker, which sets up logging its own way."""
    import subprocess

    code = """
import utils.celery_config as c
c.celery_app.conf.update(broker_url="memory://", result_backend="cache+memory://")
c.celery_app.log.setup(loglevel="INFO")

@c.celery_app.task(name="probe.job")
def failing_job(to_email):
    raise RuntimeError("smtp refused")

failing_job.apply(args=["mia@example.test"])
"""
    subprocess.run(
        [sys.executable, "-c", code],
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
            "DB_ENCRYPTION_ENABLED": "false",
            "LOG_PATH": str(tmp_path / "logs"),
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    by_logger = {r["logger"]: r for r in _records(tmp_path / "logs" / "errors.log")}
    record = by_logger["celery.app.trace"]
    assert "in failing_job" in record["error"]["stack_trace"]
    assert "mia@example.test" not in json.dumps(record)


def test_exception_text_in_the_log_files_is_redacted_like_messages(fresh_logging):
    manager = fresh_logging()
    try:
        raise ValueError("duplicate key mia@example.test")
    except ValueError:
        manager.get_logger("x").exception("save failed")
    for name in ("errors.log", "snflwr.log", "snflwr.json.log"):
        text = (manager.log_dir / name).read_text()
        assert "mia@example.test" not in text, name
        assert "ValueError" in text and "test_exception_text" in text, name


def test_unhandled_request_error_logs_the_id_the_user_was_given(monkeypatch):
    import api.exception_handlers as handlers
    from api.middleware.correlation import CorrelationIDMiddleware
    from utils.logger import get_correlation_id

    app = FastAPI()
    app.add_middleware(CorrelationIDMiddleware)
    handlers.register_exception_handlers(app)

    @app.get("/fail")
    async def fail():
        raise RuntimeError("broken")

    logged = []
    monkeypatch.setattr(
        handlers.logger, "error", lambda *a, **k: logged.append(get_correlation_id())
    )
    response = TestClient(app, raise_server_exceptions=False).get("/fail")
    assert response.status_code == 500
    request_id = response.headers["X-Request-ID"]
    assert uuid.UUID(request_id)
    assert response.json()["request_id"] == request_id
    assert logged == [request_id]
    assert get_correlation_id() is None


async def test_detailed_health_says_where_errors_go():
    from api.routes.health import health_check_detailed
    from utils.logger import logger_manager

    health = await health_check_detailed(session=None)
    assert health["checks"]["error_reporting"] == {
        "remote": "disabled",
        "local_log": str(logger_manager.log_dir / "errors.log"),
    }
