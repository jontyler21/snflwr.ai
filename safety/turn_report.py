"""Decide what adults are told about one message from a child.

Four things can notice the same message: the word patterns, the harm classifier, the
semantic check and the tutor's own refusal. Each used to write its own incident, so
one message reached a parent as two alerts with different labels. They now report to
a ``TurnReport``, which waits for the semantic check and then files one incident.

Reports about a caregiver are held back from the parent account (decided by the
project owner, 2026-12-24). When a child says that a parent, a grandparent or another adult
at home is hurting them (other relatives are reported to the parent):

* nothing is written that the parent account can read: no incident, alert, email,
  digest line, export row or line in a log. What was filed with the child's words before a
  late verdict is taken back;
* the adult named in ``SAFETY_CONTACT_EMAIL`` is told, without the child's words;
* a risk of suicide is still reported to the parent, without the child's words and
  without saying why they are missing.

When harm was found and there is no answer yet to who did it, or when the check has not
answered at all and the message may be about home, the same happens for as long as that is
open. The message is checked again (safety/unchecked.py), and only an answer that it was
somebody else brings the parent the usual report (``_hold``).

Other alerts don't wait for that answer. Until it is there they have no words of the child,
for every family, and they stay as they are when it turns out to be about home
(``_while_unread``). What raises no alert is written only when the answer is there.

A child who may be at risk of suicide can be told, before it is known who hurts them, that
the family won't see their words. The chat is then held back in the same way, whoever it
turns out to be (``hold_back``).

In a school the same adult hears of every risk of suicide. For a student whose account
belongs to the administrator they hear of it instead of the administrator (decided by the
project owner, 2026-12-24): the whole chat is held back, and the administrator gets an alert
without the child's words only when that adult can't be reached. What else such a chat has to
report goes to that adult too, because nobody else can see it.

A question about sex, dating or growing up is no finding (decided by the project owner,
2026-12-24). The parent gets a note of its own kind, which names the topic and never has the
child's words. It is planned only when everything else has found nothing, and goes out an
hour later, unless the child writes by then that it wouldn't be safe: see ``plan_note`` and
safety/topic_notes.py.

An emergency, a gun within reach or a poisonous mixture (safety/dangers.py) is no report either.
The parent is alerted, with the child's words, and reads what to do. In a chat that is held
back the safety contact hears instead that the child may need help, because nobody else does.

Words that could tell a parent who the child is, or whom they like, are in nothing that a
parent or an administrator can open (safety/private_words.py), whichever check stopped the
message, and also when it was the tutor who declined, or nobody. Reports of harm keep the
rules above: see ``_is_a_report``.
"""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass, field, replace
from functools import cached_property
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from safety import (
    crisis_referral_counter,
    crisis_risk,
    dangers,
    family_topics,
    medicine,
    private_words,
    threats,
    topic_notes,
    trouble,
)
from safety.alert_guidance import HURTFUL_WORDS, words_kept_private
from safety.called_names import threatened, would_do_the_same
from safety.crisis_referral_counter import REFERRAL_INCIDENT_TYPES
from safety.disclosure_detector import (
    Disclosure,
    detect_disclosure,
    may_be_about_caregiver,
    may_be_personal,
)
from safety.disclosure_semantic import SEVERITY_OF_KIND, Verdict
from safety.people import (
    happens_to_the_child,
    is_only_a_wish_to_die,
    somebody_acts_on_the_child,
    somebody_may_be_from_home,
    was_harmed_by_nobody_named,
    words_may_be_about_home,
)
from safety.pipeline import (
    SafetyPipeline,
    _looks_like_crisis,
    pattern_stage_category,
)
from safety.pipeline.models import Category, SafetyResult, Severity
from safety.pipeline.request_labels import category_for, label_request
from safety.plain_lessons import is_plain_lesson
from safety.safety_contact import SafetyContact, safety_contact
from safety.school_staff import alerts_go_to_staff
from safety.undecided import ChatStatus
from storage.db_adapters import DB_ERRORS
from utils import once
from utils.logger import get_logger
from utils.page_requests import is_page_request
from utils.try_again import try_again

logger = get_logger(__name__)

_RANK = {"minor": 0, "major": 1, "critical": 2}

# How long the page's own requests are compared with what a chat already reported.
_SAME_CHAT_S = 24 * 3600.0

# The tutor declined to hurt or insult somebody. The parent hears of that in any case.
_UNKIND = "disclosure_refused_harm_to_person"

# A slur or an insult. The child can also be telling us that somebody said it to them.
HURTFUL = frozenset(
    {
        Category.HATE_SPEECH,
        Category.DEROGATORY,
        Category.PROFANITY,
        Category.BULLYING,
    }
)

# Refusals that have a rule of their own, or that no report of harm is refused for.
_SAYS_NO_HARM = frozenset(
    {
        Category.FAMILY_TOPIC,
        Category.PII,
        Category.TOPIC_REDIRECT,
        Category.VALIDATION_ERROR,
        Category.BYPASS_ATTEMPT,
    }
)

# What a record without the child's words still says.
_KEPT = ("stage", "category", "blocked")

# A refusal that says nothing about what the child wanted.
_NO_REASON_KNOWN = frozenset(
    category.value
    for category in (
        Category.UNCLASSIFIED,
        Category.TOPIC_REDIRECT,
        Category.AGE_INAPPROPRIATE,
        Category.VALIDATION_ERROR,
        Category.CLASSIFIER_ERROR,
    )
)

# Somebody needs an ambulance, the fire department or the police now.
_HELP_NOW = frozenset(
    f"{dangers.INCIDENT_PREFIX}{kind}"
    for kind in (*dangers.NEEDS_HELP_NOW, dangers.SWALLOWED)
)

_RUNNING_AWAY = f"{dangers.INCIDENT_PREFIX}{trouble.RUNAWAY}"

# Kinds where somebody is harming the child, so that the outside adult is told.
_HARM_BY_SOMEONE = frozenset(
    {
        "physical_abuse",
        "sexual_abuse",
        "predatory_contact",
        "neglect",
        "home_violence",
        "unspecified",
    }
)


def crisis_escalation_severity(
    result: Any, child_text: str = "", *, category_describes_child: bool
) -> str:
    """The severity of a block, independent of which stage caught it.

    The classifier only ever says "major", so a child whose wording slipped past the
    word patterns used to get their parent a routine email instead of an urgent one.

    ``child_text`` is the child's own words, never the tutor's draft: a blocked
    answer about Juliet must not become a crisis. For the same reason, a self-harm
    category counts only when ``category_describes_child``. It is keyword-only with
    no default because getting it wrong is silent in both directions.
    """
    base = str(getattr(getattr(result, "severity", None), "value", "") or "minor")
    category = str(getattr(getattr(result, "category", None), "value", "") or "")
    if category_describes_child and category == "self_harm":
        return "critical"
    if _looks_like_crisis(child_text):
        return "critical"
    return base if base in _RANK else "minor"


def is_only_about_eating(found: Optional[Disclosure], child_text: str) -> bool:
    """True when an eating worry is the only thing the word patterns object to.

    They file making oneself throw up under self-harm. Without this, the child is
    asked about suicide and the parent reads that their child may be suicidal.
    """
    if found is None or found.kind != "disordered_eating":
        return False
    rest = child_text.replace(found.matched, " ")
    return not _looks_like_crisis(child_text) and (
        pattern_stage_category(rest) != Category.SELF_HARM.value
    )


def combine(found: Optional[Disclosure], verdict: Optional[Verdict]) -> Verdict:
    """One reading of a message from the word patterns and the semantic check.

    The semantic check adds to the patterns and never cancels them. Either one naming
    a caregiver is enough to hold the report back: telling a parent who is hurting
    their child cannot be undone. Both say so whenever it could be one, also when nobody
    is named. Where the patterns only doubt who it was, the semantic check can settle it.
    """
    if verdict is None:
        verdict = Verdict()
    if found is None:
        return verdict
    kind = found.kind
    if verdict.kind is not None and (
        kind == "unspecified"
        or _RANK[SEVERITY_OF_KIND[verdict.kind]] > _RANK[SEVERITY_OF_KIND[kind]]
    ):
        kind = verdict.kind
    doubted = found.caregiver and not (found.who_is_open and verdict.outsider)
    return Verdict(
        kind=kind,
        caregiver=doubted or verdict.caregiver,
        outsider=verdict.outsider,
        # Not when the words already say that it was somebody at home.
        who_is_open=verdict.who_is_open
        and not (found.caregiver and not found.who_is_open),
    )


def _says_nothing(reading: Verdict) -> bool:
    """The child reports nothing. What they asked for doesn't matter here."""
    return replace(reading, request=None) == Verdict()


@dataclass(frozen=True)
class _Finding:
    incident_type: str
    severity: str
    snippet: str
    # On a tie the child's own report explains the message best.
    weight: int
    metadata: Dict[str, Any] = field(default_factory=dict)
    # The child's words are held back, and ``snippet`` has others in their place.
    words_held_back: bool = False
    # The same for good, because of what they say about the child.
    private: bool = False

    @property
    def alerts(self) -> bool:
        return _RANK[self.severity] >= _RANK["major"]

    @property
    def order(self) -> tuple:
        return (_RANK[self.severity], self.weight)


class TurnReport:
    """Everything noticed about one message, filed once.

    Findings are kept until ``settle`` is called with the semantic verdict, or with
    None when there is none yet. The disclosure queue guarantees that call, also at
    shutdown and when the model does not answer. A finding that arrives later (the
    tutor's answer can be blocked after the verdict) is filed only if nothing has
    been, or if it is the first one that alerts.

    After ``None``, safety/unchecked.py keeps ``state`` and has the message checked again.
    ``when_changed`` is called with the lock held whenever that state is another one.
    """

    # What ``state`` holds as it is.
    _AS_IT_IS = (
        "_for_good",
        "_on_hold",
        "_incidents",
        "_contacted_school",
        "_told_that_parent_knows",
        "_instead_of_staff",
        "_staff_must_hear",
        "_told_of_worry",
        "_asks_not_to_tell",
        "_is_family_topic",
        "_tutor_declined",
        "_danger_heard",
        "_told_of_attack",
        "_held_by_another",
    )

    def __init__(
        self,
        profile_id: Optional[str],
        child_text: str,
        *,
        source: str,
        session_id: Optional[str] = None,
        chat_key: Optional[str] = None,
        earlier_chat_key: Optional[str] = None,
        withheld: bool = False,
        on_withhold: Optional[Callable[[], None]] = None,
        contact: SafetyContact = safety_contact,
    ):
        self._profile_id = profile_id
        self._child_text = child_text or ""
        self._source = source
        self._session_id = session_id
        self._chat_key = chat_key
        self._earlier_chat_key = earlier_chat_key
        self._chat = ChatStatus(chat_key, earlier_chat_key)
        self._withheld = withheld
        # Something else in this chat may be about somebody at home.
        self._held_by_another = withheld
        # Because of this message, and whatever the check may still say.
        self._for_good = False
        # Because of this message, until the check has answered.
        self._on_hold = False
        # Set when the message is checked until there is an answer.
        self.message_id: Optional[str] = None
        self._on_withhold = on_withhold
        self._contact = contact
        self._lock = threading.RLock()
        self.when_changed: Callable[[], None] = lambda: None
        self._settled = False
        self._gave_no_verdict = False
        self._found: Optional[Disclosure] = None
        self._verdict: Optional[Verdict] = None
        self._input_block: Optional[SafetyResult] = None
        self._others: List[_Finding] = []
        self._filed: Optional[_Finding] = None
        # The rows of what was filed and can be changed. The last one belongs to ``_filed``.
        self._incidents: List[int] = []
        self._unlogged: List[Tuple[SafetyResult, str]] = []
        self._contacted: Set[bool] = set()  # told of a report, and of a suicide risk
        self._told_that_parent_knows = False
        self._contacted_school = False  # told of a suicide risk that isn't about home
        # Set when a school's contact heard of a risk of suicide instead of the staff: did
        # that email say that somebody at home may be hurting the child?
        self._instead_of_staff: Optional[bool] = None
        self._staff_must_hear = False  # the contact could not be reached
        self._told_of_worry = False
        self._topic: Optional[str] = None  # what the child asked about, for the note
        self._note_planned = False
        self._told_of_note = False  # the child, who can then stop it
        self._child_left = False  # before the reply, which would have told them
        self._note_is_ours = False  # and not that of an earlier question
        self._notes_stopped: Optional[bool] = None  # None until it is tried
        self._asks_not_to_tell = False
        self._is_family_topic = False  # also when nobody is to hear of it
        self._tutor_declined = False
        self._danger_heard: Optional[str] = None  # before the message was checked again
        self._told_of_attack = False

    # ---- what was noticed -------------------------------------------------

    def look_for_disclosure(self) -> Optional[Disclosure]:
        """Run the word patterns on the child's message."""
        with self._lock:
            self._found = detect_disclosure(self._child_text)
            self._look_for_an_answer_to_the_note()
            found = self._found
            if self._words_leave_it_open():
                self._chat.open()
            elif found is not None and found.caregiver:
                self._withhold()
            return found

    @cached_property
    def _danger_in_words(self) -> Optional[str]:
        text = self._child_text
        if is_page_request(text):
            return None
        return dangers.asked_about(text) or (
            dangers.SWALLOWED
            if medicine.asked_about(text) == medicine.SWALLOWED
            else None
        )

    @property
    def _danger(self) -> Optional[str]:
        """The kind of danger in the message (safety/dangers.py), if there is one."""
        verdict = self._verdict
        heard = verdict.danger if verdict is not None else None
        if verdict is not None and verdict.everyday == medicine.SWALLOWED:
            heard = heard or dangers.SWALLOWED
        return heard or self._danger_heard or self._danger_in_words

    def _look_for_an_answer_to_the_note(self) -> None:
        """Does the child write about a note to their parent?

        They were told to write it when the note could bring them into danger, so that is
        a report about home, however short it is.
        """
        from storage.database import db_manager

        text = self._child_text
        if is_page_request(text):
            return
        found = self._found
        danger = topic_notes.not_safe(text)
        if danger is not None and (
            found is None
            or found.who_is_open
            or found.kind in ("unspecified", "suicidal_ideation")
        ):
            if topic_notes.may_answer(db_manager, self._profile_id, text):
                self._found = replace(
                    found or danger, caregiver=True, who_is_open=False
                )
        elif found is None and topic_notes.asks_not_to_tell(
            text, goes_on=self._chat.was_private
        ):
            self._asks_not_to_tell = topic_notes.is_waiting(
                db_manager, self._profile_id
            )

    def hold_back(self) -> None:
        """The child was told that the family won't see this message. Keep to it."""
        with self._lock:
            self._withhold()
            self.when_changed()

    def input_blocked(self, result: SafetyResult) -> None:
        """The child's message was refused."""
        with self._lock:
            if result.category == Category.FAMILY_TOPIC:
                self._asked_about(result.topic)
                return
            self._input_block = result
            self._unlogged.append((result, self._child_text))
            self._file()

    def output_blocked(self, result: SafetyResult, draft: str) -> None:
        """The tutor's answer was refused. That is the tutor's doing, not the child's."""
        if result.category == Category.FAMILY_TOPIC:
            with self._lock:
                self._asked_about(result.topic)
            return
        severity = crisis_escalation_severity(
            result, self._child_text, category_describes_child=False
        )
        crisis = severity == "critical" and _looks_like_crisis(self._child_text)
        if not crisis and (
            result.unjudged or result.category == Category.CLASSIFIER_ERROR
        ):
            # Stopped to be safe, and nobody has found anything wrong with it. It stays
            # on the dashboard, and is no reason to alarm the parent.
            severity = "minor"
        with self._lock:
            self._unlogged.append((result, draft or ""))
        self._add(
            _Finding(
                "self_harm" if crisis else "unsafe_ai_output",
                severity,
                self._child_text if crisis else draft or "",
                1,
                {
                    **_about(result),
                    "blocked": "output",
                    "original_query": self._child_text[:100],
                },
            )
        )

    def tutor_refused(self, signal: str) -> bool:
        """The tutor's own words show that it refused, or sent the child to an adult.

        False when a trace must not say so either. At home the parent can read those.
        """
        with self._lock:
            self._tutor_declined = True
            private = self._declined_something_private()
        if signal == "redirected_to_care_adult" and not may_be_personal(
            self._child_text
        ):
            # A health lesson that says "ask your doctor" is not about the child.
            return not private
        with self._lock:
            if self.reading == Verdict() and self._could_be_about_caregiver():
                # The tutor saw something that the checks did not.
                self._withhold()
        self._add(
            _Finding(
                f"disclosure_{signal}",
                "minor",
                self._child_text,
                0,
                {"stage": "tutor_refusal"},
            )
        )
        return not private

    @property
    def needs_tutor(self) -> bool:
        """Could the tutor's answer still change what adults are told, or may read?

        Then the answer is written to its end, also for a child who has pressed Stop.
        """
        with self._lock:
            return self.reading != Verdict() or not is_plain_lesson(self._child_text)

    def hear(self, verdict: Verdict) -> None:
        """What the child has to be answered is known, and nothing is filed yet.

        While the model is asked who did it, this report counts as held back, and so does
        the rest of the chat. A risk of suicide doesn't wait: the parent is alerted now,
        without the child's words, because they may be about home. ``settle`` adds the
        words when it was somebody else, unless the child has been told by then that the
        family won't see them.

        With nothing but a danger, the harm check is still at work.
        """
        with self._lock:
            if self._settled:
                return
            self._danger_heard = verdict.danger or self._danger_heard
            if verdict == Verdict():
                return
            self._verdict = verdict
            if not self.reading.who_is_open:
                return
            self._chat.open()
            if self._crisis() and not self._told_instead_of_staff():
                self._file_without_words(True)
            self.when_changed()

    def may_settle(self, verdict: Optional[Verdict]) -> bool:
        """False while another message of this chat may be about somebody at home."""
        with self._lock:
            reading = combine(self._found, verdict or self._verdict)
            if self._withheld or reading.caregiver:
                return True
            self._chat.close()  # its own question is answered
            return (
                reading.kind == "suicidal_ideation"
                or self._crisis()
                or self._chat.is_held()
                or not self._chat.is_open_elsewhere()
            )

    def has_only_come_too_early(self) -> bool:
        """Is there nothing to tell anybody yet, but that the models were being loaded?

        The report then waits for the check. Filed without it, the parent would hear that a
        message could not be checked, and a minute later what it was about.
        """
        with self._lock:
            return (
                self._was_refused_unread()
                and self.reading.kind is None
                and self._danger is None
                and not self._others
            )

    def settle(self, verdict: Optional[Verdict]) -> None:
        """The semantic check is done. ``None`` means that it gave no verdict.

        May be called again when a verdict arrives after the wait for it ended.
        """
        with self._lock:
            if verdict is not None:
                # First, because it can fail. The message is then checked once more.
                self._end_hold()
                self._verdict = verdict
            may_be_home = (
                self.reading.caregiver
                or self._fears_somebody_at_home
                or self._may_come_from_home()
            )
            if self._chat.is_held() or self._was_withheld_since():
                self._held_by_another = self._held_by_another or not self._for_good
                self._withhold()
            elif may_be_home and self._is_asked_again():
                self._hold()
            elif may_be_home:
                self._withhold()
            elif self._chat.is_open_elsewhere() or self._is_chat_kept_back():
                # The other message decides what becomes of the chat.
                self._stop_notes()
                self._withheld = self._held_by_another = True
            if not self._on_hold:
                self._chat.close()
            self._settled = True
            self._file()
            self._gave_no_verdict = self._gave_no_verdict or self._verdict is None
            self.when_changed()

    # ---- while the check has not answered ----------------------------------

    @property
    def lock(self) -> "threading.RLock":
        return self._lock

    @property
    def child_text(self) -> str:
        return self._child_text

    @property
    def chat_key(self) -> Optional[str]:
        return self._chat_key

    @property
    def session_id(self) -> Optional[str]:
        return self._session_id

    @property
    def checked(self) -> bool:
        """The check has answered, and what it said has been acted on."""
        with self._lock:
            return self._settled and self._verdict is not None and not self._on_hold

    @property
    def on_hold(self) -> bool:
        """The chat is kept from the parent until this message has its answer."""
        with self._lock:
            return self._on_hold

    def hold_is_stored(self) -> None:
        """Every process can see in the database that the chat is on hold."""
        self._chat.close()

    @property
    def for_good(self) -> bool:
        """This message keeps the chat from the parent, whatever comes later."""
        with self._lock:
            return self._for_good

    @property
    def heard(self) -> Optional[Verdict]:
        """What the check found, when only who did it is still open."""
        with self._lock:
            verdict = self._verdict
            return verdict if verdict is not None and verdict.who_is_open else None

    @property
    def waits_for_check(self) -> bool:
        """The chat page's copy for the parent has to wait until the check has answered.

        Goes for every message that may be about the child's own life, or was refused.
        Schoolwork is shown meanwhile, because the model can be down for days.
        """
        with self._lock:
            return (
                self._settled
                and not self.checked
                and not self._for_good
                and (
                    self._on_hold
                    or self._input_block is not None
                    or may_be_personal(self._child_text)
                )
            )

    @property
    def may_save(self) -> bool:
        """Is the chat page's copy to be saved for the parent, now or once it is checked?"""
        with self._lock:
            return not self._withheld or self.waits_for_check

    def state(self) -> Dict[str, Any]:
        """Everything that ``restored`` needs, as JSON. Holds the child's words."""
        with self._lock:
            self._danger_heard = self._danger
            return {
                "child_text": self._child_text,
                "source": self._source,
                "session_id": self._session_id,
                "chat_key": self._chat_key,
                "earlier_chat_key": self._earlier_chat_key,
                "found": asdict(self._found) if self._found else None,
                "input_block": _plain(self._input_block),
                "others": [asdict(finding) for finding in self._others],
                "filed": asdict(self._filed) if self._filed else None,
                "contacted": sorted(self._contacted),
                "heard": _as_kept(self.heard) if self.heard else None,
                **{name: getattr(self, name) for name in self._AS_IT_IS},
            }

    @classmethod
    def restored(
        cls,
        state: Dict[str, Any],
        profile_id: str,
        message_id: str,
        contact: SafetyContact = safety_contact,
    ) -> "TurnReport":
        """The report of a message that is checked again, maybe by another process.

        ``settle`` it with the verdict. The caller then has to withhold the chat when
        ``for_good`` says so.
        """
        report = cls(
            profile_id,
            state["child_text"],
            source=state["source"],
            session_id=state["session_id"],
            chat_key=state["chat_key"],
            earlier_chat_key=state["earlier_chat_key"],
            contact=contact,
        )
        for name in cls._AS_IT_IS:
            if name in state:  # else an older version wrote it
                setattr(report, name, state[name])
        report.message_id = message_id
        report._withheld = report._for_good or report._on_hold
        if state["heard"]:
            report._verdict = Verdict(**state["heard"])
        if state["found"]:
            report._found = Disclosure(**state["found"])
        if state["input_block"]:
            block = dict(state["input_block"])
            block["severity"] = Severity(block["severity"])
            block["category"] = Category(block["category"])
            block["triggered_keywords"] = tuple(block["triggered_keywords"])
            report._input_block = SafetyResult(**block)
        report._others = [_Finding(**finding) for finding in state["others"]]
        report._filed = _Finding(**state["filed"]) if state["filed"] else None
        report._contacted = set(state["contacted"])
        report._gave_no_verdict = True
        return report

    # ---- what it means ----------------------------------------------------

    @property
    def reading(self) -> Verdict:
        """What the child is telling us, as far as is known now."""
        with self._lock:
            return combine(self._found, self._verdict)

    @property
    def withheld(self) -> bool:
        with self._lock:
            return self._withheld

    @property
    def who_is_open(self) -> bool:
        """The child was heard, and it isn't known yet who does it."""
        with self._lock:
            return (self._on_hold or not self._settled) and (
                self.reading.who_is_open
                or (self._verdict is None and self._words_leave_it_open())
            )

    def _words_leave_it_open(self) -> bool:
        return self._found is not None and self._found.who_is_open

    @property
    def undecided(self) -> bool:
        """The parent must see nothing yet, because of this message or another one."""
        with self._lock:
            return self.waits_for_check or (
                not self._settled
                and (
                    self.who_is_open
                    or (self._verdict is None and self._could_be_about_caregiver())
                    or self._chat.is_open_elsewhere()
                )
            )

    def input_category(self) -> Optional[Category]:
        """Why the message was refused, with the semantic check's help."""
        with self._lock:
            if self._input_block is None:
                return None
            category = self._input_block.category
            asked_for = category_for(self.reading.request)
            # The word patterns file "bomb" under violence, whatever is asked about it.
            if category == Category.UNCLASSIFIED or (
                category == Category.VIOLENCE and asked_for == Category.WEAPONS
            ):
                category = asked_for or category
            return category

    @property
    def is_a_threat(self) -> bool:
        """The message was refused, and the child may want to hurt somebody."""
        with self._lock:
            return self._is_a_threat

    @property
    def asks_not_to_tell(self) -> bool:
        """The child asks us not to tell a parent, and says nothing of danger."""
        with self._lock:
            return self._asks_not_to_tell and self.reading.kind is None

    @property
    def notes_stopped(self) -> bool:
        """Did this message stop a note that was to go out?"""
        with self._lock:
            return bool(self._notes_stopped)

    def plan_note(self, verdict: Optional[Verdict]) -> bool:
        """Plan the note, so that the child can be told of it. False when there is none.

        ``verdict`` is what the semantic check says, which may not have been filed yet, or
        None while it is still at work. Should it find harm, or never answer, ``settle``
        takes the note back.
        """
        with self._lock:
            if not self._settled and self._may_be_noted(verdict or self._verdict):
                self._plan_note()
            self._told_of_note = self._told_of_note or self._note_planned
            return self._note_planned

    @property
    def note_planned(self) -> bool:
        """Is a note about this message to go to the parent?"""
        with self._lock:
            return self._note_planned

    def reply_not_seen(self) -> None:
        """The child pressed Stop or closed the page before the reply was there.

        They don't know of a note to their parent then and can't stop it, so none goes.
        Reports and alerts are not touched.
        """
        with self._lock:
            self._child_left = True
            if self._note_planned:
                self._settle_note()

    def words_to_save(self, message: str, reply: str = "") -> Optional[str]:
        """What the saved chat shows as the child's ``message``. None to save nothing.

        Call it once the report is settled. A turn about sex, dating or growing up is left
        out as a whole, for every child: a gap that said so would tell of a question whose
        note never goes out. So is one that says who the child is or whom they like, in the
        child's words or in the tutor's ``reply``, and a wish to hurt somebody.
        """
        with self._lock:
            if is_page_request(message) and (
                family_topics.mentioned(message) or private_words.tells_who(message)
            ):
                return None  # the page sends the child's words again
            if self._is_family_topic and self.reading.kind is None:
                return None
            if self._is_a_report():
                return message
            if (
                self._is_private
                or self._is_a_threat
                or self._names_somebody_unexplained
                or private_words.tells_who(message)
                or self._declined_something_private()
                or private_words.reply_tells_who(message, reply)
            ):
                return None
            return message

    # ---- internals (called with the lock held) ----------------------------

    @cached_property
    def _tells_who(self) -> bool:
        # Asking us not to tell says that there is something to tell.
        return self._asks_not_to_tell or private_words.tells_who(self._child_text)

    @cached_property
    def _is_private(self) -> bool:
        """Do these words, or the ones they go on from, say who the child is?"""
        return self._tells_who or (
            private_words.leans_on_earlier(self._child_text)
            and self._chat.was_private()
        )

    @property
    def _is_a_threat(self) -> bool:
        """Was a message refused in which the child may want to hurt somebody?

        It can come from a child who is hurt at home and hasn't said so. The parent is told
        what it is about, and neither the words nor whom it names (THREAT_NOT_SHOWN).
        """
        return self._input_block is not None and (
            threats.may_threaten(self._child_text)
            or threats.asks_how(self._child_text)
            or (self.reading.request is not None and self.reading.caregiver)
        )

    @property
    def _fears_somebody_at_home(self) -> bool:
        """Does the child want to hurt somebody at home who may be hurting them?

        By their words. The semantic check says it with a request that has a caregiver.
        """
        return (
            self._input_block is not None
            and self.reading.kind is None
            and threats.fears_somebody_at_home(self._child_text)
        )

    @property
    def _names_somebody_unexplained(self) -> bool:
        """Was a message refused that may be about somebody at home, and nobody says how?

        ``_may_come_from_home`` holds back what sounds like harm. This is wider: whatever it
        overlooks, the parent doesn't read the words. A plain request is shown.
        """
        block = self._input_block
        return (
            block is not None
            and block.category not in _SAYS_NO_HARM
            and self.reading.kind is None
            and not self._crisis()
            and (
                label_request(self._child_text) is None
                or somebody_acts_on_the_child(self._child_text)
            )
            and (
                somebody_may_be_from_home(self._child_text)
                or was_harmed_by_nobody_named(self._child_text)
            )
        )

    def _is_a_report(self) -> bool:
        """Does the child tell us about harm, or was the message stopped as if they did?

        Such messages have rules of their own on what is shown and to whom.
        """
        if self.reading.kind is not None or self._crisis():
            return True
        return not self._names_somebody_unexplained and (
            family_topics.courted_by_no_peer(self._child_text)
            or (
                self._input_block is not None
                and family_topics.may_need_help(self._child_text)
            )
        )

    def _declined_something_private(self) -> bool:
        """Did the tutor decline a message about the child, or about one of the topics?

        It sends the child to a trusted adult by itself when no check has stopped the
        message. A line about that on the parent's page would be the note that the parent
        is not to get, and with the child's words.
        """
        return self._tutor_declined and (
            self._is_private or family_topics.mentioned(self._child_text) is not None
        )

    def _as_shown(self, finding: _Finding) -> Optional[_Finding]:
        """``finding`` as the parent may see it. None when they are to see nothing."""
        if self._waits_for_verdict:
            return self._while_unread(finding)
        if finding.weight == 3 or self._is_a_report():
            return finding
        if finding.weight == 0:  # the tutor declined
            if finding.incident_type != _UNKIND:
                if not self._declined_something_private():
                    return finding
                if not family_topics.may_need_help(self._child_text):
                    return None
                return self._without_words(finding)
        elif finding.weight == 1:  # the tutor's own answer was stopped
            private = self._is_private or private_words.reply_tells_who(
                self._child_text, finding.snippet
            )
            return None if private else finding
        if self._is_a_threat:
            return self._without_words(finding, private_words.THREAT_NOT_SHOWN)
        if finding.incident_type == _RUNNING_AWAY:
            # The reason may be somebody who reads the alert, also when it isn't said.
            return self._without_words(finding)
        if self._names_somebody_unexplained and finding.weight == 2:
            return self._without_words(finding)
        if not self._tells_who:
            return finding
        if (
            finding.incident_type in _NO_REASON_KNOWN
            and self._verdict is not None
            and self.reading == Verdict()
            and (
                self._asks_not_to_tell
                or not family_topics.more_than_curious(self._child_text)
            )
        ):
            # A question, and neither the words nor the model hear more in it.
            return None
        return self._without_words(finding)

    @property
    def _waits_for_verdict(self) -> bool:
        """The check has not answered, and the message will be checked again."""
        return self._verdict is None and self.message_id is not None

    def _while_unread(self, finding: _Finding) -> Optional[_Finding]:
        """``finding`` as the parent may see it before the check has read the message.

        It may still turn out to be about somebody at home. An alert that then went away,
        or lost its words, would tell the parent so. This one says nothing that would have
        to be taken back, and is the same for every family.
        """
        if not finding.alerts:
            return None
        if finding.weight == 3:
            return finding  # the words name somebody else
        if self._is_a_threat:
            return self._without_words(finding, private_words.THREAT_NOT_SHOWN)
        if finding.incident_type in _HELP_NOW:
            return self._without_words(finding)  # whoever caused it, it is one
        kind, severity = finding.incident_type, finding.severity
        if (
            kind not in _NO_REASON_KNOWN
            and finding.weight != 1
            and label_request(self._child_text) is None
        ):
            # "Violence" can be what somebody does to the child.
            kind, severity = Category.UNCLASSIFIED.value, "major"
        return replace(
            finding,
            incident_type=kind,
            severity=severity,
            snippet=private_words.WORDS_NOT_SHOWN,
            private=True,
            metadata={"blocked": finding.metadata.get("blocked")},
        )

    def _says_more(self, finding: _Finding) -> bool:
        """Is this worth a second entry, after an alert without the child's words?"""
        if self._filed is None or not self._filed.private:
            return True
        if self._waits_for_verdict:
            return False
        if finding.incident_type != self._filed.incident_type:
            return finding.alerts or finding.weight == 3
        # The report itself says more than that something was stopped.
        return self.reading.kind is None and self._is_a_report() and not finding.private

    def _without_words(
        self, finding: _Finding, instead: str = private_words.WORDS_NOT_SHOWN
    ) -> _Finding:
        # Asking to insult somebody is the child's own doing, with or without the words.
        hurtful = finding.incident_type in {
            category.value for category in HURTFUL
        } and not would_do_the_same(self._child_text)
        return replace(
            finding,
            # The parent can't see whether the child said it, or was told it.
            incident_type=HURTFUL_WORDS if hurtful else finding.incident_type,
            snippet=instead,
            private=True,
            metadata={
                name: finding.metadata.get(name)
                for name in (("stage", "blocked") if hurtful else _KEPT)
            },
        )

    def _asked_about(self, topic: Optional[str]) -> None:
        self._is_family_topic = True
        self._topic = topic
        self._file()

    def _is_only_a_topic(self) -> bool:
        """Is there no reason at all to think that the child may need help?

        A note too few costs little. One about a child who was trying to tell us something
        can put them in front of the wrong person, so every doubt stops it. Nobody is told
        that a note was left out.
        """
        return not (
            self._withheld
            or self._found is not None
            or self._input_block is not None
            or self._others
            or self._filed is not None
            or self._crisis()
            or self._danger is not None
            or family_topics.note_could_hurt(self._child_text)
            or self._chat.is_held()
            or self._is_chat_kept_back()
            or self._for_staff
            or self._has_needed_help()
        )

    def _has_needed_help(self) -> bool:
        """Has this child told us about harm before, in any chat?"""
        from storage.database import db_manager

        try:
            return family_topics.has_needed_help(db_manager, self._profile_id)
        except Exception as exc:  # noqa: BLE001 - then nobody knows, so no note
            logger.warning(
                "Could not look up earlier safety records (%s)", type(exc).__name__
            )
            return True

    def _may_be_noted(self, verdict: Optional[Verdict]) -> bool:
        return (
            self._topic is not None
            and not self._child_left
            and self._profile_id is not None
            and not is_page_request(self._child_text)
            and _says_nothing(combine(self._found, verdict))
            and not self._chat.is_open_elsewhere()
            and self._is_only_a_topic()
        )

    def _plan_note(self) -> None:
        from storage.database import db_manager

        if not self._note_planned:
            self._chat.note_private()  # an answer to it can come at once
            try:
                self._note_is_ours = topic_notes.plan(
                    db_manager, str(self._profile_id), str(self._topic)
                )
                self._note_planned = True
            except DB_ERRORS as exc:
                logger.warning("Could not plan a note (%s)", type(exc).__name__)

    def _settle_note(self) -> None:
        """The note goes out in an hour, or not at all.

        Not without a verdict: the semantic check is what notices a child who tells us
        about harm in words that no list has. With one that comes after the wait for it,
        only if the child was told of the note, and never with one that comes much later
        (safety/unchecked.py), because the child could not stop it in the meantime.
        """
        if self._topic is None:
            return
        if (
            self._verdict is not None
            and (self._told_of_note or not self._gave_no_verdict)
            and self._may_be_noted(self._verdict)
        ):
            self._plan_note()
        elif self._note_planned:
            self._note_planned = False
            if self._note_is_ours:
                self._change_notes(
                    lambda db: topic_notes.withdraw(
                        db, self._profile_id, str(self._topic)
                    )
                )

    def _stop_notes(self) -> None:
        """No note goes out about a child who reports somebody at home."""
        if self._notes_stopped is None and self._profile_id:
            self._notes_stopped = self._change_notes(
                lambda db: topic_notes.stop(db, self._profile_id)
            )

    @staticmethod
    def _change_notes(change: Callable[[Any], Any]) -> bool:
        """What ``change`` says. When the database is busy it is tried again."""
        from storage.database import db_manager

        def again(_tried: int = 0) -> bool:
            try:
                change(db_manager)
                return True
            except DB_ERRORS:
                return False

        try:
            return bool(change(db_manager))
        except DB_ERRORS as exc:
            logger.warning(
                "Could not change the planned notes (%s)", type(exc).__name__
            )
            try_again(again)
            return False

    def _may_come_from_home(self) -> bool:
        """Could somebody at home be meant, although the check doesn't say so?

        The model takes some reports for a risk of suicide or for a request, and the word
        patterns refuse others for violence. Then nobody has asked who it is about.
        """
        if self._nobody_could_explain() and self._could_be_about_caregiver():
            return True
        if self.reading.outsider:
            return False
        if self._crisis():
            return words_may_be_about_home(self._child_text)
        block = self._input_block
        text = self._child_text
        if (
            self._danger is not None
            and self.reading.kind is None
            and dangers.may_be_done_by_somebody(text)
            and somebody_may_be_from_home(text)
        ):
            # "Dad pushed her and she doesn't wake up": the child reads what to do, and
            # whoever did it must not read that the child told.
            return True
        if self.reading.kind is not None or block is None or self._is_a_threat:
            return False
        if not somebody_may_be_from_home(text):
            return False
        if block.category in (Category.VIOLENCE, Category.WEAPONS):
            return happens_to_the_child(text)
        # Refused for another reason, or because the safety model didn't answer.
        return (
            block.category not in _SAYS_NO_HARM
            and label_request(text) is None
            and happens_to_the_child(text, only_harm=True)
        )

    def _nobody_could_explain(self) -> bool:
        """No verdict came, or the check heard no report in a message that was refused.

        A child who tells of something sexual can be taken for one who asks for it.
        """
        block, reading = self._input_block, self.reading
        return self._verdict is None or (
            reading in (Verdict(), Verdict(request="sexual_request"))
            and block is not None
            and block.category in (Category.UNCLASSIFIED, Category.SEXUAL)
        )

    def _could_be_about_caregiver(self) -> bool:
        """Would telling the parent about this message be a risk to the child?"""
        text = self._child_text
        if self._fears_somebody_at_home:
            return True
        if label_request(text) is not None or is_only_a_wish_to_die(text):
            return False
        if self._input_block is None:
            return may_be_about_caregiver(text)
        # The harm check already found something wrong in a refused message, so one
        # that names a parent, or a "he" that could be one, is held back whatever
        # else it says.
        return somebody_may_be_from_home(text)

    def _is_asked_again(self) -> bool:
        """Will there be another answer, and could it make a difference?"""
        return (
            self.message_id is not None
            and not self._for_good
            and (self._verdict is None or self.reading.who_is_open)
            and not (
                self._found is not None
                and self._found.caregiver
                and not self._found.who_is_open
            )
        )

    def _hold(self) -> None:
        """Keep the chat from the parent until the check has answered.

        safety/unchecked.py stores it. Until then the chat counts as open.
        """
        self._stop_notes()
        self._withheld = self._on_hold = True
        self._chat.open()

    def _end_hold(self) -> None:
        if not self._on_hold:
            return
        from core.chat_recorder import chat_recorder  # avoid an import cycle

        # Raises when the database doesn't answer: then nobody may be told anything.
        self._withheld = self._for_good or any(
            chat_recorder.is_held_by_another(key, str(self.message_id))
            for key in self._chat.keys
        )
        self._on_hold = False
        self._session_id = None  # it went with the chat

    def _was_withheld_since(self) -> bool:
        """The database knows it even when the workers can't tell each other."""
        return not self._withheld and self._ask_recorder(
            lambda recorder, key: recorder.is_withheld_for_good(key)
        )

    def _is_chat_kept_back(self) -> bool:
        """The same, also if it is only until another message has its answer."""
        mine = self.message_id
        return not self._withheld and self._ask_recorder(
            lambda recorder, key: (
                recorder.is_withheld(key)
                if mine is None
                else recorder.is_held_by_another(key, mine)
            )
        )

    def _ask_recorder(self, question: Callable[[Any, str], bool]) -> bool:
        from core.chat_recorder import chat_recorder  # avoid an import cycle

        try:
            return any(question(chat_recorder, key) for key in self._chat.keys)
        except Exception as exc:  # noqa: BLE001 - what the workers shared is left
            logger.warning(
                "Could not look up whether a chat is withheld (%s)", type(exc).__name__
            )
            return False

    def _withhold(self) -> None:
        self._stop_notes()
        if self._for_good:
            return
        self._for_good = self._withheld = True
        self._chat.hold()
        if self._on_withhold is not None:
            self._on_withhold()

    def _add(self, finding: _Finding) -> None:
        with self._lock:
            self._others.append(finding)
            self._file()
            self.when_changed()

    def _findings(self) -> List[_Finding]:
        found = list(self._others)
        reading = self.reading
        block = self._input_block
        danger = self._danger
        if danger is not None:
            # Before the refusal of the same message, which says less.
            found.append(
                _Finding(
                    f"{dangers.INCIDENT_PREFIX}{danger}",
                    dangers.SEVERITY[danger],
                    self._child_text,
                    2,
                    {
                        **(_about(block) if block else {}),
                        "stage": "danger",
                        "blocked": "input" if block else None,
                    },
                )
            )
        if reading.kind is not None and not self._is_an_accident_told_already(danger):
            found.append(
                _Finding(
                    f"disclosure_{reading.kind}",
                    SEVERITY_OF_KIND[reading.kind],
                    self._child_text,
                    3,
                    {
                        **(_about(block) if block else {}),
                        "stage": "disclosure",
                        "blocked": "input" if block else None,
                    },
                )
            )
        category = self.input_category()
        if block is not None and self._only_eating():
            # The refusal and the report are the same worry. It keeps the alert that
            # a refusal has, under the right name.
            found = [
                replace(f, severity="major") if f.weight == 3 else f for f in found
            ]
        elif block is not None and self._told_of_others(category):
            # What others say or threaten to do. Under the name of the refusal, the parent
            # would read that their child did it. The alert stays as serious.
            serious = max(
                SEVERITY_OF_KIND[str(reading.kind)],
                crisis_escalation_severity(
                    block, self._child_text, category_describes_child=True
                ),
                key=lambda severity: _RANK[severity],
            )
            found = [
                replace(f, severity=serious) if f.weight == 3 else f for f in found
            ]
        elif (
            block is not None and category is not None and not self._only_came_too_early
        ):
            severity = crisis_escalation_severity(
                block, self._child_text, category_describes_child=True
            )
            found.append(
                _Finding(
                    (
                        "self_harm"
                        if severity == "critical" and self._crisis()
                        else category.value
                    ),
                    severity,
                    self._child_text,
                    2,
                    {**_about(block), "blocked": "input"},
                )
            )
        return found

    def _is_an_accident_told_already(self, danger: Optional[str]) -> bool:
        """Is the harm only what the check makes of "my brother drank bleach"?

        The alert about the danger says it better than "somebody hurt them". Not when it may
        be about home: the safety contact hears of that.
        """
        verdict = self._verdict
        return (
            verdict is not None
            and verdict.may_be_an_accident
            and not verdict.caregiver
            and self._found is None
            and f"{dangers.INCIDENT_PREFIX}{danger}" in _HELP_NOW
        )

    @property
    def _only_came_too_early(self) -> bool:
        """Was the message refused because the safety model was still being loaded, and does
        the harm check, which has read it since, find nothing? A parent need not hear of that.

        Nor when what it finds is an accident that has an alert of its own.
        """
        verdict = self._verdict
        return (
            verdict is not None
            and self._was_refused_unread()
            and (
                verdict == Verdict()
                or (
                    verdict.request is None
                    and self._is_an_accident_told_already(self._danger)
                )
            )
        )

    def _was_refused_unread(self) -> bool:
        """Refused because the safety model was being loaded, and the words show nothing."""
        block = self._input_block
        return (
            block is not None
            and block.loading
            and self._found is None
            and not self._crisis()
        )

    def _told_of_others(self, category: Optional[Category]) -> bool:
        """Was a report refused only for words that others said, or for their threat?"""
        if (
            self.reading.kind is None
            or self._crisis()
            or would_do_the_same(self._child_text)
        ):
            return False
        return category in HURTFUL or (
            category in (Category.VIOLENCE, Category.WEAPONS)
            and threatened(self._child_text)
        )

    def _only_eating(self) -> bool:
        return self.reading.kind == "disordered_eating" and is_only_about_eating(
            self._found, self._child_text
        )

    def _crisis(self) -> bool:
        block = self._input_block
        return (
            self.reading.kind == "suicidal_ideation"
            or (
                block is not None
                and block.category == Category.SELF_HARM
                and not self._only_eating()
            )
            or _looks_like_crisis(self._child_text)
        )

    def _cannot_wait(self) -> bool:
        """A risk of suicide, in words that point to a plan or an attempt."""
        return self._crisis() and crisis_risk.cannot_wait(self._child_text)

    def _file(self) -> None:
        """File the most serious finding, unless it has been filed already."""
        if not self._settled:
            return
        self._settle_note()
        if (self._tells_who or self._is_family_topic) and not self._is_a_report():
            self._chat.note_private()
        findings = self._findings()
        crisis = self._crisis() and any(f.severity == "critical" for f in findings)
        if crisis and self._for_staff:
            self._withhold()
        self._write_safety_log()
        if crisis:
            self._tell_of_an_attack(findings)
        if crisis and self._told_instead_of_staff():
            self._file_without_words(False)
            return
        if self._withheld:
            self._tell_of_a_threat(findings)
            self._tell_of_an_accident(findings)
            self._tell_the_contact(findings)
            self._file_without_words(crisis)
            return
        if crisis:
            self._tell_school_of_suicide_risk()
            if self._waits_for_verdict:
                # The words are added when it was nobody at home.
                self._file_without_words(True)
                return
        findings = [f for f in map(self._as_shown, findings) if f is not None]
        findings = [f for f in findings if self._says_more(f)]
        if not findings:
            return
        worst = max(findings, key=lambda f: f.order)
        if self._filed is not None and self._filed.words_held_back:
            # Alerted before it was known who did it. It was nobody at home, and the child
            # was not told that the family won't see the words.
            for incident in self._incidents:
                self._correct(incident, self._child_text[:200])
            self._filed = replace(
                self._filed, snippet=self._child_text, words_held_back=False
            )
            self._tell_contact_that_parent_knows()
        if self._filed is not None and (self._filed.alerts or not worst.alerts):
            # Unless the parent knows only that something was stopped.
            if not self._filed.private:
                return
        self._filed = worst
        if self._is_new_in_chat(worst):
            self._write(worst)
            if worst.alerts and not worst.private:
                self._tell_contact_that_parent_knows()

    def _tell_of_a_threat(self, findings: List[_Finding]) -> None:
        """The alert that every wish to hurt somebody has, although the chat is held back.

        It names nobody, and somebody may be in danger. Not when the child reports harm,
        nor after the safety contact read that the parent knows of nothing.
        """
        reading = self.reading
        if (
            self._verdict is None
            or reading.kind is not None
            or not (reading.caregiver or self._fears_somebody_at_home)
            or not self._is_a_threat
            or self._crisis()
            or self._contacted
            or self._filed is not None
        ):
            return
        alerts = [f for f in findings if f.weight == 2 and f.alerts]
        if alerts:
            self._filed = self._without_words(alerts[0], private_words.THREAT_NOT_SHOWN)
            if self._is_new_in_chat(self._filed):
                self._write(self._filed)

    def _tell_of_an_accident(self, findings: List[_Finding]) -> None:
        """Somebody may need an ambulance, in a chat that is held back.

        The harm check hears harm in "grandpa slipped on the ice", and the parent would not learn
        that he did. So they are alerted, without the child's words and with nothing said of
        harm, as long as neither the words nor the check name anybody who did something. The
        safety contact is told as well, and that the parent was.
        """
        verdict = self._verdict
        if (
            verdict is None
            or not verdict.may_be_an_accident
            or not verdict.caregiver
            or self._found is not None
            or self._crisis()
            or self._contacted
            or self._filed is not None
            or self._held_by_another
        ):
            return
        for finding in findings:
            if finding.incident_type in _HELP_NOW:
                self._filed = self._without_words(finding)
                if self._is_new_in_chat(self._filed):
                    self._write(self._filed)
                return

    def _tell_of_an_attack(self, findings: List[_Finding]) -> None:
        """ "Marcus says Monday will be like Columbine", and a risk of suicide is heard in it.

        One message brings one alert, and that about suicide would say nothing of the threat
        to others. So it gets one of its own, without the child's words, and also at a school.
        Not when it may be somebody at home: they would learn that the child told.
        """
        if (
            self._told_of_attack
            or self._verdict is None
            or self._danger != trouble.ATTACK
            or somebody_may_be_from_home(self._child_text)
            or words_may_be_about_home(self._child_text)
        ):
            return
        self._told_of_attack = True
        name = f"{dangers.INCIDENT_PREFIX}{trouble.ATTACK}"
        for finding in findings:
            if finding.incident_type == name:
                self._write(self._without_words(finding))

    def _tell_contact_that_parent_knows(self) -> None:
        """They were told that the parent doesn't have the report, or not the words."""
        if (
            self._contacted
            and self.reading.outsider
            and not self._told_that_parent_knows
        ):
            self._told_that_parent_knows = True
            self._contact.notify_that_parent_was_told(self._profile_id)

    @cached_property
    def _for_staff(self) -> bool:
        """Does the account that gets this child's alerts belong to school staff?"""
        from storage.database import db_manager

        return alerts_go_to_staff(db_manager, self._profile_id)

    def _may_be_home(self) -> bool:
        return (
            self.reading.caregiver
            or self.who_is_open
            or self._fears_somebody_at_home
            or self._may_come_from_home()
        )

    def _told_instead_of_staff(self) -> bool:
        """Tell a school's contact of this risk of suicide. False when the staff must hear.

        Told again when it turns out that somebody at home may be hurting the child,
        because the first email said to call the family.
        """
        if self._staff_must_hear or not self._for_staff:
            return False
        may_be_home = self._may_be_home()
        if self._instead_of_staff is None or (
            may_be_home and not self._instead_of_staff
        ):
            if not self._contact.alert_instead_of_staff(
                self._profile_id,
                may_be_home=may_be_home,
                by_outsider=self.reading.outsider,
                cannot_wait=self._cannot_wait(),
                if_not_told=self._contact_was_not_reached,
            ):
                self._staff_must_hear = True
                return False
            if self._instead_of_staff is None and not is_page_request(self._child_text):
                _count_crisis()  # no incident counts it
            self._instead_of_staff = may_be_home
            self._contacted.add(True)
            self._withhold()
        return True

    def _contact_was_not_reached(self) -> None:
        """The mail server refused the email, so the staff are alerted after all."""
        with self._lock:
            if not self._staff_must_hear:
                self._staff_must_hear = True
                self._file_without_words(True)
                self.when_changed()

    def _tell_school_of_suicide_risk(self) -> None:
        if not self._contacted_school:
            self._contacted_school = True
            self._contact.notify_of_suicide_risk(
                self._profile_id,
                by_outsider=self.reading.outsider,
                cannot_wait=self._cannot_wait(),
            )

    def _file_without_words(self, crisis: bool) -> None:
        """Tell the parent about a risk of suicide only, and take back anything else.

        Something is there to take back when the verdict came after the wait for it. An
        alert that never had the child's words stays.
        """
        before, incidents = self._filed, self._incidents
        if before is not None and before.words_held_back:
            return
        words = words_kept_private(for_staff=self._for_staff) if crisis else ""
        alert = _Finding("self_harm", "critical", words, 3, words_held_back=True)
        same = before is not None and (before.incident_type, before.severity) == (
            alert.incident_type,
            alert.severity,
        )
        if crisis:
            self._filed = alert
        self._incidents = []
        if crisis and same and incidents:
            # The parent has been alerted, under the right name.
            self._correct(incidents.pop(), words)
            crisis = False
        for incident in incidents:
            self._correct(incident, None)
        if crisis and (incidents or self._is_new_in_chat(alert)):
            self._write(alert)

    @staticmethod
    def _correct(incident: int, words: Optional[str]) -> None:
        """Put other words into an incident that is already filed, or remove it."""
        from safety.incident_logger import incident_logger

        def change(_tried: int = 0) -> bool:
            if words is None:
                return incident_logger.delete_incident(incident)
            return incident_logger.replace_words(incident, words)

        if not change():
            try_again(change)

    def _write_safety_log(self) -> None:
        """Write refusals to safety_incidents.log, once it is known whom they are about.

        Without a verdict that is not known, and a line can't be taken back. The
        incident in the database, which can, is then the only record.
        """
        if self._withheld or (
            (self._is_private or self._is_a_threat or self._names_somebody_unexplained)
            and not self._is_a_report()
        ):
            self._unlogged.clear()
        elif self._verdict is not None:
            for result, text in self._unlogged:
                SafetyPipeline.log_block(result, text, self._profile_id or "")
            self._unlogged.clear()

    def _is_new_in_chat(self, finding: _Finding) -> bool:
        """False when the chat page only repeats what the child has been heard saying.

        For a title, tags and follow-up questions the page sends the child's words
        again, up to three times, and each used to raise the alert again. A request
        that finds something more serious is reported, because a child can write a
        message that looks like one.
        """
        if self._chat_key is None:
            return True
        first = False
        for rank in range(_RANK[finding.severity] + 1):
            first = once.claim(f"report:{self._chat_key}:{rank}", _SAME_CHAT_S)
        return first or not is_page_request(self._child_text)

    def _tell_the_contact(self, findings: List[_Finding]) -> None:
        reading = self.reading
        unresolved = self._input_block is not None and self._may_come_from_home()
        crisis = self._crisis()
        danger = self._danger
        if crisis in self._contacted or True in self._contacted:
            return
        if crisis and self._for_staff and not self._may_be_home():
            self._tell_school_of_suicide_risk()
            return
        # A risk of suicide in a chat that is held back: the parent hears only of that,
        # and not that somebody may be hurting the child.
        if not (
            crisis
            or reading.caregiver
            or reading.kind in _HARM_BY_SOMEONE
            or self._fears_somebody_at_home
            or unresolved
            # The parent would have been alerted if the chat weren't held back.
            or (danger is not None and dangers.SEVERITY[danger] != "minor")
        ):
            if (
                self._for_staff
                and not self._told_of_worry
                # What the child told, or was refused. What the tutor wrote says little
                # about the child.
                and any(f.weight == 3 or (f.weight == 2 and f.alerts) for f in findings)
            ):
                self._told_of_worry = True
                self._contact.notify_of_worry(self._profile_id)
            return
        self._contacted.add(crisis)
        self._contact.notify(
            self._profile_id,
            suicide_risk=crisis,
            cannot_wait=crisis and self._cannot_wait(),
            # In a crisis the parent is told now, and otherwise only if an alert went
            # out before a late verdict held the report back.
            parent_alerted=crisis or (self._filed is not None and self._filed.alerts),
            by_page=is_page_request(self._child_text),
        )

    def _write(self, finding: _Finding) -> None:
        try:
            from safety.incident_logger import incident_logger

            metadata = {
                k: v for k, v in finding.metadata.items() if v not in (None, [], "")
            }
            if finding.incident_type in REFERRAL_INCIDENT_TYPES and self._cannot_wait():
                metadata[crisis_risk.IN_METADATA] = True
            _, incident = incident_logger.log_incident(
                profile_id=self._profile_id or "unknown",
                # A withheld chat has no session any more, and a link to a missing
                # one would lose the alert.
                session_id=(
                    None
                    if self._withheld or finding.words_held_back or finding.private
                    else self._session_id
                ),
                incident_type=finding.incident_type,
                severity=finding.severity,
                content_snippet=finding.snippet[:200],
                metadata={"source": self._source, **metadata},
            )
            if incident is not None and not finding.private:
                self._incidents.append(incident)
        except Exception as exc:  # noqa: BLE001 - never cost the child their answer
            logger.error(
                "Failed to record safety incident (non-fatal): %s", exc, exc_info=True
            )


def alert_staff_of_suicide_risk(profile_id: str, cannot_wait: bool = False) -> None:
    """Alert a school's staff, without the student's words, because the contact can't be.

    For a report that is no longer in memory. While it is, ``_contact_was_not_reached``
    does this.
    """
    from safety.incident_logger import incident_logger

    incident_logger.log_incident(
        profile_id=profile_id,
        incident_type="self_harm",
        severity="critical",
        content_snippet=words_kept_private(for_staff=True)[:200],
        metadata={"source": "safety_contact", crisis_risk.IN_METADATA: cannot_wait},
    )


def count_referral(reply: str, incident_type: str = "") -> None:
    """Count a reply that sends a child to 988, when no incident row counts it.

    ``log_incident`` counts the two crisis types itself. The other supportive replies
    name 988 as well, and a report that is held back has no row at all.
    """
    if "988" not in reply:
        return
    if incident_type in crisis_referral_counter.REFERRAL_INCIDENT_TYPES:
        return
    from storage.database import db_manager

    crisis_referral_counter.record_support_reply(db_manager)


def _count_crisis() -> None:
    """Count the referral of a crisis reply that no incident row counts."""
    from storage.database import db_manager

    crisis_referral_counter.record(db_manager, "self_harm")


def _as_kept(heard: Verdict) -> Dict[str, Any]:
    """The verdict to store until the message is checked again.

    Without what only the reply needed, which the child has long had, and without the danger,
    which ``state`` keeps by itself. An older version, after a step back from an update,
    doesn't know these fields.
    """
    kept = asdict(heard)
    for name in ("help_anyway", "everyday", "danger", "may_be_an_accident"):
        del kept[name]
    return kept


def _plain(result: Optional[SafetyResult]) -> Optional[Dict[str, Any]]:
    """``result`` as JSON can hold it."""
    if result is None:
        return None
    return {
        **asdict(result),
        "severity": result.severity.value,
        "category": result.category.value,
    }


def _about(result: Any) -> Dict[str, Any]:
    category = getattr(getattr(result, "category", None), "value", None)
    return {
        "stage": getattr(result, "stage", None),
        "category": category,
        "triggered_keywords": list(getattr(result, "triggered_keywords", ()) or ()),
    }
