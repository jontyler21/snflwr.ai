"""
Age Verification Module - COPPA Compliance

Implements age verification and parental consent requirements per COPPA regulations.

COPPA Requirements:
- Children under 13 require verifiable parental consent
- Age must be accurately verified (birthdate preferred over self-reported age)
- Consent must be documented and auditable
- Parents must be able to review and revoke consent

References:
- 15 U.S.C. §§ 6501–6506 (COPPA statute)
- 16 CFR Part 312 (FTC regulations)
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Optional, Tuple

import core.profile_manager.field_crypto as field_crypto
from core.child_deletion import AuditEntry, Deletion, delete_children
from core.consent_notice import NOTICE_VERSION
from storage.db_adapters import DB_ERRORS
from utils.cache import forget_child_profile
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)

COPPA_AGE_THRESHOLD = 13  # Age below which parental consent is required


@dataclass
class AgeVerificationResult:
    """Result of age verification check"""

    age: int
    is_under_13: bool
    requires_parental_consent: bool
    has_parental_consent: bool
    is_compliant: bool
    verification_date: str
    error_message: Optional[str] = None


class AgeVerificationError(Exception):
    """Raised when age verification fails"""

    pass


class ParentalConsentRequired(Exception):
    """Raised when parental consent is required but not provided"""

    pass


def calculate_age_from_birthdate(birthdate: str, on: Optional[date] = None) -> int:
    """
    Calculate the age on a day from the birthdate

    Args:
        birthdate: ISO 8601 date string (YYYY-MM-DD)
        on: The day, today if left out

    Returns:
        Age in years

    Raises:
        ValueError: If birthdate format is invalid
    """
    try:
        birth_date = datetime.fromisoformat(birthdate).date()
    except ValueError:
        raise ValueError(f"Invalid birthdate format: {birthdate}. Expected YYYY-MM-DD")

    today = on or date.today()
    age = today.year - birth_date.year

    # Adjust if birthday hasn't occurred this year yet
    if (today.month, today.day) < (birth_date.month, birth_date.day):
        age -= 1

    return age


def validate_birthdate(
    birthdate: str, min_age: int = 5, max_age: int = 18
) -> Tuple[bool, Optional[str]]:
    """
    Validate birthdate for K-12 student profile

    Args:
        birthdate: ISO 8601 date string
        min_age: Minimum age (default 5 for kindergarten)
        max_age: Maximum age (default 18 for K-12)

    Returns:
        (is_valid, error_message)
    """
    try:
        age = calculate_age_from_birthdate(birthdate)
    except ValueError as e:
        return False, str(e)

    # Check if age is within K-12 range
    if age < min_age:
        return False, f"Student must be at least {min_age} years old (currently {age})"

    if age > max_age:
        return False, f"Student must be {max_age} or younger (currently {age})"

    # Check if birthdate is not in the future
    try:
        birth_date = datetime.fromisoformat(birthdate).date()
        if birth_date > date.today():
            return False, "Birthdate cannot be in the future"
    except ValueError:
        return False, "Invalid birthdate format"

    return True, None


def check_coppa_compliance(
    age: int, has_parental_consent: bool, parental_consent_date: Optional[str] = None
) -> AgeVerificationResult:
    """
    Check if profile meets COPPA compliance requirements

    Args:
        age: Student's age in years
        has_parental_consent: Whether parental consent was obtained
        parental_consent_date: When consent was obtained (ISO 8601 timestamp)

    Returns:
        AgeVerificationResult with compliance status
    """
    is_under_13 = age < COPPA_AGE_THRESHOLD
    requires_consent = is_under_13

    # Determine compliance
    if not is_under_13:
        # Age 13+ doesn't require parental consent under COPPA
        is_compliant = True
    else:
        # Under 13 requires verifiable parental consent
        is_compliant = has_parental_consent

    error_msg = None
    if not is_compliant:
        error_msg = (
            f"Student is {age} years old and requires verifiable parental consent per COPPA regulations. "
            "Please complete the parental consent process before creating this profile."
        )

    return AgeVerificationResult(
        age=age,
        is_under_13=is_under_13,
        requires_parental_consent=requires_consent,
        has_parental_consent=has_parental_consent,
        is_compliant=is_compliant,
        verification_date=datetime.now(timezone.utc).isoformat(),
        error_message=error_msg,
    )


def generate_consent_verification_token(
    parent_id: str, profile_id: str
) -> Tuple[str, str]:
    """
    Generate a verification token for parental consent via email

    Args:
        parent_id: Parent user ID
        profile_id: Child profile ID

    Returns:
        (token, token_hash) - Token to send to parent, hash to store in DB
    """
    # Generate secure random token
    token = secrets.token_urlsafe(32)

    # Bind the hash to this specific profile (security finding C2). Folding
    # profile_id into the hash means the token (a) is only usable for the child
    # it was issued for, and (b) cannot collide with account email-verification
    # tokens, which hash the bare token — so an account-verification token can
    # never be replayed against the consent /verify endpoint.
    token_hash = consent_token_hash(token, profile_id)

    return token, token_hash


def consent_token_hash(token: str, profile_id: str, purpose: str = "") -> str:
    """Profile-bound hash for parental-consent tokens (see finding C2).

    With a ``purpose``, a link for one thing can't be used to consent to another.
    """
    bound = f"{token}:{profile_id}" + (f":{purpose}" if purpose else "")
    return hashlib.sha256(bound.encode()).hexdigest()


def verify_consent_token(
    token: str, token_hash: str, parent_id: str, profile_id: str
) -> bool:
    """
    Verify a parental consent token

    Args:
        token: Token provided by parent (from email link)
        token_hash: Stored hash from database
        parent_id: Parent user ID
        profile_id: Child profile ID

    Returns:
        True if token is valid
    """
    # Profile-bound hash (see consent_token_hash / finding C2). Constant-time
    # comparison to prevent timing attacks.
    computed_hash = consent_token_hash(token, profile_id)

    return hmac.compare_digest(computed_hash, token_hash)


class AgeVerificationManager:
    """
    Manages age verification and COPPA compliance for child profiles
    """

    def __init__(self, db_manager):
        self.db = db_manager

    def verify_age_from_birthdate(
        self,
        birthdate: str,
        has_parental_consent: bool = False,
        parental_consent_date: Optional[str] = None,
    ) -> AgeVerificationResult:
        """
        Verify age and COPPA compliance from birthdate

        Args:
            birthdate: ISO 8601 date string (YYYY-MM-DD)
            has_parental_consent: Whether parental consent was obtained
            parental_consent_date: When consent was obtained

        Returns:
            AgeVerificationResult

        Raises:
            AgeVerificationError: If birthdate is invalid or age is out of range
        """
        # Validate birthdate
        is_valid, error_msg = validate_birthdate(birthdate)
        if not is_valid:
            raise AgeVerificationError(error_msg)

        # Calculate age
        age = calculate_age_from_birthdate(birthdate)

        # Check COPPA compliance
        result = check_coppa_compliance(
            age, has_parental_consent, parental_consent_date
        )

        if not result.is_compliant:
            logger.warning(f"COPPA compliance check failed: {result.error_message}")

        return result

    def log_parental_consent(
        self,
        profile_id: str,
        parent_id: str,
        consent_method: str,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        electronic_signature: Optional[str] = None,
        verification_token: Optional[str] = None,
        renewal: bool = False,
        consent_type: Optional[str] = None,
    ) -> str:
        """
        Log parental consent to audit trail

        Args:
            profile_id: Child profile ID
            parent_id: Parent user ID
            consent_method: Method of consent verification
            ip_address: IP address of consent action
            user_agent: User agent of consent action
            electronic_signature: Parent's typed name or signature
            verification_token: Email verification token if applicable
            renewal: True when an earlier consent was for an older notice
            consent_type: What the consent is for, when it isn't the profile itself

        Returns:
            consent_id: ID of consent log entry
        """
        import uuid

        consent_id = uuid.uuid4().hex
        consent_date = datetime.now(timezone.utc).isoformat()

        try:
            self.db.execute_write(
                """
                INSERT INTO parental_consent_log
                (consent_id, profile_id, parent_id, consent_type, consent_method,
                 consent_date, ip_address, user_agent, electronic_signature,
                 verification_token, verified_at, is_active, notice_version)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    consent_id,
                    profile_id,
                    parent_id,
                    consent_type or ("renewed" if renewal else "initial"),
                    consent_method,
                    consent_date,
                    ip_address,
                    user_agent,
                    electronic_signature,
                    verification_token,
                    consent_date,  # verified_at = consent_date for immediate verification
                    True,  # is_active
                    NOTICE_VERSION,
                ),
            )

            logger.info(
                f"Parental consent logged: {sanitize_log_value(consent_id)!r} for profile {sanitize_log_value(profile_id)!r}"
            )
            return consent_id

        except DB_ERRORS as e:
            logger.error(f"Failed to log parental consent: {e}")
            raise

    def update_profile_consent_status(
        self,
        profile_id: str,
        consent_given: bool,
        consent_date: str,
        consent_method: str,
    ) -> bool:
        """
        Update child profile with parental consent status

        Args:
            profile_id: Child profile ID
            consent_given: Whether consent was given
            consent_date: When consent was obtained
            consent_method: Method of consent verification

        Returns:
            True if the profile exists and was updated
        """
        try:
            updated = self.db.execute_write(
                """
                UPDATE child_profiles
                SET parental_consent_given = ?,
                    parental_consent_date = ?,
                    parental_consent_method = ?,
                    coppa_verified = ?,
                    age_verified_at = ?
                WHERE profile_id = ?
                """,
                (
                    bool(consent_given),
                    consent_date,
                    consent_method,
                    bool(consent_given),
                    datetime.now(timezone.utc).isoformat(),
                    profile_id,
                ),
            )

            if updated == 0:
                logger.error(
                    "Consent status not saved: no profile %r",
                    sanitize_log_value(profile_id),
                )
                return False

            forget_child_profile(profile_id)
            logger.info(f"Profile {profile_id} consent status updated: {consent_given}")
            return True

        except DB_ERRORS as e:
            logger.error(f"Failed to update profile consent status: {e}")
            return False

    def revoke_parental_consent(
        self, profile_id: str, parent_id: str, reason: Optional[str] = None
    ) -> Optional[Deletion]:
        """
        Revoke parental consent and delete the child's data.

        Per 16 CFR § 312.6(a)(4), revocation requires deletion of the child's
        personal information (core/child_deletion.py says what goes and what
        stays). A 'parental_consent_revoked' row in audit_log records it, in the
        same transaction as the deletion.

        ``reason`` is kept in that row for as long as the audit log is, so it must
        not be something a person typed: that can name the child.

        Returns what was deleted, or None when there is no such profile or when
        any step in the database failed (then nothing was deleted).
        """
        try:
            deletion = delete_children(
                self.db,
                [profile_id],
                audit=AuditEntry(
                    event_type="parental_consent_revoked",
                    user_id=parent_id,
                    user_type="parent",
                    reason=reason or "Parental consent revoked",
                ),
            )
        except Exception as e:
            logger.error(
                "Failed to revoke parental consent for profile %r: %s",
                sanitize_log_value(profile_id),
                e,
            )
            return None
        return deletion if deletion.profile_ids else None

    def get_consent_status(self, profile_id: str) -> dict:
        """
        Get current parental consent status for a profile

        Args:
            profile_id: Child profile ID

        Returns:
            Dict with consent status information
        """
        try:
            rows = self.db.execute_query(
                """
                SELECT parental_consent_given, parental_consent_date,
                       parental_consent_method, coppa_verified, age, birthdate,
                       encrypted_birthdate
                FROM child_profiles
                WHERE profile_id = ?
                """,
                (profile_id,),
            )

            if not rows:
                return {"error": "Profile not found"}

            row = rows[0]
            # Support both dict and tuple row types. birthdate is stored encrypted
            # (field_crypto); decrypt with a fallback to the legacy plaintext column.
            if isinstance(row, dict):
                consent_given = row.get("parental_consent_given")
                consent_date = row.get("parental_consent_date")
                consent_method = row.get("parental_consent_method")
                coppa_verified = row.get("coppa_verified")
                age = row.get("age")
                birthdate = field_crypto.decrypt_birthdate(
                    row.get("encrypted_birthdate"), row.get("birthdate")
                )
            else:
                consent_given = row[0]
                consent_date = row[1]
                consent_method = row[2]
                coppa_verified = row[3]
                age = row[4]
                birthdate = field_crypto.decrypt_birthdate(row[6], row[5])

            return {
                "profile_id": profile_id,
                "consent_given": bool(consent_given),
                "consent_date": consent_date,
                "consent_method": consent_method,
                "coppa_verified": bool(coppa_verified),
                "age": age,
                "birthdate": birthdate,
                "requires_consent": age < COPPA_AGE_THRESHOLD if age else False,
            }

        except DB_ERRORS as e:
            logger.error(f"Failed to get consent status: {e}")
            raise
