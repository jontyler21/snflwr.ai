import platform
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Sequence, Tuple

from core import local_day
from storage.db_adapters import DB_ERRORS
from utils.cache import cached
from utils.logger import get_logger, sanitize_log_value

logger = get_logger(__name__)


def _parse_time(value) -> Optional[datetime]:
    """A stored timestamp as an aware datetime (naive ones are UTC), or None."""
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _minutes_between(start, end) -> Optional[int]:
    start, end = _parse_time(start), _parse_time(end)
    if start is None or end is None:
        return None
    return max(0, int((end - start).total_seconds() // 60))


@dataclass
class Session:
    session_id: str
    profile_id: Optional[str]
    parent_id: Optional[str] = None
    session_type: str = "student"
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    duration_minutes: Optional[int] = None
    questions_asked: int = 0
    platform: Optional[str] = None
    last_activity: Optional[str] = None

    @property
    def is_active(self) -> bool:
        return self.ended_at is None

    @property
    def is_idle(self) -> bool:
        """Open, but unused for longer than the idle timeout. Nothing closes a
        session when the child walks away, so an open one may be long over."""
        from config import SESSION_CONFIG

        seen = _parse_time(self.last_activity)
        idle = timedelta(minutes=SESSION_CONFIG.get("idle_timeout_minutes", 30))
        return (
            self.ended_at is None
            and seen is not None
            and datetime.now(timezone.utc) - seen > idle
        )

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "profile_id": self.profile_id,
            "parent_id": self.parent_id,
            "session_type": self.session_type,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "duration_minutes": self.duration_minutes,
            "questions_asked": self.questions_asked,
            "platform": self.platform,
            "last_activity": self.last_activity,
            "is_active": self.is_active and not self.is_idle,
        }


class SessionError(Exception):
    pass


class SessionLimitError(SessionError):
    pass


class SessionTimeoutError(SessionError):
    pass


class SessionManager:
    """Session manager that persists sessions to the SQLite database."""

    @property
    def idle_after(self) -> timedelta:
        from config import SESSION_CONFIG

        return timedelta(minutes=SESSION_CONFIG.get("idle_timeout_minutes", 30))

    def __init__(self, db_manager=None):
        self.db = db_manager
        self._session_lock = threading.Lock()

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def create_session(
        self,
        profile_id: Optional[str] = None,
        parent_id: Optional[str] = None,
        session_type: str = "student",
        enforce_daily_count: bool = True,
    ) -> Session:
        # Acquire lock for entire check-and-create operation to prevent race conditions
        with self._session_lock:
            # Enforce concurrent (one active per profile) and daily limits
            from config import SESSION_CONFIG

            if (
                profile_id is not None
                and self.get_active_session(profile_id) is not None
            ):
                raise SessionLimitError("Profile already has an active session")

            if enforce_daily_count and profile_id is not None and self.db is not None:
                today_count = self.get_sessions_today_count(profile_id)
                if today_count >= SESSION_CONFIG.get("max_sessions_per_day", 5):
                    raise SessionLimitError("Daily session limit reached")

            session_id = uuid.uuid4().hex
            started_at = self._now_iso()
            plat = platform.system()

            # Persist to DB if available — fail loudly if write fails
            # so we never return a session that wasn't actually saved
            if self.db is not None:
                insert_sql = (
                    "INSERT INTO sessions (session_id, profile_id, parent_id, session_type, started_at, ended_at, duration_minutes, questions_asked, platform)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                )
                params = (
                    session_id,
                    profile_id,
                    parent_id,
                    session_type,
                    started_at,
                    None,
                    None,
                    0,
                    plat,
                )
                try:
                    self.db.execute_write(insert_sql, params)
                except DB_ERRORS as e:
                    logger.error(
                        f"Failed to persist session {session_id!r} to database: {e}"
                    )
                    raise SessionError(
                        "Could not create session: database write failed"
                    ) from e

            return Session(
                session_id=session_id,
                profile_id=profile_id,
                parent_id=parent_id,
                session_type=session_type,
                started_at=started_at,
                ended_at=None,
                duration_minutes=None,
                questions_asked=0,
                platform=plat,
            )

    def _row_to_session(self, row) -> Optional[Session]:
        if row is None:
            return None

        def _safe(col):
            try:
                return row[col]
            except (KeyError, IndexError, TypeError) as e:
                logger.debug(f"Column '{col}' not found in row: {e}")
                return None

        return Session(
            session_id=_safe("session_id"),
            profile_id=_safe("profile_id"),
            parent_id=_safe("parent_id"),
            session_type=_safe("session_type"),
            started_at=_safe("started_at"),
            ended_at=_safe("ended_at"),
            duration_minutes=_safe("duration_minutes"),
            questions_asked=_safe("questions_asked") or 0,
            platform=_safe("platform"),
            last_activity=_safe("last_activity"),
        )

    def get_session(self, session_id: str) -> Optional[Session]:
        if self.db is None:
            return None
        rows = self.db.execute_query(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        )
        if not rows:
            return None
        return self._row_to_session(rows[0])

    def get_active_session(self, profile_id: str) -> Optional[Session]:
        if self.db is None:
            return None
        rows = self.db.execute_query(
            "SELECT * FROM sessions WHERE profile_id = ? AND ended_at IS NULL ORDER BY started_at DESC LIMIT 1",
            (profile_id,),
        )
        if not rows:
            return None
        return self._row_to_session(rows[0])

    def get_profile_sessions(self, profile_id: str, limit: int = 100) -> List[Session]:
        if self.db is None:
            return []
        rows = self.db.execute_query(
            "SELECT * FROM sessions WHERE profile_id = ? ORDER BY started_at DESC LIMIT ?",
            (profile_id, limit),
        )
        return [self._row_to_session(r) for r in rows]

    def end_session(self, session_id: str, ended_at: Optional[str] = None) -> bool:
        """End a session now, or at ``ended_at`` if it was over before now."""
        session = self.get_session(session_id)
        if session is None:
            return False
        if not session.is_active:
            return True

        ended_at = ended_at or self._now_iso()
        duration = _minutes_between(session.started_at, ended_at)
        if duration is None:
            logger.warning(
                f"Failed to calculate session duration for {sanitize_log_value(session_id)!r}"
            )

        if self.db is not None:
            try:
                self.db.execute_write(
                    "UPDATE sessions SET ended_at = ?, duration_minutes = ? WHERE session_id = ?",
                    (ended_at, duration, session_id),
                )
            except DB_ERRORS as e:
                logger.error(
                    f"Failed to persist session end for {sanitize_log_value(session_id)!r}: {e}"
                )
                raise SessionError(
                    "Could not end session: database write failed"
                ) from e

        return True

    def session_at(self, profile_id: str, at: datetime) -> Optional[Session]:
        """The session that a child had at ``at``, or a short time before or after it."""
        rows = self.db.execute_query(
            "SELECT * FROM sessions WHERE profile_id = ? AND started_at <= ? "
            "AND COALESCE(last_activity, ended_at, started_at) >= ? "
            "ORDER BY started_at DESC LIMIT 1",
            (
                profile_id,
                (at + self.idle_after).isoformat(),
                (at - self.idle_after).isoformat(),
            ),
        )
        return self._row_to_session(rows[0]) if rows else None

    def spans(self, session_ids: Sequence[str]) -> List[Tuple[str, str, str]]:
        """Each session's child, and the times for which ``session_at`` returns it."""
        found = []
        for session_id in session_ids:
            session = self.get_session(session_id)
            start = _parse_time(session.started_at) if session else None
            if session is None or session.profile_id is None or start is None:
                continue
            end = _parse_time(session.last_activity or session.ended_at) or start
            found.append(
                (
                    session.profile_id,
                    (start - self.idle_after).isoformat(),
                    (end + self.idle_after).isoformat(),
                )
            )
        return found

    def include(self, session: Session, at: datetime) -> None:
        """Stretch a past session to a message that was saved into it late."""
        start = _parse_time(session.started_at) or at
        end = _parse_time(session.last_activity or session.ended_at) or start
        if start <= at <= end:
            return
        first, last = min(start, at).isoformat(), max(end, at).isoformat()
        self.db.execute_write(
            "UPDATE sessions SET started_at = ?, last_activity = ?, "
            "duration_minutes = ?, "
            "ended_at = CASE WHEN ended_at IS NULL THEN NULL ELSE ? END "
            "WHERE session_id = ?",
            (first, last, _minutes_between(first, last), last, session.session_id),
        )

    def add_past_session(
        self, profile_id: str, parent_id: Optional[str], at: datetime
    ) -> Session:
        """Record a session that was over at ``at``. Raises on a database error."""
        session = Session(
            session_id=uuid.uuid4().hex,
            profile_id=profile_id,
            parent_id=parent_id,
            session_type="student",
            started_at=at.isoformat(),
            ended_at=at.isoformat(),
            duration_minutes=0,
            questions_asked=0,
            platform=platform.system(),
            last_activity=at.isoformat(),
        )
        self.db.execute_write(
            "INSERT INTO sessions (session_id, profile_id, parent_id, session_type, "
            "started_at, ended_at, duration_minutes, questions_asked, platform, "
            "last_activity) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session.session_id,
                session.profile_id,
                session.parent_id,
                session.session_type,
                session.started_at,
                session.ended_at,
                session.duration_minutes,
                session.questions_asked,
                session.platform,
                session.last_activity,
            ),
        )
        return session

    def set_span(self, session_id: str, first: str, last: str) -> None:
        """Cut a session down to what happened between ``first`` and ``last``.

        Raises on a database error.
        """
        if self.db is None:
            return
        self.db.execute_write(
            "UPDATE sessions SET last_activity = ?, duration_minutes = ?, "
            "started_at = CASE WHEN started_at < ? THEN ? ELSE started_at END, "
            "ended_at = CASE WHEN ended_at IS NULL THEN NULL ELSE ? END "
            "WHERE session_id = ?",
            (last, _minutes_between(first, last), first, first, last, session_id),
        )

    def record_activity(self, session: Session) -> None:
        """The child used this session just now: extend it to this moment.

        The duration is kept current because an open session is what a parent is
        most likely to be looking at. Raises on a database error.
        """
        if self.db is None:
            return
        now = self._now_iso()
        self.db.execute_write(
            "UPDATE sessions SET last_activity = ?, duration_minutes = ? "
            "WHERE session_id = ? AND ended_at IS NULL",
            (now, _minutes_between(session.started_at, now), session.session_id),
        )

    def increment_question_count(self, session_id: str) -> bool:
        if self.db is None:
            return False
        try:
            self.db.execute_write(
                "UPDATE sessions SET questions_asked = COALESCE(questions_asked,0) + 1 WHERE session_id = ?",
                (session_id,),
            )
        except DB_ERRORS as e:
            logger.error(
                f"Failed to increment question count for session {session_id!r}: {e}"
            )
            return False
        return True

    def get_session_duration(self, session_id: str) -> Optional[int]:
        session = self.get_session(session_id)
        if session is None:
            return None
        if session.duration_minutes is not None:
            return session.duration_minutes
        # active session: compute from now (UTC)
        try:
            started = datetime.fromisoformat(session.started_at)
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            return int((datetime.now(timezone.utc) - started).total_seconds() // 60)
        except (ValueError, TypeError) as e:
            logger.warning(
                f"Failed to compute duration for active session {session_id}: {e}"
            )
            return None

    # Helpers used by tests to manipulate timestamps
    def _update_last_activity(self, session_id: str, iso_ts: str):
        if self.db is None:
            return False
        # Add last_activity column if missing is handled elsewhere; store into sessions.last_activity
        try:
            self.db.execute_write(
                "UPDATE sessions SET last_activity = ? WHERE session_id = ?",
                (iso_ts, session_id),
            )
            return True
        except DB_ERRORS as e:
            logger.error(
                f"Failed to update last_activity for session {session_id}: {e}"
            )
            return False

    def update_activity(self, session_id: str):
        """Public method used by tests to mark activity now."""
        return self._update_last_activity(session_id, self._now_iso())

    def _update_session_start(self, session_id: str, iso_ts: str):
        if self.db is None:
            return False
        try:
            self.db.execute_write(
                "UPDATE sessions SET started_at = ? WHERE session_id = ?",
                (iso_ts, session_id),
            )
            return True
        except DB_ERRORS as e:
            logger.error(f"Failed to update session start time for {session_id}: {e}")
            return False

    def _set_session_duration(self, session_id: str, minutes: int) -> bool:
        if self.db is None:
            return False
        try:
            self.db.execute_write(
                "UPDATE sessions SET duration_minutes = ? WHERE session_id = ?",
                (minutes, session_id),
            )
            return True
        except DB_ERRORS as e:
            logger.error(f"Failed to set session duration for {session_id}: {e}")
            return False

    def get_sessions_today_count(self, profile_id: str) -> int:
        if self.db is None:
            return 0
        rows = self.db.execute_query(
            "SELECT COUNT(*) as count FROM sessions WHERE profile_id = ? AND started_at >= ?",
            (profile_id, local_day.day_start().isoformat()),
        )
        return rows[0]["count"] if rows else 0

    def check_daily_time_limit(self, profile_id: str):
        # returns (can_start: bool, remaining_minutes: int)
        if self.db is None:
            return True, 9999

        daily_limit = self.daily_limit_minutes(profile_id)
        if daily_limit is None:
            return (True, 1440)
        remaining = daily_limit - self.get_total_session_time_today(profile_id)
        return (remaining > 0, remaining)

    def daily_limit_minutes(self, profile_id: str) -> Optional[int]:
        """The minutes a day that a parent or a school allows, or None without a limit."""
        daily_limit = 120  # Default
        if self.db is None:
            return None
        try:
            profile_rows = self.db.execute_query(
                "SELECT daily_time_limit_minutes FROM child_profiles WHERE profile_id = ?",
                (profile_id,),
            )
            if profile_rows and len(profile_rows) > 0:
                row = profile_rows[0]
                # Safely extract value whether row is dict or tuple
                if isinstance(row, dict):
                    profile_limit = row.get("daily_time_limit_minutes")
                elif row and len(row) > 0:
                    profile_limit = row[0]
                else:
                    profile_limit = None
                if profile_limit == 0:
                    return None
                if profile_limit is not None and profile_limit > 0:
                    daily_limit = profile_limit
        except DB_ERRORS as e:
            logger.debug(
                f"Failed to get daily time limit for profile {sanitize_log_value(profile_id)!r}, using default: {e}"
            )

        return daily_limit

    def get_total_session_time_today(self, profile_id: str) -> int:
        """Minutes of tutoring since the household's last midnight."""
        if self.db is None:
            return 0
        midnight = local_day.day_start()
        rows = self.db.execute_query(
            "SELECT session_id, started_at, last_activity, ended_at, duration_minutes "
            "FROM sessions WHERE profile_id = ? AND (ended_at IS NULL OR ended_at >= ?)",
            (profile_id, midnight.isoformat()),
        )
        return sum(self._minutes_since(midnight, row) for row in rows)

    def _minutes_since(self, midnight: datetime, row) -> int:
        """How much of one session falls after ``midnight``."""
        session = self._row_to_session(row)
        started = _parse_time(session.started_at) if session else None
        if session is None or started is None:
            return 0
        if session.ended_at is not None and started >= midnight:
            return session.duration_minutes or 0
        if session.ended_at is not None:
            end = session.ended_at
        elif session.is_idle:
            end = session.last_activity  # the break after it is not tutoring time
        else:
            from config import SESSION_CONFIG

            # The cap is for a session whose use was never recorded.
            longest = timedelta(hours=SESSION_CONFIG.get("max_session_hours", 4))
            end = min(datetime.now(timezone.utc), started + longest).isoformat()
        return _minutes_between(max(started, midnight).isoformat(), end) or 0

    @cached(ttl=60, key_prefix="profile_stats")
    def get_profile_statistics(self, profile_id: str) -> dict:
        # total_sessions, total_questions, total_minutes, average_session_minutes
        if self.db is None:
            return {
                "total_sessions": 0,
                "total_questions": 0,
                "total_minutes": 0,
                "average_session_minutes": 0,
            }
        rows = self.db.execute_query(
            "SELECT COUNT(*) as total_sessions, SUM(COALESCE(questions_asked,0)) as total_questions, SUM(COALESCE(duration_minutes,0)) as total_minutes FROM sessions WHERE profile_id = ?",
            (profile_id,),
        )
        if not rows:
            return {
                "total_sessions": 0,
                "total_questions": 0,
                "total_minutes": 0,
                "average_session_minutes": 0,
            }
        r = rows[0]
        total_sessions = int(r["total_sessions"] or 0)
        total_questions = int(r["total_questions"] or 0)
        total_minutes = int(r["total_minutes"] or 0)
        avg = int(total_minutes // total_sessions) if total_sessions > 0 else 0
        return {
            "total_sessions": total_sessions,
            "total_questions": total_questions,
            "total_minutes": total_minutes,
            "average_session_minutes": avg,
        }

    def is_session_timed_out(self, session_id: str) -> bool:
        # Check last_activity then max duration
        session = self.get_session(session_id)
        if session is None:
            return False
        from config import SESSION_CONFIG

        idle_minutes = SESSION_CONFIG.get("idle_timeout_minutes", 30)
        max_hours = SESSION_CONFIG.get("max_session_hours", 4)

        # Check last_activity if present
        rows = self.db.execute_query(
            "SELECT last_activity FROM sessions WHERE session_id = ?", (session_id,)
        )
        last_activity = None
        if rows:
            row = rows[0]
            if isinstance(row, dict):
                last_activity = row.get("last_activity")
            else:
                # Tuple/Row object - just get first column
                last_activity = row[0] if row and row[0] else None
        if last_activity:
            try:
                la = datetime.fromisoformat(last_activity)
                if la.tzinfo is None:
                    la = la.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - la > timedelta(minutes=idle_minutes):
                    return True
            except ValueError as e:
                logger.debug(
                    f"Failed to parse last_activity for session {session_id}: {e}"
                )

        # Check max duration
        try:
            started = datetime.fromisoformat(session.started_at)
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - started > timedelta(hours=max_hours):
                return True
        except ValueError as e:
            logger.debug(f"Failed to check max duration for session {session_id}: {e}")

        return False

    def end_if_timed_out(self, session_id: str) -> bool:
        """End a timed-out session at the moment it was last used.

        Ending it "now" would count the hours since the child left as tutoring.
        Returns False if the session is still in use.
        """
        if not self.is_session_timed_out(session_id):
            return False
        session = self.get_session(session_id)
        return self.end_session(
            session_id,
            ended_at=(session.last_activity or session.started_at) if session else None,
        )

    def cleanup_timed_out_sessions(self) -> int:
        if self.db is None:
            return 0
        # Find sessions that are active and timed out
        rows = self.db.execute_query(
            "SELECT session_id, started_at FROM sessions WHERE ended_at IS NULL"
        )
        cleaned = 0
        for r in rows:
            sid = r["session_id"]
            if self.end_if_timed_out(sid):
                cleaned += 1
        return cleaned

    def recover_orphaned_sessions(self) -> int:
        # End sessions that have been active longer than max_session_hours
        if self.db is None:
            return 0
        from config import SESSION_CONFIG

        max_hours = SESSION_CONFIG.get("max_session_hours", 4)
        rows = self.db.execute_query(
            "SELECT session_id, started_at FROM sessions WHERE ended_at IS NULL"
        )
        recovered = 0
        for r in rows:
            try:
                started = datetime.fromisoformat(r["started_at"])
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - started > timedelta(hours=max_hours):
                    if self.end_session(r["session_id"]):
                        recovered += 1
            except (ValueError, TypeError, *DB_ERRORS) as e:
                _sid = r["session_id"] if r else "unknown"
                logger.warning(f"Failed to recover orphaned session {_sid!r}: {e}")
                continue
        return recovered

    def get_all_active_sessions(self) -> List[Session]:
        if self.db is None:
            return []
        rows = self.db.execute_query(
            "SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY started_at DESC"
        )
        return [self._row_to_session(r) for r in rows]

    def get_session_history(self, profile_id: str, limit: int = 10) -> List[Session]:
        return self.get_profile_sessions(profile_id, limit)

    def get_usage_stats(self, profile_id: str, days: int = 7) -> dict:
        """Get usage statistics for a profile over the given number of days."""
        if self.db is None:
            return {
                "total_sessions": 0,
                "total_questions": 0,
                "total_minutes": 0,
                "days": days,
            }
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        rows = self.db.execute_query(
            "SELECT COUNT(*) as total_sessions, "
            "SUM(COALESCE(questions_asked,0)) as total_questions, "
            "SUM(COALESCE(duration_minutes,0)) as total_minutes "
            "FROM sessions WHERE profile_id = ? AND started_at >= ?",
            (profile_id, cutoff),
        )
        if not rows:
            return {
                "total_sessions": 0,
                "total_questions": 0,
                "total_minutes": 0,
                "days": days,
            }
        r = rows[0]
        return {
            "total_sessions": int(r["total_sessions"] or 0),
            "total_questions": int(r["total_questions"] or 0),
            "total_minutes": int(r["total_minutes"] or 0),
            "days": days,
        }

    def get_messages(self, session_id: str) -> list:
        """Get all messages for a session. Raises a database error."""
        if self.db is None:
            return []
        try:
            # Find conversations for this session, then get their messages
            rows = self.db.execute_query(
                "SELECT conversation_id FROM conversations WHERE session_id = ?",
                (session_id,),
            )
            # Lazily load encryption manager once so Fernet-encrypted messages
            # stored by ConversationStore render as readable transcripts for parents.
            _enc = None
            try:
                from storage.encryption import EncryptionManager

                _enc = EncryptionManager()
            except Exception:
                _enc = None

            def _decrypt_msg(raw):
                if not isinstance(raw, str) or not raw or _enc is None:
                    return raw
                dec = _enc.decrypt_string(raw)
                return dec if dec is not None else raw

            messages = []
            for row in rows:
                conv_id = row["conversation_id"] if isinstance(row, dict) else row[0]
                msg_rows = self.db.execute_query(
                    "SELECT message_id, conversation_id, role, content, timestamp, "
                    "model_used, response_time_ms, tokens_used, safety_filtered "
                    "FROM messages WHERE conversation_id = ? ORDER BY timestamp",
                    (conv_id,),
                )
                for m in msg_rows:
                    if isinstance(m, dict):
                        item = dict(m)
                        item["content"] = _decrypt_msg(item.get("content"))
                        messages.append(item)
                    else:
                        messages.append(
                            {
                                "message_id": m[0],
                                "conversation_id": m[1],
                                "role": m[2],
                                "content": _decrypt_msg(m[3]),
                                "timestamp": m[4],
                                "model_used": m[5],
                                "response_time_ms": m[6],
                                "tokens_used": m[7],
                                "safety_filtered": m[8],
                            }
                        )
            return messages
        except DB_ERRORS as e:
            logger.error(
                f"Failed to get messages for session {sanitize_log_value(session_id)!r}: {e}"
            )
            raise


# Module-level convenience instance — uses db_manager for persistence
# (falls back gracefully to in-memory if database not yet initialized)
try:
    from storage.database import db_manager as _db
except ImportError:
    _db = None
session_manager = SessionManager(_db)
