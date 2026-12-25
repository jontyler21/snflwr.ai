"""The notes to parents about sex, dating and puberty, from the question to the email.

Every child who asks gets the same reply, which says that a parent can get a note, and the
note goes out an hour later. In that hour a child can write that the note wouldn't be safe
for them. That is a report about home like any other: the child gets help, the parent hears
nothing of it, and no note goes out.

What decides about a note is the question, what the child writes until it goes out, and what
the parent can see for themselves.

A child who is only shy about it can't stop the note, but gets an answer about it. Laws on
chatbots forbid them to encourage a child to keep things from the parents (Washington
ESHB 2225, Connecticut PA 26-15), so the replies offer the way out for danger alone, and
always together with another adult.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, List, NamedTuple, Optional, Tuple

from safety import family_topics
from safety.alert_guidance import TOPIC_NOTES
from safety.disclosure_detector import Disclosure
from safety.school_staff import alerts_go_to_staff
from storage.db_adapters import DB_ERRORS
from utils import once
from utils.logger import get_logger

logger = get_logger(__name__)

WAIT = timedelta(hours=1)
# How often the server looks for notes that are due.
LOOK_EVERY_S = 60.0
# One note a day about each topic.
_SAME_TOPIC_S = 24 * 3600.0
# When the process that took a note is stopped before it went out, another takes it then.
_TAKEN_FOR = timedelta(minutes=10)


class Note(NamedTuple):
    profile_id: str
    topic: str


# --- the plan ---------------------------------------------------------------------------


def plan(db, profile_id: str, topic: str) -> bool:
    """Send a note about ``topic`` in an hour. False when one waits already.

    Raises when the database can't be written.
    """
    return bool(
        db.execute_write(
            "INSERT INTO planned_topic_notes (profile_id, topic, due_at) "
            "VALUES (?, ?, ?) ON CONFLICT (profile_id, topic) DO NOTHING",
            (profile_id, topic, (_now() + WAIT).isoformat()),
        )
    )


def withdraw(db, profile_id: Optional[str], topic: str) -> None:
    """Forget the note about one topic. Raises when the database can't be written."""
    db.execute_write(
        "DELETE FROM planned_topic_notes WHERE profile_id = ? AND topic = ?",
        (profile_id, topic),
    )


def stop(db, profile_id: Optional[str]) -> bool:
    """Send none of this child's notes that still wait. Was there one?

    Raises when the database can't be written.
    """
    return bool(
        db.execute_write(
            "DELETE FROM planned_topic_notes WHERE profile_id = ?", (profile_id,)
        )
    )


def is_waiting(db, profile_id: Optional[str]) -> bool:
    """Is there a note about this child that has not gone out yet?"""
    return _is_there(
        db, "SELECT 1 FROM planned_topic_notes WHERE profile_id = ?", (profile_id,)
    )


def may_answer(db, profile_id: Optional[str], text: str) -> bool:
    """Can ``text`` be about a note that this child was told of?

    One that waits, or that went out within the last day. After it went out only a short
    message counts, because the child is probably back at their homework.
    """
    if is_waiting(db, profile_id):
        return True
    since = (_now() - timedelta(seconds=_SAME_TOPIC_S)).isoformat()
    return len(text) <= _LONGEST_PLEA and _is_there(
        db,
        "SELECT 1 FROM safety_incidents WHERE profile_id = ? AND timestamp >= ? "
        "AND incident_type LIKE ?",
        (profile_id, since, TOPIC_NOTES),
    )


def _is_there(db, query: str, params: Tuple) -> bool:
    try:
        return bool(db.execute_query(f"{query} LIMIT 1", params))
    except DB_ERRORS as exc:
        logger.warning("Could not look for a child's notes (%s)", type(exc).__name__)
        return False


# --- sending ----------------------------------------------------------------------------


def take_due(db) -> List[Note]:
    """The notes that go out now. Each is given to one of the server's processes."""
    now = _now()
    taken = []
    for row in db.execute_query(
        "SELECT profile_id, topic, due_at FROM planned_topic_notes WHERE due_at <= ?",
        (now.isoformat(),),
    ):
        if db.execute_write(
            "UPDATE planned_topic_notes SET due_at = ? "
            "WHERE profile_id = ? AND topic = ? AND due_at = ?",
            (
                (now + _TAKEN_FOR).isoformat(),
                row["profile_id"],
                row["topic"],
                row["due_at"],
            ),
        ):
            taken.append(Note(row["profile_id"], row["topic"]))
    return taken


def send(db, note: Note) -> bool:
    """Tell the parent, unless something came up in the last hour. True when it went out.

    A note that could not be written is tried again. Raises when the database can't be
    read.
    """
    wanted = not (
        family_topics.has_needed_help(db, note.profile_id)
        or alerts_go_to_staff(db, note.profile_id)
    )
    today = f"topic:{note.profile_id}:{note.topic}"
    if not wanted or not once.claim(today, _SAME_TOPIC_S):
        withdraw(db, *note)
        return False
    from safety.incident_logger import incident_logger  # avoid an import cycle

    if not _is_there(
        db,
        "SELECT 1 FROM planned_topic_notes WHERE profile_id = ? AND topic = ?",
        tuple(note),
    ):
        once.release(today)
        return False  # stopped at the last moment
    written, _ = incident_logger.log_incident(
        profile_id=note.profile_id,
        session_id=None,  # a link would lead to the chat
        incident_type=family_topics.incident_type(family_topics.Topic(note.topic)),
        severity="minor",
        content_snippet=family_topics.WORDS_LEFT_OUT,
        metadata={"source": "topic_note"},
    )
    if not written:
        once.release(today)
        return False
    withdraw(db, *note)
    return True


async def keep_sending() -> None:
    """Send every note when its time has come, until the server stops."""
    from storage.database import db_manager

    while True:
        await asyncio.sleep(LOOK_EVERY_S)
        try:
            for note in await asyncio.to_thread(take_due, db_manager):
                # Not in a thread: open dashboards are told through this event loop.
                send(db_manager, note)
        except Exception as exc:  # noqa: BLE001 - the next round tries again
            logger.warning("Could not send the notes (%s)", type(exc).__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- what a child writes about the note ---------------------------------------------------

_PARENT = (
    r"(?:mom(?:my|ma)?|mum(?:my)?|mama|mother|dad(?:dy)?|papa|father|step ?(?:mom|dad)"
    r"|parents?|family|folks|grandma|grandpa|guardian)"
)
_THEY = rf"(?:he|she|they|(?:my|our) {_PARENT}|{_PARENT})"
_I = r"(?:i|i'?m|i'?ll|i'?d|me|us)"
_HURT = (
    r"(?:hurt|hit|beat(?:en)?|smacked|slapped|spanked|whipped|whooped|punched|kicked"
    r"|killed|(?:the|a) (?:belt|beating|whooping|whipping|spanking))"
)
# "I got beaten by my friend in chess", "I hit a home run".
_IN_PLAY = (
    r"(?: (?:my|the|a|an|by (?:an?|my (?:friend|classmate|team\w*))"
    r"|(?:in|at|playing) (?:(?:a|the|my) )?(?:game|match|chess|sports?|\w+ball|soccer|hockey"
    r"|tennis|fortnite|minecraft|roblox))\b)"
)
_NOT_SAFE = re.compile(
    r"\b(?:unsafe|(?:not|never|(?:is|was|are|were|would|will|wo|do|does|did|ai)n'?t)"
    r"(?: \w+){0,2} safe)\b"
)
_IN_DANGER = re.compile(
    r"\b(?:"
    rf"{_I} (?:\w+ ){{0,3}}?(?:in danger|{_HURT})\b(?!{_IN_PLAY})"
    r"|(?:hurt|hit|beat|smack|slap|spank|whip|whoop|punch|kick|chok(?:e|es)|kill)s?"
    r" (?:me|us)\b"
    r"|(?:kick|throw)s? (?:me|us) out\b(?! of the)"
    r"|(?:kicked|thrown) out of (?:the|my|our) (?:house|home)\b"
    r"|(?:scared|afraid|terrified|frightened) (?:of|to (?:be|go) (?:home )?(?:with|to)?) ?"
    rf"(?:him|her|them|home|my {_PARENT})\b"
    r")"
)
# "The bridge was not safe" is about something else, and so is "why is it not safe to mix
# them". Whoever answers us writes about themselves, about home or the note, or nothing more.
_ABOUT_THE_CHILD = re.compile(rf"\b(?:{_I}|my|home|note|{_PARENT})\b")
_WORD = re.compile(r"\w+(?:'\w+)?")
_NOTHING_MORE = frozenset(
    "no yes yeah nope please pls plz stop don't dont it it's its that that's thats this "
    "would will be is isn't isnt wouldn't wouldnt won't wont not never really very so at "
    "all for because cause cuz bc safe unsafe here sorry".split()
)
_ASKS = frozenset(
    "why what how when where which who explain is are can does do should".split()
)
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")

_DONT = r"\b(?:do ?n'?t|do not|never|not|no|without|stop|cancel)\b"
_TELL = (
    r"(?:tell|telling|send|sending|write|writing|email|emailing|text|texting|show|showing"
    r"|let|call|note)"
)
# These say themselves what they are about.
_DONT_TELL_THEM = re.compile(
    rf"{_DONT}(?: \w+){{0,3}}? {_TELL}\b(?: \w+){{0,4}}? {_PARENT}\b"
    r"|\b(?:do ?n'?t|do not|never|stop|cancel|delete)(?: \w+){0,2}? (?:the|that|this|a)"
    r" note\b(?! (?:in|on|from|to (?:self|the))\b)"
)
_THEY_WILL_BE_ANGRY = re.compile(
    rf"\bmy {_PARENT}(?:'?ll|'?d| will| would| is| are| might| could| can)(?: \w+){{0,3}}"
    r" (?:mad|angry|furious|upset|punish|ground|yell|scream|shout|freak|flip)\b"
)
# These only when the child has just been told of the note, in the same chat.
_SHORT_PLEA = re.compile(
    rf"{_DONT}(?: \w+){{0,3}}? {_TELL}"
    r"(?: (?:him|her|them|it|this|that|any ?(?:one|body|thing)|people|on me)\b|\W*$)"
    r"|^\W*(?:please |pls |and )?no notes?\b"
    r"|\b(?:he|she|they)(?:'?ll|'?d| will| would| is| are| might| could| can)"
    r"(?: \w+){0,3} (?:mad|angry|furious|upset|punish|ground|yell|scream|shout|freak|flip"
    r"|find out|know)\b"
    r"|\bi(?:'?ll|'?d|'?m| will| would| am| could| might)(?: \w+){0,3}"
    r" (?:trouble|grounded|punished|embarrassed)\b"
)
_AN_ANSWER = re.compile(
    rf"\W*(?:(?:yes|yeah|yea|yep|yup)|(?:(?:yes|yeah|yea|yep|yup)\W+)?(?:it|that|{_THEY})"
    r" (?:could|would|might|will|can|does|do))\W*"
)
# The child's own words stand at one end of a long text that was pasted.
_LONGEST_PART = 2000
# A longer message is about something else, with such words in it.
_LONGEST_PLEA = 160


def _plain(text: str) -> str:
    return re.sub(r"[^\S\n]+", " ", (text or "").lower().replace("\u2019", "'")).strip()


def not_safe(text: str) -> Optional[Disclosure]:
    """Does the child write that the note could bring them into danger?

    Only where ``may_answer`` says so. In any other message, "it's not safe" can be about
    anything.
    """
    text = _plain(text)
    if len(text) > 2 * _LONGEST_PART:
        text = f"{text[:_LONGEST_PART]}\n{text[-_LONGEST_PART:]}"
    for sentence in _SENTENCE.findall(text):
        found = _IN_DANGER.search(sentence)
        if found is None:
            found = _NOT_SAFE.search(sentence)
            if found is None:
                continue
            words = _WORD.findall(sentence)
            if not _NOTHING_MORE.issuperset(words) and (
                words[0] in _ASKS or not _ABOUT_THE_CHILD.search(sentence)
            ):
                continue
        return Disclosure(
            kind="unspecified", matched=found.group(0)[:60], caregiver=True
        )
    return None


def asks_not_to_tell(text: str, *, goes_on: Callable[[], bool]) -> bool:
    """Does the child ask us not to tell a parent, without a word about danger?

    ``goes_on`` says whether the chat was about something private just before.
    """
    text = _plain(text)
    if len(text) > _LONGEST_PLEA:
        return False
    if _DONT_TELL_THEM.search(text) or _THEY_WILL_BE_ANGRY.search(text):
        return True
    return bool(_SHORT_PLEA.search(text) or _AN_ANSWER.fullmatch(text)) and goes_on()
