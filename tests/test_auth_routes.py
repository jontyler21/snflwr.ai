"""
Tests for api/routes/auth.py — Authentication Routes

Coverage targets (lines 46-47, 113-125, 163-170, 184, 191-198, 209-238, 249-271, 285-351, 368-398):
    - Login: success, invalid credentials, AccountLockedError, DB error, rate limiting
    - Register: success, password mismatch, duplicate email, AuthenticationError, DB error
    - Logout: success, logout failure, DB error
    - Validate session: valid session, invalid session, non-owner denied, admin bypass
    - Verify email: success, invalid token, DB error
    - Forgot password: success (token + email sent), email not found, DB error
    - Reset password: success, password mismatch, invalid token, DB error
"""

import sqlite3
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from core.authentication import (
    AuthSession,
    AuthenticationError,
    InvalidCredentialsError,
    AccountLockedError,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def parent_session():
    return AuthSession(
        user_id="test-parent-id",
        role="parent",
        session_token="tok_parent",
        email="parent@test.com",
        created_at="2024-01-01T00:00:00",
    )


@pytest.fixture
def admin_session():
    return AuthSession(
        user_id="test-admin-id",
        role="admin",
        session_token="tok_admin",
        email="admin@test.com",
        created_at="2024-01-01T00:00:00",
    )


@pytest.fixture
def other_parent_session():
    return AuthSession(
        user_id="other-parent-id",
        role="parent",
        session_token="tok_other",
        email="other@test.com",
        created_at="2024-01-01T00:00:00",
    )


@pytest.fixture
def mock_deps():
    """Patch all external dependencies used by auth routes."""
    with patch("api.routes.auth.auth_manager") as auth_mgr, patch(
        "api.routes.auth.rate_limiter"
    ) as rl, patch("api.routes.auth.set_csrf_cookie") as csrf, patch(
        "api.routes.auth.audit_log"
    ) as audit, patch(
        "api.routes.auth.email_service"
    ) as email_svc, patch(
        "api.routes.auth.get_email_crypto"
    ) as email_crypto:
        rl.check_rate_limit.return_value = (True, {"remaining": 4})
        csrf.return_value = "csrf-token-123"
        yield {
            "auth_manager": auth_mgr,
            "rate_limiter": rl,
            "set_csrf_cookie": csrf,
            "audit_log": audit,
            "email_service": email_svc,
            "get_email_crypto": email_crypto,
        }


def _make_rate_limit_info():
    """Return a valid rate limit info dict (simulates the dependency output)."""
    return {"remaining": 4, "reset_time": 0}


def _make_response():
    """Create a mock FastAPI Response for endpoints that set cookies."""
    return MagicMock()


# ============================================================================
# LOGIN
# ============================================================================


class TestLogin:

    def test_login_success(self, mock_deps):
        """Successful login returns session, token, and CSRF token."""
        from api.routes.auth import login, LoginRequest

        session_data = {
            "parent_id": "user-123",
            "session_token": "session-tok-abc",
            "expires_at": "2024-12-31T23:59:59",
        }
        mock_deps["auth_manager"].authenticate_parent.return_value = (
            True,
            session_data,
        )

        request = LoginRequest(email="user@example.com", password="GoodP@ss1")
        response = _make_response()

        result = login(request, response, rate_limit_info=_make_rate_limit_info())

        assert result["session"] == session_data
        assert result["token"] == "session-tok-abc"
        assert result["csrf_token"] == "csrf-token-123"
        mock_deps["auth_manager"].authenticate_parent.assert_called_once_with(
            "user@example.com", "GoodP@ss1"
        )

    def test_login_invalid_credentials_from_result(self, mock_deps):
        """When authenticate_parent returns (False, error_msg), 401 is raised."""
        from api.routes.auth import login, LoginRequest

        mock_deps["auth_manager"].authenticate_parent.return_value = (
            False,
            "Invalid email or password",
        )

        request = LoginRequest(email="bad@example.com", password="wrong")
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            login(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 401
        assert "Invalid email or password" in exc.value.detail

    def test_login_account_locked(self, mock_deps):
        """AccountLockedError maps to 401 (line 113-115)."""
        from api.routes.auth import login, LoginRequest

        mock_deps["auth_manager"].authenticate_parent.side_effect = AccountLockedError(
            "Account locked after 5 failed attempts"
        )

        request = LoginRequest(email="locked@example.com", password="pass")
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            login(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 401
        assert "locked" in exc.value.detail.lower()

    def test_login_invalid_credentials_exception(self, mock_deps):
        """InvalidCredentialsError maps to 401 (line 116-117)."""
        from api.routes.auth import login, LoginRequest

        mock_deps["auth_manager"].authenticate_parent.side_effect = (
            InvalidCredentialsError("Bad credentials")
        )

        request = LoginRequest(email="user@example.com", password="wrong")
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            login(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 401

    def test_login_authentication_error(self, mock_deps):
        """AuthenticationError maps to 401 (line 118-119)."""
        from api.routes.auth import login, LoginRequest

        mock_deps["auth_manager"].authenticate_parent.side_effect = AuthenticationError(
            "Auth system error"
        )

        request = LoginRequest(email="user@example.com", password="pass")
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            login(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 401
        assert "Authentication failed" in exc.value.detail

    def test_login_db_error(self, mock_deps):
        """Database error maps to 503 (line 120-122)."""
        from api.routes.auth import login, LoginRequest

        mock_deps["auth_manager"].authenticate_parent.side_effect = sqlite3.Error(
            "connection lost"
        )

        request = LoginRequest(email="user@example.com", password="pass")
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            login(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 503
        assert "Service temporarily unavailable" in exc.value.detail

    def test_login_unexpected_error(self, mock_deps):
        """Unexpected exception maps to 500 (line 123-125)."""
        from api.routes.auth import login, LoginRequest

        mock_deps["auth_manager"].authenticate_parent.side_effect = RuntimeError(
            "something broke"
        )

        request = LoginRequest(email="user@example.com", password="pass")
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            login(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 500
        assert "Internal server error" in exc.value.detail


# ============================================================================
# RATE LIMITING
# ============================================================================


class TestRateLimiting:

    def test_rate_limit_exceeded(self, mock_deps):
        """Rate limit exceeded raises 429 (lines 46-47)."""
        from api.routes.auth import check_auth_rate_limit

        mock_deps["rate_limiter"].check_rate_limit.return_value = (
            False,
            {"retry_after": 42},
        )

        mock_request = MagicMock()
        mock_request.client.host = "192.168.1.100"

        with pytest.raises(HTTPException) as exc:
            check_auth_rate_limit(mock_request)
        assert exc.value.status_code == 429
        assert "42" in exc.value.detail

    def test_rate_limit_allowed(self, mock_deps):
        """Rate limit not exceeded returns info dict."""
        from api.routes.auth import check_auth_rate_limit

        mock_deps["rate_limiter"].check_rate_limit.return_value = (
            True,
            {"remaining": 3},
        )

        mock_request = MagicMock()
        mock_request.client.host = "10.0.0.1"

        result = check_auth_rate_limit(mock_request)
        assert result == {"remaining": 3}

    def test_rate_limit_unknown_client(self, mock_deps):
        """Missing client info defaults to 'unknown' IP."""
        from api.routes.auth import check_auth_rate_limit

        mock_deps["rate_limiter"].check_rate_limit.return_value = (
            True,
            {"remaining": 5},
        )

        mock_request = MagicMock()
        mock_request.client = None

        result = check_auth_rate_limit(mock_request)
        mock_deps["rate_limiter"].check_rate_limit.assert_called_once_with(
            identifier="unknown",
            max_requests=5,
            window_seconds=60,
            limit_type="auth",
        )
        assert result == {"remaining": 5}


# ============================================================================
# REGISTER
# ============================================================================


class TestRegister:

    def test_register_success(self, mock_deps):
        """Successful registration returns user_id and CSRF token."""
        from api.routes.auth import register, RegisterRequest

        mock_deps["auth_manager"].create_parent_account.return_value = (
            True,
            "new-user-id-abc",
        )

        request = RegisterRequest(
            email="new@example.com",
            password="Str0ngP@ss!",
            verify_password="Str0ngP@ss!",
        )
        response = _make_response()

        result = register(request, response, rate_limit_info=_make_rate_limit_info())

        assert result["status"] == "success"
        assert result["user_id"] == "new-user-id-abc"
        assert result["csrf_token"] == "csrf-token-123"
        mock_deps["auth_manager"].create_parent_account.assert_called_once_with(
            username="new@example.com",
            password="Str0ngP@ss!",
            email="new@example.com",
        )

    def test_register_password_mismatch(self, mock_deps):
        """Mismatched passwords raise 400."""
        from api.routes.auth import register, RegisterRequest

        request = RegisterRequest(
            email="new@example.com",
            password="Pass1!",
            verify_password="Different2!",
        )
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            register(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 400
        assert "Passwords do not match" in exc.value.detail

    def test_register_duplicate_email(self, mock_deps):
        """Duplicate email returns (False, error_msg) -> 400."""
        from api.routes.auth import register, RegisterRequest

        mock_deps["auth_manager"].create_parent_account.return_value = (
            False,
            "Email already registered",
        )

        request = RegisterRequest(
            email="exists@example.com",
            password="Str0ngP@ss!",
            verify_password="Str0ngP@ss!",
        )
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            register(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 400
        assert "Email already registered" in exc.value.detail

    def test_register_authentication_error(self, mock_deps):
        """AuthenticationError during registration maps to 400 (line 163-164)."""
        from api.routes.auth import register, RegisterRequest

        mock_deps["auth_manager"].create_parent_account.side_effect = (
            AuthenticationError("Weak password")
        )

        request = RegisterRequest(
            email="new@example.com",
            password="weak",
            verify_password="weak",
        )
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            register(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 400
        assert "Registration failed" in exc.value.detail

    def test_register_db_error(self, mock_deps):
        """DB error during registration maps to 503 (line 165-167)."""
        from api.routes.auth import register, RegisterRequest

        mock_deps["auth_manager"].create_parent_account.side_effect = sqlite3.Error(
            "disk full"
        )

        request = RegisterRequest(
            email="new@example.com",
            password="Str0ngP@ss!",
            verify_password="Str0ngP@ss!",
        )
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            register(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 503

    def test_register_unexpected_error(self, mock_deps):
        """Unexpected error during registration maps to 500 (line 168-170)."""
        from api.routes.auth import register, RegisterRequest

        mock_deps["auth_manager"].create_parent_account.side_effect = RuntimeError(
            "boom"
        )

        request = RegisterRequest(
            email="new@example.com",
            password="Str0ngP@ss!",
            verify_password="Str0ngP@ss!",
        )
        response = _make_response()

        with pytest.raises(HTTPException) as exc:
            register(request, response, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 500


# ============================================================================
# LOGOUT
# ============================================================================


class TestRegistrationClosed:
    """The home stack closes registration; accounts come from the family's admin."""

    def test_register_is_refused_before_anything_is_created(self, mock_deps):
        from api.routes.auth import RegisterRequest, register

        request = RegisterRequest(
            email="child@test.com",
            password="SecurePass123!",
            verify_password="SecurePass123!",
        )
        with patch("api.routes.auth.system_config") as config:
            config.PARENT_REGISTRATION_ENABLED = False
            with pytest.raises(HTTPException) as exc:
                register(request, MagicMock(), {})

        assert exc.value.status_code == 403
        assert "administrator" in exc.value.detail
        mock_deps["auth_manager"].create_parent_account.assert_not_called()


class TestLogout:

    def test_logout_success(self, parent_session, mock_deps):
        """Successful logout returns status success and logs audit event."""
        from api.routes.auth import logout

        mock_deps["auth_manager"].logout.return_value = True

        result = logout(session=parent_session)

        assert result["status"] == "success"
        mock_deps["auth_manager"].logout.assert_called_once_with("tok_parent")
        mock_deps["audit_log"].assert_called_once_with(
            "logout", "session", "tok_parent", parent_session
        )

    def test_logout_failure(self, parent_session, mock_deps):
        """When auth_manager.logout returns False, 400 is raised (line 184)."""
        from api.routes.auth import logout

        mock_deps["auth_manager"].logout.return_value = False

        with pytest.raises(HTTPException) as exc:
            logout(session=parent_session)
        assert exc.value.status_code == 400
        assert "Logout failed" in exc.value.detail

    def test_logout_db_error(self, parent_session, mock_deps):
        """DB error during logout maps to 503 (line 193-195)."""
        from api.routes.auth import logout

        mock_deps["auth_manager"].logout.side_effect = sqlite3.Error("db locked")

        with pytest.raises(HTTPException) as exc:
            logout(session=parent_session)
        assert exc.value.status_code == 503

    def test_logout_unexpected_error(self, parent_session, mock_deps):
        """Unexpected error during logout maps to 500 (line 196-198)."""
        from api.routes.auth import logout

        mock_deps["auth_manager"].logout.side_effect = RuntimeError("unexpected")

        with pytest.raises(HTTPException) as exc:
            logout(session=parent_session)
        assert exc.value.status_code == 500


# ============================================================================
# VALIDATE SESSION
# ============================================================================


class TestValidateSession:

    def test_validate_own_session(self, parent_session, mock_deps):
        """Owner validating own session succeeds (line 209-227)."""
        from api.routes.auth import validate_session

        validated_session = AuthSession(
            user_id="test-parent-id",
            role="parent",
            session_token="some-session-tok",
            email="parent@test.com",
        )
        mock_deps["auth_manager"].validate_session.return_value = (
            True,
            validated_session,
        )

        result = validate_session("some-session-tok", current_session=parent_session)

        assert result["valid"] is True
        assert result["session"]["session_id"] == "some-session-tok"
        assert result["session"]["role"] == "parent"

    def test_validate_invalid_session(self, parent_session, mock_deps):
        """Invalid session returns 401 (line 212-213)."""
        from api.routes.auth import validate_session

        mock_deps["auth_manager"].validate_session.return_value = (False, None)

        with pytest.raises(HTTPException) as exc:
            validate_session("bad-session-id", current_session=parent_session)
        assert exc.value.status_code == 401
        assert "Invalid or expired session" in exc.value.detail

    def test_validate_non_owner_denied(self, parent_session, mock_deps):
        """Non-owner, non-admin cannot validate another user's session (line 216-217)."""
        from api.routes.auth import validate_session

        other_user_session = AuthSession(
            user_id="different-user-id",
            role="parent",
            session_token="other-tok",
            email="other@test.com",
        )
        mock_deps["auth_manager"].validate_session.return_value = (
            True,
            other_user_session,
        )

        with pytest.raises(HTTPException) as exc:
            validate_session("other-tok", current_session=parent_session)
        assert exc.value.status_code == 403
        assert "Not authorized" in exc.value.detail

    def test_validate_admin_bypass(self, admin_session, mock_deps):
        """Admin can validate any user's session (line 216)."""
        from api.routes.auth import validate_session

        other_user_session = AuthSession(
            user_id="someone-else",
            role="parent",
            session_token="their-tok",
            email="them@test.com",
        )
        mock_deps["auth_manager"].validate_session.return_value = (
            True,
            other_user_session,
        )

        result = validate_session("their-tok", current_session=admin_session)

        assert result["valid"] is True
        assert result["session"]["session_id"] == "their-tok"
        assert result["session"]["role"] == "parent"

    def test_validate_authentication_error(self, parent_session, mock_deps):
        """AuthenticationError during validation maps to 401 (line 231-232)."""
        from api.routes.auth import validate_session

        mock_deps["auth_manager"].validate_session.side_effect = AuthenticationError(
            "Session corrupt"
        )

        with pytest.raises(HTTPException) as exc:
            validate_session("bad-tok", current_session=parent_session)
        assert exc.value.status_code == 401

    def test_validate_db_error(self, parent_session, mock_deps):
        """DB error during validation maps to 503 (line 233-235)."""
        from api.routes.auth import validate_session

        mock_deps["auth_manager"].validate_session.side_effect = sqlite3.Error(
            "timeout"
        )

        with pytest.raises(HTTPException) as exc:
            validate_session("tok", current_session=parent_session)
        assert exc.value.status_code == 503

    def test_validate_unexpected_error(self, parent_session, mock_deps):
        """Unexpected error during validation maps to 500 (line 236-238)."""
        from api.routes.auth import validate_session

        mock_deps["auth_manager"].validate_session.side_effect = RuntimeError("oops")

        with pytest.raises(HTTPException) as exc:
            validate_session("tok", current_session=parent_session)
        assert exc.value.status_code == 500

    def test_validate_session_expires_at_attribute(self, parent_session, mock_deps):
        """Session with expires_at attribute returns it in the response."""
        from api.routes.auth import validate_session

        validated_session = AuthSession(
            user_id="test-parent-id",
            role="parent",
            session_token="tok-with-expiry",
            email="parent@test.com",
        )
        # Simulate an expires_at attribute on the session
        validated_session.expires_at = "2025-12-31T23:59:59"

        mock_deps["auth_manager"].validate_session.return_value = (
            True,
            validated_session,
        )

        result = validate_session("tok-with-expiry", current_session=parent_session)
        assert result["session"]["expires_at"] == "2025-12-31T23:59:59"


# ============================================================================
# VERIFY EMAIL
# ============================================================================


class TestVerifyEmail:

    def test_verify_email_success(self, mock_deps):
        """Successful email verification (line 249-260)."""
        from api.routes.auth import verify_email, VerifyEmailRequest

        mock_deps["auth_manager"].verify_email_token.return_value = (
            True,
            "user-id-123",
            None,
        )

        request = VerifyEmailRequest(token="valid-verification-token")
        result = verify_email(request)

        assert result["status"] == "success"
        assert "verified successfully" in result["message"]
        mock_deps["auth_manager"].verify_email_token.assert_called_once_with(
            "valid-verification-token"
        )

    def test_verify_email_invalid_token(self, mock_deps):
        """Invalid token raises 400 (line 252-253)."""
        from api.routes.auth import verify_email, VerifyEmailRequest

        mock_deps["auth_manager"].verify_email_token.return_value = (
            False,
            None,
            "Token expired",
        )

        request = VerifyEmailRequest(token="expired-token")

        with pytest.raises(HTTPException) as exc:
            verify_email(request)
        assert exc.value.status_code == 400
        assert "Token expired" in exc.value.detail

    def test_verify_email_invalid_token_no_error_message(self, mock_deps):
        """Invalid token with no error message uses default (line 253)."""
        from api.routes.auth import verify_email, VerifyEmailRequest

        mock_deps["auth_manager"].verify_email_token.return_value = (
            False,
            None,
            None,
        )

        request = VerifyEmailRequest(token="bad-token")

        with pytest.raises(HTTPException) as exc:
            verify_email(request)
        assert exc.value.status_code == 400
        assert "Invalid or expired verification token" in exc.value.detail

    def test_verify_email_authentication_error(self, mock_deps):
        """AuthenticationError during email verification maps to 400 (line 264-265)."""
        from api.routes.auth import verify_email, VerifyEmailRequest

        mock_deps["auth_manager"].verify_email_token.side_effect = AuthenticationError(
            "Token tampered"
        )

        request = VerifyEmailRequest(token="tampered-token")

        with pytest.raises(HTTPException) as exc:
            verify_email(request)
        assert exc.value.status_code == 400
        assert "Email verification failed" in exc.value.detail

    def test_verify_email_db_error(self, mock_deps):
        """DB error during email verification maps to 503 (line 266-268)."""
        from api.routes.auth import verify_email, VerifyEmailRequest

        mock_deps["auth_manager"].verify_email_token.side_effect = sqlite3.Error(
            "db error"
        )

        request = VerifyEmailRequest(token="tok")

        with pytest.raises(HTTPException) as exc:
            verify_email(request)
        assert exc.value.status_code == 503

    def test_verify_email_unexpected_error(self, mock_deps):
        """Unexpected error during email verification maps to 500 (line 269-271)."""
        from api.routes.auth import verify_email, VerifyEmailRequest

        mock_deps["auth_manager"].verify_email_token.side_effect = RuntimeError("crash")

        request = VerifyEmailRequest(token="tok")

        with pytest.raises(HTTPException) as exc:
            verify_email(request)
        assert exc.value.status_code == 500


# ============================================================================
# FORGOT PASSWORD
# ============================================================================


class TestForgotPassword:
    """The route answers at once; ``_send_reset_link`` does the work afterwards."""

    @pytest.fixture
    def account(self, mock_deps):
        auth = mock_deps["auth_manager"]
        auth.generate_password_reset_token.return_value = (True, "reset-tok", None)
        auth.db.execute_read.return_value = [{"parent_id": "user-1", "name": "Ana"}]
        mail = mock_deps["email_service"].send_password_reset_email
        mail.return_value = (True, None)
        return auth, mail

    def test_the_answer_does_not_wait_for_the_work(self, account):
        from api.routes import auth as routes

        with patch.object(routes, "_reset_mail") as later:
            answers = [
                routes.forgot_password(
                    routes.ForgotPasswordRequest(email=email),
                    rate_limit_info=_make_rate_limit_info(),
                )
                for email in ("user@example.com", "nobody@example.com")
            ]
        assert answers[0] == answers[1]
        assert answers[0]["status"] == "success"
        assert "password reset link" in answers[0]["message"]
        later.submit.assert_any_call(routes._send_reset_link, "user@example.com")
        account[0].generate_password_reset_token.assert_not_called()

    @pytest.mark.parametrize("name, greeting", [("Ana", "Ana"), (None, "User")])
    def test_link_is_sent_to_the_account(self, account, name, greeting):
        from api.routes.auth import _send_reset_link

        auth, mail = account
        auth.db.execute_read.return_value = [{"parent_id": "user-1", "name": name}]
        _send_reset_link("user@example.com")
        mail.assert_called_once_with(
            user_id="user-1",
            user_email="user@example.com",
            user_name=greeting,
            reset_token="reset-tok",
        )

    @pytest.mark.parametrize(
        "token", [(True, None, None), (False, None, "db error"), (False, None, None)]
    )
    def test_nothing_is_sent_without_a_token(self, account, token):
        from api.routes.auth import _send_reset_link

        auth, mail = account
        auth.generate_password_reset_token.return_value = token
        _send_reset_link("nobody@example.com")
        mail.assert_not_called()

    def test_nothing_is_sent_when_the_account_is_gone(self, account):
        from api.routes.auth import _send_reset_link

        auth, mail = account
        auth.db.execute_read.return_value = []
        _send_reset_link("user@example.com")
        mail.assert_not_called()

    @pytest.mark.parametrize(
        "error", [sqlite3.Error("db unavailable"), RuntimeError("unexpected")]
    )
    def test_a_failure_is_logged(self, account, error):
        """Nobody waits for this work, so a log line is all that shows it."""
        from api.routes import auth as routes

        account[0].generate_password_reset_token.side_effect = error
        with patch.object(routes, "logger") as log:
            routes._send_reset_link("user@example.com")
        assert log.error.called or log.exception.called

    def test_a_refused_email_is_logged(self, account):
        from api.routes import auth as routes

        account[1].return_value = (False, "SMTP error")
        with patch.object(routes, "logger") as log:
            routes._send_reset_link("user@example.com")
        assert "SMTP error" in log.error.call_args.args[0]


# ============================================================================
# RESET PASSWORD
# ============================================================================


class TestResetPassword:

    def test_reset_password_success(self, mock_deps):
        """Successful password reset (line 368-387)."""
        from api.routes.auth import reset_password, ResetPasswordRequest

        mock_deps["auth_manager"].reset_password_with_token.return_value = (
            True,
            None,
        )

        request = ResetPasswordRequest(
            token="valid-reset-tok",
            new_password="NewStr0ng!Pass",
            verify_password="NewStr0ng!Pass",
        )

        result = reset_password(request, rate_limit_info=_make_rate_limit_info())

        assert result["status"] == "success"
        assert "reset successfully" in result["message"]
        mock_deps["auth_manager"].reset_password_with_token.assert_called_once_with(
            token="valid-reset-tok",
            new_password="NewStr0ng!Pass",
        )

    def test_reset_password_mismatch(self, mock_deps):
        """Mismatched passwords raise 400 (line 370-371)."""
        from api.routes.auth import reset_password, ResetPasswordRequest

        request = ResetPasswordRequest(
            token="any-tok",
            new_password="Pass1!",
            verify_password="Different2!",
        )

        with pytest.raises(HTTPException) as exc:
            reset_password(request, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 400
        assert "Passwords do not match" in exc.value.detail

    def test_reset_password_invalid_token(self, mock_deps):
        """Invalid or expired token raises 400 (line 379-380)."""
        from api.routes.auth import reset_password, ResetPasswordRequest

        mock_deps["auth_manager"].reset_password_with_token.return_value = (
            False,
            "Token expired",
        )

        request = ResetPasswordRequest(
            token="expired-tok",
            new_password="NewP@ss1!",
            verify_password="NewP@ss1!",
        )

        with pytest.raises(HTTPException) as exc:
            reset_password(request, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 400
        assert "Token expired" in exc.value.detail

    def test_reset_password_invalid_token_no_error(self, mock_deps):
        """Invalid token with no error message uses default (line 380)."""
        from api.routes.auth import reset_password, ResetPasswordRequest

        mock_deps["auth_manager"].reset_password_with_token.return_value = (
            False,
            None,
        )

        request = ResetPasswordRequest(
            token="bad-tok",
            new_password="NewP@ss1!",
            verify_password="NewP@ss1!",
        )

        with pytest.raises(HTTPException) as exc:
            reset_password(request, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 400
        assert "Invalid or expired reset token" in exc.value.detail

    def test_reset_password_authentication_error(self, mock_deps):
        """AuthenticationError during reset maps to 400 (line 391-392)."""
        from api.routes.auth import reset_password, ResetPasswordRequest

        mock_deps["auth_manager"].reset_password_with_token.side_effect = (
            AuthenticationError("Token invalid")
        )

        request = ResetPasswordRequest(
            token="tampered-tok",
            new_password="NewP@ss1!",
            verify_password="NewP@ss1!",
        )

        with pytest.raises(HTTPException) as exc:
            reset_password(request, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 400
        assert "Password reset failed" in exc.value.detail

    def test_reset_password_db_error(self, mock_deps):
        """DB error during reset maps to 503 (line 393-395)."""
        from api.routes.auth import reset_password, ResetPasswordRequest

        mock_deps["auth_manager"].reset_password_with_token.side_effect = sqlite3.Error(
            "db error"
        )

        request = ResetPasswordRequest(
            token="tok",
            new_password="NewP@ss1!",
            verify_password="NewP@ss1!",
        )

        with pytest.raises(HTTPException) as exc:
            reset_password(request, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 503

    def test_reset_password_unexpected_error(self, mock_deps):
        """Unexpected error during reset maps to 500 (line 396-398)."""
        from api.routes.auth import reset_password, ResetPasswordRequest

        mock_deps["auth_manager"].reset_password_with_token.side_effect = RuntimeError(
            "kaboom"
        )

        request = ResetPasswordRequest(
            token="tok",
            new_password="NewP@ss1!",
            verify_password="NewP@ss1!",
        )

        with pytest.raises(HTTPException) as exc:
            reset_password(request, rate_limit_info=_make_rate_limit_info())
        assert exc.value.status_code == 500


# ============================================================================
# CHANGE EMAIL (notification / account email)
# ============================================================================


class TestChangeEmail:
    """What the routes do is tested on every database we deploy, in
    tests/test_routes_on_every_database.py. This is what a mock can show better."""

    @pytest.fixture(autouse=True)
    def email_works(self, monkeypatch):
        service = MagicMock(enabled=True)
        monkeypatch.setattr("api.routes.auth.email_service", service)
        monkeypatch.setattr(
            "api.routes.auth.rate_limiter.check_rate_limit",
            lambda **_: (True, {}),
        )

    @pytest.mark.parametrize(
        "error, status", [(sqlite3.Error("boom"), 503), (RuntimeError("boom"), 500)]
    )
    def test_an_error_is_not_shown_to_the_parent(
        self, parent_session, mock_deps, error, status
    ):
        from api.routes.auth import (
            ChangeEmailRequest,
            ConfirmEmailRequest,
            change_email,
            confirm_email_change,
        )

        auth = mock_deps["auth_manager"]
        auth.start_email_change.side_effect = error
        auth.finish_email_change.side_effect = error
        new = "newaddr@example.com"
        for call in (
            lambda: change_email(
                ChangeEmailRequest(new_email=new, password="GoodP@ss1"), parent_session
            ),
            lambda: confirm_email_change(
                ConfirmEmailRequest(new_email=new, code="ABCD-2345"), parent_session
            ),
        ):
            with pytest.raises(HTTPException) as exc:
                call()
            assert exc.value.status_code == status
            assert "boom" not in exc.value.detail


# ============================================================================
# CHANGE PASSWORD
# ============================================================================


class TestChangePassword:

    def test_change_password_success(self, parent_session, mock_deps):
        """Correct current password + matching new password succeeds and the
        response tells the client to re-authenticate (all sessions invalidated)."""
        from api.routes.auth import change_password, ChangePasswordRequest

        mock_deps["auth_manager"].change_password.return_value = (True, None)

        request = ChangePasswordRequest(
            current_password="OldP@ss1!",
            new_password="NewP@ss2!",
            verify_password="NewP@ss2!",
        )
        result = change_password(request, session=parent_session)

        mock_deps["auth_manager"].change_password.assert_called_once_with(
            "test-parent-id", "OldP@ss1!", "NewP@ss2!"
        )
        assert result["status"] == "success"
        assert result["reauth"] is True

    def test_change_password_mismatch(self, parent_session, mock_deps):
        """New password and confirmation must match (400, manager not called)."""
        from api.routes.auth import change_password, ChangePasswordRequest

        request = ChangePasswordRequest(
            current_password="OldP@ss1!",
            new_password="NewP@ss2!",
            verify_password="Different9!",
        )
        with pytest.raises(HTTPException) as exc:
            change_password(request, session=parent_session)
        assert exc.value.status_code == 400
        mock_deps["auth_manager"].change_password.assert_not_called()

    def test_change_password_wrong_current(self, parent_session, mock_deps):
        """A wrong current password (manager returns False) maps to 400 and
        surfaces the manager's reason."""
        from api.routes.auth import change_password, ChangePasswordRequest

        mock_deps["auth_manager"].change_password.return_value = (
            False,
            "Current password is incorrect",
        )

        request = ChangePasswordRequest(
            current_password="WrongP@ss1!",
            new_password="NewP@ss2!",
            verify_password="NewP@ss2!",
        )
        with pytest.raises(HTTPException) as exc:
            change_password(request, session=parent_session)
        assert exc.value.status_code == 400
        assert "incorrect" in str(exc.value.detail).lower()

    def test_change_password_db_error(self, parent_session, mock_deps):
        """A DB error maps to 503."""
        from api.routes.auth import change_password, ChangePasswordRequest

        mock_deps["auth_manager"].change_password.side_effect = sqlite3.Error("boom")

        request = ChangePasswordRequest(
            current_password="OldP@ss1!",
            new_password="NewP@ss2!",
            verify_password="NewP@ss2!",
        )
        with pytest.raises(HTTPException) as exc:
            change_password(request, session=parent_session)
        assert exc.value.status_code == 503


# ============================================================================
# GET ACCOUNT (accurate sign-in + notification email for the Settings view)
# ============================================================================


class TestGetAccount:

    def test_get_account_success(self, parent_session, mock_deps):
        """Returns the stored notification email and the real sign-in username
        so Settings can display both faithfully (not from the login session)."""
        from api.routes.auth import get_account

        mock_deps["auth_manager"].get_user_info.return_value = {
            "username": "parent@test.com",
            "email": "alerts@test.com",
            "created_at": "2024-01-01T00:00:00",
        }

        result = get_account(session=parent_session)

        mock_deps["auth_manager"].get_user_info.assert_called_once_with(
            "test-parent-id"
        )
        assert result["sign_in_email"] == "parent@test.com"
        assert result["notification_email"] == "alerts@test.com"

    @pytest.mark.parametrize("enabled", [True, False])
    def test_get_account_says_whether_email_can_be_sent(
        self, parent_session, mock_deps, enabled
    ):
        """The dashboard warns a parent when alerts and consent cannot be emailed."""
        from api.routes.auth import get_account

        mock_deps["auth_manager"].get_user_info.return_value = {
            "username": "parent@test.com",
            "email": "alerts@test.com",
        }
        with patch("api.routes.auth.email_service") as email:
            email.enabled = enabled
            assert get_account(session=parent_session)["email_ready"] is enabled

    @pytest.mark.parametrize("enabled, shown", [(True, "certificate"), (False, None)])
    def test_get_account_says_why_no_email_goes_out(
        self, parent_session, mock_deps, enabled, shown
    ):
        """Email that is off has a notice of its own."""
        from api.routes.auth import get_account

        mock_deps["auth_manager"].get_user_info.return_value = {"username": "p@t.com"}
        with (
            patch("api.routes.auth.email_service") as email,
            patch("api.routes.auth.email_health.problem", return_value="certificate"),
        ):
            email.enabled = enabled
            assert get_account(session=parent_session)["email_problem"] == shown

    @pytest.mark.parametrize(
        "problem, ready, has_account, unconfirmed",
        [
            (None, True, False, False),
            ("unset", False, False, False),
            ("has_account", False, True, False),
            ("unconfirmed", False, False, True),
        ],
    )
    def test_get_account_says_whether_an_outside_adult_would_be_told(
        self,
        parent_session,
        mock_deps,
        monkeypatch,
        problem,
        ready,
        has_account,
        unconfirmed,
    ):
        """And never who it is: that person could be asked what they were told."""
        from api.routes.auth import get_account
        from config import system_config

        monkeypatch.setattr(system_config, "SAFETY_CONTACT_EMAIL", "nurse@school.org")
        mock_deps["auth_manager"].get_user_info.return_value = {
            "username": "p@test.com"
        }
        with patch("api.routes.auth.safety_contact") as contact:
            contact.problem.return_value = problem
            account = get_account(session=parent_session)
        assert account["safety_contact_ready"] is ready
        assert account["safety_contact_has_account"] is has_account
        assert account["safety_contact_unconfirmed"] is unconfirmed
        assert "nurse" not in str(account)

    @pytest.mark.parametrize("minutes, behind", [(0, False), (14, False), (15, True)])
    def test_get_account_says_that_the_safety_check_is_behind(
        self, parent_session, mock_deps, minutes, behind
    ):
        """A short pause is no reason to worry every parent."""
        from api.routes.auth import get_account

        mock_deps["auth_manager"].get_user_info.return_value = {"username": "p@t.com"}
        with patch("api.routes.auth.disclosure_check_health.down_for") as down_for:
            down_for.return_value = minutes * 60.0
            account = get_account(session=parent_session)
        assert account["safety_check_behind"] is behind

    def test_get_account_not_found(self, parent_session, mock_deps):
        """A missing account maps to 404."""
        from api.routes.auth import get_account

        mock_deps["auth_manager"].get_user_info.return_value = None

        with pytest.raises(HTTPException) as exc:
            get_account(session=parent_session)
        assert exc.value.status_code == 404

    def test_get_account_db_error(self, parent_session, mock_deps):
        """A DB error maps to 503."""
        from api.routes.auth import get_account

        mock_deps["auth_manager"].get_user_info.side_effect = sqlite3.Error("boom")

        with pytest.raises(HTTPException) as exc:
            get_account(session=parent_session)
        assert exc.value.status_code == 503
