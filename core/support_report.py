"""A report for support, which the person who runs snflwr.ai reads before they send it.

Nothing here sends it anywhere. The admin dashboard shows it (api/routes/admin/support_report.py),
and ``python -m core.support_report`` prints it when the dashboard can't be opened.

* **Only what is named here is in it.** The version, how it is installed, whether each part
  answers, and where in the code errors happened. Never the text of an error, an address, a
  name, a file's path or anything a child wrote: databases and mail servers quote those.
* **It can't tell that a report of harm was held back.** The person who reads it can be the one
  a child reported. An error may be listed only if it happened in a file of ``_MAY_BE_LISTED``,
  which have nothing to do with what a child wrote. Every other error is left out, and the
  report says so in the same words on every install, whether there was one or not.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from config import safety_config, system_config

_DAYS = 7
_MOST_ERRORS = 25
_ROOT = Path(__file__).resolve().parents[1].as_posix() + "/"

# Files, or folders with "/" at the end, whose errors say nothing about a child. Before you
# add one, make sure that it doesn't run because of what a child wrote.
_MAY_BE_LISTED = (
    "api/lifecycle.py",
    "api/maintenance.py",
    "api/middleware/",
    "api/routes/admin/accounts.py",
    "api/routes/admin/auth.py",
    "api/routes/admin/misc.py",
    "api/routes/admin/updates.py",
    "api/routes/auth.py",
    "api/routes/chat_page_access.py",
    "api/routes/health.py",
    "api/routes/metrics.py",
    "api/routes/ollama_proxy/warm_up.py",
    "api/server.py",
    "core/auth_password.py",
    "core/authentication.py",
    "core/inference/",
    "core/key_management/",
    "core/licensing.py",
    "core/model_manager.py",
    "core/partition_detector.py",
    "core/release_notice.py",
    "core/serving_plan.py",
    "core/system_setup.py",
    "core/thin_client.py",
    "core/updater.py",
    "database/",
    "scripts/backup_database.py",
    "scripts/database/",
    "scripts/run_maintenance.py",
    "storage/connection_pool.py",
    "storage/database.py",
    "storage/db_adapters.py",
    "storage/encrypted_db_adapter.py",
    "storage/encryption.py",
    "tasks/background_tasks.py",
    "utils/cache.py",
    "utils/celery_config.py",
    "utils/circuit_breaker.py",
    "utils/data_retention.py",
    "utils/logger.py",
    "utils/secrets_rotation.py",
    "utils/sentry_config.py",
)
# The jobs of that file that send something about a child are not among them.
_JOBS = re.compile(
    r"_purge|_clean_up|cleanup_\w+|vacuum_database|backup_database|look_for_a_newer_version"
    r"|tell_about_the_privacy_policy"
)

_CODE_NAME = re.compile(r"[A-Za-z_<][\w.<>]{0,99}", re.ASCII)
_FRAME = re.compile(r'^  File "([^"\n]+)", line (\d+), in ([^\n]+)$', re.MULTILINE)
_VERSION = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){1,3}")

TO_FILL_IN = """What happened (what you did, what you saw, and when):


Please write no names here, and nothing that a child wrote."""

LEFT_OUT = (
    "This report never lists errors from the parts that read, check or report what children "
    "write. It says so on every install, whether there were any or not."
)


def text(db: Any) -> str:
    """The whole report, as the person reads it."""
    lines = [
        "snflwr.ai support report, made " + _day_and_time(datetime.now(timezone.utc)),
        "",
        TO_FILL_IN,
        "",
    ]
    for title, facts in _sections(db):
        lines += [f"--- {title} ---", *facts, ""]
    lines += [f"--- Errors of the last {_DAYS} days ---", *_errors(), "", LEFT_OUT]
    return "\n".join(lines) + "\n"


def _day_and_time(when: datetime) -> str:
    return when.strftime("%Y-%m-%d %H:%M UTC")


# --- how it is installed, and whether each part answers ------------------------------------


def _sections(db: Any) -> List[Tuple[str, List[str]]]:
    asked: List[Tuple[str, List[Tuple[str, Callable[[], str]]]]] = [
        (
            "Version",
            [
                ("snflwr.ai", _version),
                ("Newer version", lambda: _newer(db)),
                ("Installed as", _kind),
            ],
        ),
        (
            "Computer",
            [
                ("System", _system),
                ("Memory", _memory),
                ("Free disk space", _disk),
                ("Graphics card", _card),
            ],
        ),
        (
            "Parts",
            [
                ("Database", lambda: _database(db)),
                ("Redis", _redis),
                ("Models' server", _model_server),
                ("Tutor", _tutor),
                ("Check for harm", _harm_check),
                ("Email", _email),
                ("Last backup here", _backup),
            ],
        ),
        (
            "Settings",
            [
                ("Paused for all students", lambda: _paused(db)),
                ("Daily look for a new version", lambda: _looks(db)),
                ("Homework hints check", _homework_check),
                ("Answers appear while written", _streaming),
                ("Speaking to the tutor", _voice),
                ("License needed", _license),
            ],
        ),
    ]
    return [
        (title, [f"{name}: {_answer(ask)}" for name, ask in facts])
        for title, facts in asked
    ]


def _answer(ask: Callable[[], str]) -> str:
    """A part that is broken must not stop the report about it."""
    try:
        return ask()
    except Exception as exc:  # noqa: BLE001 - only its kind is said
        return f"could not be read ({type(exc).__name__})"


def _on(value: Any) -> str:
    return "on" if value else "off"


def _version() -> str:
    from api import __version__

    return __version__


def _newer(db: Any) -> str:
    from core import release_notice

    notice = release_notice.current(db)
    if notice is None:
        return "none known"
    return notice.version + (" (with a security fix)" if notice.security else "")


def _kind() -> str:
    if os.getenv("KUBERNETES_SERVICE_HOST"):
        return "Kubernetes"
    if system_config.is_school():
        return "school server"
    if "start_snflwr" in system_config.SETUP_COMMAND.lower():
        return "one computer"
    return "home server"


def _system() -> str:
    container = ", in a container" if os.path.exists("/.dockerenv") else ""
    return (
        f"{platform.system()} {platform.machine()}, "
        f"Python {platform.python_version()}{container}"
    )


def _memory() -> str:
    import psutil

    memory = psutil.virtual_memory()
    return f"{memory.total / 1e9:.0f} GB, {memory.available / 1e9:.0f} GB free"


def _disk() -> str:
    usage = shutil.disk_usage(system_config.APP_DATA_DIR)
    return f"{usage.free / 1e9:.0f} of {usage.total / 1e9:.0f} GB"


def _card() -> str:
    from core import serving_plan

    size = serving_plan.get_plan().vram_gb
    return f"{size:.0f} GB" if size else "none found"


def _database(db: Any) -> str:
    db.execute_query("SELECT 1")
    rows = db.execute_query("SELECT MAX(version) AS version FROM schema_migrations")
    kind = "PostgreSQL" if db.db_type == "postgresql" else "SQLite"
    if kind == "SQLite":
        kind += (
            ", encrypted" if system_config.DB_ENCRYPTION_ENABLED else ", not encrypted"
        )
    return f"works, {kind}, schema {int(rows[0]['version'])}"


def _redis() -> str:
    from utils.cache import cache

    if not system_config.REDIS_ENABLED:
        return "not used"
    works = cache.enabled and cache.health_check_detailed().get("healthy")
    return "works" if works else "does not answer"


def _model_server() -> str:
    import httpx

    host = system_config.OLLAMA_HOST
    try:
        with httpx.Client(timeout=3.0, trust_env=False) as client:
            version = client.get(f"{host}/api/version").json().get("version")
            found = client.get(f"{host}/api/tags").json().get("models") or []
    except httpx.HTTPError as exc:
        return f"does not answer ({type(exc).__name__})"
    if not _VERSION.fullmatch(str(version)):
        version = "of an unknown version"
    installed = {_with_tag(str(model.get("name"))) for model in found}
    needed = {
        "tutor": system_config.OLLAMA_DEFAULT_MODEL,
        "safety check": safety_config.SAFETY_MODEL,
        "check for harm": _harm_model(),
    }
    missing = [
        use
        for use, model in needed.items()
        if model and _with_tag(model) not in installed
    ]
    models = "models missing for: " + ", ".join(missing) if missing else "models there"
    return f"Ollama {version} answers, {models}"


def _with_tag(model: str) -> str:
    return model if ":" in model else f"{model}:latest"


def _harm_model() -> str:
    from safety.disclosure_semantic import DISCLOSURE_MODEL

    return DISCLOSURE_MODEL


def _tutor() -> str:
    from core import serving_plan

    plan = serving_plan.get_plan()
    # Somebody can call a model of their own as they like, after themselves too.
    known = plan.tutor_model and serving_plan.is_certified(plan.tutor_model)
    model = plan.tutor_model if known else "another model" if plan.tutor_model else ""
    state = "can answer" if plan.tutoring_enabled else "is off on this computer"
    detail = ", ".join(filter(None, [plan.engine, model, plan.quality_tier]))
    return f"{state} ({detail}, {plan.max_concurrent_requests} at once)"


def _harm_check() -> str:
    from safety.disclosure_health import BEHIND_AFTER_S, disclosure_check_health

    behind = disclosure_check_health.down_for() >= BEHIND_AFTER_S
    return "its model does not answer" if behind else "no problem known"


def _email() -> str:
    from utils import email_health

    if not system_config.SMTP_ENABLED:
        return "off"
    problems = {
        "certificate": "the server's certificate is not trusted",
        "sign_in": "the server refuses the sign-in",
        "connection": "no connection to the server",
    }
    problem = email_health.problem()
    return problems.get(problem, "does not work") if problem else "no problem known"


def _backup() -> str:
    folder = Path(
        os.getenv("BACKUP_PATH", "").strip() or system_config.APP_DATA_DIR / "backups"
    )
    newest = max(
        (file.stat().st_mtime for file in folder.glob("snflwr_*")), default=None
    )
    if newest is None:
        return "none found"
    return _day_and_time(datetime.fromtimestamp(newest, timezone.utc))


def _paused(db: Any) -> str:
    from core import pause

    return "yes" if pause.is_on(db) else "no"


def _looks(db: Any) -> str:
    from core import release_notice

    return _on(release_notice.is_on(db))


def _homework_check() -> str:
    return _on(system_config.GUIDANCE_ENFORCEMENT_ENABLED)


def _streaming() -> str:
    return _on(system_config.CHAT_STREAMING_ENABLED)


def _voice() -> str:
    return _on(system_config.VOICE_ENABLED)


def _license() -> str:
    return "yes" if system_config.LICENSE_ENFORCED else "no"


# --- errors --------------------------------------------------------------------------------


def _errors() -> List[str]:
    try:
        since = datetime.now(timezone.utc) - timedelta(days=_DAYS)
        found: Counter = Counter()
        last: Dict[str, datetime] = {}
        for when, where in _listed(since):
            found[where] += 1
            last[where] = max(when, last.get(where, when))
    except Exception as exc:  # noqa: BLE001 - only its kind is said
        return [f"could not be read ({type(exc).__name__})"]
    lines = [
        f"{number}x, last on {last[where]:%Y-%m-%d}: {where}"
        for where, number in found.most_common(_MOST_ERRORS)
    ]
    if len(found) > _MOST_ERRORS:
        lines.append(f"and {len(found) - _MOST_ERRORS} other kinds")
    return lines or ["none that may be listed"]


def _listed(since: datetime) -> Iterator[Tuple[datetime, str]]:
    """When and where: the errors of errors.log that may be in the report."""
    from utils.logger import logger_manager

    folder = Path(logger_manager.log_dir)
    for path in sorted(folder.glob("errors.log*")):
        if path.suffix in (".lock", ".since") or path.stat().st_mtime < (
            since.timestamp()
        ):
            continue
        with open(path, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                try:
                    entry = json.loads(line)
                    when = datetime.fromisoformat(
                        entry["@timestamp"].replace("+00:00Z", "+00:00")
                    )
                    where = _where(entry)
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue  # half a line, after a crash
                if where and when >= since:
                    yield when, where


def _where(entry: Dict[str, Any]) -> Optional[str]:
    """The place in the code, and the kind of error. None if it may not be listed."""
    source = entry["source"]
    error = entry.get("error") or {}
    raised = _FRAME.findall(str(error.get("stack_trace") or ""))
    # From where it was logged to where it was raised, without the libraries on the way.
    places = [
        (file, int(line), str(function))
        for file, line, function in (
            (_own_file(path), line, function)
            for path, line, function in [
                (source["file"], source["line"], source["function"]),
                *raised,
            ]
        )
        if file
    ]
    if not places or not all(_may_be_listed(file, name) for file, _, name in places):
        return None
    file, line, function = places[-1]
    kind = str(error.get("type") or "")
    kind = f" {kind}" if _CODE_NAME.fullmatch(kind) else ""
    return f"{file}:{line} in {function}{kind}"


def _own_file(path: Any) -> Optional[str]:
    """The path inside snflwr.ai. None for a library's file."""
    plain = str(path or "").replace("\\", "/")
    if not plain.startswith(_ROOT) or "/site-packages/" in plain:
        return None
    return plain[len(_ROOT) :]


def _may_be_listed(file: str, function: str) -> bool:
    if not _CODE_NAME.fullmatch(function):
        return False
    if file == "tasks/background_tasks.py" and not _JOBS.fullmatch(function):
        return False
    return any(
        file.startswith(part) if part.endswith("/") else file == part
        for part in _MAY_BE_LISTED
    )


if __name__ == "__main__":
    import logging

    logging.disable(logging.CRITICAL)
    from storage.database import db_manager

    sys.stdout.write("\n" + text(db_manager))
