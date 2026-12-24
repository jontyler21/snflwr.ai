"""Optional error reports to a Sentry server the operator chooses.

Off unless SENTRY_ENABLED=true and SENTRY_DSN is set. This product holds
children's conversations, so a report is built from an allowlist: build_report()
copies the few fields known to be free of personal data into a new event, and
anything it does not name is never sent. That includes fields added by a later
SDK or integration. Error text is always withheld, because database, email and
validation errors quote the values they failed on. What remains is the error
type, where in the code it happened, and the request or job id, which leads the
operator to the full detail in the local log (see docs/deployment/
MONITORING_GUIDE.md, "Finding Production Errors").

Only errors are reported: no performance traces, sessions, breadcrumbs or logs.
"""

import logging
import os
import re
from typing import Any, Dict, Optional

from config import system_config
from utils.logger import get_correlation_id, get_logger

logger = get_logger(__name__)

try:
    import sentry_sdk

    _SENTRY_AVAILABLE = True
except ImportError:  # optional: the USB build does not ship it
    _SENTRY_AVAILABLE = False

FILTERED = "[Filtered]"

# The address in Sentry's documentation, which earlier .env.example files shipped.
_PLACEHOLDER_KEY = "examplePublicKey"

_state = "disabled"
_component = "unknown"


def _is_true(name: str) -> bool:
    return os.getenv(name, "false").strip().lower() in ("1", "true", "yes")


def _environment_may_send() -> bool:
    return system_config.is_production() or _is_true("SENTRY_SEND_IN_DEV")


def reporting_status() -> str:
    """Whether reports are being sent, for /health/detailed.

    disabled            not switched on
    misconfigured       switched on, but SENTRY_DSN is empty or the example value
    not_production      configured, but ENVIRONMENT is not a production one
    dependency_missing  configured, but sentry-sdk is not installed
    init_failed         configured, but the SDK refused the settings
    active              errors are being reported
    """
    return _state


def init_sentry(component: str) -> None:
    """Start error reporting in this process if the operator configured it.

    Call once at the start of each process, naming the part of the product it
    runs (api, worker, beat, maintenance, backup). Later calls do nothing. Never
    raises: a reporting problem must not stop the product.
    """
    global _state, _component
    if _state == "active":
        return
    _component = component

    if not _is_true("SENTRY_ENABLED"):
        _state = "disabled"
        return

    dsn = os.getenv("SENTRY_DSN", "").strip()
    if not dsn or _PLACEHOLDER_KEY in dsn:
        _state = "misconfigured"
        logger.error(
            "SENTRY_ENABLED is true but SENTRY_DSN is not set to your project's "
            "address, so no error reports are sent"
        )
        return
    if not _environment_may_send():
        _state = "not_production"
        logger.warning(
            "Sentry is configured but ENVIRONMENT is not production, so no error "
            "reports are sent. Set SENTRY_SEND_IN_DEV=true to send them"
        )
        return
    if not _SENTRY_AVAILABLE:
        _state = "dependency_missing"
        logger.error(
            "SENTRY_ENABLED is true but the sentry-sdk package is not installed, "
            "so no error reports are sent"
        )
        return

    try:
        _start_sdk(dsn)
    except Exception as exc:
        # The message can quote the DSN, which holds the project's key.
        _state = "init_failed"
        logger.error(
            "Sentry could not start (%s), so no error reports are sent. "
            "Check SENTRY_DSN",
            type(exc).__name__,
        )
        return
    _state = "active"
    logger.info("Sentry error reporting started (component=%s)", component)


def _start_sdk(dsn: str) -> None:
    from sentry_sdk.integrations.argv import ArgvIntegration
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration
    from sentry_sdk.integrations.modules import ModulesIntegration
    from sentry_sdk.integrations.starlette import StarletteIntegration
    from sentry_sdk.integrations.stdlib import StdlibIntegration

    from api import __version__

    # Routes that answer 5xx on purpose log the cause themselves, so only
    # unhandled errors are taken from the web framework.
    web: Dict[str, Any] = {
        "transaction_style": "endpoint",
        "failed_request_status_codes": set(),
    }
    sentry_sdk.init(
        dsn=dsn,
        environment=os.getenv("SENTRY_ENVIRONMENT")
        or os.getenv("ENVIRONMENT", "development"),
        release=f"snflwr-ai@{os.getenv('SNFLWR_VERSION') or __version__}",
        integrations=[
            LoggingIntegration(level=None, event_level=logging.ERROR),
            StarletteIntegration(**web),
            FastApiIntegration(**web),
            CeleryIntegration(propagate_traces=False),
        ],
        # Nothing the SDK detects by itself, and no patching of outgoing requests
        # (which would add trace headers to them).
        auto_enabling_integrations=False,
        disabled_integrations=[
            ArgvIntegration(),
            ModulesIntegration(),
            StdlibIntegration(),
        ],
        before_send=before_send_filter,
        # Do not collect what the allowlist would discard.
        send_default_pii=False,
        include_local_variables=False,
        include_source_context=False,
        max_request_body_size="never",
        max_breadcrumbs=0,
        attach_stacktrace=True,
        # Errors only.
        auto_session_tracking=False,
        send_client_reports=False,
        spotlight=False,
    )


# ---------------------------------------------------------------------------
# Building a report
# ---------------------------------------------------------------------------

_IDENTIFIER = re.compile(r"[\w.<>-]{1,200}", re.ASCII)
_OPAQUE_ID = re.compile(
    r"[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE
)
_LEVELS = {"debug", "info", "warning", "error", "critical", "fatal"}


def before_send_filter(event: Any, hint: Any) -> Any:
    """SDK hook: replace every event with its allowlisted copy, or drop it."""
    if not _environment_may_send():
        return None
    hint = hint if hint is not None else {}
    hint.pop("attachments", None)
    try:
        return build_report(event, hint)
    except Exception:
        # Still tell the operator that something failed, with nothing copied.
        return {
            "level": "error",
            "platform": "python",
            "message": FILTERED,
            "tags": {"component": _component},
            **({"event_id": event["event_id"]} if "event_id" in event else {}),
        }


def build_report(event: Dict[str, Any], hint: Dict[str, Any]) -> Dict[str, Any]:
    """Copy the fields that cannot hold personal data into a new event."""
    report: Dict[str, Any] = {
        key: event[key]
        for key in ("event_id", "timestamp", "platform", "release", "environment")
        if event.get(key) is not None
    }
    if isinstance(event.get("sdk"), dict):
        report["sdk"] = {k: event["sdk"].get(k) for k in ("name", "version")}
    report["level"] = event.get("level") if event.get("level") in _LEVELS else "error"
    if _identifier(event.get("logger")):
        report["logger"] = event["logger"]

    if event.get("exception"):
        report["exception"] = {
            "values": [_exception(v) for v in event["exception"]["values"]]
        }
    else:
        report["message"] = _log_location(hint.get("log_record"))
    if event.get("threads"):
        report["threads"] = {
            "values": [
                {
                    "stacktrace": _stacktrace(t.get("stacktrace")),
                    "crashed": bool(t.get("crashed")),
                    "current": bool(t.get("current")),
                }
                for t in event["threads"]["values"]
            ]
        }

    # The route's function name. Before routing the SDK uses the raw URL here,
    # which can hold an id or an email address.
    source = (event.get("transaction_info") or {}).get("source")
    if source == "component" and _identifier(event.get("transaction")):
        report["transaction"] = event["transaction"]

    report["tags"] = _tags(event)
    runtime = (event.get("contexts") or {}).get("runtime")
    if isinstance(runtime, dict):
        report["contexts"] = {
            "runtime": {k: runtime.get(k) for k in ("name", "version")}
        }
    return report


def _identifier(value: Any) -> Optional[str]:
    """The value, if it is a plain code name such as a module or function."""
    if isinstance(value, str) and _IDENTIFIER.fullmatch(value):
        return value
    return None


def _tags(event: Dict[str, Any]) -> Dict[str, str]:
    tags = {"component": _component}
    # A client can choose its X-Request-ID, so only a random-looking one is sent.
    request_id = get_correlation_id()
    if request_id and _OPAQUE_ID.fullmatch(request_id):
        tags["correlation_id"] = request_id
    task_id = (event.get("tags") or {}).get("celery_task_id")
    if isinstance(task_id, str) and _OPAQUE_ID.fullmatch(task_id):
        tags["celery_task_id"] = task_id
    job = ((event.get("extra") or {}).get("celery-job") or {}).get("task_name")
    if _identifier(job):
        tags["job"] = job
    return tags


def _exception(value: Dict[str, Any]) -> Dict[str, Any]:
    mechanism = value.get("mechanism") or {}
    return {
        "type": _identifier(value.get("type")) or FILTERED,
        "module": _identifier(value.get("module")),
        "value": FILTERED,
        "stacktrace": _stacktrace(value.get("stacktrace")),
        "mechanism": {
            "type": _identifier(mechanism.get("type")) or "generic",
            "handled": bool(mechanism.get("handled", True)),
        },
    }


def _stacktrace(stacktrace: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not stacktrace:
        return None
    return {
        "frames": [
            {
                "filename": _code_path(frame.get("filename")),
                "function": _identifier(frame.get("function")),
                "module": _identifier(frame.get("module")),
                "lineno": frame.get("lineno"),
                "in_app": bool(frame.get("in_app")),
            }
            for frame in stacktrace.get("frames") or []
        ]
    }


def _code_path(filename: Any) -> Optional[str]:
    """A source path without the install directory, which can name a person."""
    if not isinstance(filename, str):
        return None
    path = filename.replace("\\", "/")
    if path.startswith("/") or re.match(r"[A-Za-z]:", path):
        return path.rsplit("/", 1)[-1]
    return path


def _log_location(record: Optional[logging.LogRecord]) -> str:
    """Name the line that logged the error, in place of the text it logged."""
    if record is None:
        return FILTERED
    return (
        f"Error logged by {record.name} in {record.funcName} "
        f"({_code_path(record.pathname)}:{record.lineno})"
    )


__all__ = ["init_sentry", "reporting_status"]
