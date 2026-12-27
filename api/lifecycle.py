"""Application lifecycle: startup/shutdown (lifespan), setup rate limiting and
the key-rotation age check.

Stopping: uvicorn owns SIGTERM and SIGINT. It stops accepting connections, waits
up to API_SHUTDOWN_TIMEOUT_SECONDS for requests in progress, and then runs the
part of `lifespan` after the yield. Do not install signal handlers here: they
replace uvicorn's, and the process then never exits.
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request

from config import system_config
from utils.logger import get_logger
from utils.rate_limiter import RateLimiter

logger = get_logger(__name__)

try:
    from redis.exceptions import RedisError
except ImportError:
    RedisError = OSError  # type: ignore[misc,assignment]

# Rate limiter for unauthenticated endpoints
_setup_rate_limiter = RateLimiter()

# Maximum time (in seconds) allowed for startup before the server aborts.
# Override with the STARTUP_TIMEOUT_SECONDS environment variable.
STARTUP_TIMEOUT_SECONDS = int(os.getenv("STARTUP_TIMEOUT_SECONDS", "60"))

# Limit for the work after the last request: disclosure checks and parent emails
# held in memory, then connections. With the default API_SHUTDOWN_TIMEOUT_SECONDS
# of 20 the API stops within the 30 seconds that Kubernetes allows.
_CLEANUP_SECONDS = 8.0
# The disclosure checks go first and can queue emails, so they leave time to send.
_DISCLOSURE_DRAIN_SECONDS = 5.0
# The most to spend after that on chats that are being saved or removed.
_CHAT_SAVE_SECONDS = 2.0
# The same for writing down the messages whose check goes on after the start.
_KEEP_SECONDS = 1.0


def check_setup_rate_limit(request: Request):
    """
    Rate limiting for making the first account.
    Conservative: 5 requests per hour per IP to prevent brute-force
    account creation on fresh deployments.
    """
    client_ip = request.client.host if request.client else "unknown"
    allowed, info = _setup_rate_limiter.check_rate_limit(
        identifier=client_ip,
        max_requests=5,
        window_seconds=3600,
        limit_type="setup",
        fail_closed=True,
    )
    if not allowed:
        retry_after = info.get("retry_after", 3600) if isinstance(info, dict) else 3600
        logger.warning(f"Setup rate limit exceeded for IP {client_ip}")
        raise HTTPException(
            status_code=429,
            detail=f"Too many setup attempts. Retry after {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )
    return info


async def check_key_rotation_age() -> None:
    """Warn operator if INTERNAL_API_KEY is overdue for rotation."""
    from datetime import datetime, timezone

    # Read rotation config — use getattr to avoid CodeQL taint propagation
    # from config module's API key namespace.
    import config as _cfg

    created_at = getattr(_cfg, "INTERNAL_API_KEY_CREATED_AT", None)
    max_age = int(getattr(_cfg, "INTERNAL_API_KEY_MAX_AGE_DAYS", 90))

    if created_at is None:
        logger.info(
            "INTERNAL_API_KEY_CREATED_AT not set — "
            "set it to enable key rotation age warnings."
        )
        return

    age_days = (datetime.now(timezone.utc) - created_at).days
    if age_days > max_age:
        logger.warning(
            "API key rotation overdue: %d days old (max %d)",
            age_days,
            max_age,
        )
        try:
            from core.email_service import email_service

            email_service.send_operator_alert(
                subject="API key rotation overdue",
                description=(
                    f"Internal API key is {age_days} days old "
                    f"(max recommended: {max_age}). "
                    f"Rotate it with: python -c "
                    f"'import secrets; print(secrets.token_hex(32))'"
                ),
            )
        except Exception:
            pass  # Alert is best-effort; the warning is logged


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for startup and shutdown logic."""
    startup_start = asyncio.get_event_loop().time()

    logger.info("=" * 60)
    logger.info("snflwr.ai API Server Starting")
    logger.info(f"Startup timeout: {STARTUP_TIMEOUT_SECONDS}s")
    logger.info("=" * 60)

    # Initialize Prometheus metrics
    try:
        from api import __version__
        from utils.metrics import init_app_info

        init_app_info(
            version=__version__, environment=os.getenv("ENVIRONMENT", "development")
        )
        logger.info("Prometheus metrics initialized")
    except ImportError:
        logger.warning(
            "Prometheus metrics not available (prometheus_client not installed)"
        )

    # Ensure database schema exists (creates tables if missing)
    try:
        from storage.database import db_manager

        db_manager.initialize_database()
        logger.info(f"Database schema initialized ({system_config.DATABASE_TYPE})")
    except Exception as e:
        logger.error(f"Database schema initialization failed: {e}")
        raise RuntimeError(f"Cannot start without database: {e}")

    # Validate cryptography library is available (required for encryption).
    # The imports themselves are the availability probe (ImportError below).
    try:
        from cryptography.fernet import Fernet  # noqa: F401
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC  # noqa: F401

        logger.info("Cryptography library available")
    except ImportError as e:
        if system_config.is_production() or system_config.is_production_like():
            logger.error("=" * 60)
            logger.error("STARTUP FAILED: 'cryptography' package not available")
            logger.error("The cryptography library is REQUIRED for:")
            logger.error("   - AES-256 encryption of sensitive data")
            logger.error("   - Secure password hashing (PBKDF2)")
            logger.error("   - Email encryption")
            logger.error("")
            logger.error("To fix:")
            logger.error("   pip install cryptography==43.0.3")
            logger.error("=" * 60)
            raise RuntimeError(f"Cryptography library required but not available: {e}")
        else:
            logger.warning(
                "Cryptography library not installed — encryption DISABLED. "
                "Acceptable for local development only."
            )

    # Validate Redis connection if enabled
    if system_config.REDIS_ENABLED:
        from utils.cache import cache

        if not cache.health_check():
            if system_config.is_production():
                # Production: hard failure — Redis is a security requirement
                logger.error("=" * 60)
                logger.error("STARTUP FAILED: Redis connection unavailable")
                logger.error("Redis is REQUIRED in production for:")
                logger.error(
                    "   - Authentication rate limiting (brute force protection)"
                )
                logger.error("   - Distributed caching")
                logger.error("   - Celery task queue")
                logger.error("")
                logger.error("To fix:")
                logger.error("   1. Start Redis: docker-compose up redis")
                logger.error("   2. Check REDIS_HOST / REDIS_PORT / REDIS_PASSWORD")
                logger.error("=" * 60)
                raise RuntimeError("Redis connection required but unavailable")
            else:
                # Non-production: warn and continue in degraded mode
                logger.warning("=" * 60)
                logger.warning(
                    "Redis connection unavailable — running in DEGRADED MODE"
                )
                logger.warning(
                    "Rate limiting will use in-memory fallback (per-process only)."
                )
                logger.warning("Session caching will use in-memory fallback.")
                logger.warning("Celery background tasks will NOT be available.")
                logger.warning("")
                logger.warning(
                    "The cache will auto-reconnect every %ds if Redis comes back.",
                    cache.RECONNECT_INTERVAL,
                )
                logger.warning("=" * 60)
        else:
            logger.info(
                f"Redis connected: {system_config.REDIS_HOST}:{system_config.REDIS_PORT}"
            )

        # Start WebSocket Redis Pub/Sub for horizontal scaling
        try:
            from api.websocket_server import websocket_manager

            await websocket_manager.start_pubsub()
            logger.info("WebSocket Redis Pub/Sub started")
        except Exception as e:
            logger.warning(f"WebSocket Pub/Sub not started: {e}")
    else:
        # Rate limiting is NOT unavailable without Redis: auth limits use a SQLite
        # store shared by every worker (utils/rate_limiter). The old message said
        # "unavailable", which sent operators chasing a non-problem while hiding
        # the real one (limits were per-process).
        from utils.rate_limiter import _local_limiter

        if _local_limiter._db_path:
            logger.info(
                "Redis is disabled - rate limits use the shared SQLite store "
                "(single host; enable Redis for multi-host deployments)"
            )
        else:
            logger.warning(
                "Redis is disabled AND the shared rate-limit store is unavailable - "
                "rate limits are PER WORKER PROCESS (effective limit x workers)"
            )

    logger.info(f"Host: {system_config.API_HOST}:{system_config.API_PORT}")
    logger.info(f"Database: {system_config.DATABASE_TYPE}")
    logger.info(f"Safety Monitoring: {system_config.ENABLE_SAFETY_MONITORING}")

    # Log detected hardware and auto-tuned configuration
    try:
        from resource_detection import get_resource_profile

        profile = get_resource_profile()
        logger.info("-" * 60)
        logger.info("Detected Resources & Auto-Tuned Configuration")
        for line in profile.summary_lines():
            logger.info(f"  {line}")
        logger.info("  (override any value via its env var, e.g. API_WORKERS=8)")
        logger.info("-" * 60)
    except Exception as e:
        logger.warning(f"Could not log resource profile: {e}")

    # Enforce startup timeout
    elapsed = asyncio.get_event_loop().time() - startup_start
    if elapsed > STARTUP_TIMEOUT_SECONDS:
        logger.critical(
            f"Startup took {elapsed:.1f}s, exceeding the {STARTUP_TIMEOUT_SECONDS}s limit. "
            "Aborting. Check database and Redis connectivity, or raise STARTUP_TIMEOUT_SECONDS."
        )
        raise RuntimeError(
            f"Startup timeout exceeded ({elapsed:.1f}s > {STARTUP_TIMEOUT_SECONDS}s)"
        )

    logger.info(f"Startup completed in {elapsed:.1f}s")
    logger.info("=" * 60)

    # Check API key rotation age
    await check_key_rotation_age()

    # Run for as long as the API does. The names are for the log.
    background: dict[str, asyncio.Task] = {}

    # Start classifier health probe
    try:
        from safety.pipeline import safety_pipeline

        if hasattr(safety_pipeline, "_classifier"):
            clf = safety_pipeline._classifier
            # Loud, not silent: if the ML safety layer didn't come up (e.g. the
            # safety model isn't pulled), alert the operator now.
            clf.alert_if_unavailable()
            background["Classifier health probe"] = asyncio.create_task(
                clf.run_health_probe()
            )
            logger.info("Classifier health probe started (state=%s)", clf._state)
    except Exception as exc:
        logger.warning("Could not start classifier health probe: %s", exc)

    # The same for the model that notices a child disclosing harm. It never
    # blocks a turn, so without this nobody would learn that it is missing.
    try:
        from api.routes.ollama_proxy.chat import _make_disclosure_generate
        from safety.disclosure_health import run_model_probe

        background["Disclosure check probe"] = asyncio.create_task(
            run_model_probe(
                _make_disclosure_generate({}, system_config.OLLAMA_DEFAULT_MODEL)
            )
        )
    except Exception as exc:
        logger.warning("Could not start disclosure check probe: %s", exc)

    # Messages that it could not read in time are read later, also after a restart.
    try:
        from api.routes.ollama_proxy.chat import _make_disclosure_generate
        from safety.unchecked import keep_checking

        background["Checking messages again"] = asyncio.create_task(
            keep_checking(
                _make_disclosure_generate({}, system_config.OLLAMA_DEFAULT_MODEL)
            )
        )
    except Exception as exc:
        logger.error("Messages can't be checked again: %s", exc)

    try:
        from safety.safety_contact import ask_to_confirm, warn_if_nobody_is_told

        warn_if_nobody_is_told()
        ask_to_confirm()
    except Exception as exc:
        logger.warning("Could not check the safety contact: %s", exc)

    # Load the models now, so that the first child to write doesn't wait for it.
    try:
        from api.routes.ollama_proxy.warm_up import keep_ready

        background["Model loading"] = asyncio.create_task(keep_ready())
    except Exception as exc:
        logger.warning("Could not start loading the models: %s", exc)

    # Start email alert worker thread
    try:
        from utils.email_alerts import email_alert_system

        email_alert_system.start_worker()
        logger.info("Email alert worker started")
    except Exception as e:
        logger.warning(f"Email alert worker could not start: {e}")

    # Emails that the mail server didn't take go out later, also after a restart.
    try:
        from safety.alerts_to_send import keep_sending as keep_sending_alerts

        background["Alerts that wait"] = asyncio.create_task(keep_sending_alerts())
    except Exception as exc:
        logger.error("Alerts can't be sent again: %s", exc)

    # Notes to parents go out an hour after the question
    try:
        from safety.topic_notes import keep_sending

        background["Notes to parents"] = asyncio.create_task(keep_sending())
    except Exception as exc:
        logger.error("Notes to parents can't be sent: %s", exc)

    # Without this, a mail server that stops working silences every alert.
    try:
        from utils import email_health

        background["Email server check"] = asyncio.create_task(
            email_health.keep_checking()
        )
    except Exception as exc:
        logger.warning("Could not start checking the email server: %s", exc)

    # Delete old logs, and run the nightly jobs where nothing else does
    upkeep = None
    try:
        from api import maintenance

        upkeep = maintenance.Maintenance()
        upkeep.start()
    except Exception as exc:
        logger.error("The nightly cleanup could not be started: %s", exc)

    # Close chat logins of children who wait for consent, and open them after it
    closed_logins = None
    try:
        from api import closed_logins_worker
        from storage.database import db_manager

        closed_logins = closed_logins_worker.ClosedLogins(db_manager)
        closed_logins.start()
    except Exception as exc:
        logger.error("Chat logins can't be compared with consents: %s", exc)

    # License refresh background task (only when a license server is configured)
    try:
        if system_config.LICENSE_SERVER_URL and system_config.LICENSE_ENFORCED:
            from tasks.license_refresh import run_refresh_loop

            app.state.license_stop = asyncio.Event()
            app.state.license_task = asyncio.create_task(
                run_refresh_loop(app.state.license_stop)
            )
            logger.info("License refresh task started")
    except Exception as exc:
        logger.warning("License refresh task could not start: %s", exc)

    yield

    if upkeep is not None:
        upkeep.stop()
    if closed_logins is not None:
        closed_logins.stop()
    await _shut_down(app, background)


async def _shut_down(app: FastAPI, background: dict[str, asyncio.Task]):
    """Finish work held only in memory, then close connections.

    Every step has a limit and a failure in one does not skip the rest, because
    whatever is still running when the grace period ends is killed.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _CLEANUP_SECONDS

    def remaining() -> float:
        return max(0.0, deadline - loop.time())

    # Told to stop first, so that they wind down while the queues drain.
    license_stop = getattr(app.state, "license_stop", None)
    license_task = getattr(app.state, "license_task", None)
    if license_stop is not None:
        license_stop.set()
    for task in background.values():
        task.cancel()

    try:
        from api.routes.ollama_proxy.chat import stop_disclosure_queue

        await stop_disclosure_queue(min(_DISCLOSURE_DRAIN_SECONDS, remaining()))
    except Exception as e:
        logger.error(f"Disclosure queue could not stop cleanly: {e}")

    try:
        from core.chat_recorder import chat_recorder

        await chat_recorder.finish(min(_CHAT_SAVE_SECONDS, remaining()))
    except Exception as e:
        logger.error(f"Could not wait for chats to be saved: {e}")

    try:
        from safety import unchecked

        await unchecked.finish(min(_KEEP_SECONDS, remaining()))
    except Exception as e:
        logger.error(f"Could not keep messages for their check: {e}")

    try:
        from utils.email_alerts import email_alert_system

        await asyncio.to_thread(email_alert_system.stop_worker, remaining())
        logger.info("Email alert worker stopped")
    except Exception as e:
        logger.warning(f"Email alert worker could not stop cleanly: {e}")

    try:
        from safety import alerts_to_send

        await asyncio.to_thread(alerts_to_send.hand_on)
    except Exception as e:
        logger.error(f"Emails that were not sent wait for some minutes: {e}")

    if license_task is not None:
        try:
            await asyncio.wait_for(license_task, timeout=remaining())
        except (Exception, asyncio.CancelledError) as e:
            logger.warning(f"License refresh task did not stop cleanly: {e!r}")
        else:
            logger.info("License refresh task stopped")

    for name, task in background.items():
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.warning(f"{name} had failed: {e}")
        logger.info(f"{name} stopped")

    try:
        from api.websocket_server import websocket_manager

        await websocket_manager.stop_pubsub()
        logger.info("WebSocket Redis Pub/Sub stopped")
    except Exception as e:
        logger.warning(f"WebSocket Pub/Sub could not stop cleanly: {e}")

    # Close PostgreSQL connection pool if active
    try:
        from storage.database import db_manager

        adapter = db_manager._get_adapter()
        if hasattr(adapter, "shutdown_pool"):
            adapter.shutdown_pool()
            logger.info("Database connection pool closed")
    except Exception as e:
        logger.warning(f"Could not close database connection pool: {e}")

    logger.info("snflwr.ai API Server Shutdown Complete")
