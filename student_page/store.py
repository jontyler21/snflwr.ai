"""Students, who is signed in, and their chats.

One SQLite file, encrypted as a whole with SQLCipher (AES-256), like the file of
snflwr-api, but with a key of its own. Without the key not even a name can be read.

No function here gives one student's chat to another person, and none lists chats
without a student: what an adult may read is decided by snflwr-api alone.
"""

import hashlib
import logging
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Iterator, Optional, Sequence

from sqlcipher3 import dbapi2 as sqlcipher

logger = logging.getLogger(__name__)

# What the database raises when it can't do its work.
DatabaseFailed = sqlcipher.Error

# The name of a chat until snflwr-api has named it.
NEW_CHAT = "New chat"

_LONGEST_NAME = 200

# How long a student stays signed in on a device, as before: four weeks.
SIGN_IN_LASTS = 28 * 24 * 3600

# How long a chat is kept after it was last used: 180 days. Parents are told so, and
# snflwr-api keeps its own copy as long (CONVERSATION_RETENTION_DAYS in config.py).
CHATS_LAST = 180 * 24 * 3600

# How many old chats are deleted at once. Students wait for less than a moment then.
_OLD_CHATS_AT_ONCE = 100

# How many seconds to wait for another process that is writing.
_PATIENCE = 10.0

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS students (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        snflwr_user TEXT NOT NULL UNIQUE,
        layout TEXT NOT NULL CHECK (layout IN ('young', 'teen')),
        password_hash TEXT,
        is_open INTEGER NOT NULL DEFAULT 1,
        created_at INTEGER NOT NULL
    ) STRICT""",
    """CREATE TABLE IF NOT EXISTS sign_ins (
        token_hash BLOB PRIMARY KEY,
        student_id TEXT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        ends_at INTEGER NOT NULL
    ) STRICT""",
    "CREATE INDEX IF NOT EXISTS sign_ins_of_student ON sign_ins(student_id)",
    """CREATE TABLE IF NOT EXISTS chats (
        id TEXT PRIMARY KEY,
        student_id TEXT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        used_at INTEGER NOT NULL
    ) STRICT""",
    "CREATE INDEX IF NOT EXISTS chats_of_student ON chats(student_id, used_at DESC)",
    "CREATE INDEX IF NOT EXISTS chats_by_age ON chats(used_at)",
    """CREATE TABLE IF NOT EXISTS messages (
        position INTEGER PRIMARY KEY,
        chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        text TEXT NOT NULL,
        is_whole INTEGER NOT NULL,
        written_at INTEGER NOT NULL
    ) STRICT""",
    "CREATE INDEX IF NOT EXISTS messages_of_chat ON messages(chat_id, position)",
)


class StoreError(Exception):
    """The message is for the person who runs the program."""


class WrongKey(StoreError):
    pass


class Taken(StoreError):
    pass


class Layout(StrEnum):
    """How the page looks for a student."""

    YOUNG = "young"  # big buttons, few words, everything can be read aloud
    TEEN = "teen"  # compact, with the earlier chats beside the open one


@dataclass(frozen=True)
class Student:
    id: str
    name: str
    # The id under which snflwr-api knows them.
    snflwr_user: str
    layout: Layout


@dataclass(frozen=True)
class Account:
    """What snflwr-api may know of a student's account. It holds nothing of the chats."""

    name: str
    layout: Layout
    # False while the student may not chat.
    is_open: bool


@dataclass(frozen=True)
class ChatInList:
    id: str
    title: str
    used_at: int


@dataclass(frozen=True)
class Message:
    # "user" or "assistant", the words that the interface of snflwr-api has for the two.
    role: str
    text: str
    # False for an answer that the student stopped or that broke off.
    whole: bool


@dataclass(frozen=True)
class Turn:
    """A chat to which the student has just added a message."""

    chat_id: str
    is_new: bool
    # Everything in the chat, the new message last.
    messages: list[Message]


class Store:
    """One connection. Its user takes care that only one thread at a time is in here."""

    def __init__(self, file: Path, key: bytes) -> None:
        file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Made here, so that it is never readable for others. SQLite gives the files that
        # it keeps beside this one the same permissions.
        file.touch(mode=0o600)
        self._file = file
        # Changes begin and end in _change() only.
        self._db = sqlcipher.connect(
            str(file), timeout=_PATIENCE, isolation_level=None, check_same_thread=False
        )
        try:
            self._open(key)
        except BaseException:
            self._db.close()
            raise

    def _open(self, key: bytes) -> None:
        if len(key) != 32:
            raise ValueError("the key needs 32 bytes")
        # SQLCipher would choose the salt by chance when it makes the file. Two processes
        # that open a new file at the same time would then each have their own, and one
        # could not read what the other wrote. The key is random and used for this file
        # only, so a salt that follows from it is as good. A file that has content also
        # has its salt, which is another one after a backup was put back.
        salt = b""
        if not self._file.stat().st_size:
            salt = hashlib.sha256(b"snflwr.ai student page" + key).digest()[:16]
        self._db.execute(f"PRAGMA key = \"x'{key.hex()}{salt.hex()}'\"")
        if not self._db.execute("PRAGMA cipher_version").fetchone():
            raise StoreError(
                "this SQLite can't encrypt, so no chat may be saved with it"
            )
        self._keep_a_log()
        for setting in (
            "foreign_keys = ON",
            "synchronous = NORMAL",
            # What is deleted is overwritten in the file.
            "secure_delete = ON",
            "temp_store = MEMORY",
        ):
            self._db.execute(f"PRAGMA {setting}")
        with self._change():
            for statement in _SCHEMA:
                self._db.execute(statement)

    def _keep_a_log(self) -> None:
        """Let others read while something is written.

        SQLite doesn't wait by itself when another process opens the same new file in
        this moment.
        """
        end = time.monotonic() + _PATIENCE
        while True:
            try:
                self._db.execute("PRAGMA journal_mode = WAL")
                return
            except sqlcipher.OperationalError as problem:
                if "locked" not in str(problem) or time.monotonic() > end:
                    raise
            except sqlcipher.DatabaseError as problem:
                raise WrongKey(
                    "STUDENT_PAGE_KEY is not the key that the saved chats were made with, "
                    "or their file is damaged"
                ) from problem
            time.sleep(0.02)

    @contextmanager
    def _change(self) -> Iterator[None]:
        # A change that begins by reading would fail at once if another process, such as
        # one that adds a student, wrote in between. So it takes its turn right away.
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def _one(self, query: str, *values: Any) -> Optional[tuple]:
        return self._db.execute(query, values).fetchone()

    def close(self) -> None:
        self._db.close()

    def check(self) -> None:
        """Raise when the file can't be read."""
        self._one("SELECT COUNT(*) FROM students")

    # -- students ------------------------------------------------------------------------

    def add_student(
        self,
        name: str,
        snflwr_user: str,
        layout: Layout,
        password_hash: Optional[str],
    ) -> None:
        """Without a hash, the password is the one that they have in Open WebUI."""
        name = new_name(name)
        with self._change():
            if self._one("SELECT 1 FROM students WHERE snflwr_user = ?", snflwr_user):
                raise Taken("this student has an account already")
            self._refuse_a_name_in_use(name, snflwr_user)
            self._db.execute(
                "INSERT INTO students"
                " (id, name, snflwr_user, layout, password_hash, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (_id(), name, snflwr_user, str(layout), password_hash, _now()),
            )

    def change_account(
        self,
        snflwr_user: str,
        *,
        name: Optional[str] = None,
        layout: Optional[Layout] = None,
        password_hash: Optional[str] = None,
        is_open: Optional[bool] = None,
    ) -> bool:
        """Change what is given. False when this student has no account.

        A new password and closing the account end every sign-in.
        """
        with self._change():
            if not self._one(
                "SELECT 1 FROM students WHERE snflwr_user = ?", snflwr_user
            ):
                return False
            if name is not None:
                name = new_name(name)
                self._refuse_a_name_in_use(name, snflwr_user)
            self._db.execute(
                "UPDATE students SET name = COALESCE(?, name),"
                " layout = COALESCE(?, layout),"
                " password_hash = COALESCE(?, password_hash),"
                " is_open = COALESCE(?, is_open) WHERE snflwr_user = ?",
                (name, layout and str(layout), password_hash, is_open, snflwr_user),
            )
            if password_hash is not None or is_open is False:
                self._db.execute(
                    "DELETE FROM sign_ins WHERE student_id ="
                    " (SELECT id FROM students WHERE snflwr_user = ?)",
                    (snflwr_user,),
                )
            return True

    def _refuse_a_name_in_use(self, name: str, snflwr_user: str) -> None:
        if self._one(
            "SELECT 1 FROM students WHERE name = ? AND snflwr_user <> ?",
            name,
            snflwr_user,
        ):
            raise Taken("this name is already used")

    def account(self, snflwr_user: str) -> Optional[Account]:
        row = self._one(
            "SELECT name, layout, is_open FROM students WHERE snflwr_user = ?",
            snflwr_user,
        )
        return Account(row[0], Layout(row[1]), bool(row[2])) if row else None

    def remove_student(self, snflwr_user: str) -> bool:
        """Delete the student, their sign-ins and their chats. False when there was none."""
        deleted = self._db.execute(
            "DELETE FROM students WHERE snflwr_user = ?", (snflwr_user,)
        )
        self._forget_what_was_deleted()
        return deleted.rowcount == 1

    def delete_chats_of(self, snflwr_user: str) -> bool:
        """Delete every chat of a student. False when they have no account."""
        self._db.execute(
            "DELETE FROM chats WHERE student_id ="
            " (SELECT id FROM students WHERE snflwr_user = ?)",
            (snflwr_user,),
        )
        self._forget_what_was_deleted()
        return self.account(snflwr_user) is not None

    def _forget_what_was_deleted(self) -> None:
        if not self.clear_log():
            logger.warning(
                "what was deleted is still in the log beside the file, because another "
                "program reads it. The page clears the log within the hour"
            )

    def student_named(self, name: str) -> Optional[tuple[Student, Optional[str]]]:
        """The student with this name, and the hash of their password, if it is known.

        Also when the account is closed: ``sign_in`` finds that out.
        """
        row = self._one(
            "SELECT id, name, snflwr_user, layout, password_hash"
            " FROM students WHERE name = ?",
            name,
        )
        return (_student(row[:4]), row[4]) if row else None

    # -- signing in ----------------------------------------------------------------------

    def sign_in(self, student_id: str) -> Optional[str]:
        """Sign a student in, and give the secret that their browser keeps.

        None when the account is closed.
        """
        token = secrets.token_hex(32)
        added = self._db.execute(
            "INSERT INTO sign_ins SELECT ?, id, ? FROM students WHERE id = ? AND is_open",
            (_hash_of(token), _now() + SIGN_IN_LASTS, student_id),
        )
        return token if added.rowcount == 1 else None

    def sign_out(self, token: str) -> None:
        self._db.execute(
            "DELETE FROM sign_ins WHERE token_hash = ?", (_hash_of(token),)
        )

    def signed_in(self, token: str) -> Optional[Student]:
        row = self._one(
            "SELECT id, name, snflwr_user, layout FROM students WHERE id ="
            " (SELECT student_id FROM sign_ins WHERE token_hash = ? AND ends_at > ?)",
            _hash_of(token),
            _now(),
        )
        return _student(row) if row else None

    # -- chats ---------------------------------------------------------------------------

    def chats(self, student_id: str) -> list[ChatInList]:
        rows = self._db.execute(
            "SELECT id, title, used_at FROM chats WHERE student_id = ?"
            " ORDER BY used_at DESC, rowid DESC",
            (student_id,),
        )
        return [ChatInList(*row) for row in rows]

    def messages(self, student_id: str, chat_id: str) -> Optional[list[Message]]:
        """The messages of a chat, or None when this student has no such chat."""
        if not self._is_chat_of(student_id, chat_id):
            return None
        return self._messages_of(chat_id)

    def add_question(
        self, student_id: str, chat_id: Optional[str], text: str
    ) -> Optional[Turn]:
        """Add what a student wrote to one of their chats, or to a new one.

        None when ``chat_id`` isn't a chat of theirs, or when their account was closed or
        deleted in this moment.
        """
        with self._change():
            if not self._one(
                "SELECT 1 FROM students WHERE id = ? AND is_open", student_id
            ):
                return None
            is_new = chat_id is None
            if chat_id is None:
                chat_id = _id()
                self._db.execute(
                    "INSERT INTO chats VALUES (?, ?, ?, ?)",
                    (chat_id, student_id, NEW_CHAT, _now()),
                )
            elif not self._is_chat_of(student_id, chat_id):
                return None
            self._add_message(chat_id, "user", text, True)
            return Turn(chat_id, is_new, self._messages_of(chat_id))

    def bring_chat(
        self,
        snflwr_user: str,
        chat: ChatInList,
        messages: Sequence[Message],
    ) -> Optional[bool]:
        """Add a whole chat that the student had elsewhere.

        False when it is here already, and None when they have no account. Raises Taken
        when another student has a chat with this id.
        """
        with self._change():
            student = self._one(
                "SELECT id FROM students WHERE snflwr_user = ?", snflwr_user
            )
            if student is None:
                return None
            owner = self._one("SELECT student_id FROM chats WHERE id = ?", chat.id)
            if owner is not None:
                if owner != student:
                    raise Taken("another student has a chat with this id")
                return False
            self._db.execute(
                "INSERT INTO chats VALUES (?, ?, ?, ?)",
                (chat.id, student[0], chat.title, chat.used_at),
            )
            self._db.executemany(
                "INSERT INTO messages (chat_id, role, text, is_whole, written_at)"
                " VALUES (?, ?, ?, ?, ?)",
                [(chat.id, m.role, m.text, m.whole, chat.used_at) for m in messages],
            )
            return True

    def add_answer(self, chat_id: str, text: str, whole: bool) -> None:
        with self._change():
            # The student may have been removed while the tutor was writing.
            if self._one("SELECT 1 FROM chats WHERE id = ?", chat_id):
                self._add_message(chat_id, "assistant", text, whole)

    def name_chat(self, chat_id: str, title: str) -> None:
        self._db.execute("UPDATE chats SET title = ? WHERE id = ?", (title, chat_id))

    # -- what is too old -----------------------------------------------------------------

    def delete_old_chats(self) -> int:
        """Delete some of the chats that nobody has used for too long.

        Returns how many there were. Call it until there are none.
        """
        deleted = self._db.execute(
            "DELETE FROM chats WHERE id IN"
            " (SELECT id FROM chats WHERE used_at < ? ORDER BY used_at LIMIT ?)",
            (_now() - CHATS_LAST, _OLD_CHATS_AT_ONCE),
        )
        return deleted.rowcount

    def delete_old_sign_ins(self) -> None:
        self._db.execute("DELETE FROM sign_ins WHERE ends_at <= ?", (_now(),))

    def clear_log(self) -> bool:
        """Remove what was deleted also from the log that SQLite keeps beside the file.

        False when another program was using it. Then it has to be tried again.
        """
        still_in_use = self._one("PRAGMA wal_checkpoint(TRUNCATE)")
        return still_in_use is not None and not still_in_use[0]

    # -- within a chat -------------------------------------------------------------------

    def _is_chat_of(self, student_id: str, chat_id: str) -> bool:
        return bool(
            self._one(
                "SELECT 1 FROM chats WHERE id = ? AND student_id = ?",
                chat_id,
                student_id,
            )
        )

    def _messages_of(self, chat_id: str) -> list[Message]:
        rows = self._db.execute(
            "SELECT role, text, is_whole FROM messages WHERE chat_id = ? ORDER BY position",
            (chat_id,),
        )
        return [Message(role, text, bool(whole)) for role, text, whole in rows]

    def _add_message(self, chat_id: str, role: str, text: str, whole: bool) -> None:
        self._db.execute(
            "INSERT INTO messages (chat_id, role, text, is_whole, written_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (chat_id, role, text, whole, _now()),
        )
        self._db.execute("UPDATE chats SET used_at = ? WHERE id = ?", (_now(), chat_id))


def new_name(typed: str) -> str:
    """The name for a new account. Raises StoreError when nobody can have it."""
    name = sign_in_name(typed)
    if len(name) > _LONGEST_NAME or not any(letter.isalnum() for letter in name):
        raise StoreError(
            f"a name needs a letter or a digit, and at most {_LONGEST_NAME} characters"
        )
    return name


def sign_in_name(typed: str) -> str:
    """``Maya ``, ``maya`` and ``maya@snflwr.local`` are the same student."""
    return typed.strip().lower().removesuffix("@snflwr.local")


def _student(row: tuple) -> Student:
    return Student(row[0], row[1], row[2], Layout(row[3]))


def _now() -> int:
    return int(time.time())


def _id() -> str:
    return secrets.token_hex(16)


def _hash_of(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
