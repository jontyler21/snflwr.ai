"""Tell one adult outside the home when a child reports harm by somebody at home.

Such a report is held back from the parent account (safety/turn_report.py), so
without this nobody would hear about it. The family names the adult at setup, with
``SAFETY_CONTACT_EMAIL``: a school counselor or a doctor, for example. Not a relative,
because a report can be about one.

That adult must not have an account here. A dashboard parent who is named would be told
that a report exists, which is what holding it back prevents. Accounts refuse the named
address, and it is checked again for each email, because the account can be older. At
home a refused email leaves no trace: startup, the dashboard and ``deploy.sh --status``
warn about the address itself, whether or not a child ever reported anything. In a
school the operator is told.

A school's contact also hears of every other risk of suicide. For a student from the class
list they hear of it instead of the administrator, whose account the student belongs to: a
decision of the project owner (2026-12-24), so that fewer people learn something so private.
The administrator is told after all when the contact can't be (``alert_instead_of_staff``).
A parent whose account the student belongs to is always told. At home nobody but the parent
hears of a risk that has nothing to do with somebody there.

The email says that the child may need help and what to do. It never repeats the
child's words, because it can be forwarded, and because on a home server it is sent
through the family's own mail account.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from functools import partial
from typing import Any, Callable, Dict, Iterator, Optional, Set, Tuple

import core.profile_manager.field_crypto as field_crypto
from config import system_config
from core.contact_address import contact_address, same_mailbox
from core.email_crypto import get_email_crypto
from safety import alerts_to_send
from safety.contact_confirmation import contact_confirmation
from safety.school_staff import alerts_go_to_staff
from storage.database import db_manager
from storage.db_adapters import DB_ERRORS
from utils import once
from utils.logger import get_logger
from utils.try_again import WAITS_S, try_again

logger = get_logger(__name__)

# A child who tells us keeps talking. One message an hour is enough to act on. What is
# written in that hour is not lost: one more email follows when the hour is over. The first
# one can have been a false alarm, and the second message the real report.
REPEAT_AFTER_S = 3600.0
# Unless nobody else hears of it: "I took the pills" must not wait for an hour.
REPEAT_ALONE_AFTER_S = 600.0

# Failed tries in the background before a school hears that nobody could be told. By then
# about 11 minutes have passed.
_TELL_SCHOOL_AFTER = 3
# How often it hears so when the tries go on for days.
_TELL_SCHOOL_DAILY_S = 24 * 3600.0


def _account_addresses() -> Iterator[str]:
    """Every address that a parent or an administrator here signs in or is mailed with."""
    yield from (
        system_config.ADMIN_EMAIL or "",
        system_config.SMTP_USERNAME or "",
        system_config.SMTP_FROM_EMAIL or "",
    )
    yield from _addresses_of_accounts()


def _addresses_of_accounts() -> Iterator[str]:
    crypto = get_email_crypto()
    for row in db_manager.execute_query(
        "SELECT username, email, encrypted_email FROM accounts"
    ):
        yield row["username"] or ""
        yield row["email"] or ""
        if row["encrypted_email"]:
            yield crypto.decrypt_email(row["encrypted_email"]) or ""


def belongs_to_an_account(address: str) -> bool:
    """True when somebody who has an account here would read mail to ``address``.

    Raises when the accounts can't be read, so that the caller has to decide.
    """
    wanted = same_mailbox(address)
    return any(same_mailbox(known) == wanted for known in _account_addresses() if known)


def sent_from_an_account() -> bool:
    """True when somebody who has an account here reads the mailbox that sends emails.

    They could find the email to the safety contact there. Never at a school, whose
    mailbox is run by its staff.
    """
    if system_config.is_school():
        return False
    senders = {
        same_mailbox(address)
        for address in (system_config.SMTP_FROM_EMAIL, system_config.SMTP_USERNAME)
        if address and "@" in address
    }
    return any(same_mailbox(known) in senders for known in _addresses_of_accounts())


class SafetyContact:
    """Sends the notice, at most once an hour for each child, whichever process asks."""

    # How long the dashboard may show an old answer. Emails never use it.
    _REMEMBER_S = 60.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._checked: Tuple[str, float, bool] = ("", 0.0, False)
        # Reports that are tried again from memory, because the database was away.
        self._waiting: Set[str] = set()

    @staticmethod
    def address() -> Optional[str]:
        """The configured address, or None when it is unset or unusable."""
        return contact_address()

    def problem(self) -> Optional[str]:
        """Why no adult would be told, or None.

        "unset", "no_email", "has_account", or "unconfirmed" when nobody knows yet
        whether the address is right.
        """
        address = self.address()
        if address is None:
            return "unset"
        if not system_config.SMTP_ENABLED:
            return "no_email"
        if self._has_account(address):
            return "has_account"
        return "unconfirmed" if contact_confirmation.waiting() else None

    def _has_account(self, address: str) -> bool:
        with self._lock:
            known, until, has_account = self._checked
            if known == address and time.monotonic() < until:
                return has_account
        try:
            has_account = belongs_to_an_account(address)
        except Exception as exc:  # noqa: BLE001 - a notice must not break the page
            logger.warning("accounts could not be read (%s)", type(exc).__name__)
            return False
        with self._lock:
            self._checked = (
                address,
                time.monotonic() + self._REMEMBER_S,
                has_account,
            )
        return has_account

    def notify(
        self,
        profile_id: Optional[str],
        *,
        suicide_risk: bool = False,
        parent_alerted: bool = False,
        by_page: bool = False,
        cannot_wait: bool = False,
    ) -> bool:
        """Tell the contact about this child. True when an email was queued.

        In the hour after another one, the email waits until that hour is over, unless it
        is the first one that ``cannot_wait`` (safety/crisis_risk.py). Not when
        ``by_page`` says that the chat page only sent the child's words again.

        A failure is tried again for days, also when the mail server refuses the email
        later, and after a restart (safety/alerts_to_send.py): nobody else hears of the
        report.

        Never raises, and logs nothing that says a child told us something: on a
        home server the parent can read the logs. That includes a refused address.
        """
        if not profile_id:
            return False
        notice = _Notice(
            profile_id, suicide_risk, parent_alerted, cannot_wait=cannot_wait
        )
        outcome = self._outcome(notice)
        if outcome is _Outcome.TOLD_ALREADY and not by_page:
            self._tell_after_the_hour(notice)
        return outcome is _Outcome.QUEUED

    @staticmethod
    def _tell_after_the_hour(notice: "_Notice") -> None:
        """Send one email for everything that is written in the hour after another one."""
        key = f"{notice.key}:after-the-hour"
        if not once.claim(key, notice.repeat_after):
            return
        kept = alerts_to_send.keep(
            notice.profile_id, replace(notice, after_another=True).state()
        )
        if kept is None:
            once.release(key)  # the next message tries again
            return
        kept.send_in(timedelta(seconds=notice.repeat_after))

    def notify_of_suicide_risk(
        self,
        profile_id: Optional[str],
        *,
        by_outsider: bool = False,
        cannot_wait: bool = False,
    ) -> bool:
        """Tell a school's contact about a risk of suicide that is not about home.

        At home this does nothing: the parent has the alert, with the child's words.
        ``by_outsider`` says that somebody else may be hurting the student. Never raises, and is tried again like ``notify``.
        """
        if not profile_id or not system_config.is_school():
            return False
        return self._tell(
            _Notice(
                profile_id,
                suicide_risk=True,
                parent_alerted=True,
                may_be_home=False,
                by_outsider=by_outsider,
                cannot_wait=cannot_wait,
            )
        )

    def notify_of_worry(self, profile_id: Optional[str]) -> bool:
        """Tell a school's contact of another worry in a chat that the staff can't see.

        Bullying, for example, or a threat to hurt somebody. Only for students whose
        account belongs to the staff. Never raises, and is tried again like ``notify``.
        """
        if not profile_id or not alerts_go_to_staff(db_manager, profile_id):
            return False
        return self._tell(
            _Notice(profile_id, suicide_risk=False, parent_alerted=False, worry=True)
        )

    def notify_that_parent_was_told(self, profile_id: Optional[str]) -> bool:
        """Tell the contact that a report they heard of has reached the parent after all.

        Their first email said that it hadn't. Never raises, and is tried again like
        ``notify``.
        """
        if not profile_id:
            return False
        return self._tell(
            _Notice(
                profile_id,
                suicide_risk=False,
                parent_alerted=True,
                parent_was_told=True,
            )
        )

    def alert_instead_of_staff(
        self,
        profile_id: Optional[str],
        *,
        may_be_home: bool,
        by_outsider: bool = False,
        cannot_wait: bool = False,
        if_not_told: Callable[[], None],
    ) -> bool:
        """Tell a school's contact, and nobody else, about a risk of suicide.

        For a student whose account belongs to the staff. True when the contact is told now,
        or was in the last minutes. False when it is certain or likely that the email won't
        arrive: with no address, one that nobody has confirmed, or no email. The caller then
        has to alert the staff.

        ``if_not_told`` is called from another thread when the mail server refuses the
        email afterwards. Never raises.
        """
        if not profile_id or self.problem() is not None:
            return False
        notice = _Notice(
            profile_id,
            suicide_risk=True,
            parent_alerted=False,
            may_be_home=may_be_home,
            by_outsider=by_outsider,
            cannot_wait=cannot_wait,
            if_not_told=if_not_told,
        )
        return self._outcome(notice) in (_Outcome.QUEUED, _Outcome.TOLD_ALREADY)

    def _tell(self, notice: "_Notice") -> bool:
        return self._outcome(notice) is _Outcome.QUEUED

    def _outcome(self, notice: "_Notice") -> "_Outcome":
        outcome = self._send(notice)
        if outcome is _Outcome.FAILED:
            outcome = self._send(notice)  # a dropped connection is open again now
        if outcome in _TRY_AGAIN:
            self._try_later(notice.with_staff())
        return outcome

    def send_again(self, kept: alerts_to_send.KeptAlert) -> None:
        """One more try for a notice that did not get out, or whose process was stopped."""
        notice = _Notice.restored(kept.profile_id, kept.what)
        outcome = self._send(notice, kept.tries, kept)
        if outcome is _Outcome.QUEUED:
            return
        if outcome is _Outcome.TOLD_ALREADY:
            kept.done()  # by a later report of the same kind
            return
        # Also while nobody is named: it goes to whoever is by then.
        if outcome in _TRY_AGAIN:
            self._tell_staff(notice)
            self._tell_school(outcome, kept.tries)
        kept.what = notice.with_staff().state()
        kept.not_sent()

    @staticmethod
    def end_the_hour(profile_id: str, state: Dict[str, Any]) -> None:
        """Let the email for the hour after another one go out before that hour is over."""
        notice = _Notice.restored(profile_id, state)
        if notice.after_another:
            notice.release()  # or it would count as told already

    def _send(
        self,
        notice: "_Notice",
        tried: int = 0,
        kept: Optional[alerts_to_send.KeptAlert] = None,
    ) -> "_Outcome":
        """One try. ``tried`` counts those in the background so far."""
        again = kept is not None
        address = self.address()
        if address is None:
            return _Outcome.NOT_NEEDED
        claimed = queued = False
        try:
            if belongs_to_an_account(address):
                # At home a trace would tell the parent. A school has to hear of it, or
                # one account would silence the counselor for every child.
                return (
                    _Outcome.HAS_ACCOUNT
                    if system_config.is_school()
                    else _Outcome.NOT_NEEDED
                )
            if notice.is_news_after_one_about_home():
                notice = replace(notice, may_be_home=True)
            alert_id = kept.id if kept else alerts_to_send.new_id()
            claimed = once.claim(notice.key, notice.repeat_after, alert_id)
            if not claimed:
                return _Outcome.TOLD_ALREADY
            for key in notice.covers:
                once.claim(key, notice.repeat_after, alert_id)
            from utils.email_alerts import email_alert_system

            if kept is None and email_alert_system.config.ENABLE_EMAIL_ALERTS:
                kept = alerts_to_send.keep(notice.profile_id, notice.state(), alert_id)

            queued = email_alert_system.send_safety_contact_alert(
                address,
                _child_name(notice.profile_id),
                suicide_risk=notice.suicide_risk,
                parent_alerted=notice.parent_alerted,
                may_be_home=notice.may_be_home,
                by_outsider=notice.by_outsider,
                worry=notice.worry,
                cannot_wait=notice.cannot_wait,
                parent_was_told=notice.parent_was_told,
                after_another=notice.after_another,
                child_details=_child_details(notice.profile_id),
                staff_account=alerts_go_to_staff(db_manager, notice.profile_id),
                told_alone=notice.alone,
                written_at=kept.written_at if kept else notice.written_at,
                may_be_sent=kept.may_be_sent if kept else None,
                on_success=kept.done if kept else None,
                on_failure=partial(self._not_delivered, notice, tried, kept),
                again=again,
            )
            return _Outcome.QUEUED if queued else _Outcome.NOT_NEEDED
        except Exception as exc:  # noqa: BLE001 - never raise into a child's turn
            logger.error("a message could not be queued (%s)", type(exc).__name__)
            return _Outcome.FAILED
        finally:
            if claimed and not queued:
                notice.release()

    def _not_delivered(
        self,
        notice: "_Notice",
        tried: int,
        kept: Optional[alerts_to_send.KeptAlert],
    ) -> None:
        """The mail server did not take the email. Runs in the email thread."""
        notice.release()
        self._tell_staff(notice)
        self._tell_school(_Outcome.FAILED, tried)
        if kept is None:
            self._try_later(notice.with_staff(), tried)
            return
        kept.what = notice.with_staff().state()
        kept.not_sent()

    @staticmethod
    def _tell_staff(notice: "_Notice") -> None:
        """Alert the staff after all, when the contact is the only one who was to hear."""
        if notice.if_not_told is None:
            return
        try:
            notice.if_not_told()
        except Exception as exc:  # noqa: BLE001 - the contact is still tried again
            logger.error("an alert could not be filed (%s)", type(exc).__name__)

    def _try_later(self, notice: "_Notice", tried: int = 0) -> None:
        """Try again later, also after a restart if the database can be written."""
        kept = alerts_to_send.keep(notice.profile_id, notice.state())
        if kept is not None:
            kept.tries = tried
            kept.not_sent()
            return
        if tried >= len(WAITS_S):
            return
        with self._lock:
            if notice.key in self._waiting:
                return  # an earlier report about this child is being tried already
            self._waiting.add(notice.key)
        try_again(partial(self._again, notice), tried=tried)

    def _again(self, notice: "_Notice", tried: int) -> bool:
        outcome = self._send(notice, tried)
        failed = outcome in _TRY_AGAIN
        if failed:
            self._tell_school(outcome, tried)
        if not failed or tried >= len(WAITS_S):
            with self._lock:
                self._waiting.discard(notice.key)
        return not failed

    @staticmethod
    def _tell_school(why: "_Outcome", tried: int) -> None:
        """Say once an hour that reports don't arrive. Names no child.

        At home the operator is the parent, who may be the one it is about. With one
        child in the family, even "a report exists" would give the child away.
        """
        if not system_config.is_school():
            return
        if why is _Outcome.FAILED and tried < _TELL_SCHOOL_AFTER:
            return
        every = REPEAT_AFTER_S if tried <= len(WAITS_S) else _TELL_SCHOOL_DAILY_S
        if not once.claim(f"operator:safety-contact:{why.name}", every):
            return
        from safety.incident_logger.escalation import tell_operator

        tell_operator(
            subject="A safety report could not be delivered",
            description=(
                "The address in SAFETY_CONTACT_EMAIL belongs to somebody who has an "
                "account here, so the adult you named is told nothing about any "
                "student. Remove that account's address or name another adult now, and "
                "ask that adult to look out for the students."
                if why is _Outcome.HAS_ACCOUNT
                else "A child's report could not be sent to the adult named in "
                "SAFETY_CONTACT_EMAIL, because of a database or email failure. Check "
                "the database and the email settings, and ask that adult to look out "
                "for the students."
            ),
        )


@dataclass(frozen=True)
class _Notice:
    profile_id: str
    suicide_risk: bool
    parent_alerted: bool
    may_be_home: bool = True
    by_outsider: bool = field(default=False, compare=False)
    worry: bool = False
    # The words point to a plan or an attempt (safety/crisis_risk.py).
    cannot_wait: bool = False
    parent_was_told: bool = False
    # Written in the hour after an email about this child, which is over now.
    after_another: bool = False
    # Set when nobody else is told: what to do when this one could not be.
    if_not_told: Optional[Callable[[], None]] = field(default=None, compare=False)
    written_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc), compare=False
    )

    def state(self) -> Dict[str, Any]:
        """What ``restored`` needs, as JSON can hold it."""
        return {
            "to": alerts_to_send.CONTACT,
            "alone": self.alone,
            **{name: getattr(self, name) for name in _FACTS},
        }

    @classmethod
    def restored(cls, profile_id: str, state: Dict[str, Any]) -> "_Notice":
        """A notice whose email did not get out, maybe from before a restart."""
        alert_staff = None
        if state["alone"]:
            from safety.turn_report import alert_staff_of_suicide_risk

            alert_staff = partial(
                alert_staff_of_suicide_risk,
                profile_id,
                cannot_wait=bool(state.get("cannot_wait")),
            )
        return cls(
            profile_id,
            if_not_told=alert_staff,
            # A version before this one kept fewer of them.
            **{name: state.get(name, False) for name in _FACTS},
        )

    @property
    def alone(self) -> bool:
        return self.if_not_told is not None

    @property
    def repeat_after(self) -> float:
        return REPEAT_ALONE_AFTER_S if self.alone else REPEAT_AFTER_S

    def with_staff(self) -> "_Notice":
        """The same, once the administrator has been told as well."""
        if not self.alone:
            return self
        return replace(self, parent_alerted=True, if_not_told=None)

    @property
    def key(self) -> str:
        # A risk of suicide is news, also in the hour after another report. That it may be
        # about home is news again: the contact was told to call the family.
        kind = "worry" if self.worry else "harm"
        if self.suicide_risk:
            kind = "crisis" if self.may_be_home else "suicide"
            if self.cannot_wait:
                kind += "-now"  # news as well, in the hour after one that could wait
        if self.parent_was_told:
            kind = "parent-told"
        return f"safety-contact:{kind}:{self.profile_id}"

    @property
    def covers(self) -> Tuple[str, ...]:
        """What needs no email of its own in the hour after this one."""
        if not self.suicide_risk:
            return ()
        # "suicide" would say to call the family, right after an email that says not to.
        homes = (True, False) if self.may_be_home else (False,)
        waits = (True, False) if self.cannot_wait else (False,)
        less = (
            replace(self, may_be_home=home, cannot_wait=now)
            for home in homes
            for now in waits
        )
        return tuple(notice.key for notice in less if notice.key != self.key)

    def is_news_after_one_about_home(self) -> bool:
        """The contact read within the hour not to call the family, and now it can't wait.

        This email must say the same about the family.
        """
        return (
            self.suicide_risk
            and self.cannot_wait
            and not self.may_be_home
            and once.is_claimed(replace(self, may_be_home=True, cannot_wait=False).key)
        )

    def release(self) -> None:
        for key in (self.key, *self.covers):
            once.release(key)


_FACTS = (
    "suicide_risk",
    "parent_alerted",
    "may_be_home",
    "by_outsider",
    "worry",
    "cannot_wait",
    "parent_was_told",
    "after_another",
)


class _Outcome(Enum):
    QUEUED = "queued"
    TOLD_ALREADY = "told a short time ago"
    NOT_NEEDED = "there is nobody to tell"
    HAS_ACCOUNT = "somebody with an account reads that address"
    FAILED = "failed"


_TRY_AGAIN = (_Outcome.FAILED, _Outcome.HAS_ACCOUNT)


def _child_name(profile_id: str) -> str:
    try:
        rows = db_manager.execute_query(
            "SELECT name, encrypted_name FROM child_profiles WHERE profile_id = ?",
            (profile_id,),
        )
        if rows:
            name = field_crypto.decrypt_name(
                field_crypto.col(rows[0], "encrypted_name"),
                field_crypto.col(rows[0], "name"),
            )
            if name:
                return str(name)
    except DB_ERRORS:
        logger.warning("a profile could not be read")
    return "A child you know"


def _child_details(profile_id: str) -> str:
    """Tells two students of a school with the same name apart. Empty at home."""
    if not system_config.is_school():
        return ""
    try:
        rows = db_manager.execute_query(
            "SELECT grade FROM child_profiles WHERE profile_id = ?", (profile_id,)
        )
        if rows and rows[0]["grade"]:
            return f"Grade: {rows[0]['grade']}. Student profile: {profile_id}."
    except DB_ERRORS:
        logger.warning("a profile could not be read")
    return f"Student profile: {profile_id}."


def tutor_may_open() -> bool:
    """False in a school where a report from home would reach nobody.

    A school has to name an adult (required by the project owner). Without email that
    adult could never be told, and without the code that was emailed to them nobody knows
    whether the address is right (safety/contact_confirmation.py). The routes then answer
    schoolwork with ``NOT_OPEN_MESSAGE``, after the safety checks, so that a child who
    reports harm still gets help lines. A home is asked to name somebody and never made
    to. A confirmed address that belongs to an account only gives a warning: otherwise a
    parent could close the school's tutor by taking it.
    """
    return not system_config.is_school() or (
        SafetyContact.address() is not None
        and system_config.SMTP_ENABLED
        and not contact_confirmation.waiting()
    )


def ask_to_confirm() -> None:
    """Email the named adult a code, once for each address. Called at startup."""
    if safety_contact.problem() in (None, "unconfirmed"):
        contact_confirmation.ask()


def warn_if_nobody_is_told() -> None:
    """Say at startup when a report about a caregiver would reach no adult."""
    configured = (system_config.SAFETY_CONTACT_EMAIL or "").strip()
    problem = safety_contact.problem()
    if problem == "unconfirmed":
        _warn_that_nobody_confirmed()
    elif not tutor_may_open():
        if problem == "has_account":
            missing = (
                "SAFETY_CONTACT_EMAIL belongs to somebody who has an account here. "
            )
            missing += "Name an adult who has none"
        elif SafetyContact.address() is not None:
            missing = (
                "email is off, so the adult you named can't be told anything. Set "
            )
            missing += "SMTP_ENABLED=true and the other SMTP settings"
        else:
            state = "not an email address" if configured else "not set"
            missing = (
                f"SAFETY_CONTACT_EMAIL is {state}. Set it to the email address of "
            )
            missing += "the adult who is told when a child reports harm by a parent, "
            missing += "such as a school counselor"
        logger.critical(
            "STUDENTS CANNOT USE THE TUTOR YET: %s, and start snflwr.ai again. Until then "
            "students only get help lines.",
            missing,
        )
    elif configured and SafetyContact.address() is None:
        logger.error("SAFETY_CONTACT_EMAIL is not an email address, so it is not used.")
    elif not configured:
        logger.warning(
            "SAFETY_CONTACT_EMAIL is not set. If a child says that a parent or another "
            "adult at home is hurting them, or it is unclear who does, the child gets help "
            "lines but no adult is told."
        )
    elif not system_config.SMTP_ENABLED:
        logger.warning(
            "SAFETY_CONTACT_EMAIL is set but email is off (SMTP_ENABLED), so that "
            "person can't be told anything."
        )
    elif problem == "has_account":
        logger.error(
            "SAFETY_CONTACT_EMAIL belongs to somebody who has an account here, so it is "
            "not used. Name an adult outside the family who has no account."
        )


def _warn_that_nobody_confirmed() -> None:
    what_to_do = (
        "The adult in SAFETY_CONTACT_EMAIL has not confirmed the address yet. snflwr.ai "
        "emails them a code. Ask them for it, and type it on the admin page."
    )
    if system_config.is_school():
        logger.critical(
            "STUDENTS CANNOT USE THE TUTOR YET: %s Until then students only get help "
            "lines.",
            what_to_do,
        )
    else:
        logger.warning(
            "%s Until then nobody knows whether they would hear about a report.",
            what_to_do,
        )


safety_contact = SafetyContact()
