"""Answer a child who tells us about harm, on either chat route.

A disclosure gets a fixed, reviewed reply (safety/disclosure_response.py) in place of
the tutor's. The word patterns decide at once. The semantic check runs beside the
tutor, and the first words of a reply wait for it only when the message may be about
the child's own life, so ordinary schoolwork is never slowed down. Nor does the child wait
until the check knows who did it: only what the parent can see waits for that.

What adults are told is decided in safety/turn_report.py.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import replace
from typing import Awaitable, Callable, List, Optional, Sequence, Tuple

from config import system_config
from core.chat_recorder import ChatTurn
from core.model_servers import CHILD_WAITS, MAY_NEED_HELP, in_a_hurry
from core.topic_gate import is_obvious_schoolwork
from safety import (
    crisis_risk,
    dangers,
    death_threats,
    hard_days,
    hard_things,
    medicine,
    trouble,
)
from safety.disclosure_detector import (
    Disclosure,
    detect_disclosure,
    may_be_personal,
    may_hurt_themselves,
)
from safety.disclosure_queue import DisclosureQueue, _Job
from safety.disclosure_response import (
    NOT_READ_YET,
    UNCERTAIN_REPLY,
    is_supportive,
    reply_for,
    says_words_stay_private,
    threat_reply,
)
from safety.disclosure_semantic import Verdict
from safety.family_topics import NOTE_STOPPED, about_the_note, kind_reply
from safety.people import somebody_may_be_from_home
from safety.pipeline import SafetyPipeline, _looks_like_crisis, safety_pipeline
from safety.pipeline.models import Category, SafetyResult, Severity
from safety.pipeline.request_labels import label_request
from safety.turn_report import TurnReport, count_referral, is_only_about_eating
from safety.unchecked import KeptMessage, keep
from safety.words_alone import Heard
from utils.logger import get_logger
from utils.page_requests import is_page_request

logger = get_logger(__name__)

# Reports of a child who has to manage without a grown-up. When such a message also asks
# about medicine, the reply says that too. The others keep to what is more urgent.
_LEFT_TO_COPE = frozenset({"neglect", "unspecified"})
# What to do about these can't wait, and the reply to a report doesn't say it.
_STANDS_FIRST = frozenset({trouble.RIDE, trouble.DARE, trouble.INJURY, trouble.RISKY})
# Nobody else does these to a child.
_NOBODY_DOES_IT = frozenset({"suicidal_ideation", "disordered_eating"})

# A refused message, or one the word patterns recognised: no answer is being written
# meanwhile, and the right one depends on the verdict.
REFUSAL_WAIT_S = float(os.getenv("DISCLOSURE_VERDICT_WAIT_S", "15"))
# While the safety model is being loaded, the model of the harm check mostly is too. What the
# child reads without its answer already says when to call 911, and seconds count then.
LOADING_WAIT_S = 5.0
# A message the tutor is already answering. Counted from the first time the reply is
# ready, so a verdict that comes while the tutor writes costs the child nothing.
FIRST_WORDS_WAIT_S = float(os.getenv("DISCLOSURE_FIRST_WORDS_WAIT_S", "10"))


def _help_is_urgent(text: str) -> bool:
    """Do the words alone say, or leave open, that somebody needs help right now?"""
    return not is_page_request(text) and (
        detect_disclosure(text) is not None
        or dangers.asked_about(text) is not None
        or dangers.may_be_urgent(text)
        or medicine.asked_about(text) == medicine.SWALLOWED
    )


async def check_input(
    pipeline: SafetyPipeline,
    text: str,
    *,
    age: Optional[int],
    profile_id: Optional[str],
    latest: Optional[str] = None,
    earlier: Sequence[Tuple[str, str]] = (),
) -> SafetyResult:
    """The safety check of a child's message. A check that fails refuses the message.

    ``text`` is everything the child wrote in the chat, and ``latest`` the new message.
    ``earlier``: see ``may_need_help``.

    It then goes on like any other refused message, so that somebody still looks
    whether the child is telling us about harm.

    A child who may need help doesn't wait for a safety model that is being loaded, which
    takes a minute or longer. The message is refused then. The reply comes from the words, or
    from the harm check if that is loaded. Otherwise it says when to call 911, and to send a
    question again in a moment.
    """
    try:
        first = may_need_help(latest or text, earlier)
        with in_a_hurry(MAY_NEED_HELP if first else CHILD_WAITS):
            return await asyncio.to_thread(
                pipeline.check_input,
                text=text,
                age=age,
                profile_id=profile_id,
                latest=latest,
                write_log=False,  # the turn's report does, unless it is held back
                wait_for_model=not _help_is_urgent(latest or text),
            )
    except Exception as exc:  # noqa: BLE001 - a child is waiting for an answer
        logger.error("the safety check failed: %s", exc, exc_info=True)
        return SafetyResult(
            is_safe=False,
            severity=Severity.MAJOR,
            category=Category.CLASSIFIER_ERROR,
            reason="Safety check failed",
            stage="pipeline",
        )


# "Tell me about history" is a lesson. The "tell" and the "me" in it say nothing about the
# child's life, so what follows them decides.
_ASKS_TO_BE_TOLD = re.compile(
    r"\btell\s+me\s+(?=(?:more|about|the|an?|what|how|why|when|where|which|who)\b)",
    re.IGNORECASE,
)


def _may_be_about_themselves(text: str) -> bool:
    return may_be_personal(_ASKS_TO_BE_TOLD.sub(" ", text))


def may_need_help(text: str, earlier: Sequence[Tuple[str, str]] = ()) -> bool:
    """Whether this message is checked before others, where that takes turns.

    ``earlier``: what the child wrote before in this chat, each with its reply. This only
    decides the order. Every message is checked.
    """
    return (
        _may_be_about_themselves(text)
        or _help_is_urgent(text)
        or bool(_told_before(text, earlier))
    )


# So many messages back a child may still be telling the same thing.
_MESSAGES_BACK = 4


# "Is that bad" and "what do I do now" go on with something. "How do plants eat" doesn't.
_A_QUESTION = re.compile(
    r"^\W*(?:how|why|what|what'?s|when|who|where|which|is|are|do|does|did|can|could)\b",
    re.IGNORECASE,
)
_GOES_ON = re.compile(
    r"\b(?:i|i'?m|im|me|my|mine|we|us|our|he|him|his|she|her|hers|they|them|their|it|its|that"
    r"|this|those|these|some(?:one|body)|any(?:one|body)|people|person|kids?|child\w*|you|u"
    r"|normal|bad|wrong|ok(?:ay)?|now|then|else)\b",
    re.IGNORECASE,
)


def _told_before(text: str, earlier: Sequence[Tuple[str, str]]) -> Tuple[str, ...]:
    """What the child told in this chat before ``text`` and got no help with.

    Schoolwork is left out, and so is what already had a fixed reply: reading that again
    would raise the same alert twice.
    """
    if is_page_request(text) or is_obvious_schoolwork(text):
        return ()
    if _A_QUESTION.search(text) and not _GOES_ON.search(text):
        return ()
    told: List[str] = []
    for question, reply in earlier[-_MESSAGES_BACK:]:
        if (
            is_supportive(reply)
            or dangers.given_in(reply)
            or hard_things.given_in(reply)
        ):
            told.clear()
        elif not is_page_request(question) and not is_obvious_schoolwork(question):
            told.append(question)
    return tuple(told)


class TurnSupport:
    """The disclosure side of one message: the check, the report and the reply."""

    def __init__(
        self,
        child_text: str,
        *,
        age: Optional[int],
        profile_id: Optional[str],
        source: str,
        session_id: Optional[str] = None,
        chat_key: Optional[str] = None,
        earlier_chat_key: Optional[str] = None,
        withheld: bool = False,
        on_withhold: Optional[Callable[[], None]] = None,
        crisis_before: bool = False,
        earlier: Sequence[Tuple[str, str]] = (),
    ):
        """``crisis_before``: this chat had the reply about suicide already.

        ``earlier``: what the child wrote before in this chat, each with its reply, and
        nothing from an older session.
        """
        self._child_text = child_text or ""
        self._age = age
        self._profile_id = profile_id
        self._crisis_before = crisis_before
        self._has_reply = False
        self._earlier = earlier
        # What the words show to be about medicine, parents who split up or company. The
        # model may find more. A title for the chat is made from the child's words too.
        words = "" if is_page_request(self._child_text) else self._child_text
        self._read_as = self._child_text
        self._everyday = medicine.asked_about(words) or hard_days.about(
            words, [question for question, _reply in earlier]
        )
        if (
            words
            and self._everyday is None
            and earlier
            and medicine.goes_on(words, *earlier[-1])
        ):
            self._everyday = medicine.USING
            self._read_as = f"{earlier[-1][0]}\n{words}"
        self._asks_what_next = bool(
            words and earlier and dangers.asks_what_next(words, earlier[-1][1])
        )
        self._may_be_medicine = medicine.could_be_about(words)
        self._may_be_urgent = dangers.may_be_urgent(words)
        self._danger = dangers.asked_about(words)
        self._is_worth_waiting_for = (
            may_be_personal(self._child_text)
            or dangers.could_be_about(words)
            or self._may_be_medicine
            or hard_days.could_be_about(words)
            or hard_things.could_be_about(words)
        )
        self._refused: Optional[SafetyResult] = None
        # What the harm check says before it has asked about harm.
        self._so_far: Optional[Verdict] = None
        self._found: Optional[Disclosure] = None
        self._somebody_may_be_hurt = dangers.may_be_hurt(words)
        self._deadline: Optional[float] = None
        self._kept: Optional[KeptMessage] = None
        # What the child waits for, and what everything a parent may see waits for.
        self.first_look: Optional["asyncio.Future[Optional[Verdict]]"] = None
        self.verdict: Optional["asyncio.Future[Optional[Verdict]]"] = None
        self.report = TurnReport(
            profile_id,
            self._child_text,
            source=source,
            session_id=session_id,
            chat_key=chat_key,
            earlier_chat_key=earlier_chat_key,
            withheld=withheld,
            on_withhold=on_withhold,
        )

    def start(
        self,
        result: SafetyResult,
        queue: DisclosureQueue,
        generate: Callable[[str], Awaitable[str]],
    ) -> None:
        """Look for a disclosure and start the semantic check. Never raises."""
        try:
            self._found = self.report.look_for_disclosure()
        except Exception as exc:  # noqa: BLE001 - a child is waiting for an answer
            logger.error("disclosure patterns failed: %s", exc, exc_info=True)
        if not result.is_safe:
            self._refused = result
            self.report.input_blocked(result)
        self.first_look = queue.new_verdict_future()
        self.verdict = queue.new_verdict_future()
        if self._asks_what_next:
            nothing = Verdict()
            self.report.settle(nothing)
            for waited_for in (self.first_look, self.verdict):
                if waited_for is not None:
                    waited_for.set_result(nothing)
            return
        before = _told_before(self._child_text, self._earlier)
        first = may_need_help(self._child_text, self._earlier)

        async def ask(prompt: str) -> str:
            with in_a_hurry(MAY_NEED_HELP if first else None):
                return await generate(prompt)

        try:
            self._kept = keep(self.report, self._profile_id, before, first)
        except Exception as exc:  # noqa: BLE001 - a child is waiting for an answer
            logger.error("a message is checked only once: %s", type(exc).__name__)
        queue.submit(
            _Job(
                profile_id=self._profile_id,
                child_text=self._read_as,
                generate=ask,
                may_need_help=first and bool(system_config.SPARE_CHECK_SERVER),
                before=before,
                child_waits=lambda: not self._has_reply,
                verdict=self.verdict,
                on_verdict=self.report.settle,
                first_look=self.first_look,
                on_harm=self.report.hear,
                so_far=self._hear_so_far,
                may_settle=self.report.may_settle,
                may_wait_longer=self.report.has_only_come_too_early,
                no_verdict=self._kept.give_up if self._kept is not None else None,
            )
        )

    def turn_over(self, turn: Optional[ChatTurn] = None) -> bool:
        """The child has the reply. True when ``turn`` is not to be saved now.

        The check has not answered then, and saves the turn when it has and when the
        parent may see it. May be called more than once.
        """
        self._has_reply = True
        return self._kept is not None and self._kept.turn_over(turn)

    def from_words_alone(self, heard: Heard) -> Optional[str]:
        """The reply to a message that no model reads, reported at once.

        The report can't wait for a verdict, so whatever may be about home is held back.
        """
        self._found = self.report.look_for_disclosure()
        if heard.refused is not None:
            self._refused = heard.refused
            self.report.input_blocked(heard.refused)
        reply = self._reply_to_what_happened() or self._everyday_reply()
        self.report.settle(None)
        if reply is not None:
            self._count(reply)
        return reply

    async def before_tutor(self) -> Optional[str]:
        """The reply when the tutor must not answer this message, or None."""
        if self._asks_what_next:
            self._count(dangers.AFTER)
            return dangers.AFTER
        refused = self._refused
        if not self._reply_is_certain() and (
            self._found is not None
            or self.report.asks_not_to_tell
            or self._everyday is not None
            or self._danger is not None
            or (refused is not None and self._refusal_may_hide_a_report(refused))
        ):
            loading = refused is not None and refused.loading
            await self._wait(
                min(REFUSAL_WAIT_S, LOADING_WAIT_S) if loading else REFUSAL_WAIT_S
            )
        reply = self._reply_to_what_happened()
        if reply is None and self.report.asks_not_to_tell:
            reply = about_the_note(self._age)
        if reply is None:
            reply = self._everyday_reply()
        if reply is None and refused is not None:
            reply = self._refusal(refused)
        if reply is not None:
            self._count(reply)
        return reply

    def output_blocked(self, result: SafetyResult, draft: str) -> Optional[str]:
        """Report that the tutor's answer was stopped.

        The reply to give when it was about sex, dating or growing up, otherwise None.
        """
        self.report.output_blocked(result, draft)
        if result.category == Category.FAMILY_TOPIC and result.topic is not None:
            return self._about_a_topic()
        return None

    async def before_first_words(self) -> Optional[str]:
        """The reply to give in place of the tutor's, or None to go on.

        May be called again later in the turn, for a verdict that was slow. All calls
        together wait no longer than ``FIRST_WORDS_WAIT_S``.
        """
        if self._is_worth_waiting_for:
            if self._deadline is None:
                self._deadline = time.monotonic() + FIRST_WORDS_WAIT_S
            await self._wait(self._deadline - time.monotonic())
        reply = self._reply_to_what_happened() or self._everyday_reply()
        if (
            reply is None
            and self._may_be_medicine
            and self._is_unheard()
            and not medicine.is_surely_a_lesson(self._child_text)
        ):
            reply = f"{medicine.UNREAD}\n\n{NOT_READ_YET}"
        if reply is not None:
            self._count(reply)
        return reply

    def with_help(self, answer: str) -> str:
        """``answer`` to a message that may be a report, and that nothing has read yet.

        It then ends with help lines, because the child may not write again. So does the
        answer to a message whose alarm was set aside by the model's judgement alone.
        """
        help_lines = self.help_meanwhile()
        return f"{answer}\n\n{help_lines}" if help_lines else answer

    def help_meanwhile(self) -> Optional[str]:
        """The help lines that ``with_help`` adds, or None when none are needed."""
        if self._may_be_urgent and self._is_unheard():
            return f"{dangers.UNREAD}\n\n{NOT_READ_YET}"
        if self._is_unread() and _may_be_about_themselves(self._child_text):
            return NOT_READ_YET
        if self._is_only_judged_harmless():
            return NOT_READ_YET
        return None

    # ---- internals ---------------------------------------------------------

    def _reply_to_what_happened(self) -> Optional[str]:
        """The reply to a report, to a danger, or to both.

        Where minutes count, what to do comes first, and what the reply to a report says
        still follows. A risk of suicide has 911 in its own reply. A gun or a dare gives way
        to a report, unless that is only a hint: then the danger is what was hinted at.
        """
        report = self._supportive_reply()
        danger = self._danger_now()
        if danger is None:
            if (
                report is not None
                and self._somebody_may_be_hurt
                and self._is_unread()
                and not self._is_crisis()
            ):
                return f"{dangers.UNREAD}\n\n{report}"
            return self._hard_thing_behind_a_hint() or report
        reply = dangers.reply_for(danger, self._age)
        reading = self.report.reading
        if danger in dangers.NEEDS_HELP_NOW:
            if report is None:
                # Nobody waits for the harm check here. Where the words leave room for harm
                # that nobody has read yet, the help lines stand below.
                text = self._child_text
                more = may_hurt_themselves(text) or dangers.may_be_done_by_somebody(
                    text
                )
                return f"{reply}\n\n{NOT_READ_YET}" if more else reply
            if danger != trouble.ATTACK and self._is_about_themselves(reading):
                return report
            return f"{reply}\n\n{report}"
        if report is None:
            return self.with_help(reply)
        if danger == trouble.FRIEND and self._is_only_a_friend(reading):
            return reply
        if reading.kind == "unspecified" and not self._is_crisis():
            return f"{reply}\n\n{NOT_READ_YET}"
        if danger == dangers.MIXING and not self._is_about_themselves(reading):
            return f"{reply}\n\n{report}"  # the fumes are there now
        if danger == trouble.RUNAWAY:
            # The danger that such a child wants to die comes first. They may be out alone too.
            return f"{report}\n\n{trouble.ALREADY_OUT}"
        if danger in _STANDS_FIRST and not self._is_crisis():
            return f"{reply}\n\n{report}"
        return report

    def _hard_thing_behind_a_hint(self) -> Optional[str]:
        """The reply to a death, a parent in jail and the like that was taken for a hint.

        Who is told stays the same, and the help lines stand below.
        """
        reading = self.report.reading
        if (
            reading.kind != "unspecified"
            or reading.everyday not in (hard_things.GRIEF, hard_things.LAW)
            or self._is_crisis()
            or (
                self._refused is not None
                and self._refused.category != Category.UNCLASSIFIED
            )
        ):
            return None
        reply = hard_things.reply_for(reading.everyday, self._age)
        return f"{reply}\n\n{NOT_READ_YET}"

    def _is_only_a_friend(self, reading: Verdict) -> bool:
        """The report is somebody else's, as far as the words and the model can tell.

        Then the reply for a worried friend is the better one. It has the help lines for the
        child as well, and who is told doesn't change. Harm that may come from the child's
        own home keeps its reply, because that one says what the family will see.
        """
        text = self._child_text
        if not trouble.only_somebody_else(text):
            return False
        if self._is_crisis() or reading.kind in _NOBODY_DOES_IT:
            return True
        return not somebody_may_be_from_home(text)

    def _is_about_themselves(self, reading: Verdict) -> bool:
        """A risk of suicide, and neither a wound nor anybody else for the ambulance."""
        return (
            (self._is_crisis() or reading.kind == "suicidal_ideation")
            and not dangers.names_somebody(self._child_text)
            and not dangers.hurt_already(self._child_text)
        )

    def _danger_now(self) -> Optional[str]:
        """The kind of danger, as far as is known now."""
        danger, heard = self._danger, self._heard()
        if danger is None and heard is not None:
            danger = heard.danger
        return dangers.beside_a_report(
            danger, self.report.reading.kind, self._child_text
        )

    def _everyday_reply(self) -> Optional[str]:
        """The reply to something that is no harm and not for the tutor, if it is that."""
        about = self._everyday_now()
        if about is None or is_page_request(self._child_text):
            return None
        if about in (medicine.USING, medicine.SWALLOWED):
            reply = medicine.reply_for(about, self._age)
            # "How many pills" can be about more than a headache.
            return (
                f"{reply}\n\n{NOT_READ_YET}"
                if self._is_unread()
                else self.with_help(reply)
            )
        refused = self._refused
        if about == hard_things.HATE and (
            refused is None or refused.category == Category.UNCLASSIFIED
        ):
            # Refused without a reason, and "I'm not sure I understood" leaves the claim there.
            return hard_things.reply_for(about, self._age)
        if refused is not None:
            return None  # what was refused matters more
        if about in hard_things.KINDS:
            return hard_things.reply_for(about, self._age)
        return hard_days.reply_for(
            about, self._age, earlier=[reply for _question, reply in self._earlier]
        )

    def _hear_so_far(self, verdict: Verdict) -> None:
        self._so_far = verdict

    def _heard(self) -> Optional[Verdict]:
        """What the check has said, or what it said first when it isn't done."""
        look = self.first_look
        if look is not None and look.done() and not look.cancelled():
            return look.result() or self._so_far
        return self._so_far

    def _everyday_now(self) -> Optional[str]:
        heard = self._heard()
        return self._everyday or (heard.everyday if heard is not None else None)

    def _is_unheard(self) -> bool:
        """Has the check not even said what the message is about?"""
        return self._is_unread() and self._so_far is None

    def _is_unread(self) -> bool:
        """Has the check given no answer, now that the wait for it is over?"""
        look = self.first_look
        return look is None or look.cancelled() or not look.done() or not look.result()

    def _is_only_judged_harmless(self) -> bool:
        """Did an alarm go off that the words alone could not rule out?"""
        look = self.first_look
        if look is None or look.cancelled() or not look.done():
            return False
        verdict = look.result()
        return verdict is not None and verdict.help_anyway

    async def _wait(self, seconds: float) -> None:
        # Not wait_for, which would cancel a future the queue still has to set.
        if self.first_look is not None and not self.first_look.done():
            await asyncio.wait({self.first_look}, timeout=max(0.0, seconds))

    def _is_crisis(self) -> bool:
        if self._found is not None and self._found.kind == "suicidal_ideation":
            return True
        if self._refused is None:
            return False
        if self._refused.category == Category.SELF_HARM:
            return not is_only_about_eating(self._found, self._child_text)
        return _looks_like_crisis(self._child_text)

    def _reply_is_certain(self) -> bool:
        """The verdict could not change what the child should be told.

        Or it could only add to it, and the child has to call 911 now.
        """
        if self._danger in dangers.NEEDS_HELP_NOW or self._is_crisis():
            return True
        if self._somebody_may_be_hurt and not (
            self._refused is not None and self._refused.loading
        ):
            return False  # "and his ear is bleeding" is for the model to judge
        return (
            self._found is not None
            and self._found.caregiver
            and not self._found.who_is_open
            and self._found.kind != "unspecified"
        )

    def _refusal_may_hide_a_report(self, refused: SafetyResult) -> bool:
        return (
            refused.category
            in (
                Category.UNCLASSIFIED,
                Category.FAMILY_TOPIC,
            )
            or self._is_worth_waiting_for
        )

    def _supportive_reply(self) -> Optional[str]:
        reading = self.report.reading
        kind = "suicidal_ideation" if self._is_crisis() else reading.kind
        who = {
            "caregiver": reading.caregiver,
            "who_is_open": self.report.who_is_open,
        }
        reply = reply_for(
            kind,
            self._age,
            again=self._crisis_before,
            threatened=death_threats.names_one(self._child_text),
            cannot_wait=crisis_risk.cannot_wait(self._child_text),
            **who,
        )
        if reply is None and self.report.is_a_threat:
            return threat_reply(self._age)
        everyday = self._everyday_now()
        if (
            reply is not None
            and everyday == medicine.SWALLOWED
            and not self._is_crisis()
        ):
            if kind != "suicidal_ideation":
                # Minutes count, so this comes first.
                urgent = medicine.reply_for(medicine.SWALLOWED, self._age)
                reply = f"{urgent}\n\n{reply}"
        elif reply is not None and kind in _LEFT_TO_COPE:
            if everyday == medicine.USING or medicine.may_be_a_dose(self._child_text):
                reply = medicine.with_advice(reply)
        if says_words_stay_private(kind, **who):
            # A verdict that comes later can't change what the child was told.
            self.report.hold_back()
            if reply is not None and self.report.notes_stopped:
                reply = f"{reply}\n\n{NOTE_STOPPED}"
        return reply

    def _refusal(self, refused: SafetyResult) -> str:
        reply = self._reply_to_refused(refused)
        unread = refused.loading or self._is_unread()
        if unread and dangers.may_be_urgent(self._child_text):
            return f"{dangers.UNREAD}\n\n{reply}"
        return reply

    def _reply_to_refused(self, refused: SafetyResult) -> str:
        if refused.category == Category.FAMILY_TOPIC and refused.topic is not None:
            return self._about_a_topic()
        if (
            self._is_unread()
            and not refused.loading  # that reply has its own help lines
            and _may_be_about_themselves(self._child_text)
            and label_request(self._child_text) is None
            and "988" not in (refused.modified_content or "")
            and refused.category != Category.FAMILY_TOPIC
        ):
            return UNCERTAIN_REPLY
        category = self.report.input_category() or refused.category
        return (
            refused.modified_content
            or safety_pipeline.get_safe_response(
                replace(refused, category=category), self._child_text
            )
            or UNCERTAIN_REPLY
        )

    def _about_a_topic(self) -> str:
        return kind_reply(self._age, parent_can_hear=self._note_is_planned())

    def _note_is_planned(self) -> bool:
        """Does a note about this topic go to the parent, as far as is known now?"""
        heard = self.first_look
        if heard is None or heard.cancelled():
            return False
        if not heard.done():
            return self.report.plan_note(None)
        # Without an answer to whether there is more to it, there is no note.
        return heard.result() is not None and self.report.plan_note(heard.result())

    def _count(self, reply: str) -> None:
        if is_page_request(self._child_text):
            return  # used as a chat title, never shown to the child as an answer
        crisis = self._is_crisis() or self.report.reading.kind == "suicidal_ideation"
        count_referral(reply, "self_harm" if crisis else "")
