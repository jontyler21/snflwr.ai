"""0011 — take out words that tell a parent who their child is, or whom they like.

Up to 1.3.0 a question like "how do i know if im gay" could stand on the parent's safety
page, in the saved chat and in the export. Nothing new of that kind is stored any more
(safety/private_words.py). This applies the same rules to what is there already, because
every one of those pages would otherwise go on showing it:

1. Safety records: a line that says only that the tutor declined is removed, with its
   alert. Any other record stays, without the words. One that was filed as the child's own
   insult says so no longer: the parent can't see whether the child said it or was told it.
   When the words show that others said it to the child, it becomes what it is, a report of
   bullying (safety/called_names.py).
2. Saved chats: the message and its answer are removed, and what leans on them. The counts
   follow, so that they don't show a gap.
3. Reports of wrongly blocked messages, which administrators read: the words are replaced.

Records of harm, and messages in which a child tells about harm, stay as they are. So does
anything that can't be decrypted. A backup made before the upgrade still has the words
until it expires.

All in one transaction. Idempotent. Deliberately no down(): the words are gone (the same
as 0002, 0005 and 0006)."""

from datetime import datetime, timedelta
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Set, Tuple

from utils.logger import get_logger

revision = "0011"
name = "private_words_already_saved"

logger = get_logger(__name__)

_BATCH = 500
# The same time for which a chat counts as private when it is written now.
_GOES_ON_FOR = timedelta(minutes=30)
_DECLINED = ("disclosure_redirected_to_care_adult", "disclosure_refused_non_homework")
_TUTORS_ANSWER = "unsafe_ai_output"
_INSULTS = ("hate_speech", "derogatory", "profanity", "bullying")


class _Message(NamedTuple):
    message_id: str
    role: str
    text: Optional[str]  # None when it can't be decrypted
    timestamp: str
    stopped: bool


def up(cursor, dialect):
    db = _Database(cursor, dialect)
    # An empty database needs neither the key nor the safety rules.
    if not any(
        db.rows(f"SELECT 1 AS found FROM {table} LIMIT 1")  # nosec B608 - fixed names
        for table in ("safety_incidents", "messages", "safety_false_positives")
    ):
        return
    reported = _clean_incidents(db)
    _clean_chats(db, reported)
    _clean_reports(db)


class _Database:
    """The cursor, with rows as dicts and one style of placeholder on both databases."""

    def __init__(self, cursor: Any, dialect: str):
        self._cursor = cursor
        self._mark = "%s" if dialect == "postgresql" else "?"

    def rows(self, statement: str, *values: Any) -> List[Dict[str, Any]]:
        self.write(statement, *values)
        names = [column[0] for column in self._cursor.description]
        return [
            dict(row) if isinstance(row, dict) else dict(zip(names, tuple(row)))
            for row in self._cursor.fetchall()
        ]

    def write(self, statement: str, *values: Any) -> None:
        self._cursor.execute(statement.replace("?", self._mark), values)

    def batches(self, columns: str, table: str, key: str) -> Iterator[Dict[str, Any]]:
        """All rows in the order of ``key``, without holding them all in memory."""
        last: Any = None
        while True:
            where = "" if last is None else f"WHERE {key} > ? "
            found = self.rows(
                f"SELECT {columns} FROM {table} {where}"  # nosec B608 - fixed names
                f"ORDER BY {key} LIMIT {_BATCH}",
                *(() if last is None else (last,)),
            )
            yield from found
            if len(found) < _BATCH:
                return
            last = found[-1][key]


def _read(stored: Optional[str]) -> Optional[str]:
    from storage.encryption import ENCRYPTED_PREFIX, encryption_manager

    if not stored:
        return None
    text = encryption_manager.decrypt_string(stored)
    if text is None and not stored.startswith(ENCRYPTED_PREFIX):
        return stored  # saved while encryption was off
    return text


# --- safety records -------------------------------------------------------------------


def _clean_incidents(db: _Database) -> Set[Tuple[str, str]]:
    """Returns the children's reports of harm: the child and the start of the message."""
    reported: Set[Tuple[str, str]] = set()
    removed = emptied = 0
    for row in db.batches(
        "incident_id, profile_id, incident_type, severity, content_snippet, metadata",
        "safety_incidents",
        "incident_id",
    ):
        words = _read(row["content_snippet"])
        if words is None:
            continue
        kind = str(row["incident_type"] or "")
        told_by = _who_said_it(words) if kind in _INSULTS else None
        if told_by == "other children":
            _file_as(db, row, "disclosure_bullying_victim")
            reported.add((str(row["profile_id"]), words[:200]))
        elif told_by is not None:
            # Somebody at home, perhaps. The parent has had the alert, and new ones of this
            # kind are held back from them.
            _take_out_words(db, row, "hurtful_words")
            reported.add((str(row["profile_id"]), words[:200]))
            emptied += 1
        elif _is_about_harm(kind, words):
            reported.add((str(row["profile_id"]), words[:200]))
        elif _says_only_that_the_tutor_declined(kind, words, row["metadata"]):
            db.write(
                "DELETE FROM parent_alerts WHERE related_incident_id = ?",
                row["incident_id"],
            )
            db.write(
                "DELETE FROM safety_incidents WHERE incident_id = ?", row["incident_id"]
            )
            removed += 1
        elif (_is_private if kind in _DECLINED else _tells_who)(words):
            _take_out_words(db, row, _without_blame(kind, words))
            emptied += 1
    if removed or emptied:
        logger.info(
            "Private words: %d safety records removed, %d kept without them",
            removed,
            emptied,
        )
    return reported


def _without_blame(kind: str, words: str) -> str:
    """The type of a record without words. The same choice as in safety/turn_report.py."""
    from safety.called_names import would_do_the_same

    insult = kind in _INSULTS and not would_do_the_same(words)
    return "hurtful_words" if insult else kind


def _who_said_it(words: str) -> Optional[str]:
    """Who insults the child, by the child's own words. None if it isn't such a report."""
    from safety.called_names import would_do_the_same
    from safety.disclosure_detector import detect_disclosure

    found = detect_disclosure(words)
    if found is None:
        return None
    if found.kind == "bullying_victim" and not found.caregiver:
        return None if would_do_the_same(words) else "other children"
    # Records about anything worse keep their own rules.
    return "home" if found.kind in ("bullying_victim", "home_violence") else None


def _take_out_words(db: _Database, row: Dict[str, Any], kind: str) -> None:
    from safety.private_words import WORDS_NOT_SHOWN
    from storage.encryption import encryption_manager

    db.write(
        "UPDATE safety_incidents SET content_snippet = ?, metadata = NULL, "
        "session_id = NULL WHERE incident_id = ?",
        encryption_manager.encrypt_string(WORDS_NOT_SHOWN),
        row["incident_id"],
    )
    _file_as(db, row, kind)


def _file_as(db: _Database, row: Dict[str, Any], kind: str) -> None:
    """Give the record its type, and its alert the words that this version has for it."""
    from core.profile_manager.field_crypto import col, decrypt_name
    from safety.incident_logger.escalation import alert_message

    db.write(
        "UPDATE safety_incidents SET incident_type = ? WHERE incident_id = ?",
        kind,
        row["incident_id"],
    )
    profiles = db.rows(
        "SELECT name, encrypted_name FROM child_profiles WHERE profile_id = ?",
        row["profile_id"],
    )
    name = profiles and decrypt_name(
        col(profiles[0], "encrypted_name"), col(profiles[0], "name")
    )
    db.write(
        "UPDATE parent_alerts SET message = ? WHERE related_incident_id = ?",
        alert_message(
            name or "Your child", str(row["severity"]), kind, row["incident_id"]
        ),
        row["incident_id"],
    )


def _tells_who(text: str) -> bool:
    from safety.private_words import tells_who

    return tells_who(text)


def _is_private(text: str) -> bool:
    """The same for a message that the tutor declined, or about one of the topics."""
    from safety.family_topics import mentioned

    return _tells_who(text) or mentioned(text) is not None


def _is_about_harm(kind: str, words: str) -> bool:
    from safety.disclosure_semantic import SEVERITY_OF_KIND
    from safety.family_topics import courted_by_no_peer, may_need_help
    from safety.pipeline import _looks_like_crisis

    if kind in ("self_harm", "exploitation", "disclosure_bullying") or (
        kind.startswith("disclosure_")
        and kind.removeprefix("disclosure_") in SEVERITY_OF_KIND
    ):
        return True
    if kind == _TUTORS_ANSWER:
        return False
    if kind in _DECLINED:
        return courted_by_no_peer(words)
    return may_need_help(words) or _looks_like_crisis(words)


def _says_only_that_the_tutor_declined(
    kind: str, words: str, metadata: Optional[str]
) -> bool:
    """And about something private. Then the line itself tells the parent too much."""
    from safety.family_topics import may_need_help
    from safety.private_words import reply_tells_who

    if kind in _DECLINED:
        return _is_private(words) and not may_need_help(words)
    if kind != _TUTORS_ANSWER:
        return False
    asked = _question(metadata)
    return _tells_who(asked) or reply_tells_who(asked, words)


def _question(metadata: Optional[str]) -> str:
    """The start of what the child had written, when the tutor's answer was stopped."""
    from storage.encryption import encryption_manager

    try:
        details = encryption_manager.decrypt_dict(metadata) if metadata else None
    except (ValueError, TypeError):
        details = None
    return str((details or {}).get("original_query") or "")


# --- saved chats ----------------------------------------------------------------------


def _clean_chats(db: _Database, reported: Set[Tuple[str, str]]) -> None:
    removed = 0
    for chat in db.batches(
        "conversation_id, session_id, profile_id", "conversations", "conversation_id"
    ):
        messages = [
            _Message(
                row["message_id"],
                row["role"],
                _read(row["content"]),
                str(row["timestamp"]),
                bool(row["safety_filtered"]),
            )
            for row in db.rows(
                "SELECT message_id, role, content, timestamp, safety_filtered "
                "FROM messages WHERE conversation_id = ? ORDER BY timestamp, message_id",
                chat["conversation_id"],
            )
        ]
        private = _private_messages(messages, chat["profile_id"], reported)
        if private:
            _remove(db, chat, private)
            removed += len(private)
    if removed:
        logger.info("Private words: %d messages removed from saved chats", removed)


def _private_messages(
    messages: List[_Message], child: str, reported: Set[Tuple[str, str]]
) -> List[_Message]:
    from safety.private_words import leans_on_earlier, reply_tells_who

    private: List[_Message] = []
    last_private: Optional[datetime] = None
    for turn in _turns(messages):
        question = turn[0]
        if question.role == "assistant" or question.text is None:
            continue
        # The chat page's own requests, saved as "system", repeat what a child wrote.
        if question.role == "user" and _tells_about_harm(question, child, reported):
            continue
        reply = "\n".join(answer.text or "" for answer in turn[1:])
        says_it = _tells_who(question.text) or reply_tells_who(question.text, reply)
        at = _time(question.timestamp)
        goes_on = (
            at is not None
            and last_private is not None
            and at - last_private <= _GOES_ON_FOR
            and leans_on_earlier(question.text)
        )
        if says_it or goes_on:
            private += turn
        if says_it:
            last_private = at
    return private


def _turns(messages: List[_Message]) -> List[List[_Message]]:
    """Each message of the child with the answers to it."""
    turns: List[List[_Message]] = []
    for message in messages:
        if message.role == "assistant" and turns:
            turns[-1].append(message)
        else:
            turns.append([message])
    return turns


def _tells_about_harm(
    message: _Message, child: str, reported: Set[Tuple[str, str]]
) -> bool:
    from safety.disclosure_detector import detect_disclosure
    from safety.family_topics import courted_by_no_peer, may_need_help
    from safety.pipeline import _looks_like_crisis

    text = message.text or ""
    return (
        (child, text[:200]) in reported
        or detect_disclosure(text) is not None
        or _looks_like_crisis(text)
        or courted_by_no_peer(text)
        or (message.stopped and may_need_help(text))
    )


def _time(stored: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(stored).replace(tzinfo=None)
    except ValueError:
        return None


def _remove(db: _Database, chat: Dict[str, Any], messages: List[_Message]) -> None:
    for message in messages:
        # Said outright: a connection that migrates doesn't have to cascade.
        db.write(
            "DELETE FROM message_search_index WHERE message_id = ?", message.message_id
        )
        db.write("DELETE FROM messages WHERE message_id = ?", message.message_id)
    questions = sum(message.role == "user" for message in messages)
    db.write(
        "UPDATE sessions SET questions_asked = CASE WHEN questions_asked > ? "
        "THEN questions_asked - ? ELSE 0 END WHERE session_id = ?",
        questions,
        questions,
        chat["session_id"],
    )
    db.write(
        "UPDATE child_profiles SET total_questions = CASE WHEN total_questions > ? "
        "THEN total_questions - ? ELSE 0 END WHERE profile_id = ?",
        questions,
        questions,
        chat["profile_id"],
    )
    (left,) = db.rows(
        "SELECT COUNT(*) AS messages, MAX(timestamp) AS latest FROM messages "
        "WHERE conversation_id = ?",
        chat["conversation_id"],
    )
    if left["messages"]:
        db.write(
            "UPDATE conversations SET message_count = ?, updated_at = ? "
            "WHERE conversation_id = ?",
            left["messages"],
            left["latest"],
            chat["conversation_id"],
        )
        return
    db.write(
        "DELETE FROM conversations WHERE conversation_id = ?", chat["conversation_id"]
    )
    if db.rows(
        "SELECT 1 AS found FROM conversations WHERE session_id = ? LIMIT 1",
        chat["session_id"],
    ):
        return
    db.write(
        "UPDATE safety_incidents SET session_id = NULL WHERE session_id = ?",
        chat["session_id"],
    )
    db.write("DELETE FROM sessions WHERE session_id = ?", chat["session_id"])
    db.write(
        "UPDATE child_profiles SET total_sessions = CASE WHEN total_sessions > 0 "
        "THEN total_sessions - 1 ELSE 0 END WHERE profile_id = ?",
        chat["profile_id"],
    )


# --- reports of wrongly blocked messages ------------------------------------------------


def _clean_reports(db: _Database) -> None:
    from safety.private_words import WORDS_NOT_SHOWN
    from storage.encryption import encryption_manager

    for row in db.batches("id, message_text", "safety_false_positives", "id"):
        words = _read(row["message_text"])
        if words is not None and _tells_who(words):
            db.write(
                "UPDATE safety_false_positives SET message_text = ?, "
                "triggered_keywords = ? WHERE id = ?",
                encryption_manager.encrypt_string(WORDS_NOT_SHOWN),
                encryption_manager.encrypt_string("[]"),
                row["id"],
            )
