"""Whoever reads the web server's log can't use the links that were emailed to parents."""

import io
import logging
import logging.config

import pytest

from api import server
from utils.logger import web_server_log_config


@pytest.fixture
def access_log():
    """uvicorn's access log with our settings, under a name of its own, and its output."""
    settings = web_server_log_config()
    name = "test.link-tokens.access"
    settings["loggers"] = {name: settings["loggers"]["uvicorn.access"]}
    settings["formatters"]["access"]["use_colors"] = False
    output = settings["handlers"]["access"]["stream"] = io.StringIO()
    logging.config.dictConfig(settings)
    logger = logging.getLogger(name)
    yield logger, output
    logger.handlers.clear()


@pytest.mark.parametrize(
    "path, logged",
    [
        (
            "/api/parental-consent/verify?token=s3cret_-9&profile_id=7",
            "/api/parental-consent/verify?token=[hidden]&profile_id=7",
        ),
        ("/reset-password?token=s3cret", "/reset-password?token=[hidden]"),
        ("/verify-email?next=1&token=s3cret", "/verify-email?next=1&token=[hidden]"),
        ("/api/profiles?page=2", "/api/profiles?page=2"),
    ],
)
def test_the_access_log_hides_the_token_and_nothing_else(access_log, path, logged):
    request = ("10.0.0.7:5000", "GET", path, "1.1", 200)
    logger, output = access_log
    logger.info('%s - "%s %s HTTP/%s" %d', *request)
    line = output.getvalue()
    assert f'10.0.0.7:5000 - "GET {logged} HTTP/1.1" 200' in line
    assert "s3cret" not in line


def test_the_server_starts_with_these_settings(monkeypatch):
    started = {}
    monkeypatch.setattr(server.signal, "signal", lambda *_: None)
    monkeypatch.setattr(server.uvicorn, "run", lambda _app, **kw: started.update(kw))
    monkeypatch.setattr(server.sys, "argv", ["api.server"])
    server.main()
    assert started["log_config"] == web_server_log_config()
