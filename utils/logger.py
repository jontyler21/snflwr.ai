# utils/logger.py
"""
Comprehensive Logging System for snflwr.ai
Production-grade structured logging with rotation, filtering, and diagnostics

Features:
- Correlation ID tracking for distributed tracing
- JSON structured logging for production observability
- Automatic context injection (request_id, user_id, session_id)
- Thread-safe operation
- Log rotation with configurable size limits
"""

import contextlib
import contextvars
import copy
import json
import logging
import logging.handlers
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from config import system_config

# =============================================================================
# Context Variables for Request Tracking
# =============================================================================

# These can be set by middleware and will be automatically included in logs
correlation_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "correlation_id", default=None
)
user_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "user_id", default=None
)
session_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "session_id", default=None
)


def set_correlation_id(request_id: str) -> contextvars.Token:
    """Set the correlation ID for the current context"""
    return correlation_id_var.set(request_id)


def get_correlation_id() -> Optional[str]:
    """Get the correlation ID from the current context"""
    return correlation_id_var.get()


def set_user_context(user_id: str, session_id: Optional[str] = None):
    """Set user context for logging"""
    user_id_var.set(user_id)
    if session_id:
        session_id_var.set(session_id)


class CorrelationIDFilter(logging.Filter):
    """
    Logging filter that adds correlation ID and user context to log records.

    This filter automatically injects:
    - correlation_id: Request tracking ID from X-Request-ID header
    - user_id: Current user ID if set in context
    - session_id: Current session ID if set in context
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """Add context variables to log record"""
        record.correlation_id = correlation_id_var.get() or "-"
        record.user_id = user_id_var.get() or "-"
        record.session_id = session_id_var.get() or "-"
        return True


class PIISanitizer(logging.Filter):
    """
    Logging filter that scrubs PII patterns from log messages before they are written.

    Redacts:
    - Email addresses -> [EMAIL_REDACTED]
    - Long hex tokens (32+ chars) -> [TOKEN_REDACTED]
    - Password field values (password=, passwd=, pwd=) -> [PASSWORD_REDACTED]
    - IPv4 and IPv6 addresses -> [IP_REDACTED]
    - JWT tokens (eyJ... patterns) -> [JWT_REDACTED]

    Enabled by default. Disable via LOG_PII_SANITIZE=false env var.
    """

    # Compile patterns once at class level for efficiency
    _EMAIL_PATTERN = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
    _TOKEN_PATTERN = re.compile(r"\b[0-9a-fA-F]{32,}\b")
    _PASSWORD_PATTERN = re.compile(r"(password|passwd|pwd)\s*[=:]\s*\S+", re.IGNORECASE)
    _IPV4_PATTERN = re.compile(
        r"\b(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}"
        r"(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\b"
    )
    _IPV6_PATTERN = re.compile(
        r"(?:[0-9a-fA-F]{1,4}:){2,7}[0-9a-fA-F]{1,4}"
        r"|::(?:[0-9a-fA-F]{1,4}:){0,5}[0-9a-fA-F]{1,4}"
        r"|(?:[0-9a-fA-F]{1,4}:){1,6}:"
    )
    _JWT_PATTERN = re.compile(
        r"eyJ[A-Za-z0-9_\-]+\.eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+"
    )

    def __init__(self):
        super().__init__()
        enabled_str = os.getenv("LOG_PII_SANITIZE", "true").lower()
        self.enabled = enabled_str != "false"

    def filter(self, record: logging.LogRecord) -> bool:
        """Sanitize PII from the log record message and args"""
        if not self.enabled:
            return True

        # Sanitize the formatted message
        if record.msg:
            record.msg = self._sanitize(str(record.msg))

        # Sanitize string args so %-formatting also gets cleaned
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: self._sanitize(str(v)) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    self._sanitize(str(a)) if isinstance(a, str) else a
                    for a in record.args
                )

        return True

    def _sanitize(self, text: str) -> str:
        """Apply all PII redaction patterns to a text string"""
        # Order matters: JWT before generic token (JWT contains long base64 segments)
        text = self._JWT_PATTERN.sub("[JWT_REDACTED]", text)
        text = self._EMAIL_PATTERN.sub("[EMAIL_REDACTED]", text)
        text = self._PASSWORD_PATTERN.sub(
            lambda m: (
                m.group().split("=")[0] + "=[PASSWORD_REDACTED]"
                if "=" in m.group()
                else m.group().split(":")[0] + ":[PASSWORD_REDACTED]"
            ),
            text,
        )
        text = self._TOKEN_PATTERN.sub("[TOKEN_REDACTED]", text)
        text = self._IPV4_PATTERN.sub("[IP_REDACTED]", text)
        text = self._IPV6_PATTERN.sub("[IP_REDACTED]", text)
        return text


class LinkTokenFilter(logging.Filter):
    """Keep the tokens of emailed links out of the web server's access log.

    A link to confirm an address, consent or a new password works for whoever has it.
    The log is read by people who are not meant to do any of that.
    """

    _TOKEN = re.compile(r"(?<=[?&]token=)[^&\s]+", re.IGNORECASE)

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                self._TOKEN.sub("[hidden]", arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


def web_server_log_config() -> Dict[str, Any]:
    """uvicorn's own log settings, with ``LinkTokenFilter`` on the access log.

    Every worker process sets up its log from this, so it holds only plain values.
    """
    from uvicorn.config import LOGGING_CONFIG

    settings = copy.deepcopy(LOGGING_CONFIG)
    settings["filters"] = {"link_tokens": {"()": "utils.logger.LinkTokenFilter"}}
    settings["handlers"]["access"]["filters"] = ["link_tokens"]
    return settings


class _RedactingFormatter(logging.Formatter):
    """Applies the PIISanitizer patterns to exception text and tracebacks.

    The filter covers only the log message. A traceback ends with the error's own
    text, and database and email errors quote the values they failed on.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._sanitizer = PIISanitizer()

    def redact(self, text: str) -> str:
        return self._sanitizer._sanitize(text) if self._sanitizer.enabled else text

    def formatException(self, ei) -> str:
        return self.redact(super().formatException(ei))


class SnflwrFormatter(_RedactingFormatter):
    """
    Custom formatter with correlation ID support and structured output.

    Supports two modes:
    - Standard: Human-readable format with correlation ID prefix
    - Structured: JSON format for log aggregation systems (ELK, Datadog, etc.)
    """

    # ANSI Color codes for terminal output
    COLORS = {
        "DEBUG": "\033[36m",  # Cyan
        "INFO": "\033[32m",  # Green
        "WARNING": "\033[33m",  # Yellow
        "ERROR": "\033[31m",  # Red
        "CRITICAL": "\033[35m",  # Magenta
    }

    RESET = "\033[0m"

    # Service metadata for structured logs
    SERVICE_NAME = os.getenv("SERVICE_NAME", "snflwr-ai")
    ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
    HOSTNAME = os.getenv("HOSTNAME", "unknown")

    def __init__(
        self,
        use_color: bool = False,
        structured: bool = False,
        include_extras: bool = True,
    ):
        super().__init__()
        self.use_color = use_color
        self.structured = structured
        self.include_extras = include_extras

        if not structured:
            # Include correlation_id in format
            self.fmt = "[%(correlation_id)s] " + system_config.LOG_FORMAT
            self.datefmt = system_config.LOG_DATE_FORMAT

    def format(self, record: logging.LogRecord) -> str:
        """Format log record with optional color and structure"""

        # Ensure context variables are present
        if not hasattr(record, "correlation_id"):
            record.correlation_id = correlation_id_var.get() or "-"
        if not hasattr(record, "user_id"):
            record.user_id = user_id_var.get() or "-"
        if not hasattr(record, "session_id"):
            record.session_id = session_id_var.get() or "-"

        if self.structured:
            return self._format_structured(record)
        else:
            return self._format_standard(record)

    def _format_structured(self, record: logging.LogRecord) -> str:
        """
        Format as JSON for structured logging.

        Output is compatible with ELK Stack, Datadog, Splunk, etc.
        """
        log_data = {
            "@timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat()
            + "Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "service": {
                "name": self.SERVICE_NAME,
                "environment": self.ENVIRONMENT,
                "hostname": self.HOSTNAME,
            },
            "source": {
                "module": record.module,
                "function": record.funcName,
                "file": record.pathname,
                "line": record.lineno,
            },
            "trace": {
                "correlation_id": getattr(record, "correlation_id", None),
                "user_id": getattr(record, "user_id", None),
                "session_id": getattr(record, "session_id", None),
            },
        }

        # Add exception info if present
        if record.exc_info:
            log_data["error"] = {
                "type": record.exc_info[0].__name__ if record.exc_info[0] else None,
                "message": (
                    self.redact(str(record.exc_info[1])) if record.exc_info[1] else None
                ),
                "stack_trace": self.formatException(record.exc_info),
            }

        # Add extra fields from log call
        if self.include_extras and hasattr(record, "__dict__"):
            extras = {}
            skip_keys = {
                "name",
                "msg",
                "args",
                "created",
                "filename",
                "funcName",
                "levelname",
                "levelno",
                "lineno",
                "module",
                "msecs",
                "pathname",
                "process",
                "processName",
                "relativeCreated",
                "stack_info",
                "exc_info",
                "exc_text",
                "thread",
                "threadName",
                "correlation_id",
                "user_id",
                "session_id",
                "message",
                "taskName",
            }
            for key, value in record.__dict__.items():
                if key not in skip_keys and not key.startswith("_"):
                    try:
                        # Ensure value is JSON serializable
                        json.dumps(value)
                        extras[key] = value
                    except (TypeError, ValueError):
                        extras[key] = str(value)

            if extras:
                log_data["extra"] = extras

        # Remove None values from trace
        log_data["trace"] = {
            k: v for k, v in log_data["trace"].items() if v and v != "-"
        }
        if not log_data["trace"]:
            del log_data["trace"]

        return json.dumps(log_data, default=str)

    def _format_standard(self, record: logging.LogRecord) -> str:
        """Format as standard text log with correlation ID"""
        formatter = _RedactingFormatter(self.fmt, self.datefmt)
        formatted = formatter.format(record)

        if self.use_color and sys.stdout.isatty():
            color = self.COLORS.get(record.levelname, "")
            return f"{color}{formatted}{self.RESET}"

        return formatted


try:  # POSIX advisory locks; the Windows USB build runs a single process
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - exercised only on Windows
    _fcntl = None  # type: ignore[assignment]


class ProcessSafeRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """RotatingFileHandler that several PROCESSES can share.

    The stdlib handler rotates by renaming files from inside whichever process
    crosses maxBytes, with no coordination. api.server runs 4 workers and the backup
    sidecar shares the data volume, so on the live box (2026-09-16) rollovers
    cascaded: snflwr.json.log.1-.5 were all one identical 82 KB fragment, the real
    history was gone, and doRollover raised FileNotFoundError when a sibling had
    already renamed the file.

    Every emit takes an exclusive flock on ``<file>.lock``; inside it, a stream whose
    file was rotated away by another process is reopened before writing, and the
    rollover check and rename happen under the same lock. Without fcntl it behaves
    exactly like the stdlib handler.
    """

    def __init__(self, filename, *args, **kwargs):
        super().__init__(filename, *args, **kwargs)
        self._lock_path = os.fspath(filename) + ".lock"

    def _stream_is_stale(self) -> bool:
        if self.stream is None:
            return True
        try:
            on_disk = os.stat(self.baseFilename)
        except FileNotFoundError:
            return True
        return os.fstat(self.stream.fileno()).st_ino != on_disk.st_ino

    def emit(self, record):
        if _fcntl is None:
            return super().emit(record)
        try:
            with open(self._lock_path, "a", encoding="utf-8") as lock:
                _fcntl.flock(lock, _fcntl.LOCK_EX)
                try:
                    if self._stream_is_stale():
                        if self.stream is not None:
                            self.stream.close()
                        self.stream = self._open()
                    super().emit(record)  # rollover check + write, under the lock
                finally:
                    _fcntl.flock(lock, _fcntl.LOCK_UN)
        except Exception:
            self.handleError(record)

    def close_stream(self) -> None:
        """Let go of the file. The next line opens it again."""
        if self.stream is not None:
            self.stream.close()
            self.stream = None  # type: ignore[assignment]

    def put_aside(self) -> None:
        """Start a new file now. Call it with ``_file_lock`` held."""
        self.close_stream()
        if os.path.exists(self.baseFilename) and os.path.getsize(self.baseFilename):
            self.doRollover()


@contextlib.contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """The lock that ProcessSafeRotatingFileHandler takes for this file."""
    if _fcntl is None:
        yield
        return
    with open(f"{path}.lock", "a", encoding="utf-8") as lock:
        _fcntl.flock(lock, _fcntl.LOCK_EX)
        try:
            yield
        finally:
            _fcntl.flock(lock, _fcntl.LOCK_UN)


def _is_due(path: Path, days: int) -> bool:
    """Whether the file was started ``days`` ago, or nobody knows when."""
    try:
        return os.path.getmtime(f"{path}.since") < time.time() - days * 86400
    except FileNotFoundError:
        return True


def _mark_start(path: Path) -> None:
    Path(f"{path}.since").touch()


class SafetyLogger:
    """Special logger for child safety incidents"""

    def __init__(self, log_dir: Path):
        self.log_file = log_dir / "safety_incidents.log"
        self.logger = logging.getLogger("snflwr.safety")
        self._lock = threading.Lock()

    def log_incident(
        self,
        incident_type: str,
        child_profile_id: str,
        content: str,
        severity: str,
        metadata: Optional[Dict] = None,
    ):
        """Log a safety incident with full details"""

        with self._lock:
            # SECURITY: the raw triggering text is the most sensitive child PII on
            # the platform (often a self-harm/crisis/abuse disclosure). It is stored
            # ENCRYPTED in the DB incident record (safety/incident_logger). This file
            # is an unencrypted operational trail that bypasses the DB encryption,
            # the PII log sanitizer, and the retention/erasure purge — so it must
            # record only non-PII metadata, NEVER the message itself. We keep the
            # character count as a harmless size signal for debugging.
            incident_data = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "type": incident_type,
                "profile_id": child_profile_id,
                "content_chars": len(content or ""),
                "severity": severity,
                "metadata": metadata or {},
            }

            # Write to dedicated safety log
            try:
                with open(self.log_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(incident_data) + "\n")

                # Also log through standard logger
                self.logger.warning(
                    f"Safety incident: {incident_type} (severity: {severity})",
                    extra={"profile_id": child_profile_id},
                )
            except (
                Exception
            ) as e:  # Intentional catch-all: incident logger must not crash
                self.logger.error(f"Failed to log safety incident: {e}")

    def put_aside(self) -> None:
        """Start a new file now. Other processes open the file for each line."""
        with self._lock:
            path = Path(self.log_file)
            if path.exists() and path.stat().st_size:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
                path.rename(f"{path}.{stamp}")


class PerformanceLogger:
    """Logger for performance metrics and diagnostics"""

    def __init__(self):
        self.logger = logging.getLogger("snflwr.performance")
        self._metrics: Dict[str, list] = {}
        self._lock = threading.Lock()

    def log_metric(self, metric_name: str, value: float, unit: str = "ms"):
        """Log a performance metric"""

        with self._lock:
            if metric_name not in self._metrics:
                self._metrics[metric_name] = []

            self._metrics[metric_name].append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "value": value,
                    "unit": unit,
                }
            )

            # Keep only recent metrics (last 1000 per metric)
            if len(self._metrics[metric_name]) > 1000:
                self._metrics[metric_name] = self._metrics[metric_name][-1000:]

    def get_statistics(self, metric_name: str) -> Optional[Dict]:
        """Get statistics for a metric"""

        with self._lock:
            if metric_name not in self._metrics or not self._metrics[metric_name]:
                return None

            values = [m["value"] for m in self._metrics[metric_name]]

            return {
                "metric": metric_name,
                "count": len(values),
                "min": min(values),
                "max": max(values),
                "avg": sum(values) / len(values),
                "recent": values[-10:],  # Last 10 values
            }


class LoggerManager:
    """Centralized logging management for snflwr.ai"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        """Singleton pattern"""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        """Initialize logging system"""
        if hasattr(self, "_initialized"):
            return

        self._initialized = True
        self.log_level = getattr(logging, system_config.LOG_LEVEL.upper())
        self.log_dir = self._usable_log_dir()
        self.file_handlers: List[ProcessSafeRotatingFileHandler] = []

        # Initialize loggers
        self._setup_root_logger()
        self._setup_application_logger()

        # Special loggers
        self.safety_logger = SafetyLogger(self.log_dir)
        self.performance_logger = PerformanceLogger()

        if self.log_dir != system_config.LOG_DIR:
            self.get_logger("logger").error(
                "Cannot write to LOG_PATH %s; logging to %s instead",
                system_config.LOG_DIR,
                self.log_dir,
            )

    @staticmethod
    def _usable_log_dir() -> Path:
        """LOG_DIR, or the data directory's logs if LOG_PATH cannot be written.

        A wrong LOG_PATH must not stop the app, and it must not hide errors.
        """
        log_dir = system_config.LOG_DIR
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            if os.access(log_dir, os.W_OK | os.X_OK):
                return log_dir
        except OSError:
            pass
        fallback = system_config.APP_DATA_DIR / "logs"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    def _setup_root_logger(self):
        """Setup root logger configuration"""
        root_logger = logging.getLogger()
        root_logger.setLevel(self.log_level)

        # Remove existing handlers
        for handler in root_logger.handlers[:]:
            root_logger.removeHandler(handler)

        # Add correlation ID filter and PII sanitizer
        correlation_filter = CorrelationIDFilter()
        pii_sanitizer = PIISanitizer()

        # Console handler (standard output)
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(self.log_level)
        console_handler.setFormatter(SnflwrFormatter(use_color=False))
        console_handler.addFilter(correlation_filter)
        console_handler.addFilter(pii_sanitizer)
        root_logger.addHandler(console_handler)

        # httpx reports every request at INFO, with its address. The API looks at
        # what Ollama has loaded several times a minute in each process, which
        # would bury everything else. Failures are reported by the callers.
        if self.log_level > logging.DEBUG:
            logging.getLogger("httpx").setLevel(logging.WARNING)

    def _setup_application_logger(self):
        """Setup main application logger with rotation"""
        app_logger = logging.getLogger("snflwr")
        app_logger.setLevel(self.log_level)
        app_logger.propagate = False  # Don't propagate to root

        # Add correlation ID filter and PII sanitizer to all handlers
        correlation_filter = CorrelationIDFilter()
        pii_sanitizer = PIISanitizer()

        # Determine if we should use structured logging (JSON)
        use_structured = os.getenv("LOG_FORMAT", "standard").lower() == "json"

        # Console handler
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(self.log_level)
        console_handler.setFormatter(
            SnflwrFormatter(use_color=sys.stdout.isatty(), structured=use_structured)
        )
        console_handler.addFilter(correlation_filter)
        console_handler.addFilter(pii_sanitizer)
        app_logger.addHandler(console_handler)

        # File handler with rotation (standard format)
        max_bytes = system_config.LOG_MAX_SIZE_MB * 1024 * 1024
        file_handler = ProcessSafeRotatingFileHandler(
            self.log_dir / "snflwr.log",
            maxBytes=max_bytes,
            backupCount=system_config.LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setLevel(self.log_level)
        file_handler.setFormatter(SnflwrFormatter(structured=False))
        file_handler.addFilter(correlation_filter)
        file_handler.addFilter(pii_sanitizer)
        app_logger.addHandler(file_handler)

        # JSON-structured log file for log aggregation systems
        json_handler = ProcessSafeRotatingFileHandler(
            self.log_dir / "snflwr.json.log",
            maxBytes=max_bytes,
            backupCount=system_config.LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        json_handler.setLevel(self.log_level)
        json_handler.setFormatter(SnflwrFormatter(structured=True))
        json_handler.addFilter(correlation_filter)
        json_handler.addFilter(pii_sanitizer)
        app_logger.addHandler(json_handler)

        # Error-specific handler (JSON format for analysis)
        error_handler = ProcessSafeRotatingFileHandler(
            self.log_dir / "errors.log",
            maxBytes=max_bytes,
            backupCount=system_config.LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        error_handler.setLevel(logging.ERROR)
        error_handler.setFormatter(SnflwrFormatter(structured=True))
        error_handler.addFilter(correlation_filter)
        error_handler.addFilter(pii_sanitizer)
        app_logger.addHandler(error_handler)

        # Errors logged by libraries (a crashed Celery job, an asyncio task nobody
        # awaited) belong in the same file. Their extra fields are left out: Celery
        # attaches the job's arguments, such as a parent's address. Kept on self
        # because a Celery worker replaces the root logger's handlers and has to
        # add this one back (utils/celery_config.py).
        self.library_error_handler = library_handler = ProcessSafeRotatingFileHandler(
            self.log_dir / "errors.log",
            maxBytes=max_bytes,
            backupCount=system_config.LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        library_handler.setLevel(logging.ERROR)
        library_handler.setFormatter(
            SnflwrFormatter(structured=True, include_extras=False)
        )
        library_handler.addFilter(correlation_filter)
        library_handler.addFilter(pii_sanitizer)
        logging.getLogger().addHandler(library_handler)
        self.file_handlers = [
            file_handler,
            json_handler,
            error_handler,
            library_handler,
        ]

    def delete_old_logs(self, days: int) -> int:
        """Delete log lines after about ``days`` days. Returns the files deleted.

        A file in use has lines of any age, so it is put aside several times in that
        period, and a file that was put aside is deleted by its last line. When a file
        was started is the date of ``<file>.since``. Raises OSError when a file cannot
        be deleted, after trying the others.
        """
        put_aside_after = max(1, days // 4)
        # Its first line is older than its last, by that and the time between two runs.
        delete_after = max(1, days - put_aside_after - 1)
        by_path: Dict[Path, List[ProcessSafeRotatingFileHandler]] = {}
        for handler in self.file_handlers:
            by_path.setdefault(Path(handler.baseFilename), []).append(handler)

        for path, handlers in by_path.items():
            # Emitting takes the handler's lock first, then the file's.
            for handler in handlers:
                handler.acquire()
            try:
                with _file_lock(path):
                    if _is_due(path, put_aside_after):
                        for other in handlers[1:]:
                            other.close_stream()
                        handlers[0].put_aside()
                        _mark_start(path)
            finally:
                for handler in handlers:
                    handler.release()

        safety = Path(self.safety_logger.log_file)
        with _file_lock(safety):
            if _is_due(safety, put_aside_after):
                self.safety_logger.put_aside()
                _mark_start(safety)

        deleted = 0
        errors = []
        cutoff = time.time() - delete_after * 86400
        for path in [*by_path, safety]:
            for old in path.parent.glob(f"{path.name}.*"):
                if old.suffix in (".lock", ".since"):
                    continue
                try:
                    if old.stat().st_mtime < cutoff:
                        old.unlink()
                        deleted += 1
                except FileNotFoundError:
                    continue  # another process was faster
                except OSError as exc:
                    errors.append(str(exc))
        if errors:
            raise OSError("Old log files could not be deleted: " + "; ".join(errors))
        return deleted

    def get_logger(self, name: str) -> logging.Logger:
        """Get a logger instance"""
        return logging.getLogger(f"snflwr.{name}")

    def set_level(self, level: str):
        """Change logging level dynamically"""
        numeric_level = getattr(logging, level.upper())

        root_logger = logging.getLogger()
        root_logger.setLevel(numeric_level)

        app_logger = logging.getLogger("snflwr")
        app_logger.setLevel(numeric_level)

        for handler in app_logger.handlers:
            handler.setLevel(numeric_level)

    def log_system_info(self):
        """Log system information at startup"""
        logger = self.get_logger("system")

        info = system_config.get_info()
        logger.info("=" * 60)
        logger.info(f"snflwr.ai v{info['version']}")
        logger.info(f"Platform: {info['platform']}")
        logger.info(f"Database: {info['db_type']} (encrypted: {info['db_encryption']})")
        logger.info(f"Production: {info['production']}")
        logger.info(f"Redis: {info['redis_enabled']}")
        logger.info("=" * 60)

    def cleanup(self):
        """Cleanup logging resources"""
        logging.shutdown()


def mask_email(email: str) -> str:
    """Mask email for safe logging: j***@example.com"""
    if not email or "@" not in email:
        return "***"
    local, domain = email.rsplit("@", 1)
    masked = f"{local[0]}***@{domain}" if local else f"***@{domain}"
    # Both halves are still caller-supplied: strip CR/LF so they cannot forge log lines.
    return masked.replace("\r", "").replace("\n", "")


def sanitize_log_value(value) -> str:
    """Sanitize a value for safe inclusion in log messages (CWE-117).

    Replaces newlines and carriage returns to prevent log injection / forging.
    """
    s = str(value) if not isinstance(value, str) else value
    return s.replace("\n", "\\n").replace("\r", "\\r")


# Initialize logger manager singleton
logger_manager = LoggerManager()


def get_logger(name: str) -> logging.Logger:
    """
    Get a logger instance for a module

    Usage:
        from utils.logger import get_logger
        logger = get_logger(__name__)
    """
    return logger_manager.get_logger(name)


def log_safety_incident(
    incident_type: str,
    profile_id: str,
    content: str,
    severity: str,
    metadata: Optional[Dict] = None,
):
    """
    Log a child safety incident

    Args:
        incident_type: Type of incident (e.g., 'prohibited_keyword')
        profile_id: Child profile ID
        content: Content that triggered the incident
        severity: 'minor', 'major', or 'critical'
        metadata: Additional context
    """
    logger_manager.safety_logger.log_incident(
        incident_type, profile_id, content, severity, metadata
    )


def log_performance_metric(metric_name: str, value: float, unit: str = "ms"):
    """
    Log a performance metric

    Args:
        metric_name: Name of the metric (e.g., 'model_response_time')
        value: Numeric value
        unit: Unit of measurement
    """
    logger_manager.performance_logger.log_metric(metric_name, value, unit)


def get_performance_statistics(metric_name: str) -> Optional[Dict]:
    """Get statistics for a performance metric"""
    return logger_manager.performance_logger.get_statistics(metric_name)


def log_system_startup():
    """Log system startup information"""
    logger_manager.log_system_info()


# Export public interface
__all__ = [
    # Core logger functions
    "get_logger",
    "logger_manager",
    "mask_email",
    # Correlation ID / distributed tracing
    "set_correlation_id",
    "get_correlation_id",
    "set_user_context",
    "correlation_id_var",
    "user_id_var",
    "session_id_var",
    "CorrelationIDFilter",
    "PIISanitizer",
    "LinkTokenFilter",
    "web_server_log_config",
    # Safety logging
    "log_safety_incident",
    # Performance metrics
    "log_performance_metric",
    "get_performance_statistics",
    # System
    "log_system_startup",
]
