import hashlib
import re
import secrets
import threading
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, Optional, Tuple

from storage.db_adapters import DB_ERRORS

try:
    from redis.exceptions import RedisError
except ImportError:
    RedisError = OSError  # type: ignore[misc,assignment]

try:
    from argon2 import PasswordHasher
except ImportError:
    # Secure fallback PasswordHasher using PBKDF2 for environments without argon2
    from storage.encryption import EncryptionManager

    class PasswordHasher:  # type: ignore[no-redef]
        def __init__(self):
            self._enc_manager = EncryptionManager()

        def hash(self, password: str) -> str:
            """Hash password using PBKDF2-HMAC-SHA256 with 100k iterations and random salt"""
            pbkdf2_hash = self._enc_manager.hash_password(password)
            return f"$pbkdf2-fallback${pbkdf2_hash}"

        def verify(self, stored: str, password: str) -> bool:
            """Verify password using constant-time comparison"""
            if not stored.startswith("$pbkdf2-fallback$"):
                # Handle legacy SHA256 hashes (should not exist in production)
                return False

            # Extract PBKDF2 hash
            pbkdf2_hash = stored.replace("$pbkdf2-fallback$", "", 1)
            return self._enc_manager.verify_password(password, pbkdf2_hash)


from core.auth_email_change import EmailChangeMixin, end_mailed_links
from core.auth_email_verification import EmailVerificationMixin
from core.auth_password import _PasswordMixin
from core.auth_session_cache import SessionCacheMixin
from core.contact_address import ADDRESS_NOT_ALLOWED, is_contact_address
from core.email_crypto import get_email_crypto
from utils.logger import get_logger, mask_email

logger = get_logger(__name__)

_EMAIL = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")


def hash_session_token(token: str) -> str:
    """Hash a session token with SHA-256 for secure database storage.

    Raw tokens are returned to the client; only the hash is persisted.
    SHA-256 is appropriate (vs. bcrypt/argon2) because session tokens
    are high-entropy random values, not user-chosen passwords.
    """
    return hashlib.sha256(token.encode()).hexdigest()


# A child's chat login must open neither /admin nor the parent dashboard, whatever
# role Open WebUI gives it. An adult may have a profile of their own: that one is
# theirs, so it does not count.
NOT_A_CHILDS_ACCOUNT = (
    "(NOT EXISTS (SELECT 1 FROM child_profiles WHERE owui_user_id = {account} "
    "AND child_profiles.parent_id <> {account}) "
    # The profile is deleted, and the chat page still has the login.
    "AND NOT EXISTS (SELECT 1 FROM chat_page_deletions "
    "WHERE owui_user_id = {account} AND chats_only = FALSE))"
)


# Not "is_active = TRUE": a session without an account row, or a row from before the
# column had a value, counts as active, as it does at the sign-in.
_ACCOUNT_NOT_DEACTIVATED = (
    "NOT EXISTS (SELECT 1 FROM accounts WHERE accounts.parent_id = {account} "
    "AND accounts.is_active = FALSE)"
)


class AuthenticationError(Exception):
    pass


class InvalidCredentialsError(AuthenticationError):
    pass


class AccountLockedError(AuthenticationError):
    pass


class SubscriptionError(AuthenticationError):
    pass


@dataclass
class AuthSession:
    """Authenticated session information"""

    user_id: str  # parent_id
    role: str  # 'parent' or 'admin'
    session_token: str
    email: Optional[str] = None
    created_at: Optional[str] = None


class AuthenticationManager(
    SessionCacheMixin, EmailVerificationMixin, EmailChangeMixin, _PasswordMixin
):
    """Lightweight Authentication manager used by tests.

    This implementation focuses on the operations exercised by unit tests:
    - `create_parent_account(username, password, email=None, role='parent')` -> (success, parent_id|error)
    - `authenticate_parent(username, password)` -> (success, session_data|error)
    Behavior: uses `storage.database.DatabaseManager` methods `execute_query` and `execute_write`.
    """

    def __init__(self, db_manager, storage_path=None):
        self.db = db_manager
        self.storage_path = storage_path
        self.ph = PasswordHasher()
        self._dummy_hash: Optional[str] = None
        self._session_lock = threading.RLock()  # Thread-safe access
        self._redis = None
        self._fallback_sessions = {}  # In-memory fallback if Redis unavailable
        self._session_ttl = 86400  # 24 hours in seconds
        self._initialize_redis()

    def problem_with_new_account(
        self, username: str, password: str, email: Optional[str] = None
    ) -> Optional[str]:
        """Why this account can't be made, or None."""
        if not username or len(username) < 3:
            return "Username must be at least 3 characters"
        if not password or len(password) < 8:
            return "Password must be at least 8 characters"
        if email and not _EMAIL.match(email):
            return "Invalid email format"
        if is_contact_address(email) or is_contact_address(username):
            return ADDRESS_NOT_ALLOWED
        if self.db.execute_query(
            "SELECT parent_id FROM accounts WHERE username = ?", (username,)
        ):
            return "Username already exists"
        valid, reason = self._validate_password_strength(password)
        return None if valid else reason

    def create_parent_account(
        self,
        username: str,
        password: str,
        email: Optional[str] = None,
        role: str = "parent",
        only_as_first: bool = False,
    ) -> Tuple[bool, Optional[str]]:
        """Create an account. Returns ``(True, parent_id)`` or ``(False, reason)``.

        With ``only_as_first`` it is created only while there is no other account, also
        when several requests ask in the same moment.
        """
        problem = self.problem_with_new_account(username, password, email)
        if problem:
            return False, problem

        parent_id = uuid.uuid4().hex
        device_id = uuid.uuid4().hex
        created_at = datetime.now(timezone.utc).isoformat()

        try:
            password_hash = self.ph.hash(password)
        except (
            Exception
        ) as e:  # Intentional catch-all: argon2 can raise varied internal errors
            logger.error(f"Password hashing failed (argon2 unavailable?): {e}")
            return False, "Password hashing failed - server configuration error"

        # Prepare email_hash and encrypted_email for secure storage/lookup
        email_hash = None
        encrypted_email = None
        if email:
            try:
                email_crypto = get_email_crypto()
                email_hash, encrypted_email = email_crypto.prepare_email_for_storage(
                    email
                )
            except Exception as e:
                logger.warning(f"Email encryption failed (non-fatal): {e}")

        try:
            with self._only_first_account() if only_as_first else nullcontext():
                created = self.db.execute_write(
                    "INSERT INTO accounts (parent_id, username, password_hash, email, "
                    "email_hash, encrypted_email, device_id, role, created_at) "
                    + (
                        "SELECT ?, ?, ?, ?, ?, ?, ?, ?, ? "
                        "WHERE NOT EXISTS (SELECT 1 FROM accounts)"
                        if only_as_first
                        else "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                    ),
                    (
                        parent_id,
                        username,
                        password_hash,
                        None,
                        email_hash,
                        encrypted_email,
                        device_id,
                        role,
                        created_at,
                    ),
                )
        except DB_ERRORS as e:
            logger.error(f"Failed to create parent account: {e}")
            return False, "Database error"

        if only_as_first and not created:
            return False, "There is an account already"
        return True, parent_id

    @contextmanager
    def _only_first_account(self) -> Iterator[None]:
        """Let nobody else add an account until this one is in, or refused.

        SQLite has one writer at a time, and the statement itself looks for others.
        PostgreSQL would not see an account that another request is just adding.
        """
        if self.db.db_type != "postgresql":
            yield
            return
        with self.db.all_or_nothing():
            self.db.execute_write("LOCK TABLE accounts IN SHARE ROW EXCLUSIVE MODE")
            yield

    def _timing_dummy_hash(self) -> str:
        """An Argon2 hash with this hasher's parameters, so a login for an unknown
        account costs the same verify as one for a real account."""
        if self._dummy_hash is None:
            self._dummy_hash = self.ph.hash("snflwr-timing-equalizer-not-a-password")
        return self._dummy_hash

    def is_childs_chat_account(self, chat_user_id: str, account_id: str) -> bool:
        """Whether this Open WebUI account is a child's chat login.

        ``account_id`` is the snflwr.ai account that would sign in with it.
        """
        return bool(
            self.db.execute_query(
                "SELECT 1 FROM child_profiles "
                "WHERE owui_user_id = ? AND parent_id NOT IN (?, ?)",
                (chat_user_id, chat_user_id, account_id),
            )
            # The profile is deleted, and the chat page still has the login.
            or self.db.execute_query(
                "SELECT 1 FROM chat_page_deletions "
                "WHERE owui_user_id = ? AND chats_only = FALSE",
                (chat_user_id,),
            )
        )

    def authenticate_parent(
        self, username: str, password: str
    ) -> Tuple[bool, Optional[Any]]:
        identifier = (username or "").strip()
        adult = NOT_A_CHILDS_ACCOUNT.format(account="accounts.parent_id")
        rows = self.db.execute_query(
            "SELECT parent_id, password_hash, failed_login_attempts, account_locked_until, is_active "
            f"FROM accounts WHERE username = ? AND {adult}",
            (identifier,),
        )
        if not rows and "@" in identifier:
            # Admin-created accounts get a random internal username and parents
            # sign in with their email address; resolve via deterministic hash.
            email_hash = get_email_crypto().hash_email(identifier.lower())
            rows = self.db.execute_query(
                "SELECT parent_id, password_hash, failed_login_attempts, account_locked_until, is_active "
                f"FROM accounts WHERE email_hash = ? AND {adult}",
                (email_hash,),
            )
        if not rows:
            # Same message AND similar cost as a wrong password. Returning "User not
            # found" let anyone test whether a parent's email has an account (seen
            # live 2026-09-16), and skipping Argon2 made the miss measurably faster,
            # so the message alone would still leak it through timing.
            try:
                self.ph.verify(self._timing_dummy_hash(), password or "")
            except Exception:  # expected: the dummy never matches
                pass
            return False, "Invalid username or password"

        row = rows[0]

        # row may be sqlite3.Row or dict-like
        def rget(idx, key=None):
            if isinstance(row, dict):
                return row.get(key) if key is not None else None
            try:
                return row[idx]
            except (IndexError, KeyError, TypeError) as e:
                logger.warning(
                    f"Failed to extract field '{key}' (index {idx}) from auth row: {e}"
                )
                return None

        parent_id = rget(0, "parent_id")
        password_hash = rget(1, "password_hash")

        # Validate critical fields are present - fail early with clear error
        if not parent_id:
            logger.error(
                "Authentication failed: parent_id is None - database row malformed"
            )
            return False, "Authentication system error"
        if not password_hash:
            logger.error(
                "Authentication failed: password_hash is None - database row malformed"
            )
            return False, "Authentication system error"

        failed = int(rget(2, "failed_login_attempts") or 0)
        locked_until = rget(3, "account_locked_until")

        # Check lockout
        if locked_until:
            try:
                locked_time = datetime.fromisoformat(locked_until)
                if locked_time.tzinfo is None:
                    locked_time = locked_time.replace(tzinfo=timezone.utc)
                if locked_time > datetime.now(timezone.utc):
                    return False, "Invalid username or password"
                # Served. Otherwise the first typing mistake would lock it again.
                failed = 0
            except ValueError as e:
                logger.warning(f"Failed to check account lock status: {e}")

        # Verify password
        verified: bool
        try:
            verified = self.ph.verify(password_hash, password)
        except (ValueError, TypeError) as e:
            # Invalid hash format or type - treat as mismatch
            logger.debug(f"Password verification failed due to invalid format: {e}")
            verified = False
        except (
            Exception
        ) as e:  # Intentional catch-all: argon2 can raise varied internal errors
            logger.warning(f"Unexpected error during password verification: {e}")
            verified = False

        if not verified:
            # increment failed counter
            failed += 1
            try:
                if failed >= 5:
                    lock_until = (
                        datetime.now(timezone.utc) + timedelta(minutes=30)
                    ).isoformat()
                else:
                    lock_until = None
                self.db.execute_write(
                    "UPDATE accounts SET failed_login_attempts = ?, account_locked_until = ? WHERE parent_id = ?",
                    (failed, lock_until, parent_id),
                )
            except DB_ERRORS as e:
                logger.error(
                    f"CRITICAL: Failed to update failed login attempts for {parent_id}: {e}"
                )
                # Don't return credentials error - return system error to prevent bypass
                return False, "Authentication system error. Please try again later."
            return False, "Invalid username or password"

        # Reject suspended/deactivated accounts (checked AFTER password verify so
        # we never leak which accounts are suspended to an unauthenticated caller).
        # is_active is the operator's lever to cut off a delinquent/abusive
        # customer; None (legacy/missing) is treated as active to avoid locking
        # out legitimate users.
        is_active = rget(4, "is_active")
        if is_active is not None and not is_active:
            logger.warning(
                "Login blocked: account %s is deactivated (is_active=0)", parent_id
            )
            return False, "This account has been deactivated. Please contact support."

        # Successful login: reset counters
        try:
            self.db.execute_write(
                "UPDATE accounts SET failed_login_attempts = 0, account_locked_until = NULL, last_login = ? WHERE parent_id = ?",
                (datetime.now(timezone.utc).isoformat(), parent_id),
            )
        except DB_ERRORS as e:
            logger.error(
                f"Failed to reset login counters for {parent_id} after successful login: {e}"
            )

        # Create session token
        session_token = secrets.token_hex(32)

        # Calculate expiry time (24 hours from now)
        expires_at = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()

        session_data = {
            "parent_id": parent_id,
            "session_token": session_token,
            "expires_at": expires_at,  # Include expiry for cache validation
        }

        # Persist hashed token in auth_tokens table (never store raw token)
        hashed_token = hash_session_token(session_token)
        db_persisted = False
        try:
            token_id = uuid.uuid4().hex
            self.db.execute_write(
                """INSERT INTO auth_tokens
                   (token_id, user_id, parent_id, token_type, session_token, created_at, expires_at, is_valid)
                   VALUES (?, ?, ?, 'session', ?, ?, ?, TRUE)""",
                (
                    token_id,
                    parent_id,
                    parent_id,
                    hashed_token,
                    datetime.now(timezone.utc).isoformat(),
                    expires_at,
                ),
            )
            db_persisted = True
        except DB_ERRORS as e:
            logger.warning(
                f"Failed to persist session token for {parent_id} to database: {e}"
            )

        # Always cache the session (Redis or fallback) to ensure it's valid
        # This is critical when DB persistence fails - session still works until cache expires
        self._set_session_in_cache(session_token, session_data)

        if not db_persisted:
            logger.warning(
                f"Session for {parent_id} is cached only - will not survive server restart"
            )

        return True, session_data

    def logout(self, session_id: str) -> bool:
        """
        End session

        Args:
            session_id: Session to terminate

        Returns:
            True if successful
        """
        try:
            # Remove from cache (Redis or fallback)
            self._delete_session_from_cache(session_id)

            # Deactivate in database (match by hashed token)
            hashed_token = hash_session_token(session_id)
            self.db.execute_write(
                "UPDATE auth_tokens SET is_valid = FALSE WHERE session_token = ?",
                (hashed_token,),
            )

            logger.info("Session logged out successfully")
            return True

        except DB_ERRORS as e:
            logger.error(f"Logout failed: {e}")
            return False

    def end_all_sessions(self, user_id: str) -> None:
        """Sign an account out everywhere, and end the links and codes sent to it.

        Raises on a database error.
        """
        self.db.execute_write(
            "UPDATE auth_tokens SET is_valid = FALSE "
            "WHERE (parent_id = ? OR user_id = ?) AND is_valid = TRUE",
            (user_id, user_id),
        )
        self._delete_user_sessions_from_cache(user_id)

    def validate_session_token(self, session_token: str) -> Tuple[bool, Optional[str]]:
        """
        Validate a session token

        Args:
            session_token: Session token to validate

        Returns:
            Tuple of (is_valid: bool, parent_id: Optional[str])
        """
        try:
            # Check cache first for parent_id (performance optimization)
            cached_session = self._get_session_from_cache(session_token)

            # Always verify token validity and expiry from database
            # This ensures immediate effect when tokens are invalidated or expired
            hashed_token = hash_session_token(session_token)
            rows = self.db.execute_query(
                "SELECT parent_id, expires_at FROM auth_tokens "
                "WHERE session_token = ? AND is_valid = TRUE AND "
                + NOT_A_CHILDS_ACCOUNT.format(account="auth_tokens.parent_id")
                + " AND "
                + _ACCOUNT_NOT_DEACTIVATED.format(account="auth_tokens.parent_id"),
                (hashed_token,),
            )

            if not rows:
                # Clear stale cache entry if it exists
                if cached_session:
                    self._delete_session_from_cache(session_token)
                return False, None

            row = rows[0]
            parent_id = row[0] if isinstance(row, tuple) else row["parent_id"]
            expires_str = row[1] if isinstance(row, tuple) else row["expires_at"]

            # Check if token is expired
            try:
                expires_at = datetime.fromisoformat(expires_str)
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at < datetime.now(timezone.utc):
                    return False, None
            except ValueError as e:
                logger.warning(f"Failed to parse token expiration time: {e}")

            session_data = {
                "parent_id": parent_id,
                "session_token": session_token,
                "expires_at": expires_str,  # Include expiry for cache validation
            }

            # Cache it (Redis or fallback) - only if not already cached
            if not cached_session:
                self._set_session_in_cache(session_token, session_data)

            return True, parent_id

        except DB_ERRORS as e:
            logger.error(f"Session validation failed: {e}")
            return False, None

    def validate_session(
        self, session_token: str
    ) -> Tuple[bool, Optional[AuthSession]]:
        """
        Validate a session token and return AuthSession object

        Args:
            session_token: Session token to validate

        Returns:
            Tuple of (is_valid: bool, session: Optional[AuthSession])
        """
        is_valid, parent_id = self.validate_session_token(session_token)

        if not is_valid or not parent_id:
            return False, None

        # Get parent info for email (decrypt from encrypted_email, never read plaintext)
        try:
            rows = self.db.execute_query(
                "SELECT encrypted_email, role FROM accounts WHERE parent_id = ?",
                (parent_id,),
            )
            encrypted = rows[0]["encrypted_email"] if rows else None
            email = get_email_crypto().decrypt_email(encrypted) if encrypted else None
            role = rows[0]["role"] if rows else "parent"
        except (KeyError, IndexError, TypeError) as e:
            logger.warning(
                "Could not retrieve role/email for session (parent_id=%s): %s",
                parent_id,
                e,
            )
            email = None
            role = "parent"
        except DB_ERRORS as e:
            logger.error(
                f"Database error retrieving role/email for session (parent_id={parent_id}): {e}"
            )
            email = None
            role = "parent"

        # Create AuthSession object
        session = AuthSession(
            user_id=parent_id,
            role=role,
            session_token=session_token,
            email=email,
            created_at=datetime.now(timezone.utc).isoformat(),
        )

        return True, session

    def email_is_free(self, parent_id: str, new_email: str) -> bool:
        """True when this account may have this address. Raises on a database error."""
        if not re.match(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$", new_email):
            logger.warning(f"Invalid email format: {mask_email(new_email)}")
            return False

        if is_contact_address(new_email):
            logger.warning("Refused the address in SAFETY_CONTACT_EMAIL for an account")
            return False

        if self.db.execute_query(
            "SELECT parent_id FROM accounts WHERE email_hash = ? AND parent_id != ?",
            (get_email_crypto().hash_email(new_email), parent_id),
        ):
            logger.warning("Email already in use")
            return False
        return True

    def update_parent_email(self, parent_id: str, new_email: str) -> bool:
        """
        Give the account an address that its owner has shown to read
        (core/auth_email_change.py)

        Returns:
            bool: False when this account can't have the address

        Raises on a database error.
        """
        if not self.email_is_free(parent_id, new_email):
            return False

        new_hash, new_encrypted = get_email_crypto().prepare_email_for_storage(
            new_email
        )

        # First, so that no link outlives the address it was sent to.
        end_mailed_links(self.db, parent_id)

        # Update email_hash and encrypted_email; clear plaintext email column
        self.db.execute_write(
            "UPDATE accounts SET email = NULL, email_hash = ?, encrypted_email = ?, "
            "email_verified = TRUE WHERE parent_id = ?",
            (new_hash, new_encrypted, parent_id),
        )

        logger.info(f"Email updated for parent {parent_id[:8]}...")
        return True

    def get_user_info(self, user_id: str) -> Optional[Dict]:
        """
        Get user information

        Args:
            user_id: User identifier

        Returns:
            User info dictionary or None
        """
        try:
            result = self.db.execute_read(
                """
                SELECT parent_id, username, encrypted_email, created_at, last_login, role, email_verified
                FROM accounts WHERE parent_id = ?
                """,
                (user_id,),
            )

            if not result:
                return None

            row = result[0]
            if isinstance(row, tuple):
                (
                    parent_id,
                    username,
                    encrypted_email,
                    created_at,
                    last_login,
                    role,
                    email_verified,
                ) = row
            else:
                parent_id = row["parent_id"]
                username = row["username"]
                encrypted_email = row["encrypted_email"]
                created_at = row["created_at"]
                last_login = row["last_login"]
                try:
                    role = row["role"]
                except (KeyError, IndexError, TypeError):
                    role = "parent"
                try:
                    email_verified = row["email_verified"]
                except (KeyError, IndexError, TypeError):
                    email_verified = False

            # Decrypt email from encrypted_email; never read plaintext column
            email = (
                get_email_crypto().decrypt_email(encrypted_email)
                if encrypted_email
                else None
            )

            return {
                "user_id": parent_id,
                "parent_id": parent_id,
                "username": username,
                "email": email,
                "role": role or "parent",
                "created_at": created_at,
                "last_login": last_login,
                "email_verified": bool(email_verified),
            }

        except DB_ERRORS as e:
            logger.error(f"Failed to get user info: {e}")
            return None

    def generate_password_reset_token(
        self, email: str
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Generate password reset token

        Args:
            email: User's email address

        Returns:
            Tuple: (success, token, error_message)
        """
        try:
            # Look up user by email hash
            email_crypto = get_email_crypto()
            email_hash = email_crypto.hash_email(email)

            result = self.db.execute_read(
                "SELECT parent_id FROM accounts WHERE email_hash = ?", (email_hash,)
            )

            if not result:
                # Don't reveal if email exists - return success anyway for security
                logger.warning("Password reset requested for non-existent email")
                return True, None, None

            user_id = (
                result[0]["parent_id"] if isinstance(result[0], dict) else result[0][0]
            )

            # Invalidate any existing password reset tokens for this user
            self.db.execute_write(
                """
                UPDATE auth_tokens
                SET is_valid = FALSE
                WHERE user_id = ? AND token_type = 'password_reset' AND is_valid = TRUE
                """,
                (user_id,),
            )

            # Generate secure random token
            token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            token_id = f"reset_{secrets.token_hex(8)}"

            # Token expires in 1 hour (shorter for security)
            created_at = datetime.now(timezone.utc)
            expires_at = created_at + timedelta(hours=1)

            # Store token
            self.db.execute_write(
                """
                INSERT INTO auth_tokens (token_id, user_id, token_type, token_hash, created_at, expires_at)
                VALUES (?, ?, 'password_reset', ?, ?, ?)
                """,
                (
                    token_id,
                    user_id,
                    token_hash,
                    created_at.isoformat(),
                    expires_at.isoformat(),
                ),
            )

            logger.info(f"Password reset token generated for user: {user_id}")
            return True, token, None

        except DB_ERRORS as e:
            logger.error(f"Failed to generate password reset token: {e}")
            return False, None, str(e)

    def cleanup_expired_sessions(self) -> int:
        """
        Clean up expired sessions

        Returns:
            Number of sessions cleaned up
        """
        try:
            now = datetime.now(timezone.utc).isoformat()

            # Delete expired sessions
            result = self.db.execute_write(
                "DELETE FROM auth_tokens WHERE expires_at < ? OR is_valid = FALSE",
                (now,),
            )

            count = result if result else 0
            logger.info(f"Cleaned up {count} expired sessions")
            return count

        except DB_ERRORS as e:
            logger.error(f"Session cleanup failed: {e}")
            return 0


# Create a default auth_manager instance for tests and runtime convenience.
try:
    from storage.database import db_manager as default_db_manager

    auth_manager = AuthenticationManager(default_db_manager)
except ImportError:
    # Fall back to an in-memory manager if DB not available during import
    auth_manager = AuthenticationManager(db_manager=None)
