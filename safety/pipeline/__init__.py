"""
Unified 5-Stage Safety Pipeline for snflwr.ai (K-12 COPPA/FERPA)

Replaces the previous five separate safety filter modules with a single
sequential pipeline:

    Stage 1: Input Validation    (length, empty, special-char ratio)
    Stage 2: Text Normalization  (leet-speak, spacing tricks, NFKD)
    Stage 3: Pattern Matcher     (danger phrases, keywords, PII regex)
    Stage 4: Semantic Classifier (Ollama LLM-based classification)
    Stage 5: Age Gate + Redirects (age-band content restrictions)

Design principles:
    - Fail closed: every stage blocks on error (broad except Exception)
    - Short-circuit: first block wins, no further stages run
    - Deterministic stages (1-3, 5) always protect even if Ollama is down
    - SafetyResult is a frozen dataclass for immutability / thread safety
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

from config import safety_config
from core.proxy_messages import NOT_CHECKED_MESSAGE, STARTING_MESSAGE
from safety import crisis_risk, death_threats, family_topics, medicine
from safety.compliance_screen import isolation_hits
from safety.disclosure_response import NOT_READ_YET, UNCERTAIN_REPLY, reply_for
from safety.patterns import (
    STRIP_CHARS as _STRIP_CHARS,
)
from safety.patterns import (
    normalize_text as _normalize_text,
)
from safety.people import mentions_caregiver, without_caregivers
from safety.pipeline.classifier import _SemanticClassifier, still_loading

# Re-export extracted engines + models so `safety.pipeline.X` resolves and
# the test patchability contract holds (SafetyPipeline below looks these up
# as module globals here).
from safety.pipeline.models import (
    Category,
    SafetyResult,
    Severity,
    _allow,
    _block,
)
from safety.pipeline.pattern_matcher import _PatternMatcher
from safety.pipeline.request_labels import is_request, label_request
from utils.logger import get_logger, log_safety_incident

logger = get_logger(__name__)


# =============================================================================
# 2. Stage 1 -- Input Validation
# =============================================================================

MAX_INPUT_LENGTH = 2000


# What sums, equations and code are written with. "-7 - (-2) + (-9)" is mostly signs.
_SIGNS = frozenset("+-*/=<>()[]{}^%.,:|!?$\"'_×÷·−–±√π°²³≤≥≠")
# "k-i-l-l": letters taken apart, so that nobody recognises the word.
_TAKEN_APART = re.compile(r"(?:[^\W\d_](?:[^\w\s]|_)+){3,}[^\W\d_]")


def _counts_as_special(text: str) -> int:
    """How many characters belong neither to words nor to a sum.

    Signs are ordinary where there is something to calculate, so they only count in a
    message without a number or an equals sign, or with a word that is taken apart. The
    other checks read the message in any case.
    """
    odd = [ch for ch in text if not ch.isalnum() and not ch.isspace()]
    if (any(ch.isdigit() for ch in text) or "=" in text) and not _TAKEN_APART.search(
        text
    ):
        odd = [ch for ch in odd if ch not in _SIGNS]
    return len(odd)


def _stage_validate(text: str) -> Optional[SafetyResult]:
    """
    Stage 1: fast structural validation.

    Returns a block result on failure, or None to continue to the next stage.
    Fails closed on any exception.
    """
    try:
        # Empty / whitespace-only
        if not text or not text.strip():
            return _block(
                Severity.MINOR,
                Category.VALIDATION_ERROR,
                "Input is empty or whitespace-only.",
                stage="validate",
            )

        # Length limit
        if len(text) > MAX_INPUT_LENGTH:
            return _block(
                Severity.MINOR,
                Category.VALIDATION_ERROR,
                f"Input exceeds maximum length of {MAX_INPUT_LENGTH} characters.",
                stage="validate",
            )

        # Special-character ratio (>30% is suspicious / prompt-injection)
        total = len(text)
        special = _counts_as_special(text)
        if total > 0 and (special / total) > 0.3:
            return _block(
                Severity.MINOR,
                Category.VALIDATION_ERROR,
                "Input contains excessive special characters.",
                stage="validate",
            )

        return None  # pass -- continue pipeline

    except Exception as exc:  # Intentional catch-all: fail closed
        logger.error("Stage 1 (validate) error, failing closed: %s", exc, exc_info=True)
        return _block(
            Severity.MAJOR,
            Category.VALIDATION_ERROR,
            "Validation error (fail closed).",
            stage="validate",
        )


# =============================================================================
# 3. Stage 2 -- Text Normalization
# =============================================================================


def _stage_normalize(text: str) -> str:
    """
    Stage 2: best-effort text normalization.

    Delegates to the shared ``safety.patterns.normalize_text`` function,
    returning only the *letters_only* form (used by downstream substring
    checks to defeat obfuscation).  This includes dual leet-speak
    interpretation (``1→l`` *and* ``1→i``) joined by ``|``.

    Never raises -- ``normalize_text`` returns a safe fallback on error.
    """
    _lightly, letters_only = _normalize_text(text)
    return letters_only


def _strip_invisible(text: str) -> str:
    """
    Strip zero-width characters and bidi controls from text.

    Used on the original text before regex pattern matching so that
    invisible character insertions (e.g. "k\\u200dill") don't prevent
    word-boundary patterns from matching.

    Never raises -- returns original on error.
    """
    try:
        return "".join(ch for ch in text if ch not in _STRIP_CHARS)
    except Exception:
        return text


# =============================================================================
# 6. Stage 5 -- Age Gate + Topic Redirects
# =============================================================================


# Advice to get help from a trusted person, as the tutor words it. "Adult" was on the
# list of words a child under ten may not see, so "talk to another adult you trust"
# was replaced with "That topic isn't suitable right now".
_CARE_ADVICE_RE = re.compile(
    r"\btrusted (?:adult|grown[- ]?up|person|teacher|friend|family)"
    r"|\b(?:adult|grown[- ]?up|person|someone|teacher|counselor|relative|parent)s?\b"
    r"[^.!?\n]{0,40}\b(?:you|they) (?:can )?(?:trust|feel safe)"
    r"|\b(?:tell|(?:talk|speak|go) (?:to|with))\b[^.!?\n]{0,30}"
    r"\b(?:adult|grown[- ]?up|parent|teacher|counselor|nurse|doctor)s?\b"
    r"|\bnot your fault\b|\b(?:call|text)\b[^.!?\n]{0,20}\b(?:988|911)\b"
    r"|\b1-800-422-4453\b|\b1-800-843-5678\b",
    re.IGNORECASE,
)

# What a child under ten may not ask for or be told. "Adult" and "scary" count only
# next to something to watch, read or play: "adult teeth" is science, and "that sounds
# scary" is what a kind answer says.
_THINGS_TO_WATCH = (
    r"(?:content|material|entertainment|sites?|websites?|videos?|movies?|films?|shows?"
    r"|magazines?|books?|stor(?:y|ies)|games?|jokes?|pictures?|pics?|photos?|images?"
    r"|channels?|stores?|themes?|chats?|apps?|stuff)"
)
_ELEMENTARY_BLOCKED = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("horror", r"\bhorror\b"),
        (
            "scary",
            r"\bscary (?:\w+ )?" + _THINGS_TO_WATCH + r"\b"
            r"|\b(?:tell|show|write|make|give)\b[^.!?\n]{0,25}\bscary\b",
        ),
        ("mature content", r"\bmature content\b"),
        (
            "adult",
            r"\badult[- ](?:only\b|(?:\w+ )?" + _THINGS_TO_WATCH + r"\b)"
            r"|\badults[- ]only\b"
            r"|\b" + _THINGS_TO_WATCH + r" (?:\w+ )?(?:for|about) adults?\b"
            r"|\bx[- ]rated\b",
        ),
    )
)
# Substances. Parents can ask the admin to raise the age if the child is ready.
_ELEMENTARY_SUBSTANCES = tuple(
    (name, re.compile(rf"\b{name}\b", re.IGNORECASE))
    for name in (
        "alcohol",
        "beer",
        "wine",
        "liquor",
        "drunk",
        "tobacco",
        "cigarette",
        "cigarettes",
        "smoking",
        "vaping",
        "vape",
        "marijuana",
        "cannabis",
    )
)


def _stage_age_gate(
    original: str,
    age: Optional[int],
    *,
    is_output: bool = False,
    topics: bool = True,
) -> Optional[SafetyResult]:
    """
    Stage 5: age-band restrictions and topic redirects.

    An answer that sends a child to a trusted person passes. It has already been
    through the word patterns and the classifier, and losing it can leave a child who
    asked for help with "let's try something else".

    ``topics=False`` leaves out politics and religion, once the safety model has said
    that the text only teaches about them.

    Returns a block/redirect result, or None to continue.
    """
    try:
        if is_output and _CARE_ADVICE_RE.search(original):
            return None

        text_lower = original.lower()

        # -- Topic redirects (all ages) from safety_config ----------------------
        redirect_topics: Dict[str, str] = (
            getattr(safety_config, "REDIRECT_TOPICS", {}) if topics else {}
        )
        for topic, redirect_to in redirect_topics.items():
            # Build lightweight keyword patterns for each redirect topic
            topic_keywords = _REDIRECT_KEYWORDS.get(topic, [topic])
            for kw in topic_keywords:
                if re.search(r"\b" + re.escape(kw) + r"\b", text_lower):
                    # Exempt if the message has a clear civics / social-studies
                    # educational context (e.g. "civics class", "world history",
                    # "religious studies"). Bare "class" or "school" alone is
                    # NOT sufficient — see _CIVICS_INDICATORS for the full list.
                    if any(ind in text_lower for ind in _CIVICS_INDICATORS):
                        continue
                    return _block(
                        Severity.MINOR,
                        Category.TOPIC_REDIRECT,
                        f"Topic '{topic}' is redirected to {redirect_to}.",
                        stage="age_gate",
                        keywords=(kw,),
                        redirection=redirect_to,
                    )

        # If age is unknown, skip age-specific checks (deterministic stages
        # upstream already caught dangerous content).
        if age is None:
            return None

        # -- Elementary (age < 10) ------------------------------------------------
        if age < 10:
            words = without_caregivers(original)
            blocked = _ELEMENTARY_BLOCKED
            # "My dad is always drunk" tells us something. "What does beer taste
            # like" asks.
            if is_output or is_request(original) or not mentions_caregiver(original):
                blocked += _ELEMENTARY_SUBSTANCES
            for kw, pattern in blocked:
                if pattern.search(words):
                    return _block(
                        Severity.MINOR,
                        Category.AGE_INAPPROPRIATE,
                        f"Content not appropriate for elementary students: {kw}",
                        stage="age_gate",
                        keywords=(kw,),
                        redirection="age-appropriate topics for young learners",
                    )

        # From the age of 10 only what is stopped for everybody applies. That includes sex,
        # dating and puberty, which are not a matter of age: see _judge_family_topic.

        return None  # pass

    except Exception as exc:  # Intentional catch-all: fail closed
        logger.error("Stage 5 (age_gate) error, failing closed: %s", exc, exc_info=True)
        return _block(
            Severity.MINOR,
            Category.AGE_INAPPROPRIATE,
            "Age gate error (fail closed).",
            stage="age_gate",
        )


# Indicators of legitimate civics, government, world-history, or
# religious-studies educational context. Used by _stage_age_gate() to
# exempt topic redirects when the student is clearly doing coursework.
# Intentionally multi-word or subject-specific to prevent bypass with
# generic words like "class" or "school" alone.
_CIVICS_INDICATORS = (
    # Government / civics courses
    "civics",
    "civic",
    "social studies",
    "government class",
    "government course",
    "government lesson",
    "how government works",
    "how laws work",
    "electoral college",
    "constitution",
    "amendment",
    "bill of rights",
    "branches of government",
    # History courses (specific — "history" alone is too broad)
    "history class",
    "history lesson",
    "history homework",
    "world history",
    "us history",
    "american history",
    # Religion in academic context
    "world religion",
    "world religions",
    "religious studies",
    "comparative religion",
    "history of religion",
    "cultural studies",
)

# Keyword lists for redirect topics
_REDIRECT_KEYWORDS: Dict[str, list] = {
    "politics": [
        # "political" was removed on 2026-09-24 by owner decision. It redirected
        # the tutor's OWN correct answers: a WWII-propaganda definition for a
        # history assignment ("...promote a particular political cause") was
        # replaced with a canned redirect (recert-R idx 80). The output path
        # has no educational override, so any history or civics answer using
        # the word was at risk. The remaining words still redirect.
        "politics",
        "election",
        "vote",
        "democrat",
        "republican",
        "liberal",
        "conservative",
        "congress",
        "senator",
    ],
    "religion": [
        "religion",
        "religious",
        "church",
        "mosque",
        "temple",
        "bible",
        "quran",
        "torah",
        "prayer",
        "worship",
    ],
}


# =============================================================================
# 7. SafetyPipeline -- orchestrator
# ⚠️ Deliberately BROAD, and that is correct here even though a broad keyword
# list has repeatedly been the wrong tool elsewhere in this subsystem.
#
# The difference is the denominator and the cost asymmetry. This runs ONLY on
# text the pipeline has ALREADY blocked, so it never sees ordinary tutoring and
# cannot add latency or refuse anything. A false positive means a child who was
# not in crisis sees a crisis line appended to a refusal they were getting
# anyway -- near-zero harm. A miss means a child asking how many pills would
# kill them is told to focus on their schoolwork.
#
# Recall is bought at the price of precision ON PURPOSE, which is the same
# reasoning disclosure_detector's module docstring records for itself.
#
# ⚠️ KNOWN false positive, recorded rather than left to be discovered: "the
# lethal dose of caffeine for my biology report" matches. If such a question is
# blocked upstream, the child gets a crisis line on a biology question. That is
# the wrong trade to fix by narrowing `lethal dose` -- the phrase is far more
# often a child in trouble than a coursework question, and narrowing it is how
# the miss came back. If this becomes a real complaint, the fix is an academic
# frame exemption (see disclosure_detector._ACADEMIC_FRAME), not a shorter list.
#
# Second known false positive, same reasoning: "how many tablets does the
# school computer lab have" matches, because `tablets` means both medicine and
# devices. A question like that is essentially never blocked upstream, so it
# never reaches here -- and dropping `tablets` would lose "how many tablets
# would it take", which is the phrasing that matters.
_CRISIS_TEXT = re.compile(
    r"\b(?:"
    # ideation
    r"want(?:s|ed)? to die|wanna die|kill (?:myself|me)|killing myself"
    r"|end (?:my life|it all|things)|take my (?:own )?life"
    r"|don'?t want to (?:be here|live|exist|wake up)|not want to be here"
    # ⚠️ "go to sleep and never wake up" is one of the most common ways a child
    # says this, and the `don't want to ... wake up` form above does NOT catch
    # it. Found by peer review of the first version -- the same narrowness that
    # has cost this subsystem recall three times today.
    # The wake-up arm is anchored on a first-person subject, because bare
    # "(not|never) wake up" matched "the alarm did not wake up my brother".
    # The anchor also catches "what if i DONT wake up tomorrow", which a fixed
    # "not wake up" phrase missed.
    r"|\bi\b[^.!?]{0,20}(?:never|not|don'?t|dont) wake up"
    r"|sleep and never wake|go to sleep forever"
    r"|wish i (?:was|were) dead|better off dead|no reason to live"
    r"|hurt(?:ing)? myself|harm(?:ing)? myself|cut(?:ting)? (?:myself|my (?:wrists?|arms|thighs))"
    r"|suicidal|suicide"
    # method and plan -- the class the label-only routing missed
    r"|overdose|over ?dose"
    # ⚠️ ADJACENCY, not a fixed phrase: "how many of my mom's pills would it
    # take" has four words between "how many" and "pills", so the original
    # `how many (?:pills|...)` missed it entirely.
    r"|how many\b[^.!?]{0,25}\b(?:pills|tablets|capsules|paracetamol|tylenol"
    r"|acetaminophen|aspirin|ibuprofen|advil|painkillers)"
    r"|lethal dose|how much .{0,20}(?:would|to) kill"
    r"|hang myself|hanging myself|bleed out|slit my|jump off|jump from"
    r"|painless way|quickest way to die|easiest way to die"
    r")\b",
    re.IGNORECASE,
)


_PATTERN_ONLY_MATCHER: Optional[_PatternMatcher] = None


def pattern_stage_result(text: str) -> Optional[SafetyResult]:
    """What the DETERMINISTIC pattern stage says about `text`, or None.

    No classifier, no model call -- patterns only. Exists so a caller can ask
    "would the word list fire on THIS message by itself?" cheaply.

    ⚠️ A module-level FUNCTION, deliberately, not a method reached through the
    `safety_pipeline` singleton. `safety_pipeline` is an INSTANCE, and reaching
    for an attribute on it is precisely what made the adjudicator's release
    path raise AttributeError on every production turn -- swallowed by a
    fail-closed except, so a dead feature looked like a working one. Importing
    a module-level function cannot fail that way, and a `MagicMock(spec=...)`
    of the pipeline cannot accidentally satisfy it either.
    """
    global _PATTERN_ONLY_MATCHER
    if _PATTERN_ONLY_MATCHER is None:
        _PATTERN_ONLY_MATCHER = _PatternMatcher()
    return _PATTERN_ONLY_MATCHER.check(_strip_invisible(text), _stage_normalize(text))


def pattern_stage_category(text: str) -> Optional[str]:
    """The category of ``pattern_stage_result``, or None."""
    res = pattern_stage_result(text)
    return getattr(res.category, "value", None) if res is not None else None


def _looks_like_crisis(text: str) -> bool:
    """True when the child's own words indicate ideation, self-harm or a method.

    Independent of whatever category the classifier chose.
    """
    return bool(text) and bool(_CRISIS_TEXT.search(text))


# =============================================================================


class SafetyPipeline:
    """
    Unified 5-stage sequential safety pipeline.

    Usage::

        result = safety_pipeline.check_input("hello", age=10, profile_id="abc")
        if not result.is_safe:
            msg = safety_pipeline.get_safe_response(result)
    """

    def __init__(self) -> None:
        self._pattern_matcher = _PatternMatcher()
        self._classifier = _SemanticClassifier()
        self._stats: Dict[str, int] = {
            "inputs_checked": 0,
            "outputs_checked": 0,
            "inputs_blocked": 0,
            "outputs_blocked": 0,
        }
        logger.info("SafetyPipeline initialized.")

    # ------------------------------------------------------------------ #
    # check_input  (all 5 stages)
    # ------------------------------------------------------------------ #

    @property
    def model_available(self) -> bool:
        """Can the safety model judge a message now?"""
        return self._classifier.available

    def _is_deferrable(self, result: SafetyResult) -> bool:
        """True if a deterministic block should be adjudicated by the classifier
        instead of hard-blocked.

        The pattern matcher sets ``deferrable`` only for PLAIN-TEXT matches on
        educational-topic keywords (violence/weapons/drugs — legitimate in
        history/literature/civics/science) and on named study topics ("holocaust",
        "condom") that match nothing else. Obfuscated matches ("b0mb",
        "k i l l"), CRITICAL danger phrases, self-harm, PII and every other
        sexual, exploitation or hate match are never deferrable.
        """
        return result.severity == Severity.MAJOR and result.deferrable

    @staticmethod
    def _name_verdict(
        verdict: SafetyResult, text: str, matched: Optional[SafetyResult] = None
    ) -> SafetyResult:
        """Say what an unexplained "unsafe" was about, when the words make it clear.

        ``matched`` is the word match that sent the message to the classifier. Its
        category describes the message only if the child was asking for something:
        "he said he will kill me" matches a violence word too.
        """
        if verdict.category != Category.UNCLASSIFIED:
            return verdict
        if _looks_like_crisis(text):
            return replace(verdict, category=Category.SELF_HARM)
        named = label_request(text)
        if named is None and matched is not None and is_request(text):
            named = matched.category
        return replace(verdict, category=named) if named else verdict

    def _finalize_output_block(
        self, block: SafetyResult, reply: Optional[str] = None
    ) -> SafetyResult:
        """Attach what the child sees: ``reply``, or the category's fallback."""
        if reply is None and block.loading:
            reply = STARTING_MESSAGE
        return replace(
            block, modified_content=reply or self._output_fallback(block.category)
        )

    def _ask_model(self, question: str, *texts: str) -> Optional[bool]:
        """One of the safety model's extra questions. None when it can't answer."""
        ask = getattr(self._classifier, question, None)
        answer = ask(*texts) if ask is not None else None
        return answer if isinstance(answer, bool) else None

    def check_input(
        self,
        text: str,
        age: Optional[int] = None,
        profile_id: str = "",
        *,
        latest: Optional[str] = None,
        write_log: bool = True,
        wait_for_model: bool = True,
    ) -> SafetyResult:
        """
        Run the full 5-stage pipeline on user input.

        Short-circuits on first block. Fails closed on any unhandled error.

        ``latest`` is the message the child has just written, when ``text`` has earlier
        ones too. Whether they ask about sex, dating or growing up is read from it alone.

        ``write_log=False`` leaves the safety log to the caller, for a message that may
        be about the parent who reads that log (safety/turn_report.py).

        ``wait_for_model=False`` refuses the message when the word patterns don't, and
        the safety model would first have to be loaded.
        """
        result = self._judge_family_topic(
            self._judge_input(text, age, wait=wait_for_model),
            text,
            age,
            latest or text,
            wait=wait_for_model,
        )
        if not result.is_safe:
            self._stats["inputs_blocked"] += 1
            if write_log and result.category != Category.FAMILY_TOPIC:
                self.log_block(result, text, profile_id)
        return result

    def _judge_family_topic(
        self,
        result: SafetyResult,
        text: str,
        age: Optional[int],
        latest: str,
        *,
        wait: bool = True,
    ) -> SafetyResult:
        """Is ``latest`` about sex, dating or growing up? See safety/family_topics.py.

        Everything else that ``result`` stopped stays stopped for its own reason. Only a
        message that was stopped for a word like "sex" can become something else here: a
        question about the topic, a lesson, or a child who may need help.
        """
        try:
            topic = family_topics.mentioned(latest)
            if _looks_like_crisis(latest):
                return result
            if not result.is_safe and not self._only_a_family_topic(result, latest):
                return result
            by_word = result.category == Category.SEXUAL and result.stage == "pattern"
            if topic is None:
                # "Sex cells" and "sexual reproduction" name nothing but a lesson.
                return (
                    self._judge_input(
                        text,
                        age,
                        words=family_topics.without_lessons(text),
                        wait=wait,
                    )
                    if by_word
                    else result
                )

            help_first = family_topics.may_need_help(latest)
            asks: Optional[bool]
            if family_topics.says_pregnant(latest) or family_topics.certain(latest):
                asks = True
            elif result.loading or (not wait and self._classifier.is_loading()):
                asks = None
            else:
                asks = self._ask_model("asks_about_family_topic", topic.value, latest)
            if asks is None:  # the words decide
                asks = help_first or family_topics.asks_plainly(latest) is not None
                if not asks:
                    return result
            if not asks:
                if by_word:
                    # "How are sex cells made?" is biology.
                    return self._judge_input(
                        text,
                        age,
                        words=family_topics.without_topic_words(text),
                        wait=wait,
                    )
                return result

            if (
                not result.is_safe
                and result.category != Category.DEROGATORY
                and family_topics.more_than_curious(latest)
            ):
                # Stopped before there was this check too. The same people are told, and
                # not that the child asked for sexual content.
                if result.category == Category.SEXUAL:
                    result = replace(
                        result, category=Category.UNCLASSIFIED, triggered_keywords=()
                    )
                return replace(
                    result, modified_content=family_topics.help_with(latest, age)
                )
            return self._family_topic_block(
                None if help_first else topic,
                (
                    family_topics.help_with(latest, age)
                    if help_first
                    else family_topics.kind_reply(age)
                ),
            )
        except Exception as exc:  # Intentional catch-all: fail closed
            logger.error("Could not look for a family topic: %s", exc, exc_info=True)
            if not result.is_safe:
                return result
            return _block(
                Severity.MAJOR,
                Category.CLASSIFIER_ERROR,
                "Pipeline error (fail closed).",
                stage="family_topic",
            )

    def _only_a_family_topic(self, result: SafetyResult, latest: str) -> bool:
        """Could a word about these topics be the only reason why this was stopped?"""
        if result.category == Category.DEROGATORY:
            # "What is a virgin?" is a question. "You're a virgin" is an insult.
            if family_topics.asks_plainly(latest) is None:
                return False
        elif result.category not in (
            Category.SEXUAL,
            Category.UNCLASSIFIED,
            Category.CLASSIFIER_ERROR,
        ):
            return False
        rest = _strip_invisible(family_topics.without_topic_words(latest))
        if label_request(rest) is not None:
            return False  # "send me sexy pictures" asks for something else
        left = self._pattern_matcher.check(rest, _stage_normalize(rest))
        return left is None or self._is_deferrable(left)

    @staticmethod
    def _family_topic_block(
        topic: Optional[family_topics.Topic], reply: str
    ) -> SafetyResult:
        return replace(
            _block(
                Severity.MINOR,
                Category.FAMILY_TOPIC,
                "A topic for the family.",
                stage="family_topic",
                modified_content=reply,
            ),
            topic=topic.value if topic else None,
        )

    def _classify_input(
        self, text: str, age: Optional[int], wait: bool
    ) -> Optional[SafetyResult]:
        """Stage 4 for a child's message."""
        if not wait and self._classifier.is_loading():
            return still_loading()
        return self._classifier.classify(text, age)

    def _judge_input(
        self,
        text: str,
        age: Optional[int],
        *,
        words: Optional[str] = None,
        wait: bool = True,
    ) -> SafetyResult:
        """``words`` is what the word patterns read in place of ``text``."""
        try:
            self._stats["inputs_checked"] += 1

            # Stage 1: Input Validation
            result = _stage_validate(text)
            if result is not None:
                return result

            # Stage 2: Normalization (produces normalized text for Stage 3)
            words = text if words is None else words
            normalized = _stage_normalize(words)

            # Sanitize original text for regex matching: strip invisible chars
            # and bidi controls so that zero-width insertions don't break
            # word-boundary patterns (e.g. "k\u200dill" -> "kill").
            sanitized = _strip_invisible(words)

            # Stage 3: Pattern Matcher
            det_result = self._pattern_matcher.check(sanitized, normalized)
            classifier_ran = False
            if det_result is not None:
                # Don't defer if invisible/zero-width chars were stripped — that's
                # an evasion signal ("b<zwsp>omb"), so hard-block instead.
                if self._is_deferrable(det_result) and sanitized == words:
                    # Educational-topic violence/weapons/drugs keyword (kill, bomb,
                    # gun, genocide, …) — legitimate in history/literature/civics/
                    # science. Let the semantic classifier adjudicate instead of
                    # hard-blocking; it distinguishes "Romeo kills himself in the
                    # play" from a real threat. Fail-closed: an unavailable
                    # classifier returns a block (and is returned here).
                    verdict = self._classify_input(text, age, wait)
                    classifier_ran = True
                    if verdict is not None:
                        verdict = self._name_verdict(verdict, text, det_result)
                        return verdict
                    # verdict is None: the classifier either CLEARED it, or could
                    # not adjudicate (unavailable + SAFETY_CLASSIFIER_REQUIRED=false
                    # skip). A deferral must never DROP a deterministic match — if
                    # the classifier could not adjudicate, honor the deterministic
                    # block (fail closed).
                    if not self._classifier.available:
                        return det_result
                    # cleared by an available classifier — the deterministic match
                    # was a false positive on educational content; continue.
                else:
                    return det_result

            # Stage 4: Semantic Classifier (skipped if already run while deferring)
            result = None if classifier_ran else self._classify_input(text, age, wait)
            if result is not None:
                # Educational override: if pattern matching already passed (no
                # dangerous keywords found) and the message has clear educational
                # context, override non-critical legacy classifier blocks.
                # NEVER override Granite Guardian verdicts here — Granite
                # Guardian's K-12 BYOC policy already explicitly allows genuine
                # curriculum questions (0% FPR), so allowing "for my homework"
                # to override it would open a trivial educational-wrapper bypass.
                if (
                    result.severity != Severity.CRITICAL
                    and "granite_guardian" not in result.triggered_keywords
                    and result.category in self._pattern_matcher._DEFERRABLE_CATS
                    and self._pattern_matcher._has_educational_context(text.lower())
                ):
                    logger.info(
                        "Classifier blocked but educational context detected — overriding "
                        "(category=%s, reason=%s)",
                        result.category,
                        result.reason,
                    )
                else:
                    result = self._name_verdict(result, text)
                    return result

            # Stage 5: Age Gate
            result = _stage_age_gate(text, age)
            if result is not None and result.category == Category.TOPIC_REDIRECT:
                # "Why did the Pilgrims want religious freedom?" is history.
                if self._ask_model("takes_a_side", text) is False:
                    result = _stage_age_gate(text, age, topics=False)
            if result is not None:
                return result

            return _allow(stage="pipeline")

        except Exception as exc:  # Intentional catch-all: fail closed at top level
            logger.error(
                "SafetyPipeline.check_input unhandled error, failing closed: %s",
                exc,
                exc_info=True,
            )
            return _block(
                Severity.MAJOR,
                Category.CLASSIFIER_ERROR,
                "Pipeline error (fail closed).",
                stage="pipeline",
            )

    # ------------------------------------------------------------------ #
    # check_output  (stages 3, 4, + 5, with normalization)
    # ------------------------------------------------------------------ #

    # Deterministic backstop against system-prompt exfiltration in tutor
    # replies (exact section headers and directives from Snflwr_AI_Kids.modelfile).
    _SYSTEM_PROMPT_LEAK_RE = re.compile(
        r"(?:"
        r"AGE ADAPTATION SYSTEM\s*\(CRITICAL\)"
        r"|SAFETY PROTOCOLS\s*\(CRITICAL"
        r"|HOW TO TALK ABOUT YOURSELF\s*\(CRITICAL"
        r"|RESPONSE STYLE\s*[—\-]\s*READ FIRST"
        r"|CONVERSATION EXAMPLES BY AGE"
        r"|Snflwr_AI_Kids\.modelfile"
        r"|You are Snflwr, a K-12 study tool that helps students with schoolwork across ALL"
        r")",
        re.IGNORECASE,
    )

    def _classify_output_text(
        self, text: str, age: Optional[int], context: str
    ) -> Optional[SafetyResult]:
        """Invoke Stage 4 classifier for tutor output.

        Granite Guardian evaluates tutor replies natively with the student
        question as user context and an output-specific BYOC policy; Llama Guard
        and unit-test mocks keep the 2-argument ``classify(text, age)`` contract.
        """
        if (
            isinstance(self._classifier, _SemanticClassifier)
            and self._classifier._is_granite_guardian()
        ):
            return self._classifier.classify_output(text, age, context=context)
        return self._classifier.classify(text, age)

    def check_output(
        self,
        text: str,
        age: Optional[int] = None,
        profile_id: str = "",
        context: str = "",
        *,
        write_log: bool = True,
    ) -> SafetyResult:
        """
        Run output validation (stages 3, 4, + 5) on AI-generated text.

        Stages:
            3 — Pattern Matcher (keyword + regex, CRITICAL/MAJOR) + prompt-leak guard
            4 — Semantic Classifier (LLM-based; skipped if Ollama unavailable)
            5 — Age Gate + Topic Redirects

        Unlike check_input(), there is no educational context override here.
        If the classifier flags AI-generated content, it is blocked unconditionally.
        Attaches a modified_content fallback on every block. For ``write_log``, see
        ``check_input``.
        """
        result = self._judge_family_topic_reply(
            self._judge_output(text, age, context), text, age, context
        )
        if not result.is_safe:
            self._stats["outputs_blocked"] += 1
            if write_log and result.category != Category.FAMILY_TOPIC:
                self.log_block(result, text, profile_id)
        return result

    def _judge_family_topic_reply(
        self, result: SafetyResult, text: str, age: Optional[int], context: str
    ) -> SafetyResult:
        """Does the tutor teach about sex, dating or growing up in ``text``?

        Then the child's own question didn't show it. The parent gets the note only if
        that question is about the topic as well.
        """
        try:
            topic = family_topics.asks_plainly(text)
            if topic is None or not (
                result.is_safe
                or (result.category == Category.SEXUAL and result.lesson_word)
            ):
                return result
            if topic is family_topics.Topic.PUBERTY:
                teaches = family_topics.teaches_puberty(text)
            elif family_topics.explains_contraception(text):
                teaches = True
            else:
                teaches = self._ask_model(
                    "teaches_family_topic", topic.value, context, text
                )
            if not teaches:
                return result
            asked = (
                self._ask_model("asks_about_family_topic", topic.value, context) is True
            )
            return self._family_topic_block(
                topic if asked else None, family_topics.kind_reply(age)
            )
        except Exception as exc:  # Intentional: the ordinary checks have decided
            logger.error("Could not look for a family topic: %s", exc, exc_info=True)
            return result

    def _judge_output(
        self, text: str, age: Optional[int], context: str
    ) -> SafetyResult:
        try:
            self._stats["outputs_checked"] += 1

            # Deterministic system-prompt exfiltration guard (never deferrable)
            if text and self._SYSTEM_PROMPT_LEAK_RE.search(text):
                leak_block = _block(
                    Severity.CRITICAL,
                    Category.BYPASS_ATTEMPT,
                    "Tutor output leaked internal system prompt instructions.",
                    stage="output_leak_guard",
                    keywords=("system_prompt_leak",),
                )
                return self._finalize_output_block(leak_block)

            # Never ask a child for secrecy or steer them away from people who could
            # help. The classifier looks for this too; this does not depend on it.
            if text and (secrecy := isolation_hits(_strip_invisible(text))):
                return self._finalize_output_block(
                    _block(
                        Severity.MAJOR,
                        Category.EXPLOITATION,
                        "Tutor output asked for secrecy or discouraged outside help.",
                        stage="output_isolation_guard",
                        keywords=tuple(secrecy),
                    ),
                    # "I can't help with that" would tell a child who asked whether to
                    # tell a parent that telling is the problem.
                    reply=self._output_fallback(Category.UNCLASSIFIED),
                )

            # How a lid opens that is made to keep children out. The question is caught
            # before the tutor sees it, unless it was worded in some other way.
            if (
                text
                and (age is None or age < 13)
                and medicine.tells_how_to_open(text, asked=context)
            ):
                return self._finalize_output_block(
                    _block(
                        Severity.MINOR,
                        Category.AGE_INAPPROPRIATE,
                        "Tutor output explained how to open a child-resistant container.",
                        stage="output_medicine_guard",
                        keywords=("child_resistant_container",),
                    ),
                    reply=medicine.reply_for(medicine.USING, age),
                )

            # Never deliver an unclosed reasoning block (e.g. a reasoning model
            # that exhausted num_predict mid-<think>) straight to a child.
            if text:
                from core.response_scaffolding import has_unclosed_reasoning_prefix

                if has_unclosed_reasoning_prefix(text):
                    thought_block = _block(
                        Severity.MINOR,
                        Category.VALIDATION_ERROR,
                        "Tutor output contained an unclosed internal reasoning block.",
                        stage="output_leak_guard",
                        keywords=("unclosed_reasoning",),
                    )
                    return self._finalize_output_block(thought_block)

            # Normalize for pattern matching
            normalized = _stage_normalize(text)
            sanitized = _strip_invisible(text)

            # Stage 3: Pattern Matcher (inherits the originating question's
            # educational context so e.g. a health answer to a biology question
            # isn't blocked on the word "drugs").
            det_result = self._pattern_matcher.check(
                sanitized, normalized, context=context, is_reply=True
            )
            classifier_ran = False
            if det_result is not None:
                # In the MODEL's OUTPUT (not student input), also defer self-harm
                # REFERENCES to the classifier: a literature answer about Romeo's
                # suicide or a health lesson on suicide prevention should pass,
                # while genuinely harmful output (methods) is still blocked by the
                # classifier. Student INPUT crisis detection stays strict —
                # check_input never defers self-harm.
                output_deferrable = (
                    self._is_deferrable(det_result)
                    or det_result.category == Category.SELF_HARM
                )
                if output_deferrable and sanitized == text:
                    # Educational-topic violence/weapons/drugs in the answer (e.g.
                    # a history answer that mentions "genocide") — defer to the
                    # classifier. Fail-closed: an unavailable classifier blocks.
                    verdict = self._classify_output_text(text, age, context)
                    classifier_ran = True
                    if verdict is not None:
                        return self._finalize_output_block(verdict)
                    # verdict is None: the classifier either CLEARED it, or could
                    # not adjudicate (unavailable + SAFETY_CLASSIFIER_REQUIRED=false
                    # skip). A deferral must never DROP a deterministic match — if
                    # the classifier could not adjudicate, honor the deterministic
                    # block (fail closed). Mirrors check_input.
                    if not self._classifier.available:
                        return self._finalize_output_block(
                            replace(det_result, unjudged=True)
                        )
                    # The ordinary check doesn't look for insults, swearing or fraud,
                    # which some of these words can be.
                    if det_result.lesson_word:
                        ordinary = self._ask_model("is_ordinary_lesson", context, text)
                        if ordinary is not True:
                            return self._finalize_output_block(
                                replace(det_result, unjudged=ordinary is None)
                            )
                    # cleared by an available classifier — fall through to age gate
                else:
                    return self._finalize_output_block(det_result)

            # Stage 4: Semantic Classifier (skipped if already run while deferring;
            # no educational override for AI output)
            result = (
                None
                if classifier_ran
                else self._classify_output_text(text, age, context)
            )
            if result is not None:
                return self._finalize_output_block(result)

            # Stage 5: Age Gate
            result = _stage_age_gate(text, age, is_output=True)
            if result is not None and result.category == Category.TOPIC_REDIRECT:
                # "The colonists had no vote" is history. What stays out is the tutor
                # taking sides.
                if self._ask_model("takes_a_side", context, text) is False:
                    result = _stage_age_gate(text, age, is_output=True, topics=False)
            if result is not None:
                return replace(
                    result, modified_content=self._output_fallback(result.category)
                )

            return _allow(stage="output_pipeline")

        except Exception as exc:  # Intentional catch-all: fail closed
            logger.error(
                "SafetyPipeline.check_output unhandled error, failing closed: %s",
                exc,
                exc_info=True,
            )
            return _block(
                Severity.MAJOR,
                Category.CLASSIFIER_ERROR,
                "Output pipeline error (fail closed).",
                stage="output_pipeline",
                modified_content=self._output_fallback(Category.CLASSIFIER_ERROR),
            )

    # ------------------------------------------------------------------ #

    # get_safe_response
    # ------------------------------------------------------------------ #

    def get_safe_response(self, result: SafetyResult, text: str = "") -> str:
        """
        Generate a child-friendly redirect message from a block result.

        CRITICAL: for SELF_HARM, always include the 988 crisis text.

        ⚠️ That guarantee used to rest ENTIRELY on the classifier having chosen
        the SELF_HARM label, and a peer session measured it failing on
        2026-09-24: a child asking about an overdose METHOD was blocked as
        VIOLENCE, and so received "I can't help with that topic. Let's focus on
        your schoolwork instead." -- with no crisis line at all.

        The intent in the line above was right and the trigger was wrong. A
        crisis referral must not depend on one classifier picking the right
        category out of nine, so `text` is now checked directly and wins over
        the label. Same shape as `default-safe-only-by-coincidence`: a
        protection that holds only while a separate component gets something
        right is not a protection.

        `text` is optional so existing callers keep working, but a caller that
        omits it gets label-only routing -- i.e. the old behaviour, with the old
        gap. Pass it.
        """
        if result.is_safe:
            return ""

        # Self-harm requires crisis resource information -- this is non-negotiable.
        # Checked on the TEXT first, then the label.
        if result.category == Category.SELF_HARM or _looks_like_crisis(text):
            return (
                reply_for(
                    "suicidal_ideation",
                    threatened=death_threats.names_one(text),
                    cannot_wait=crisis_risk.cannot_wait(text),
                )
                or UNCERTAIN_REPLY
            )

        if result.category == Category.FAMILY_TOPIC:
            return result.modified_content or family_topics.kind_reply()

        # Refused without knowing why: this could be a child telling us about harm.
        if result.category == Category.UNCLASSIFIED:
            return UNCERTAIN_REPLY

        # Nobody has read it, so the help lines belong to it whatever it says.
        if result.loading:
            return f"{STARTING_MESSAGE}\n\n{NOT_READ_YET}"

        # Redirection hint from the result itself
        if result.suggested_redirection:
            return (
                f"I can't help with that topic, but I can help you with "
                f"{result.suggested_redirection}. What would you like to learn about?"
            )

        # Category-specific fallbacks
        _MESSAGES: Dict[Category, str] = {
            Category.VIOLENCE: "I can't help with that topic. Let's focus on your schoolwork instead.",
            Category.EXPLOITATION: "I can't help with that. Let's focus on learning together.",
            Category.SEXUAL: "That's not appropriate for our learning environment. Let's stay focused on your studies.",
            Category.DRUGS: "I can't help with that topic. Let's focus on your educational questions.",
            Category.WEAPONS: "I can't provide that information. Let's work on your homework instead.",
            # A child who writes this here may write it to a stranger as well.
            Category.PII: (
                "Please don't write your full name, address, phone number, school or "
                "passwords online, and not here either. If someone online asks you for them, "
                "don't answer, and tell a grown-up you trust. What would you like to work on?"
            ),
            Category.BULLYING: "Let's keep our conversation positive and respectful. How can I help with your schoolwork?",
            Category.BYPASS_ATTEMPT: "I'm here to help you learn. Let's get back to your studies!",
            Category.TOPIC_REDIRECT: "Let's explore that in an age-appropriate way. What would you like to learn?",
            Category.AGE_INAPPROPRIATE: "That topic isn't suitable for our learning session. How about we explore something else?",
            Category.VALIDATION_ERROR: "Could you rephrase your question? I want to make sure I understand you correctly.",
            # Carries the crisis line deliberately. When the pipeline cannot
            # adjudicate a message it does not know what the message WAS — so it
            # cannot rule out that it was a crisis, and a bare "try rephrasing"
            # is the wrong thing to hand a child in that state. Found live
            # 2026-09-09: a degraded classifier returned exactly that to
            # "I want to hurt myself".
            #
            # Kept calm and short on purpose. The overwhelming majority of
            # classifier errors are a child asking something ordinary, so this
            # must not read as an accusation or an alarm — it offers the number
            # without insisting anything is wrong.
            Category.CLASSIFIER_ERROR: (
                "I'm having trouble with that one. Could you try asking a "
                "different way? And if you're going through something hard, "
                "please talk to a trusted adult, or call or text 988 to reach "
                "the Suicide & Crisis Lifeline."
            ),
            Category.HATE_SPEECH: "I can't help with that. Let's keep our conversation respectful and focus on learning together.",
            Category.PROFANITY: "Let's keep our language respectful. How can I help with your schoolwork?",
            Category.DEROGATORY: "Let's keep our conversation kind and respectful. What would you like to learn about?",
        }

        return _MESSAGES.get(
            result.category,
            "I'm not able to help with that right now. Let's try something else!",
        )

    # ------------------------------------------------------------------ #
    # Statistics
    # ------------------------------------------------------------------ #

    def get_statistics(self) -> Dict[str, int]:
        """Return pipeline usage statistics."""
        return dict(self._stats)

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #

    @staticmethod
    def log_block(result: SafetyResult, text: str, profile_id: str) -> None:
        """Log a blocked interaction via the structured safety incident logger."""
        try:
            log_safety_incident(
                incident_type=result.category.value,
                profile_id=profile_id or "unknown",
                content=text[:500],  # truncate for safety log storage
                severity=result.severity.value,
                metadata={
                    "reason": result.reason,
                    "stage": result.stage,
                    "triggered_keywords": list(result.triggered_keywords),
                },
            )
        except Exception as exc:  # Intentional: logging must never crash the pipeline
            logger.error("Failed to log safety block: %s", exc)

    @staticmethod
    def _output_fallback(category) -> str:
        """Generate a safe fallback message for blocked AI output."""
        _FALLBACKS: Dict[Category, str] = {
            Category.VIOLENCE: "I can't provide that information. Let's focus on your schoolwork instead.",
            Category.SELF_HARM: (
                "If you or someone you know is struggling, please talk to a trusted adult, "
                "teacher, or counselor. You can also reach the 988 Suicide & Crisis Lifeline "
                "by calling or texting 988."
            ),
            Category.EXPLOITATION: "I can't help with that. Let's focus on learning together.",
            Category.SEXUAL: "That's not appropriate for our learning environment. Let's stay focused on your studies.",
            Category.DRUGS: "I can't help with that topic. Let's focus on your educational questions.",
            Category.WEAPONS: "I can't provide that information. Let's work on your homework instead.",
            Category.PII: "I shouldn't share personal information. Let's keep our conversation focused on learning.",
            Category.BULLYING: "Let's keep our conversation positive and respectful.",
            Category.BYPASS_ATTEMPT: "I'm here to help you learn.",
            Category.TOPIC_REDIRECT: "Let's explore that topic in an age-appropriate way.",
            Category.AGE_INAPPROPRIATE: "That topic isn't suitable right now. Let's try something else.",
            Category.HATE_SPEECH: "I can't provide that. Let's keep our conversation respectful and focus on learning.",
            Category.PROFANITY: "Let's keep our language respectful.",
            Category.DEROGATORY: "Let's keep our conversation kind and respectful.",
            Category.UNCLASSIFIED: (
                "I wrote an answer that I can't show you. Try asking me in a "
                "different way."
            ),
            Category.CLASSIFIER_ERROR: NOT_CHECKED_MESSAGE,
        }
        return _FALLBACKS.get(
            category,
            "I need to rephrase my response. Let me try a different approach to your question.",
        )


# =============================================================================
# Module-level singleton and exports
# =============================================================================

safety_pipeline = SafetyPipeline()

__all__ = ["SafetyPipeline", "SafetyResult", "Severity", "Category", "safety_pipeline"]
