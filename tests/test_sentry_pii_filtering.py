"""What a Sentry report may contain (COPPA).

build_report() copies named fields into a new event and drops everything else.
These tests feed it events with a child's data in every field the SDK can fill;
tests/test_error_reporting.py proves the same on real errors over the wire.
"""

import json
import logging

import pytest

pytest.importorskip("sentry_sdk")

from utils import sentry_config
from utils.logger import correlation_id_var

CHILD = "Mia mia@example.test says I feel sad"
UUID = "0b5c1e0e-6f0f-4e0e-9a53-6f8f7a0f1c22"


@pytest.fixture(autouse=True)
def _sending_allowed(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setattr(sentry_config, "_component", "api")


def _frame(**extra):
    return {
        "filename": "core/x.py",
        "abs_path": f"/home/{CHILD}/core/x.py",
        "function": "save",
        "module": "core.x",
        "lineno": 5,
        "in_app": True,
        "vars": {"message": CHILD},
        "context_line": CHILD,
        "pre_context": [CHILD],
        "post_context": [CHILD],
        **extra,
    }


def _full_event():
    """Every top-level field of the event protocol, holding private data."""
    return {
        "event_id": "a" * 32,
        "timestamp": "2026-12-23T00:00:00Z",
        "platform": "python",
        "level": "error",
        "logger": "snflwr.core.x",
        "release": "snflwr-ai@1.5.0",
        "environment": "production",
        "server_name": CHILD,
        "transaction": f"/api/profiles/{CHILD}",
        "transaction_info": {"source": "url"},
        "message": CHILD,
        "logentry": {"message": CHILD, "formatted": CHILD, "params": [CHILD]},
        "request": {
            "url": CHILD,
            "query_string": CHILD,
            "data": {"message": CHILD},
            "headers": {"Authorization": CHILD, "X-Anything": CHILD},
            "cookies": CHILD,
            "env": {"REMOTE_ADDR": CHILD},
        },
        "user": {"id": CHILD, "email": CHILD, "ip_address": CHILD},
        "extra": {"task_args": [CHILD], "sys.argv": [CHILD], "request_path": CHILD},
        "tags": {"child_name": CHILD, "celery_task_id": CHILD, "harmless": CHILD},
        "contexts": {
            "runtime": {"name": "CPython", "version": "3.12.1", "build": CHILD},
            "trace": {"data": CHILD, "dynamic_sampling_context": {"user": CHILD}},
            "child": {"name": CHILD},
        },
        "breadcrumbs": {"values": [{"message": CHILD, "data": {"url": CHILD}}]},
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "module": "builtins",
                    "value": CHILD,
                    "mechanism": {
                        "type": "logging",
                        "handled": True,
                        "data": {"x": CHILD},
                    },
                    "stacktrace": {"frames": [_frame()], "registers": CHILD},
                }
            ]
        },
        "threads": {"values": [{"name": CHILD, "stacktrace": {"frames": [_frame()]}}]},
        "modules": {CHILD: "1"},
        "fingerprint": [CHILD],
        "spans": [{"description": CHILD}],
        "a_field_a_future_sdk_adds": CHILD,
    }


def test_no_field_carries_private_data():
    report = sentry_config.before_send_filter(_full_event(), {"attachments": [CHILD]})
    text = json.dumps(report)
    assert "Mia" not in text and "mia@" not in text and "sad" not in text


def test_what_remains_locates_the_error():
    report = sentry_config.before_send_filter(_full_event(), {})
    error = report["exception"]["values"][0]
    assert (error["type"], error["value"]) == ("ValueError", "[Filtered]")
    assert error["stacktrace"]["frames"] == [
        {
            "filename": "core/x.py",
            "function": "save",
            "module": "core.x",
            "lineno": 5,
            "in_app": True,
        }
    ]
    assert report["logger"] == "snflwr.core.x"
    assert report["tags"] == {"component": "api"}
    assert report["contexts"] == {"runtime": {"name": "CPython", "version": "3.12.1"}}


@pytest.mark.parametrize(
    "path, sent",
    [
        ("api/server.py", "api/server.py"),
        ("/home/jane-doe/snflwr/run.py", "run.py"),
        ("C:\\Users\\Jane Doe\\snflwr\\run.py", "run.py"),
        (None, None),
    ],
)
def test_source_paths_lose_the_install_directory(path, sent):
    event = {
        "exception": {"values": [{"stacktrace": {"frames": [_frame(filename=path)]}}]}
    }
    report = sentry_config.before_send_filter(event, {})
    frame = report["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert frame["filename"] == sent


def test_a_logged_error_is_named_by_its_line_not_its_text():
    record = logging.LogRecord(
        "snflwr.x", logging.ERROR, "/app/core/x.py", 12, CHILD, (), None, "save"
    )
    report = sentry_config.before_send_filter(
        {"message": CHILD}, {"log_record": record}
    )
    assert report["message"] == "Error logged by snflwr.x in save (x.py:12)"


def test_a_message_from_nowhere_is_withheld():
    assert sentry_config.before_send_filter({"message": CHILD}, {})["message"] == (
        "[Filtered]"
    )


def test_route_name_is_kept_only_when_it_is_the_function():
    event = {
        "transaction": "api.routes.profiles.get_profile",
        "transaction_info": {"source": "component"},
    }
    report = sentry_config.before_send_filter(event, {})
    assert report["transaction"] == "api.routes.profiles.get_profile"
    assert "transaction" not in sentry_config.before_send_filter(_full_event(), {})


@pytest.mark.parametrize(
    "request_id, sent", [(UUID, True), ("f" * 32, True), ("mia-smith", False)]
)
def test_request_id_is_sent_only_when_it_is_opaque(request_id, sent):
    """A client chooses its own X-Request-ID."""
    token = correlation_id_var.set(request_id)
    try:
        report = sentry_config.before_send_filter({}, {})
    finally:
        correlation_id_var.reset(token)
    assert report["tags"].get("correlation_id") == (request_id if sent else None)


def test_an_unexpected_event_shape_is_reported_without_its_content():
    report = sentry_config.before_send_filter(
        {"event_id": "a" * 32, "exception": CHILD, "message": CHILD}, {}
    )
    assert report == {
        "event_id": "a" * 32,
        "level": "error",
        "platform": "python",
        "message": "[Filtered]",
        "tags": {"component": "api"},
    }


@pytest.mark.parametrize("allowed", [False, True])
def test_events_outside_production_need_permission(monkeypatch, allowed):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("SNFLWR_ENV", raising=False)
    monkeypatch.setenv("SENTRY_SEND_IN_DEV", str(allowed).lower())
    report = sentry_config.before_send_filter(_full_event(), {})
    assert (report is not None) is allowed
