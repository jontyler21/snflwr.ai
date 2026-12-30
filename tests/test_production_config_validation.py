"""
Tests for production security configuration validation.

Verifies that validate_production_security() correctly blocks unsafe
configurations in production and production-like environments. These
checks are the last line of defense before enterprise deployment.
"""

import os
import pytest
from unittest.mock import patch, MagicMock
from dataclasses import dataclass

from config import _SystemConfig, INSECURE_JWT_DEFAULTS, MIN_JWT_KEY_LENGTH

# A valid long JWT secret for tests that need config to pass JWT checks
_VALID_JWT = "a" * 64


def _make_config(**overrides):
    """Build a _SystemConfig with sane test defaults, then apply overrides."""
    # We patch _get_jwt_secret to avoid filesystem side effects
    with patch.object(_SystemConfig, "_get_jwt_secret", return_value=_VALID_JWT):
        cfg = _SystemConfig()
    # Apply overrides directly
    for k, v in overrides.items():
        object.__setattr__(cfg, k, v)
    return cfg


# =========================================================================
# JWT Secret Validation
# =========================================================================


class TestJWTSecretValidation:

    @pytest.mark.parametrize("bad_secret", list(INSECURE_JWT_DEFAULTS - {""}))
    def test_insecure_jwt_default_flagged(self, bad_secret):
        """Every known insecure JWT default must produce an error."""
        cfg = _make_config(JWT_SECRET_KEY=bad_secret)
        errors = cfg.validate_production_security()
        assert any(
            "insecure default" in e.lower() or "JWT_SECRET_KEY" in e for e in errors
        )

    def test_short_jwt_secret_flagged(self):
        """JWT secrets shorter than MIN_JWT_KEY_LENGTH must be rejected."""
        cfg = _make_config(JWT_SECRET_KEY="short")
        errors = cfg.validate_production_security()
        assert any("too short" in e for e in errors)

    def test_valid_jwt_secret_passes(self):
        """A long, non-default JWT secret should not produce JWT errors."""
        cfg = _make_config(JWT_SECRET_KEY=_VALID_JWT)
        errors = cfg.validate_production_security()
        jwt_errors = [e for e in errors if "JWT_SECRET_KEY" in e]
        assert not jwt_errors


# =========================================================================
# Database Encryption (FERPA)
# =========================================================================


class TestDatabaseEncryptionValidation:

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_sqlite_without_encryption_blocked(self):
        """Production + SQLite + no encryption = FERPA violation → error."""
        cfg = _make_config(
            DB_TYPE="sqlite",
            DB_ENCRYPTION_ENABLED=False,
            REDIS_ENABLED=True,
        )
        with pytest.raises(RuntimeError, match="security validation failed"):
            cfg.validate_production_security()

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_without_smtp_blocked(self):
        """Production with email OFF must fail — parental crisis alerts and COPPA
        consent both depend on it (a children's product can't run blind)."""
        cfg = _make_config(
            DB_TYPE="sqlite",
            DB_ENCRYPTION_ENABLED=True,
            DB_ENCRYPTION_KEY="x" * 40,
            REDIS_ENABLED=True,
            SMTP_ENABLED=False,
        )
        with pytest.raises(RuntimeError, match="SMTP"):
            cfg.validate_production_security()

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_smtp_enabled_without_admin_email_blocked(self):
        """SMTP ON but ADMIN_EMAIL/credentials missing must fail — otherwise
        operator and child-safety alerts are sent to nowhere (silently dropped),
        which is worse than email-off because it looks configured."""
        cfg = _make_config(
            DB_TYPE="sqlite",
            DB_ENCRYPTION_ENABLED=True,
            DB_ENCRYPTION_KEY="x" * 40,
            REDIS_ENABLED=True,
            SMTP_ENABLED=True,
            ADMIN_EMAIL="",
            SMTP_USERNAME="",
            SMTP_PASSWORD="",
            SMTP_FROM_EMAIL="",
        )
        with pytest.raises(RuntimeError, match="ADMIN_EMAIL"):
            cfg.validate_production_security()

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_smtp_fully_configured_passes(self):
        """SMTP ON with ADMIN_EMAIL + credentials must not trip the email gate.
        (Other prod checks may still fail and raise — we only assert the new
        SMTP-fields-blank gate does not fire.)"""
        cfg = _make_config(
            DB_TYPE="sqlite",
            DB_ENCRYPTION_ENABLED=True,
            DB_ENCRYPTION_KEY="x" * 40,
            REDIS_ENABLED=True,
            SMTP_ENABLED=True,
            ADMIN_EMAIL="ops@example.com",
            SMTP_USERNAME="mailer",
            SMTP_PASSWORD="secret",
            SMTP_FROM_EMAIL="noreply@example.com",
        )
        try:
            errors = cfg.validate_production_security()
        except RuntimeError as exc:  # raised if some unrelated prod check fails
            errors = [str(exc)]
        assert not [e for e in errors if "required fields are blank" in e]

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_encryption_without_key_blocked(self):
        """Encryption enabled but no key = error."""
        cfg = _make_config(
            DB_TYPE="sqlite",
            DB_ENCRYPTION_ENABLED=True,
            DB_ENCRYPTION_KEY=None,
            REDIS_ENABLED=True,
        )
        with pytest.raises(RuntimeError, match="security validation failed"):
            cfg.validate_production_security()

    @patch.dict(os.environ, {"ENVIRONMENT": "development"})
    def test_dev_mode_allows_unencrypted_sqlite(self):
        """Development mode should not require encryption."""
        cfg = _make_config(
            DB_TYPE="sqlite",
            DB_ENCRYPTION_ENABLED=False,
        )
        errors = cfg.validate_production_security()
        enc_errors = [e for e in errors if "encryption" in e.lower() and "FERPA" in e]
        assert not enc_errors


# =========================================================================
# Redis Required in Production
# =========================================================================


class TestRedisRequirement:

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_without_redis_blocked(self):
        """Production without Redis = error (rate limiting needs it)."""
        cfg = _make_config(
            DB_TYPE="postgresql",
            DB_ENCRYPTION_ENABLED=False,
            REDIS_ENABLED=False,
        )
        with pytest.raises(RuntimeError, match="security validation failed"):
            cfg.validate_production_security()

    @patch.dict(os.environ, {"ENVIRONMENT": "development"})
    def test_dev_mode_allows_no_redis(self):
        """Development mode should not require Redis."""
        cfg = _make_config(REDIS_ENABLED=False)
        errors = cfg.validate_production_security()
        redis_errors = [e for e in errors if "redis" in e.lower()]
        assert not redis_errors


# =========================================================================
# PostgreSQL SSL Mode
# =========================================================================


class TestPostgresSSLValidation:

    @pytest.mark.parametrize("weak_mode", ["disable", "allow", "prefer"])
    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_weak_ssl_blocked(self, weak_mode):
        """Production PostgreSQL with weak SSL mode = error."""
        cfg = _make_config(
            DB_TYPE="postgresql",
            POSTGRES_SSLMODE=weak_mode,
            POSTGRES_PASSWORD="strongpassword",
            DB_ENCRYPTION_ENABLED=False,
            REDIS_ENABLED=True,
        )
        with pytest.raises(RuntimeError, match="security validation failed"):
            cfg.validate_production_security()

    @pytest.mark.parametrize("strong_mode", ["require", "verify-full"])
    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_strong_ssl_passes(self, strong_mode):
        """Production PostgreSQL with strong SSL mode should not flag SSL errors."""
        cfg = _make_config(
            DB_TYPE="postgresql",
            POSTGRES_SSLMODE=strong_mode,
            POSTGRES_PASSWORD="strongpassword",
            DB_ENCRYPTION_ENABLED=False,
            REDIS_ENABLED=True,
        )
        # May still raise for other reasons (ENCRYPT_CONVERSATIONS, etc.)
        # We just check that no SSL-specific error exists
        try:
            errors = cfg.validate_production_security()
        except RuntimeError as e:
            assert "SSLMODE" not in str(e)

    @pytest.mark.parametrize("weak_mode", ["disable", "allow", "prefer"])
    @patch.dict(
        os.environ,
        {
            "ENVIRONMENT": "development",
            "INTERNAL_API_KEY": "a" * 64,
        },
    )
    def test_dev_weak_ssl_is_warning_only(self, weak_mode):
        """Dev mode weak SSL should warn, not error."""
        cfg = _make_config(
            DB_TYPE="postgresql",
            POSTGRES_SSLMODE=weak_mode,
        )
        # Should not raise (dev mode: errors returned but not raised)
        errors = cfg.validate_production_security()
        ssl_errors = [e for e in errors if "SSLMODE" in e]
        assert not ssl_errors  # warnings go to warnings module, not returned


# =========================================================================
# PostgreSQL Password
# =========================================================================


class TestPostgresPassword:

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_pg_no_password_blocked(self):
        """Production PostgreSQL with empty password = error."""
        cfg = _make_config(
            DB_TYPE="postgresql",
            POSTGRES_PASSWORD="",
            POSTGRES_SSLMODE="require",
            REDIS_ENABLED=True,
            DB_ENCRYPTION_ENABLED=False,
        )
        with pytest.raises(RuntimeError, match="security validation failed"):
            cfg.validate_production_security()


# =========================================================================
# CORS Wildcards
# =========================================================================


class TestCORSValidation:

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_wildcard_cors_blocked(self):
        """Production CORS with wildcards = error."""
        cfg = _make_config(
            DB_TYPE="postgresql",
            POSTGRES_PASSWORD="pass",
            POSTGRES_SSLMODE="require",
            REDIS_ENABLED=True,
            DB_ENCRYPTION_ENABLED=False,
            CORS_ORIGINS=["*"],
        )
        with pytest.raises(RuntimeError, match="security validation failed"):
            cfg.validate_production_security()


# =========================================================================
# Flower Monitoring Credentials
# =========================================================================


class TestFlowerCredentials:

    def test_flower_weak_password_flagged(self):
        """Flower enabled with weak password = error."""
        cfg = _make_config(FLOWER_ENABLED=True, FLOWER_PASSWORD="admin")
        errors = cfg.validate_production_security()
        assert any("Flower" in e for e in errors)

    def test_flower_no_password_flagged(self):
        """Flower enabled with no password = error."""
        cfg = _make_config(FLOWER_ENABLED=True, FLOWER_PASSWORD="")
        errors = cfg.validate_production_security()
        assert any("Flower" in e for e in errors)

    def test_flower_disabled_no_check(self):
        """Flower disabled should not flag anything."""
        cfg = _make_config(FLOWER_ENABLED=False, FLOWER_PASSWORD="")
        errors = cfg.validate_production_security()
        flower_errors = [e for e in errors if "Flower" in e]
        assert not flower_errors


# =========================================================================
# Internal API Key
# =========================================================================


class TestInternalAPIKey:

    @patch.dict(
        os.environ,
        {
            "ENVIRONMENT": "production",
            "INTERNAL_API_KEY": "snflwr-internal-dev-key",
        },
    )
    def test_production_default_api_key_blocked(self):
        """Production with default internal API key = error."""
        cfg = _make_config(
            DB_TYPE="postgresql",
            POSTGRES_PASSWORD="pass",
            POSTGRES_SSLMODE="require",
            REDIS_ENABLED=True,
        )
        with pytest.raises(RuntimeError, match="security validation failed"):
            cfg.validate_production_security()

    @patch.dict(
        os.environ,
        {
            "ENVIRONMENT": "production",
            "INTERNAL_API_KEY": "short",
        },
    )
    def test_production_short_api_key_blocked(self):
        """Production with too-short internal API key = error."""
        cfg = _make_config(
            DB_TYPE="postgresql",
            POSTGRES_PASSWORD="pass",
            POSTGRES_SSLMODE="require",
            REDIS_ENABLED=True,
        )
        with pytest.raises(RuntimeError, match="security validation failed"):
            cfg.validate_production_security()


# =========================================================================
# Conversation Encryption (COPPA/FERPA)
# =========================================================================


class TestConversationEncryption:

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_production_unencrypted_conversations_blocked(self):
        """Production without ENCRYPT_CONVERSATIONS = COPPA/FERPA violation."""
        cfg = _make_config(
            DB_TYPE="postgresql",
            POSTGRES_PASSWORD="pass",
            POSTGRES_SSLMODE="require",
            REDIS_ENABLED=True,
            DB_ENCRYPTION_ENABLED=False,
        )
        with patch("config.safety_config") as mock_safety:
            mock_safety.ENCRYPT_CONVERSATIONS = False
            with pytest.raises(RuntimeError, match="security validation failed"):
                cfg.validate_production_security()


# =========================================================================
# Production-Like Detection
# =========================================================================


class TestProductionDetection:

    @patch.dict(os.environ, {"ENVIRONMENT": "production"})
    def test_is_production_true(self):
        cfg = _make_config()
        assert cfg.is_production() is True

    @patch.dict(os.environ, {"ENVIRONMENT": "staging"})
    def test_staging_is_production(self):
        cfg = _make_config()
        assert cfg.is_production() is True

    @patch.dict(os.environ, {"ENVIRONMENT": "development"})
    def test_dev_is_not_production(self):
        cfg = _make_config()
        assert cfg.is_production() is False

    @patch.dict(os.environ, {"ENVIRONMENT": "development", "SNFLWR_ENV": "production"})
    def test_is_production_honors_snflwr_env_alias(self):
        """Setting only SNFLWR_ENV=production must still be detected as production
        — historically is_production() read only ENVIRONMENT, so an operator using
        the SNFLWR_ENV var would silently skip the production security gate."""
        cfg = _make_config()
        assert cfg.is_production() is True

    def test_postgresql_is_production_like(self):
        cfg = _make_config(DB_TYPE="postgresql")
        assert cfg.is_production_like() is True

    def test_nonlocalhost_base_url_is_production_like(self):
        cfg = _make_config(BASE_URL="https://snflwr.school.edu")
        assert cfg.is_production_like() is True

    def test_smtp_enabled_is_production_like(self):
        cfg = _make_config(SMTP_ENABLED=True)
        assert cfg.is_production_like() is True

    @patch.dict(os.environ, {"ENVIRONMENT": "development"}, clear=False)
    def test_sqlite_localhost_is_not_production_like(self):
        cfg = _make_config(
            DB_TYPE="sqlite",
            BASE_URL="http://localhost:8000",
            SMTP_ENABLED=False,
        )
        # Remove API_WORKERS from env if present
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("API_WORKERS", None)
            assert cfg.is_production_like() is False


# =========================================================================
# Key Rotation — CREATED_AT provisioning
# =========================================================================


def test_setup_production_auth_lines_include_created_at():
    """The auth .env lines include a parseable INTERNAL_API_KEY_CREATED_AT so the
    key-rotation age check is not inert on the setup_production path."""
    import importlib.util, re
    from datetime import datetime
    spec = importlib.util.spec_from_file_location(
        "setup_production", "scripts/setup_production.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    lines = mod._auth_env_lines("j", "s", "c", "ikey", "w")
    text = "\n".join(lines)
    assert "INTERNAL_API_KEY=ikey" in text
    m = re.search(r"^INTERNAL_API_KEY_CREATED_AT=(.+)$", text, re.M)
    assert m, "CREATED_AT line missing"
    datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))  # parseable


class TestKeyGeneratorsHonorSnflwrEnv:
    """M3: the JWT + DB-encryption-key generators must treat SNFLWR_ENV=production
    as production, not only ENVIRONMENT. Otherwise a box configured solely via
    SNFLWR_ENV silently auto-generates keys the operator never explicitly chose."""

    def test_jwt_generator_treats_snflwr_env_as_prod(self, monkeypatch):
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
        monkeypatch.delenv("ENVIRONMENT", raising=False)
        monkeypatch.setenv("SNFLWR_ENV", "production")
        with pytest.raises(RuntimeError):
            _SystemConfig._get_jwt_secret()

    def test_db_key_generator_treats_snflwr_env_as_prod(self, monkeypatch):
        # In prod an unset DB key returns None (no silent auto-generate); the
        # startup validator then hard-fails. Via SNFLWR_ENV this must hold too.
        monkeypatch.delenv("DB_ENCRYPTION_KEY", raising=False)
        monkeypatch.delenv("ENVIRONMENT", raising=False)
        monkeypatch.setenv("SNFLWR_ENV", "production")
        assert _SystemConfig._get_db_encryption_key() is None


# =========================================================================
# Template placeholders left in place
# =========================================================================


class TestPlaceholderSecrets:
    """The templates ship values like CHANGE-THIS-SECURE-PASSWORD.

    They are public and long enough to pass a length check, so a deployment that
    kept one would run with a password anyone can read in the repository.
    """

    _VALID = {
        "DB_TYPE": "postgresql",
        "POSTGRES_PASSWORD": "p" * 40,
        "POSTGRES_SSLMODE": "require",
        "DB_ENCRYPTION_ENABLED": True,
        "DB_ENCRYPTION_KEY": "x" * 40,
        "REDIS_ENABLED": True,
        "REDIS_PASSWORD": "r" * 40,
        "SMTP_ENABLED": True,
        "ADMIN_EMAIL": "ops@example.com",
        "SMTP_USERNAME": "mailer",
        "SMTP_PASSWORD": "s" * 40,
        "SMTP_FROM_EMAIL": "noreply@example.com",
        "PRIVACY_POLICY_URL": "https://example.com/privacy",
    }

    @pytest.fixture(autouse=True)
    def _production(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("CSRF_COOKIE_SECURE", "true")
        monkeypatch.setenv("INTERNAL_API_KEY", "k" * 64)

    def test_generated_values_pass(self):
        assert _make_config(**self._VALID).validate_production_security() == []

    @pytest.mark.parametrize(
        "name, placeholder",
        [
            ("JWT_SECRET_KEY", "CHANGE-THIS-TO-SECURE-RANDOM-64-CHAR-VALUE"),
            ("JWT_SECRET_KEY", "change-this-to-secure-random-value-64-characters-min"),
            ("POSTGRES_PASSWORD", "CHANGE-THIS-SECURE-PASSWORD"),
            ("REDIS_PASSWORD", "CHANGE-THIS-SECURE-PASSWORD"),
            ("SMTP_PASSWORD", "SG.CHANGE-THIS-SENDGRID-API-KEY"),
        ],
    )
    def test_placeholder_blocks_production_by_name(self, name, placeholder):
        cfg = _make_config(**{**self._VALID, name: placeholder})
        with pytest.raises(RuntimeError, match=name) as exc:
            cfg.validate_production_security()
        assert placeholder not in str(exc.value)

    def test_internal_api_key_placeholder_blocks_production(self, monkeypatch):
        monkeypatch.setenv("INTERNAL_API_KEY", "CHANGE-THIS-SHARED-PROXY-BEARER-KEY")
        with pytest.raises(RuntimeError, match="INTERNAL_API_KEY"):
            _make_config(**self._VALID).validate_production_security()

    def test_unused_postgres_password_is_ignored_on_sqlite(self):
        cfg = _make_config(
            **{
                **self._VALID,
                "DB_TYPE": "sqlite",
                "POSTGRES_PASSWORD": "CHANGE-THIS-SECURE-PASSWORD",
            }
        )
        assert cfg.validate_production_security() == []

    def test_development_is_not_blocked(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "development")
        cfg = _make_config(
            **{**self._VALID, "REDIS_PASSWORD": "CHANGE-THIS-SECURE-PASSWORD"}
        )
        cfg.validate_production_security()


def test_key_creation_date_without_a_time_zone_is_read_as_utc():
    """A plain date has no zone, and comparing it with the current time raised
    TypeError, which stopped the API from starting."""
    from datetime import datetime, timezone

    import config

    parsed = config._parse_created_at("2026-01-31")
    assert parsed == datetime(2026, 1, 31, tzinfo=timezone.utc)


class TestPublishedDatabaseKey:
    """docs/guides/DATABASE_ENCRYPTION.md once showed a real key as its example."""

    def test_it_is_recognized_by_its_hash(self, monkeypatch):
        import hashlib

        import config

        known = "a key that everybody can read"
        monkeypatch.setattr(
            config,
            "_PUBLISHED_DB_KEY_SHA256",
            hashlib.sha256(known.encode()).hexdigest(),
        )
        assert config._is_published_db_key(known)
        for other in (None, "", known + "x"):
            assert not config._is_published_db_key(other)

    def test_the_guide_shows_no_key_any_more(self):
        import re
        from pathlib import Path

        guide = Path(__file__).parent.parent / "docs/guides/DATABASE_ENCRYPTION.md"
        shown = re.findall(
            r"DB_ENCRYPTION_KEY=[\"']?(?!your-)([A-Za-z0-9+/_=-]{40,})",
            guide.read_text(encoding="utf-8"),
        )
        assert not shown
