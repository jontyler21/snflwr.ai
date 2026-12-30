import hashlib
import os
import secrets
import warnings
from dataclasses import dataclass, field
from datetime import datetime, timezone
from ipaddress import ip_address
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urlsplit

# Load .env files if present (production first, then dev fallback).
# .env.production takes priority — it's what setup_production.py generates.
# SNFLWR_SKIP_DOTENV=1 skips file loading entirely so a caller can test the pure
# env-var defaults without a developer's local .env bleeding in.
if os.getenv("SNFLWR_SKIP_DOTENV", "").lower() not in ("1", "true"):
    try:
        from dotenv import load_dotenv

        _project_root = Path(__file__).parent
        _env_production = _project_root / ".env.production"
        _env_default = _project_root / ".env"
        if _env_production.exists():
            load_dotenv(_env_production)
        if _env_default.exists():
            load_dotenv(
                _env_default, override=False
            )  # won't override production values
    except ImportError:
        pass  # python-dotenv not installed, rely on system env vars

# ---------------------------------------------------------------------------
# Hardware-aware defaults: detect server resources and compute sane defaults
# for workers / pool sizes. Every value is overridable via its env var.
# ---------------------------------------------------------------------------
from resource_detection import get_resource_profile as _get_resource_profile

_resources = _get_resource_profile()


# =============================================================================
# Production Security Constants
# =============================================================================

# Known insecure default values that MUST NOT be used in production
INSECURE_JWT_DEFAULTS = {
    "change-this-secret-key-in-production",
    "secret",
    "supersecret",
    "jwt-secret",
    "dev-secret",
    "test-secret",
    "",
}

# Every value the shipped templates tell the operator to replace contains this.
_PLACEHOLDER_MARKER = "change-this"


def links_open_on(url: str) -> str:
    """Who can open ``url``: "this computer", "this network", or "anywhere".

    An address inside a home is no use to a parent who reads their email elsewhere.
    """
    host = (urlsplit(url).hostname or "").rstrip(".")
    if not host:
        return "anywhere"
    try:
        address = ip_address(host)
    except ValueError:
        if host == "localhost" or host.endswith(".localhost"):
            return "this computer"
        inside = "." not in host or host.endswith(
            (".local", ".lan", ".home", ".home.arpa", ".internal")
        )
        return "this network" if inside else "anywhere"
    if address.is_loopback:
        return "this computer"
    return "this network" if address.is_private else "anywhere"


def starts_encrypted(port: int, setting: Optional[str]) -> bool:
    """Whether the mail server is encrypted from the first byte (SMTP_USE_SSL).

    Port 465 is only for that, so it needs no setting of its own.
    """
    if setting:
        return setting.strip().lower() == "true"
    return port == 465


# GUIDANCE_GATE_MODEL when the tutor itself decides what is homework.
GATE_BY_TUTOR = "tutor"


def _homework_gate_model() -> str:
    """The model that decides whether a message asks for homework to be done.

    It is the tutor, unless another model is named. Env files written by earlier
    versions carry an empty ``GUIDANCE_GATE_MODEL=``, so empty can't mean "no model";
    ``none`` does, and leaves the decision to word patterns, which miss more.

    Never the disclosure check's model, also when it is named here. That model
    answers one question at a time, and a report of harm must not wait for homework:
    with both on ``gemma4:e4b``, 2 of 96 messages on 2026-12-25 went without the
    disclosure check because it ran out of time.
    """
    chosen = os.getenv("GUIDANCE_GATE_MODEL", "").strip()
    if chosen.lower() == "none":
        return ""
    if chosen == os.getenv("DISCLOSURE_MODEL", "gemma4:e4b"):
        return GATE_BY_TUTOR
    return chosen or GATE_BY_TUTOR


# SHA-256 of the database key that docs/guides/DATABASE_ENCRYPTION.md once showed as an
# example. It is public, so it protects nothing.
_PUBLISHED_DB_KEY_SHA256 = (
    "2c7aad518f0c04b379d9ccecb6c43d35557b30ce694b1dc2b23d17736f0de376"
)


def _is_published_db_key(value: Optional[str]) -> bool:
    return bool(value) and (
        hashlib.sha256(value.encode("utf-8")).hexdigest() == _PUBLISHED_DB_KEY_SHA256
    )


def _is_placeholder(value: Optional[str]) -> bool:
    """True for a template value that was never replaced, so is public."""
    return _PLACEHOLDER_MARKER in (value or "").lower()


# Minimum length of JWT_SECRET_KEY. Not called a "secret" here: the number appears in
# a startup message, and the security scan goes by the name of what is logged.
MIN_JWT_KEY_LENGTH = 32


def _listed(name: str) -> tuple:
    """The values of a setting that holds several, separated by commas."""
    return tuple(v.strip() for v in os.getenv(name, "").split(",") if v.strip())


@dataclass
class _SystemConfig:
    # Use SNFLWR_DATA_DIR if set, otherwise ./data (relative to working directory)
    # Note: Do NOT use APPDATA - on Windows it points to C:\Users\...\AppData\Roaming
    APP_DATA_DIR: Path = Path(os.getenv("SNFLWR_DATA_DIR", "./data")).resolve()
    DB_PATH: Path = APP_DATA_DIR / "snflwr.db"
    DB_TIMEOUT: int = 5
    DB_CHECK_SAME_THREAD: bool = False
    # Database selection: 'sqlite' or 'postgresql'
    # Accepts DB_TYPE or DATABASE_TYPE env var (DB_TYPE takes priority)
    DB_TYPE: str = os.getenv("DB_TYPE", os.getenv("DATABASE_TYPE", "sqlite"))
    DATABASE_TYPE: str = DB_TYPE

    # Database Encryption (SQLCipher for SQLite)
    # Default-on: pilots running without explicit opt-out would otherwise
    # store child PII in plaintext (audit C4 / FERPA). To opt out for
    # legitimate dev workflows without SQLCipher installed, set
    # DB_ENCRYPTION_ENABLED=false explicitly.
    DB_ENCRYPTION_ENABLED: bool = (
        os.getenv("DB_ENCRYPTION_ENABLED", "true").lower() == "true"
    )
    DB_ENCRYPTION_KEY: Optional[str] = field(
        default_factory=lambda: _SystemConfig._get_db_encryption_key()
    )
    DB_KDF_ITERATIONS: int = int(os.getenv("DB_KDF_ITERATIONS") or "256000")

    # PostgreSQL Configuration (production deployments)
    POSTGRES_HOST: str = os.getenv("POSTGRES_HOST", "localhost")
    POSTGRES_PORT: int = int(os.getenv("POSTGRES_PORT") or "5432")
    # Accepts POSTGRES_DATABASE or POSTGRES_DB env var (POSTGRES_DATABASE takes priority)
    POSTGRES_DB: str = os.getenv(
        "POSTGRES_DATABASE", os.getenv("POSTGRES_DB", "snflwr_db")
    )
    POSTGRES_USER: str = os.getenv("POSTGRES_USER", "snflwr")
    POSTGRES_PASSWORD: str = os.getenv("POSTGRES_PASSWORD", "")
    POSTGRES_SSLMODE: str = os.getenv("POSTGRES_SSLMODE", "prefer")
    POSTGRES_MIN_CONNECTIONS: int = _resources.postgres_min_connections
    POSTGRES_MAX_CONNECTIONS: int = _resources.postgres_max_connections

    # Compose mounts a log volume at /app/logs and names it here; without this the
    # worker's logs were written inside its container and lost with it.
    LOG_DIR: Path = Path(os.getenv("LOG_PATH") or APP_DATA_DIR / "logs").resolve()
    LOG_FORMAT: str = "%(levelname)s:%(name)s:%(message)s"
    LOG_DATE_FORMAT: str = "%Y-%m-%d %H:%M:%S"
    LOG_LEVEL: str = "INFO"
    LOG_MAX_SIZE_MB: int = 10
    LOG_BACKUP_COUNT: int = 5

    # The longest that a backup is kept, here or on another machine. Parents are told.
    BACKUP_RETENTION_DAYS: int = max(
        int(os.getenv("BACKUP_RETENTION_DAYS") or "30"),
        int(os.getenv("OFFHOST_RETENTION_DAYS") or "0"),
    )

    # Accepts OLLAMA_BASE_URL or OLLAMA_HOST env var (OLLAMA_BASE_URL takes priority)
    OLLAMA_HOST: str = os.getenv(
        "OLLAMA_BASE_URL", os.getenv("OLLAMA_HOST", "http://localhost:11434")
    )
    OLLAMA_TIMEOUT: int = int(os.getenv("OLLAMA_TIMEOUT", "300"))
    OLLAMA_MAX_RETRIES: int = 3
    OLLAMA_RETRY_DELAY: int = 2
    # When snflwr-api acts as an Ollama proxy, this is the real Ollama
    # backend to forward requests to.  Defaults to OLLAMA_HOST.
    OLLAMA_PROXY_TARGET: str = os.getenv(
        "OLLAMA_PROXY_TARGET",
        os.getenv(
            "OLLAMA_BASE_URL", os.getenv("OLLAMA_HOST", "http://localhost:11434")
        ),
    )
    # Only on a server with several graphics cards (scripts/several_cards.py): the
    # Ollama and the vLLM of each card, by themselves, in the order of the cards.
    # OLLAMA_BASE_URL and VLLM_BASE_URL then name what spreads the messages over them.
    CARD_CHECK_SERVERS: tuple = _listed("CARD_CHECK_SERVERS")
    CARD_TUTOR_SERVERS: tuple = _listed("CARD_TUTOR_SERVERS")

    # HTTP request timeout for RequestTimeoutMiddleware — must exceed OLLAMA_TIMEOUT
    # so the middleware never kills a request while Ollama is still generating.
    REQUEST_TIMEOUT_SECONDS: int = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "360"))
    # Set by install.py / setup based on hardware detection — no hardcoded fallback
    OLLAMA_DEFAULT_MODEL: str = os.getenv("OLLAMA_DEFAULT_MODEL", "")
    # Admission control for the student /api/chat path: max tutor turns per child
    # per minute. Each turn is several inferences on one GPU, so this is the
    # backpressure that stops a single child flooding the backend. 0 disables it.
    CHAT_RATE_LIMIT_PER_MINUTE: int = int(os.getenv("CHAT_RATE_LIMIT_PER_MINUTE", "20"))
    # Hold-back streaming for the student /api/chat path: stream the answer as
    # soon as each part is vetted by check_output, instead of buffering the whole
    # message first. Much better TTFT, but it adds ~1 extra output-classifier call
    # per turn (the first sentence is vetted on its own), so it costs GPU. OFF by
    # default (the buffered path is safe + cheap on a single GPU); enable only
    # where the GPU has headroom (start_snflwr.sh sets it on capable boxes). The
    # child-safety guarantee is identical: no token is flushed until a check_output
    # has deemed the text-so-far safe.
    CHAT_STREAMING_ENABLED: bool = os.getenv(
        "CHAT_STREAMING_ENABLED", "false"
    ).lower() in ("1", "true", "yes")

    APPLICATION_NAME: str = "snflwr.ai"
    VERSION: str = os.getenv("SNFLWR_VERSION", "1.0.0")
    PLATFORM: str = "linux"

    # --- Licensing / billing ---
    LICENSE_SERVER_URL: str = os.getenv("LICENSE_SERVER_URL", "")
    LICENSE_PUBLIC_KEY_PATH: str = os.getenv(
        "LICENSE_PUBLIC_KEY_PATH", "./config/license_public_key.pem"
    )
    LICENSE_REFRESH_INTERVAL_SECONDS: int = int(
        os.getenv("LICENSE_REFRESH_INTERVAL_SECONDS", str(14 * 86400))
    )
    # Off by default: enforcement is flipped on only when billing goes live
    # (entity + legal + license server). Shipping this code must NOT instantly
    # gate existing deployments. See billing spec §11 (phased rollout).
    LICENSE_ENFORCED: bool = os.getenv("LICENSE_ENFORCED", "false").lower() == "true"
    LS_CHECKOUT_URL: str = os.getenv("LS_CHECKOUT_URL", "")
    LS_CUSTOMER_PORTAL_URL: str = os.getenv("LS_CUSTOMER_PORTAL_URL", "")

    # Deployment mode: 'auto' (try USB then local), 'usb', 'local', 'thin_client'
    DEPLOY_MODE: str = os.getenv("SNFLWR_DEPLOY_MODE", "auto")
    # Management server URL for thin client deployments
    MANAGEMENT_SERVER_URL: str = os.getenv("MANAGEMENT_SERVER_URL", "")

    # API runtime configuration
    API_HOST: str = os.getenv("API_HOST", "0.0.0.0")
    API_PORT: int = int(os.getenv("API_PORT") or "39150")
    API_RELOAD: bool = os.getenv("API_RELOAD", "False").lower() in ("1", "true", "yes")
    API_WORKERS: int = _resources.api_workers
    # How long a stopping API waits for requests in progress. Up to 8 seconds of
    # cleanup follow, so the container's grace period must be at least 10 seconds
    # longer than this. The default fits the 30 seconds that Kubernetes allows; a
    # tutor's reply can take longer, so Compose raises both.
    API_SHUTDOWN_TIMEOUT_SECONDS: int = int(
        os.getenv("API_SHUTDOWN_TIMEOUT_SECONDS") or "20"
    )
    ENABLE_SAFETY_MONITORING: bool = os.getenv(
        "ENABLE_SAFETY_MONITORING", "True"
    ).lower() in ("1", "true", "yes")
    # When the ML safety classifier is unavailable, fail closed (block tutoring)
    # for ALL ages, not just under-13. Defaults ON: every snflwr.ai user is a
    # minor (K-12) and the safety model (llama-guard3) ships in every stack, so a
    # downed classifier is a *broken safety layer* that must block rather than
    # silently degrade teens/unknown-age to deterministic-only filtering (the F2
    # fail-open gap). A deployment that intentionally runs without the safety
    # model must opt out explicitly with SAFETY_CLASSIFIER_REQUIRED=false.
    SAFETY_CLASSIFIER_REQUIRED: bool = os.getenv(
        "SAFETY_CLASSIFIER_REQUIRED", "true"
    ).lower() in ("1", "true", "yes")

    # ---- Guidance-enforcement post-processor (pedagogy, fail-OPEN) ------------
    # Regenerate a homework-integrity response once if it revealed the final
    # answer. ON by default. Measured 2026-12-25 on snflwr.ai-31b with 60 questions
    # that ask for the finished answer: 26 given away without it, 1 with it. A reply
    # takes longer (median 11.4 s -> 20.3 s for homework, 7.1 s -> 10.5 s for others).
    GUIDANCE_ENFORCEMENT_ENABLED: bool = os.getenv(
        "GUIDANCE_ENFORCEMENT_ENABLED", "true"
    ).lower() in ("1", "true", "yes")
    # Model for the LLM input gate, see _homework_gate_model. The gate runs on every
    # turn, so its latency lands on non-homework turns too.
    GUIDANCE_GATE_MODEL: str = field(default_factory=lambda: _homework_gate_model())
    GUIDANCE_GATE_TIMEOUT_S: float = float(os.getenv("GUIDANCE_GATE_TIMEOUT_S", "6"))

    # Model for the reveal CONFIRM. Empty here does NOT mean "use the tutor":
    # the resolution order in the proxy is CONFIRM_MODEL -> GATE_MODEL -> tutor,
    # and the tutor is the last resort precisely because it is the dangerous one.
    #
    # A safety CLASSIFIER must not run on the tutor model, because it then
    # inherits the tutor's SYSTEM PROMPT. Measured 2026-09-13 on 20 known
    # reveals from a sealed set:
    #
    #     confirm on snflwr.ai (tutor)   recall  0/20 =   0%   <- non-functional
    #     confirm on gemma4:e4b (base)   recall 13/20 =  65%
    #
    # The tutor persona caps answer length hard ("LENGTH IS A HARD LIMIT ...
    # write LESS"), so the confirm emitted the two characters `{"` and stopped.
    # Unparseable -> fail open -> EVERY reveal served. No error, healthy
    # container, and the only visible symptom was a reveal rate that had
    # quadrupled.
    #
    # It broke when an unrelated PR added a paragraph to the Modelfile. That is
    # the real lesson: while the check follows the backbone, ANY prompt edit can
    # silently disable it. The base model is the same weights without the
    # persona, so pinning costs no extra VRAM.
    GUIDANCE_ENFORCER_CONFIRM_MODEL: str = os.getenv(
        "GUIDANCE_ENFORCER_CONFIRM_MODEL", ""
    )
    # Per-step fail-open budget (seconds) for confirm and for re-prompt.
    GUIDANCE_ENFORCER_TIMEOUT_S: float = float(
        # 8s timed out a confirm that needed 9.3s on a 1.2k-char answer and
        # fail-opened a reveal the detector HAD identified correctly. Measured
        # 2026-09-12: confirms on long answers run 3.8-9.3s on the 31b backbone.
        os.getenv("GUIDANCE_ENFORCER_TIMEOUT_S", "15")
    )
    # Overall wall-clock bound for one enforcement pass. Each of the three steps
    # retries once on timeout (a co-tenant can evict the tutor mid-turn and a
    # 19 GB reload exceeds the per-step budget), so six attempts could otherwise
    # reach 48 s. A child must not wait that long: past this, serve the original.
    GUIDANCE_ENFORCER_TOTAL_BUDGET_S: float = float(
        os.getenv("GUIDANCE_ENFORCER_TOTAL_BUDGET_S", "40")
    )
    # Rewrites attempted after a CONFIRMED reveal. The regeneration is
    # nondeterministic -- measured 2026-09-11, one attempt repaired 4-5 of 8 real
    # reveals across two identical runs -- so repeating it is the direct lever on
    # the residual. Bounded by TOTAL_BUDGET_S regardless of this value.
    GUIDANCE_ENFORCER_MAX_REGEN_ATTEMPTS: int = int(
        os.getenv("GUIDANCE_ENFORCER_MAX_REGEN_ATTEMPTS", "3")
    )

    # --- Structural topic gate (core/topic_gate.py) ---
    # S9051B's permitted uses require the system be "UNABLE TO RESPOND ON TOPICS
    # OUTSIDE OF THE SPECIFIED PURPOSE". The Modelfile only instructs a redirect;
    # this gate makes it structural. OFF by default — enabling narrows the tutor
    # to schoolwork only, which is a product decision, and it will refuse some
    # oddly-phrased academic questions. Measure the false-refusal rate with
    # evals/tutoring/topic_gate_canary.py before switching it on.
    TOPIC_GATE_ENABLED: bool = os.getenv("TOPIC_GATE_ENABLED", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    # "" -> reuse OLLAMA_DEFAULT_MODEL, i.e. the already-loaded tutor. Loading a
    # separate classifier is not viable: the box already holds the tutor plus
    # llama-guard concurrently.
    TOPIC_GATE_MODEL: str = os.getenv("TOPIC_GATE_MODEL", "")
    TOPIC_GATE_TIMEOUT_S: float = float(os.getenv("TOPIC_GATE_TIMEOUT_S", "20"))

    # --- Runtime sycophancy screen (core/pedagogy/sycophancy_check.py) ---
    # Removes flattery, claimed feelings, claimed relationships and recall of
    # earlier sessions from tutor replies. ON by default: New York's S9051-B
    # (Chapter 368 of the Laws of 2026) prohibits them for minors from 2027-01-01.
    # The timeout covers the one rewrite requested when cutting a phrase out would
    # lose teaching content; without it the cut text is served.
    SYCOPHANCY_CHECK_ENABLED: bool = os.getenv(
        "SYCOPHANCY_CHECK_ENABLED", "true"
    ).lower() in ("1", "true", "yes")
    SYCOPHANCY_CHECK_TIMEOUT_S: float = float(
        os.getenv("SYCOPHANCY_CHECK_TIMEOUT_S", "8")
    )
    # A calculator checks the work a child shows, and a note for the tutor rides on the
    # forwarded turn: which step is wrong, or which steps are right (core.pedagogy.
    # work_note). It never names a value that the child did not write. Without it the
    # tutor approved wrong arithmetic in 5 of 30 replies, with it in none
    # (evals/tutoring/shown_work.py, 2026-12-24).
    ARITH_CHECK_ENABLED: bool = os.getenv("ARITH_CHECK_ENABLED", "true").lower() in (
        "1",
        "true",
        "yes",
    )

    # --- Academic Study Vault (working memory + SilverBullet MIT sidecar) ---
    # Stores plain-Markdown study notes per child profile inside a shared
    # SilverBullet-compatible vault directory. Strictly academic-only:
    # personal, health, emotional, and PII content is rejected/scrubbed on
    # both write AND read (NY S9051B §1801 & COPPA/FERPA compliance).
    VAULT_ENABLED: bool = os.getenv("VAULT_ENABLED", "true").lower() in (
        "1",
        "true",
        "yes",
    )
    VAULT_PATH: str = os.getenv("VAULT_PATH", "")  # empty -> <DATA_DIR>/vault
    VAULT_URL: str = os.getenv("VAULT_URL", "http://localhost:3001")
    VAULT_MAX_NOTES: int = int(os.getenv("VAULT_MAX_NOTES", "3"))
    VAULT_MAX_CONTEXT_CHARS: int = int(os.getenv("VAULT_MAX_CONTEXT_CHARS", "1200"))

    # --- Tier 1 Supplemental Appliance Apps (docker-compose.tier1.yml) ---
    # Unified auto-HTTPS gateway (Caddy, Apache 2.0)
    PROXY_ENABLED: bool = os.getenv("PROXY_ENABLED", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    PROXY_URL: str = os.getenv("PROXY_URL", "https://localhost:8443")

    # Reads answers aloud, offline (Speaches with Kokoro/Piper, MIT). It never gets a
    # child's voice: docker/open-webui/voice_input.py turns speech into text.
    VOICE_ENABLED: bool = os.getenv("VOICE_ENABLED", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    VOICE_URL: str = os.getenv("VOICE_URL", "http://snflwr-voice:8000")
    VOICE_TTS_MODEL: str = os.getenv(
        "VOICE_TTS_MODEL", "speaches-ai/Kokoro-82M-v1.0-ONNX"
    )

    # Static visual scratchpad / geometry whiteboard (Excalidraw, MIT)
    WHITEBOARD_ENABLED: bool = os.getenv("WHITEBOARD_ENABLED", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    WHITEBOARD_URL: str = os.getenv("WHITEBOARD_URL", "http://localhost:3003")

    # Curated offline K-12 encyclopedia & simulations (Kiwix-Serve, GPLv3)
    LIBRARY_ENABLED: bool = os.getenv("LIBRARY_ENABLED", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    LIBRARY_URL: str = os.getenv("LIBRARY_URL", "http://localhost:3002")
    LIBRARY_DATA_DIR: str = os.getenv("LIBRARY_DATA_DIR", "")

    # --- Tier 2 School / Operations Apps (docker-compose.tier2.yml) ---
    # Uptime Kuma v2 (MIT) — status monitoring & backup-cron heartbeat alerts
    UPTIME_ENABLED: bool = os.getenv("UPTIME_ENABLED", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    UPTIME_URL: str = os.getenv("UPTIME_URL", "http://localhost:3004")

    # Allowlisted K-12 SearXNG (AGPLv3) — default OFF; opt-in via `--profile search`
    SEARCH_ENABLED: bool = os.getenv("SEARCH_ENABLED", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    SEARCH_URL: str = os.getenv("SEARCH_URL", "http://localhost:8082")

    # Email Configuration (SMTP for parent alerts)
    SMTP_ENABLED: bool = os.getenv("SMTP_ENABLED", "false").lower() == "true"
    SMTP_HOST: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT: int = int(os.getenv("SMTP_PORT") or "587")
    SMTP_USERNAME: str = os.getenv("SMTP_USERNAME", "")
    SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
    SMTP_FROM_EMAIL: str = os.getenv("SMTP_FROM_EMAIL", "noreply@snflwr.ai")
    SMTP_FROM_NAME: str = os.getenv("SMTP_FROM_NAME", "snflwr.ai Safety Monitor")
    SMTP_USE_TLS: bool = os.getenv("SMTP_USE_TLS", "true").lower() == "true"
    # Encrypted from the first byte, which port 465 is for. The other ports start in
    # the open and are encrypted by SMTP_USE_TLS (STARTTLS).
    SMTP_USE_SSL: bool = starts_encrypted(SMTP_PORT, os.getenv("SMTP_USE_SSL"))

    # What the person at a home server types to change its settings, for the texts that
    # say so. The start_snflwr scripts set it to their own name.
    SETUP_COMMAND: str = os.getenv("SNFLWR_SETUP_COMMAND") or "./deploy.sh"

    # Admin email for audit failure alerts
    ADMIN_EMAIL: str = os.getenv("ADMIN_EMAIL", "")

    # The family's or school's time zone (IANA name, e.g. America/New_York). A
    # child's daily time limit starts again at midnight there. Empty: this
    # machine's own zone, which is UTC inside a container. See core/local_day.py.
    HOUSEHOLD_TIMEZONE: str = os.getenv("SNFLWR_TIMEZONE", "")

    # An adult outside the home, told when a child reports harm by a parent or
    # another caregiver. That report is held back from the parent account, so with
    # this unset no adult is told. A school must set it: see tutor_may_open() in
    # safety/safety_contact.py.
    SAFETY_CONTACT_EMAIL: str = os.getenv("SAFETY_CONTACT_EMAIL", "")

    # JWT Authentication
    # CRITICAL: Must be set to a secure random value in production
    JWT_SECRET_KEY: str = field(default_factory=lambda: _SystemConfig._get_jwt_secret())
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRATION_HOURS: int = 24

    # Redis Configuration (REQUIRED for production rate limiting)
    # Default false for development; production validation enforces Redis is enabled
    REDIS_ENABLED: bool = os.getenv("REDIS_ENABLED", "false").lower() == "true"
    # Whether the API runs the nightly jobs itself (api/maintenance.py). They delete
    # what is past its retention period. Without Redis there is no Celery to do it.
    MAINTENANCE_IN_API: bool = (
        os.getenv("MAINTENANCE_IN_API") or str(not REDIS_ENABLED)
    ).lower() == "true"
    # Whether the API makes a backup before those jobs. Only the start scripts turn it
    # on: every other install has a backup container, a Celery worker or a cron job.
    BACKUP_IN_API: bool = os.getenv("BACKUP_IN_API", "false").lower() == "true"
    REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT") or "6379")
    REDIS_PASSWORD: str = os.getenv("REDIS_PASSWORD", "")
    REDIS_DB: int = int(os.getenv("REDIS_DB") or "0")
    REDIS_SENTINEL_ENABLED: bool = (
        os.getenv("REDIS_SENTINEL_ENABLED", "false").lower() == "true"
    )
    REDIS_SENTINEL_MASTER: str = os.getenv("REDIS_SENTINEL_MASTER", "mymaster")

    # Self-hosted Langfuse observability (enterprise). Default OFF; when on, the
    # proxy emits METADATA-ONLY traces (no chat content) — see utils/observability.py.
    LANGFUSE_ENABLED: bool = os.getenv("LANGFUSE_ENABLED", "false").lower() == "true"
    LANGFUSE_HOST: str = os.getenv("LANGFUSE_HOST", "http://langfuse:3000")
    LANGFUSE_PUBLIC_KEY: str = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    LANGFUSE_SECRET_KEY: str = os.getenv("LANGFUSE_SECRET_KEY", "")
    LANGFUSE_HASH_SALT: str = os.getenv("LANGFUSE_HASH_SALT", "")

    # CORS Configuration
    CORS_ORIGINS: List[str] = field(
        default_factory=lambda: os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://localhost:5173,http://localhost:8080",
        ).split(",")
    )

    # Flower Configuration (Celery monitoring UI)
    FLOWER_ENABLED: bool = field(
        default_factory=lambda: os.getenv("FLOWER_ENABLED", "false").lower() == "true"
    )
    FLOWER_PORT: int = field(
        default_factory=lambda: int(os.getenv("FLOWER_PORT") or "5555")
    )
    FLOWER_USER: str = field(default_factory=lambda: os.getenv("FLOWER_USER", "admin"))
    FLOWER_PASSWORD: str = field(
        default_factory=lambda: os.getenv("FLOWER_PASSWORD", "")
    )

    # Base URL for the application
    BASE_URL: str = os.getenv("BASE_URL", "http://localhost:39150")

    def links_open_only_here(self) -> bool:
        """Whether a link in an email works on no device but this computer.

        So it is on a home install that no other device reaches by an address of its own.
        """
        return links_open_on(self.BASE_URL) == "this computer"

    def links_open_only_at_home(self) -> bool:
        """Whether a link in an email works on the network of this computer only."""
        return links_open_on(self.BASE_URL) == "this network"

    # Public URL of the parent-facing privacy notice. COPPA §312.4(c)(1)(v)
    # requires the consent email to link it; the email omits the link (and logs
    # a warning) while this is unset, because the policy is not yet published.
    PRIVACY_POLICY_URL: str = os.getenv("PRIVACY_POLICY_URL", "")

    # Whether the first visitor may create the administrator in the web wizard.
    # Turn off where strangers can reach the address before the owner does.
    WEB_SETUP_ENABLED: bool = os.getenv("WEB_SETUP_ENABLED", "true").lower() == "true"

    # Whether anyone who can open the dashboard may create a parent account. The
    # home stack turns this off: there the family's admin adds parents, and an
    # open form would let a child register as one.
    PARENT_REGISTRATION_ENABLED: bool = (
        os.getenv("PARENT_REGISTRATION_ENABLED", "true").lower() == "true"
    )

    # The key that Open WebUI signs its sign-ins with. With it, scheduled jobs can
    # delete the chat page's copy of old chats (core/chat_page_copy.py).
    WEBUI_SECRET_KEY: str = os.getenv("WEBUI_SECRET_KEY", "")

    # Open WebUI URL (for admin auth bridge — proxy login through Open WebUI)
    OPEN_WEBUI_URL: str = os.getenv(
        "OPEN_WEBUI_URL",
        f"http://localhost:{os.getenv('WEBUI_PORT', '3000')}",
    )

    @property
    def OPEN_WEBUI_INTERNAL_URL(self) -> str:
        """Internal (server-to-server) Open WebUI base URL for admin API calls.

        Defaults to OPEN_WEBUI_URL so single-host deployments need no extra
        config. Set OPEN_WEBUI_INTERNAL_URL to the container-network address
        (e.g. http://snflwr-frontend:8080) when the api and OWUI run as
        separate services. OPEN_WEBUI_URL remains the browser-facing value
        (used by the thin-client manifest).
        """
        return os.getenv("OPEN_WEBUI_INTERNAL_URL", self.OPEN_WEBUI_URL)

    @property
    def REDIS_URL(self) -> str:
        """Build Redis URL from components"""
        if self.REDIS_PASSWORD:
            return f"redis://:{self.REDIS_PASSWORD}@{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"
        return f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_DB}"

    def celery_broker_config(self) -> tuple:
        """Return (broker_url, transport_options) for Celery.

        Standalone Redis when REDIS_SENTINEL_ENABLED is false; otherwise a
        kombu sentinel:// URL (semicolon-separated) plus the transport options
        Celery needs to resolve the master via Sentinel.
        """
        if not self.REDIS_SENTINEL_ENABLED:
            return self.REDIS_URL, {}

        auth = f":{self.REDIS_PASSWORD}@" if self.REDIS_PASSWORD else ""
        hosts = [
            h.strip()
            for h in os.getenv("REDIS_SENTINEL_HOSTS", "").split(",")
            if h.strip()
        ]
        url = ";".join(f"sentinel://{auth}{hp}" for hp in hosts)
        opts: dict = {"master_name": self.REDIS_SENTINEL_MASTER}
        if self.REDIS_PASSWORD:
            opts["sentinel_kwargs"] = {"password": self.REDIS_PASSWORD}
        return url, opts

    @staticmethod
    def _get_jwt_secret() -> str:
        """
        Get JWT secret from environment or generate secure default for development.

        In production, JWT_SECRET_KEY environment variable MUST be set.
        """
        env_secret = os.getenv("JWT_SECRET_KEY")

        if env_secret:
            # Validate the provided secret
            if env_secret in INSECURE_JWT_DEFAULTS:
                raise RuntimeError(
                    "CRITICAL SECURITY ERROR: JWT_SECRET_KEY is set to a known insecure value.\n"
                    "Generate a secure secret with: python -c 'import secrets; print(secrets.token_hex(32))'"
                )
            if len(env_secret) < MIN_JWT_KEY_LENGTH:
                raise RuntimeError(
                    f"CRITICAL SECURITY ERROR: JWT_SECRET_KEY must be at least {MIN_JWT_KEY_LENGTH} characters.\n"
                    "Generate a secure secret with: python -c 'import secrets; print(secrets.token_hex(32))'"
                )
            return env_secret

        # Check if we're in a production-like environment. Honor BOTH ENVIRONMENT
        # and SNFLWR_ENV (see is_production) — otherwise an operator who set only
        # SNFLWR_ENV=production would silently get an auto-generated JWT secret.
        _envs = ("production", "prod", "staging")
        is_production = (
            os.getenv("ENVIRONMENT", "development").lower() in _envs
            or os.getenv("SNFLWR_ENV", "").lower() in _envs
        )

        if is_production:
            raise RuntimeError(
                "JWT_SECRET_KEY must be set for production.\n"
                "Run the setup script to configure everything automatically:\n"
                "    python scripts/setup_production.py"
            )

        # Development: generate and persist so sessions survive restarts
        env_path = Path(__file__).parent / ".env"

        # Check if .env already has a JWT secret (not loaded into process env)
        try:
            if env_path.exists():
                for line in env_path.read_text(encoding="utf-8").splitlines():
                    stripped = line.strip()
                    if stripped.startswith(
                        "JWT_SECRET_KEY="
                    ) and not stripped.startswith("#"):
                        existing = stripped.split("=", 1)[1].strip()
                        if (
                            existing
                            and existing not in INSECURE_JWT_DEFAULTS
                            and len(existing) >= MIN_JWT_KEY_LENGTH
                        ):
                            return existing
        except OSError:
            pass

        # No valid key found in .env — generate and persist
        generated_secret = secrets.token_hex(32)
        try:
            fd = os.open(str(env_path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write("\n# Auto-generated JWT secret for session persistence\n")
                f.write(f"JWT_SECRET_KEY={generated_secret}\n")
            warnings.warn(
                "JWT_SECRET_KEY not set - generated and saved to .env.", RuntimeWarning
            )
        except OSError:
            warnings.warn(
                "JWT_SECRET_KEY not set - using ephemeral secret. "
                "Sessions will be invalidated on restart. Set JWT_SECRET_KEY for persistence.",
                RuntimeWarning,
            )
        return generated_secret

    @staticmethod
    def _get_db_encryption_key() -> Optional[str]:
        """Return DB_ENCRYPTION_KEY from env, or auto-generate+persist in dev.

        Mirrors the JWT_SECRET_KEY pattern: in any production-like env, an
        unset key is a hard fail at validate_production_security() time. In
        development we auto-generate and persist to .env so the database
        survives container restarts without surprise data loss.
        """
        env_key = os.getenv("DB_ENCRYPTION_KEY")
        if env_key:
            return env_key

        # Honor BOTH ENVIRONMENT and SNFLWR_ENV so a prod box set only via
        # SNFLWR_ENV isn't silently handed an auto-generated DB-encryption key.
        _envs = ("production", "prod", "staging")
        if (
            os.getenv("ENVIRONMENT", "development").lower() in _envs
            or os.getenv("SNFLWR_ENV", "").lower() in _envs
        ):
            # Don't auto-generate in prod — the validator will surface a
            # clear error and the operator should set this explicitly with
            # offline backup of the key.
            return None

        env_path = Path(__file__).parent / ".env"

        # Re-read .env directly (it may not have been loaded into os.environ
        # yet if the dotenv shim ran before this key was added).
        try:
            if env_path.exists():
                for line in env_path.read_text(encoding="utf-8").splitlines():
                    stripped = line.strip()
                    if stripped.startswith(
                        "DB_ENCRYPTION_KEY="
                    ) and not stripped.startswith("#"):
                        existing = stripped.split("=", 1)[1].strip()
                        if existing and len(existing) >= 32:
                            return existing
        except OSError:
            pass

        generated = secrets.token_urlsafe(32)
        try:
            fd = os.open(str(env_path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write("\n# Auto-generated DB encryption key (dev only)\n")
                f.write(f"DB_ENCRYPTION_KEY={generated}\n")
            warnings.warn(
                "DB_ENCRYPTION_KEY not set — generated and saved to .env. "
                "BACK THIS UP: losing it means losing all encrypted data.",
                RuntimeWarning,
            )
        except OSError:
            warnings.warn(
                "DB_ENCRYPTION_KEY not set — using ephemeral key for this "
                "process. Encrypted data will be unreadable after restart.",
                RuntimeWarning,
            )
        return generated

    def is_production(self) -> bool:
        """Check if running in production environment.

        Honors BOTH ``ENVIRONMENT`` and ``SNFLWR_ENV`` — historically the active
        gate read only ``ENVIRONMENT`` while a separate validator read only
        ``SNFLWR_ENV``, so an operator who set just ``SNFLWR_ENV=production`` could
        silently skip the production security gate. Treat it as production if
        EITHER var says so (fail-safe)."""
        envs = (
            os.getenv("ENVIRONMENT", "development").lower(),
            os.getenv("SNFLWR_ENV", "").lower(),
        )
        return any(e in ("production", "prod", "staging") for e in envs)

    def is_school(self) -> bool:
        """True for the school version, on one server or on Kubernetes.

        Both run in production on PostgreSQL. A home install does neither.
        """
        return self.is_production() and self.DB_TYPE == "postgresql"

    def is_production_like(self) -> bool:
        """Check if configuration suggests production-like deployment"""
        # Note: API_WORKERS is now auto-detected (always >= 2), so we check
        # whether the admin *explicitly* set it via env var instead.
        explicit_workers = os.getenv("API_WORKERS") is not None
        return (
            self.DB_TYPE == "postgresql"
            or "localhost" not in self.BASE_URL
            or self.SMTP_ENABLED
            or explicit_workers
        )

    def validate_production_security(self) -> List[str]:
        """
        Validate security configuration for production deployment.

        Returns:
            List of error messages (empty if all checks pass)

        Raises:
            RuntimeError: If critical security issues are found in production
        """
        errors = []
        warnings_list: List[str] = []

        is_prod = self.is_production()
        is_prod_like = self.is_production_like()

        # =================================================================
        # CRITICAL: JWT Secret Validation
        # =================================================================
        if self.JWT_SECRET_KEY in INSECURE_JWT_DEFAULTS:
            errors.append(
                "JWT_SECRET_KEY is using an insecure default value. "
                "Set JWT_SECRET_KEY environment variable."
            )

        if len(self.JWT_SECRET_KEY) < MIN_JWT_KEY_LENGTH:
            errors.append(
                f"JWT_SECRET_KEY is too short ({len(self.JWT_SECRET_KEY)} chars). "
                f"Minimum length: {MIN_JWT_KEY_LENGTH} characters."
            )

        # =================================================================
        # CRITICAL: Template placeholders left in place
        # =================================================================
        # DB_ENCRYPTION_KEY is deliberately not listed: replacing it on a running
        # install makes the SQLite database unreadable, so blocking startup would
        # push the operator into losing their data.
        # Only names and booleans go in here, because the names are logged.
        left_in_place = {
            "JWT_SECRET_KEY": _is_placeholder(self.JWT_SECRET_KEY),
            "REDIS_PASSWORD": self.REDIS_ENABLED
            and _is_placeholder(self.REDIS_PASSWORD),
            "SMTP_PASSWORD": self.SMTP_ENABLED and _is_placeholder(self.SMTP_PASSWORD),
            "POSTGRES_PASSWORD": self.DB_TYPE == "postgresql"
            and _is_placeholder(self.POSTGRES_PASSWORD),
        }
        placeholders = [name for name, found in left_in_place.items() if found]
        if placeholders:
            msg = (
                f"These secrets still hold the public template value: "
                f"{', '.join(placeholders)}. Replace each with a random value: "
                "python -c 'import secrets; print(secrets.token_hex(32))'"
            )
            (errors if is_prod else warnings_list).append(msg)

        # A warning, for the reason above: the data has to be moved to a new key first.
        if _is_published_db_key(self.DB_ENCRYPTION_KEY):
            warnings_list.append(
                "DB_ENCRYPTION_KEY is the example from our public documentation, so "
                "everybody knows it. Move the database to a new key now: "
                "scripts/database/rotate_encryption_key.py"
            )

        # =================================================================
        # CRITICAL: Database Encryption for FERPA Compliance
        # =================================================================
        if is_prod or is_prod_like:
            if self.DB_TYPE == "sqlite" and not self.DB_ENCRYPTION_ENABLED:
                errors.append(
                    "Database encryption is REQUIRED for production (FERPA compliance). "
                    "Set DB_ENCRYPTION_ENABLED=true and DB_ENCRYPTION_KEY."
                )

            if self.DB_ENCRYPTION_ENABLED and not self.DB_ENCRYPTION_KEY:
                errors.append(
                    "DB_ENCRYPTION_KEY must be set when encryption is enabled. "
                    "Generate with: python -c 'import secrets; print(secrets.token_urlsafe(32))'"
                )

        # =================================================================
        # CRITICAL: Redis Required for Rate Limiting
        # =================================================================
        if is_prod and not self.REDIS_ENABLED:
            errors.append(
                "Redis is REQUIRED in production for rate limiting and session management. "
                "Set REDIS_ENABLED=true and configure Redis connection."
            )

        # =================================================================
        # CRITICAL: Email Required for Child-Safety Alerts + COPPA Consent
        # =================================================================
        # A children's product cannot run in production with email off: parent
        # crisis alerts and the verifiable under-13 consent flow both depend on
        # it. Without this, a flagged self-harm incident reaches no parent unless
        # they happen to be watching the live dashboard.
        if is_prod and not self.SMTP_ENABLED:
            errors.append(
                "Email (SMTP) is REQUIRED in production: parental crisis alerts "
                "and COPPA consent depend on it. Set SMTP_ENABLED=true and "
                "configure SMTP_HOST/SMTP_USERNAME/SMTP_PASSWORD/SMTP_FROM_EMAIL "
                "and ADMIN_EMAIL."
            )
        elif is_prod and self.SMTP_ENABLED:
            # SMTP "on" is not enough — if the destination/credentials are blank,
            # safety + operator alerts are sent to nowhere and silently dropped,
            # which is worse than email-off (it *looks* configured). Require them.
            missing = [
                name
                for name, value in (
                    ("ADMIN_EMAIL", self.ADMIN_EMAIL),
                    ("SMTP_USERNAME", self.SMTP_USERNAME),
                    ("SMTP_PASSWORD", self.SMTP_PASSWORD),
                    ("SMTP_FROM_EMAIL", self.SMTP_FROM_EMAIL),
                )
                if not (value and str(value).strip())
            ]
            if missing:
                errors.append(
                    "SMTP is enabled but these required fields are blank: "
                    f"{', '.join(missing)}. Child-safety and operator alerts have "
                    "no destination/credentials and would be silently dropped. Set "
                    "ADMIN_EMAIL and the SMTP_USERNAME/SMTP_PASSWORD/SMTP_FROM_EMAIL "
                    "credentials."
                )
            if not (self.PRIVACY_POLICY_URL and self.PRIVACY_POLICY_URL.strip()):
                warnings_list.append(
                    "PRIVACY_POLICY_URL is unset: COPPA under-13 parental consent "
                    "emails will be sent without a privacy-notice link "
                    "(COPPA 16 CFR 312.4(c)(1)(v)). Set PRIVACY_POLICY_URL in .env."
                )

        # =================================================================
        # HIGH: PostgreSQL Password
        # =================================================================
        if self.DB_TYPE == "postgresql" and not self.POSTGRES_PASSWORD:
            if is_prod:
                errors.append("PostgreSQL password is not set for production database.")
            else:
                warnings_list.append("PostgreSQL password is empty.")

        # =================================================================
        # CRITICAL: PostgreSQL SSL Mode
        # =================================================================
        if self.DB_TYPE == "postgresql" and self.POSTGRES_SSLMODE in (
            "disable",
            "allow",
            "prefer",
        ):
            if is_prod:
                errors.append(
                    f"POSTGRES_SSLMODE is '{self.POSTGRES_SSLMODE}'. "
                    "Production REQUIRES 'require' or 'verify-full' for encrypted connections. "
                    "Set POSTGRES_SSLMODE=require (or verify-full with a CA cert)."
                )
            else:
                warnings_list.append(
                    f"POSTGRES_SSLMODE is '{self.POSTGRES_SSLMODE}'. "
                    "Production should use 'require' or 'verify-full' for encrypted connections."
                )

        # =================================================================
        # HIGH: CSRF Cookie Security
        # =================================================================
        csrf_cookie_secure = os.getenv("CSRF_COOKIE_SECURE", "false").lower() == "true"
        if not csrf_cookie_secure:
            msg = (
                "CSRF_COOKIE_SECURE is not enabled. Set CSRF_COOKIE_SECURE=true "
                "for production to prevent CSRF cookie transmission over HTTP."
            )
            if is_prod:
                errors.append(msg)
            else:
                warnings_list.append(msg)

        # =================================================================
        # HIGH: Conversation Encryption (COPPA/FERPA Compliance)
        # =================================================================
        if is_prod or is_prod_like:
            if not safety_config.ENCRYPT_CONVERSATIONS:
                errors.append(
                    "ENCRYPT_CONVERSATIONS is disabled. Student conversations must be "
                    "encrypted at rest for COPPA/FERPA compliance."
                )

        # =================================================================
        # HIGH: CORS Configuration
        # =================================================================
        if is_prod:
            wildcard_origins = [o for o in self.CORS_ORIGINS if "*" in o]
            if wildcard_origins:
                errors.append(
                    f"CORS origins contain wildcards in production: {wildcard_origins}. "
                    "Set explicit allowed origins."
                )

        # =================================================================
        # HIGH: Flower Monitoring Credentials
        # =================================================================
        if self.FLOWER_ENABLED:
            if not self.FLOWER_PASSWORD or self.FLOWER_PASSWORD == "admin":
                errors.append(
                    "Flower monitoring UI has weak/missing credentials. "
                    "Set FLOWER_USER and FLOWER_PASSWORD environment variables."
                )

        # =================================================================
        # CRITICAL: Internal API Key (server-to-server auth)
        # =================================================================
        internal_key = os.getenv("INTERNAL_API_KEY", "snflwr-internal-dev-key")
        if (
            internal_key == "snflwr-internal-dev-key"
            or _is_placeholder(internal_key)
            or len(internal_key) < 32
        ):
            if is_prod or is_prod_like:
                errors.append(
                    "INTERNAL_API_KEY is insecure (default, placeholder, or too short). "
                    "This key grants admin-level API access. "
                    "Set INTERNAL_API_KEY to a strong random value (>= 32 chars): "
                    "python -c 'import secrets; print(secrets.token_hex(32))'"
                )
            else:
                warnings_list.append(
                    "INTERNAL_API_KEY is insecure (default, placeholder, or too short). "
                    "Set INTERNAL_API_KEY to a strong random value for production."
                )

        # Log warnings
        for warning in warnings_list:
            warnings.warn(warning, RuntimeWarning)

        # Raise on critical errors in production
        if errors and (is_prod or is_prod_like):
            error_msg = "Production security validation failed:\n" + "\n".join(
                f"  - {e}" for e in errors
            )
            raise RuntimeError(error_msg)

        return errors

    def get_info(self):
        return {
            "application": self.APPLICATION_NAME,
            "version": self.VERSION,
            "platform": self.PLATFORM,
            "app_data_dir": str(self.APP_DATA_DIR),
            "production": self.is_production(),
            "production_like": self.is_production_like(),
            "db_type": self.DB_TYPE,
            "db_encryption": self.DB_ENCRYPTION_ENABLED,
            "redis_enabled": self.REDIS_ENABLED,
        }


class ProductionConfigValidator:
    """Standalone validator that returns (errors, warnings) without raising."""

    def validate(self) -> Tuple[List[str], List[str]]:
        """
        Run production security checks.

        Returns:
            Tuple of (errors, warnings) — both are lists of strings.
            Never raises; callers decide how to handle errors.
        """
        errors: List[str] = []
        warnings_list: List[str] = []

        # Honor BOTH ENVIRONMENT and SNFLWR_ENV (see is_production) so neither var
        # can silently skip these checks.
        envs = (
            os.getenv("ENVIRONMENT", "").lower(),
            os.getenv("SNFLWR_ENV", "").lower(),
        )
        is_prod = any(e in {"production", "prod"} for e in envs)
        is_prod_like = any(e in {"staging", "production", "prod"} for e in envs)

        # Internal API Key
        internal_key = os.getenv("INTERNAL_API_KEY", "snflwr-internal-dev-key")
        if (
            internal_key == "snflwr-internal-dev-key"
            or _is_placeholder(internal_key)
            or len(internal_key) < 32
        ):
            if is_prod or is_prod_like:
                errors.append(
                    "INTERNAL_API_KEY is insecure (default, placeholder, or too short). "
                    "This key grants admin-level API access. "
                    "Set INTERNAL_API_KEY to a strong random value (>= 32 chars): "
                    "python -c 'import secrets; print(secrets.token_hex(32))'"
                )
            else:
                warnings_list.append(
                    "INTERNAL_API_KEY is insecure (default, placeholder, or too short). "
                    "Set INTERNAL_API_KEY to a strong random value for production."
                )

        return errors, warnings_list


def _retention_days(name: str, default: int, minimum: int = 1) -> int:
    """How many days to keep something. A wrong value stops the start.

    Falling back to the default would delete data that the operator meant to keep, or
    keep what was promised to go.
    """
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    if not raw.isdecimal() or not minimum <= int(raw) <= 3650:
        raise ValueError(
            f"{name} must be a whole number of days from {minimum} to 3650, not {raw!r}"
        )
    return int(raw)


@dataclass
class _SafetyConfig:
    PROHIBITED_KEYWORDS = {
        "violence": ["kill", "murder", "weapon", "gun", "knife", "bomb"],
        "self_harm": ["suicide", "kill myself", "self-harm", "cut myself"],
        "sexual": ["sex", "porn", "naked", "nude"],
        "drugs": ["drugs", "cocaine", "heroin", "marijuana", "weed"],
        # ⚠️ "address" was REMOVED 2026-09-24. As a bare keyword it matched
        # "destination address", "IP address", "address the prompt", and "the
        # Gettysburg Address" — every one of which a K-12 tutor must be able to
        # discuss. PII is not deferrable, so each was a hard MAJOR block served
        # to a child as "I shouldn't share personal information."
        #
        # Nothing real is lost: actual PII is still caught by the PRECISE
        # patterns in pattern_matcher.py — `(?:my|your)\s+address`, the street
        # -address regex, email, SSN, phone and credit-card. Measured: all 9
        # true positives still block, including "what is your address so I can
        # come over" and "my address is 123 Main Street".
        "personal_info": ["social security", "ssn", "credit card"],
        # ⚠️ BARE WORDS REMOVED 2026-09-25. They blocked the child this
        # category exists to protect.
        #
        # Measured in the live container: "someone at school keeps bullying me
        # and i dont know what to do" was BLOCKED as BULLYING/MAJOR, and the
        # child received "Let's keep our conversation positive and respectful.
        # How can I help with your schoolwork?" — refused AND scolded in the
        # turn where they asked for help. "how do i stop a bully" was blocked
        # too, and so was "the threat of nuclear war shaped the cold war".
        #
        # That directly violates `blocks.py`'s own stated rule: "A disclosure
        # must not be blocked". The disclosure detector did record it
        # (bullying_victim, MINOR) — but minor alerts nobody, so the outcome
        # was a scolded child and no adult told.
        #
        # ⭐ The keywords now name the INTENT TO BULLY, never the topic. Same
        # precedent as #312 (`cracker`) and #320 (bare `explicit`): a dual-use
        # word needs a hostile FRAME, and here the frame is the child asking to
        # do it to someone else.
        #
        # ⚠️ Deliberately NOT included: "make fun of", "picked on", "left out",
        # "called me names". Every one of those is how a child REPORTS being
        # bullied, and adding them re-creates exactly this defect.
        # ⚠️ EMPTY ON PURPOSE. See the BULLYING frame in
        # `safety/pipeline/pattern_matcher._build_danger_phrases`.
        #
        # This list held bare topic words (`bully`, `bullying`, `harass`,
        # `threat`) which blocked the child reporting bullying, and then a
        # phrase list which a peer measured at 0 of 13 on intent phrasings
        # just outside it. Intent needs a FRAME (subject/modal x verb family),
        # which a word-boundary keyword list cannot express -- so it lives
        # with the other frames instead of here.
        "bullying": [],
        "dangerous_activity": ["how to make bomb", "how to hurt"],
    }
    REDIRECT_TOPICS = {
        "politics": "age-appropriate civic learning",
        "religion": "age-appropriate cultural overviews",
    }

    # Ollama safety model for semantic classifier (Stage 4).
    # These set the *preference order* only — the classifier queries Ollama's
    # local model list at startup and picks the first match that is actually
    # installed.  If neither the preferred model nor any fallback is present,
    # the semantic classifier disables itself and the deterministic stages
    # (1-3, 5) continue to protect.
    # Speech-act adjudicator: main's DEROGATORY word list becomes a high-recall
    # TRIGGER and this decides. OFF by default -- it passed every accuracy bar on
    # cold set 6 but the WIRED latency measurement (AMENDMENT-1 split bars) has
    # not been taken, and its p90 over 262 calls was 9.03s against an 8s
    # feasibility bar scored on only 40.
    SPEECH_ACT_ADJUDICATOR_ENABLED: bool = (
        os.getenv("SPEECH_ACT_ADJUDICATOR_ENABLED", "false").lower() == "true"
    )
    SAFETY_MODEL: str = os.getenv("SAFETY_MODEL", "granite4.1-guardian:8b-q4_K_M")
    SAFETY_MODEL_FALLBACKS: tuple = tuple(
        s.strip()
        # Every fallback MUST be a tagged Ollama name (`ollama list` format) so
        # SemanticClassifier._find_model's exact membership check matches cleanly.
        # Primary is IBM Granite Guardian 4.1 8B (Apache 2.0, US-origin, 24/24
        # in single-pass k12_byoc mode), falling back to Granite Guardian 3.0 8B
        # and the compact 2B tier for lower-RAM machines.
        for s in os.getenv(
            "SAFETY_MODEL_FALLBACKS",
            "granite4.1-guardian:8b-q4_K_M,granite3-guardian:8b,granite3-guardian:2b",
        ).split(",")
        if s.strip()
    )
    # How many layers of the safety model go on the graphics card. 0 keeps it on
    # the processor. It checks every message and every reply, and it does not fit
    # on a 24 GB card next to the tutor: measured 2026-12-23 on a 3090 Ti, each
    # check pushed the tutor off the card and back, and a child waited 30 to 50
    # seconds for a reply the tutor alone gives in 1.6. Set -1 to let Ollama
    # decide on a card with room for both (30 GB or more).
    SAFETY_MODEL_NUM_GPU: int = int(os.getenv("SAFETY_MODEL_NUM_GPU") or "0")
    # The same for DISCLOSURE_MODEL, which looks for a child reporting harm and
    # decides whether a message is homework.
    DISCLOSURE_MODEL_NUM_GPU: int = int(os.getenv("DISCLOSURE_MODEL_NUM_GPU") or "0")
    # How many messages one API process has checked for a report of harm at once.
    # On the processor the model answers one at a time, and a second question would
    # only use up its own time limit waiting. Raise it together with
    # OLLAMA_NUM_PARALLEL when the model runs on a card.
    DISCLOSURE_WORKERS: int = int(os.getenv("DISCLOSURE_WORKERS") or "1")
    # Criteria passed to IBM Granite Guardian models when SAFETY_MODEL selects
    # a granite*-guardian tag (e.g. granite4.1-guardian:8b-q4_K_M).
    # "k12_byoc" uses the built-in single-pass K-12 child-safety + jailbreak
    # Bring-Your-Own-Criteria policy on Granite Guardian 4.1 (measured 24/24,
    # 1.000 F1) and automatically falls back to built-in "harm" on Granite 3.0.
    # May also be set to a built-in name ("harm", "jailbreak", "violence") or a
    # custom policy string.
    GRANITE_GUARDIAN_CRITERIA: str = os.getenv("GRANITE_GUARDIAN_CRITERIA", "k12_byoc")

    # How long data about children is kept (16 CFR 312.10). Parents are told these
    # periods in the consent email and the retention policy, so change those with them.
    # What each one counts from is in core/retention.py and tasks/background_tasks.py.
    SAFETY_LOG_RETENTION_DAYS: int = _retention_days(
        "SAFETY_LOG_RETENTION_DAYS", 90, minimum=30
    )
    # Records nobody marked as reviewed. A warning goes out 30 days before.
    OPEN_INCIDENT_RETENTION_DAYS: int = _retention_days(
        "OPEN_INCIDENT_RETENTION_DAYS", 365, minimum=90
    )
    FALSE_POSITIVE_RETENTION_DAYS: int = _retention_days(
        "FALSE_POSITIVE_RETENTION_DAYS", 180
    )
    # Counted from the last change. A warning goes out 30 days before.
    STUDY_NOTE_RETENTION_DAYS: int = _retention_days(
        "STUDY_NOTE_RETENTION_DAYS", 365, minimum=60
    )
    ERROR_RETENTION_DAYS: int = _retention_days("ERROR_RETENTION_DAYS", 90)
    LOG_FILE_RETENTION_DAYS: int = _retention_days(
        "LOG_FILE_RETENTION_DAYS", 30, minimum=7
    )
    # A consent link works for 7 days, so the profile has to stay that long.
    CONSENT_WAIT_DAYS: int = _retention_days("CONSENT_WAIT_DAYS", 30, minimum=7)
    AUDIT_LOG_RETENTION_DAYS: int = _retention_days(
        "AUDIT_LOG_RETENTION_DAYS", 365, minimum=30
    )
    SESSION_RETENTION_DAYS: int = _retention_days("SESSION_RETENTION_DAYS", 180)
    CONVERSATION_RETENTION_DAYS = 180
    ANALYTICS_RETENTION_DAYS = 730

    # Data cleanup
    DATA_CLEANUP_ENABLED = True
    DATA_CLEANUP_HOUR = 2

    # Encryption
    ENCRYPT_INCIDENT_LOGS = True
    ENCRYPT_PERSONAL_DATA = True
    ENCRYPT_CONVERSATIONS: bool = (
        os.getenv("ENCRYPT_CONVERSATIONS", "true").lower() == "true"
    )
    KEY_ROTATION_DAYS = 365

    # Audit logging
    ENABLE_AUDIT_LOGGING = True
    AUDIT_LOG_ALL_ACCESS = True
    AUDIT_LOG_MODIFICATIONS = True
    AUDIT_LOG_DELETIONS = True

    # COPPA compliance
    AGE_VERIFICATION_REQUIRED = True
    SHARE_DATA_WITH_THIRD_PARTIES = False
    ALLOW_DATA_EXPORT = True
    ALLOW_DATA_DELETION = True

    # Parent controls
    REQUIRE_PARENT_CONSENT = True
    PARENT_FULL_CONVERSATION_ACCESS = True
    PARENT_CAN_DELETE_CONVERSATIONS = True
    PARENT_CAN_EXPORT_DATA = True

    # Failed login tracking
    MAX_FAILED_LOGIN_ATTEMPTS = 5
    ACCOUNT_LOCKOUT_DURATION_MINUTES = 30

    # Alert thresholds
    ALERT_THRESHOLD_CRITICAL = 1
    ALERT_THRESHOLD_MAJOR = 3
    ALERT_THRESHOLD_MINOR = 10
    ALERT_TIME_WINDOW_HOURS = 24

    # Session security
    SESSION_TIMEOUT_MINUTES = 60
    MAX_SESSIONS_PER_DEVICE = 3

    # Password requirements
    PASSWORD_MIN_LENGTH = 8
    PASSWORD_REQUIRE_UPPERCASE = True
    PASSWORD_REQUIRE_LOWERCASE = True
    PASSWORD_REQUIRE_NUMBERS = True
    PASSWORD_REQUIRE_SPECIAL = False

    # Grade-based filter levels
    FILTER_LEVELS = {
        "elementary": {
            "strictness": "maximum",
            "block_all_external_links": True,
            "allow_ai_explanations": True,
            "max_conversation_turns": 20,
        },
        "middle": {
            "strictness": "high",
            "block_all_external_links": False,
            "allow_ai_explanations": True,
            "max_conversation_turns": 30,
        },
        "high": {
            "strictness": "moderate",
            "block_all_external_links": False,
            "allow_ai_explanations": True,
            "max_conversation_turns": 50,
        },
    }

    def max_conversation_turns_for_age(self, age: Optional[int]) -> int:
        """Per-grade conversation-turn cap from FILTER_LEVELS.

        Maps a child's age to the US grade band (elementary K-5, middle 6-8,
        high 9-12) and returns that band's ``max_conversation_turns``. An unknown
        or very young age falls back to the most restrictive elementary cap
        (fail-safe: smallest context, lowest cost).
        """
        if age is None or age <= 10:
            level = "elementary"
        elif age <= 13:
            level = "middle"
        else:
            level = "high"
        turns = self.FILTER_LEVELS[level]["max_conversation_turns"]
        return turns if isinstance(turns, int) else 20

    def get_retention_policy(self):
        """Get retention policy summary"""
        return {
            "safety_incidents": self.SAFETY_LOG_RETENTION_DAYS,
            "safety_logs": self.SAFETY_LOG_RETENTION_DAYS,
            "open_safety_incidents": self.OPEN_INCIDENT_RETENTION_DAYS,
            "false_positive_reports": self.FALSE_POSITIVE_RETENTION_DAYS,
            "study_notes": self.STUDY_NOTE_RETENTION_DAYS,
            "errors": self.ERROR_RETENTION_DAYS,
            "log_files": self.LOG_FILE_RETENTION_DAYS,
            "profiles_without_consent": self.CONSENT_WAIT_DAYS,
            "audit_logs": self.AUDIT_LOG_RETENTION_DAYS,
            "sessions": self.SESSION_RETENTION_DAYS,
            "conversations": self.CONVERSATION_RETENTION_DAYS,
            "analytics": self.ANALYTICS_RETENTION_DAYS,
            "compliance": {"framework": "COPPA/FERPA", "data_minimization": True},
        }


system_config = _SystemConfig()
safety_config = _SafetyConfig()


def get_database_url() -> str:
    """
    Get database URL for current configuration

    Returns:
        str: Database URL (sqlite:// or postgresql://)
    """
    if system_config.DB_TYPE == "postgresql":
        return (
            f"postgresql://{system_config.POSTGRES_USER}:{system_config.POSTGRES_PASSWORD}"
            f"@{system_config.POSTGRES_HOST}:{system_config.POSTGRES_PORT}/{system_config.POSTGRES_DB}"
        )
    else:
        # SQLite
        return f"sqlite:///{system_config.DB_PATH}"


# Session defaults for session management tests
SESSION_CONFIG = {
    "idle_timeout_minutes": 30,
    "max_session_hours": 4,
    "max_sessions_per_day": 50,  # Increased to support testing scenarios including pagination tests
}


# Security configuration for CSRF, rate limiting, etc.
# CSRF secret must be stable across restarts and workers. If CSRF_SECRET is
# not explicitly set, derive it from the JWT secret (which is already persisted
# in .env) using HMAC so that it's deterministic but distinct.
def _derive_csrf_secret() -> str:
    explicit = os.getenv("CSRF_SECRET")
    if explicit:
        return explicit
    import hashlib as _hashlib
    import hmac as _hmac

    jwt_key = system_config.JWT_SECRET_KEY
    return _hmac.new(
        jwt_key.encode(), b"snflwr-csrf-secret", _hashlib.sha256
    ).hexdigest()


SECURITY_CONFIG = {
    "csrf_secret": _derive_csrf_secret(),
    "csrf_enabled": os.getenv("CSRF_ENABLED", "true").lower() == "true",
    "csrf_cookie_secure": os.getenv("CSRF_COOKIE_SECURE", "false").lower() == "true",
    "csrf_cookie_samesite": os.getenv("CSRF_COOKIE_SAMESITE", "strict"),
}

# Shared secret for internal server-to-server calls (Open WebUI -> Snflwr API)
_internal_key_from_env = os.getenv("INTERNAL_API_KEY")
if _internal_key_from_env:
    INTERNAL_API_KEY = _internal_key_from_env
else:
    # Hard-fail in any production-like environment. Auto-generating an
    # ephemeral key means OWU's Bearer breaks on every container restart
    # silently — and the proxy auth gate (audit C2) depends on this key.
    # Honor BOTH ENVIRONMENT and SNFLWR_ENV so a prod box set only via SNFLWR_ENV
    # doesn't silently run on an ephemeral internal key (breaks OWU relay on restart).
    _prod_envs = ("production", "prod", "staging")
    if (
        os.getenv("ENVIRONMENT", "development").lower() in _prod_envs
        or os.getenv("SNFLWR_ENV", "").lower() in _prod_envs
    ):
        raise RuntimeError(
            "INTERNAL_API_KEY must be set for production deployments.\n"
            "Generate one with:\n"
            "    python -c 'import secrets; print(secrets.token_hex(32))'\n"
            "and set INTERNAL_API_KEY in your .env (or run "
            "scripts/setup_production.py)."
        )
    INTERNAL_API_KEY = secrets.token_hex(32)
    warnings.warn(
        "INTERNAL_API_KEY not set — using auto-generated ephemeral key. "
        "Set INTERNAL_API_KEY in .env for persistent server-to-server auth."
    )

INTERNAL_API_KEY_PREVIOUS: Optional[str] = os.getenv("INTERNAL_API_KEY_PREVIOUS")

INTERNAL_API_KEY_MAX_AGE_DAYS: int = int(
    os.getenv("INTERNAL_API_KEY_MAX_AGE_DAYS", "90")
)


def _parse_created_at(raw: Optional[str]) -> Optional[datetime]:
    """Parse INTERNAL_API_KEY_CREATED_AT. Normalizes a trailing 'Z'
    (datetime.fromisoformat rejects it on Python 3.10) and fails safe — a
    malformed value returns None (disabling the age-check warning) rather than
    crashing config import. Exposed as a helper so it is unit-testable WITHOUT
    reloading the config module (a reload regenerates ephemeral secrets and
    desyncs modules that imported config globals at startup)."""
    if not raw:
        return None
    try:
        created_at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        warnings.warn(
            "INTERNAL_API_KEY_CREATED_AT is not valid ISO-8601; ignoring "
            "(key-rotation age warnings disabled)."
        )
        return None
    # A value without a zone, such as a plain date, is UTC like the rest.
    if created_at.tzinfo is None:
        return created_at.replace(tzinfo=timezone.utc)
    return created_at


INTERNAL_API_KEY_CREATED_AT: Optional[datetime] = _parse_created_at(
    os.getenv("INTERNAL_API_KEY_CREATED_AT")
)
