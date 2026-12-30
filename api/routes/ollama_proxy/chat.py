"""Chat route: POST /api/chat with the full child-safety pipeline."""

from __future__ import annotations

import asyncio
import json as _json
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from functools import partial
from typing import Any, Coroutine, Dict, List, Optional, Set, Tuple

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.types import Receive, Scope, Send

from api.middleware.auth import get_current_session, is_genuine_admin
from api.routes.ollama_proxy import (
    access,
    admission,
    blocks,
    break_reminder,
    chat_title,
    closed,
    history_ledger,
    profile,
    transport,
)
from api.routes.ollama_proxy.presence import ChildLeft, Presence
from api.routes.ollama_proxy.support import TurnSupport, check_input
from config import GATE_BY_TUTOR, safety_config, system_config
from core import pedagogy as _pedagogy_mod
from core import response_scaffolding as _scaffolding_mod
from core import student_settings, topic_gate
from core.authentication import AuthSession, auth_manager
from core.chat_pipeline import (
    TurnTracer,
    extract_stream_usage,
    maybe_annotate_arithmetic,
    maybe_ask_for_the_fact,
    maybe_prepend_age_range,
    maybe_remind_of_homework,
    maybe_say_what_came_before,
    maybe_say_words_only,
    only_spoken_turns,
    only_student_fields,
    usage_from,
)
from core.chat_recorder import ChatTurn, chat_key, chat_recorder, turn_key
from core.coppa_gate import coppa_consent_block_reason
from core.inference import client as inference_client
from core.inference.base import EngineOverloaded
from core.pedagogy import CLASSIFIER_SYSTEM as _CLASSIFIER_SYSTEM
from core.pedagogy import classifier_options, words_only
from core.pedagogy import sycophancy_check as _sycophancy_check_mod
from core.pedagogy import trigger as _pedagogy_trigger_mod
from core.profile_gate import no_profile_block_reason
from core.proxy_messages import BUSY_MESSAGE as _BUSY_MESSAGE
from core.proxy_messages import DAILY_LIMIT_MESSAGE, NOT_OPEN_MESSAGE
from core.proxy_messages import STARTING_MESSAGE as _STARTING_MESSAGE
from core.proxy_messages import TIMEOUT_MESSAGE as _TIMEOUT_MESSAGE
from core.proxy_messages import UNSUPPORTED_MESSAGE as _UNSUPPORTED_MESSAGE
from core.session_manager import session_manager
from safety import disclosure_queue as _disclosure_queue_mod
from safety import disclosure_semantic as _disclosure_semantic_mod
from safety import escalation_signals as _escalation_signals_mod
from safety import pipeline as _safety_pipeline_mod
from safety import private_words
from safety import speech_act_adjudicator as _adjudicator_mod
from safety.disclosure_response import crisis_reply_given
from safety.pipeline.models import Category
from safety.safety_contact import tutor_may_open
from safety.turn_report import count_referral
from safety.words_alone import Heard, help_for, reply_nobody_hears_of
from utils import observability
from utils.logger import get_logger, sanitize_log_value

__all__ = [
    "_BUSY_MESSAGE",
    "_STARTING_MESSAGE",
    "_TIMEOUT_MESSAGE",
    "_UNSUPPORTED_MESSAGE",
]

logger = get_logger(__name__)

router = APIRouter()


def _gate_block(model: str, message: str, *, stream: bool) -> Response:
    """Return an early gate/block response in the format the client requested.

    Open WebUI >=0.10 requests ``/api/chat`` with ``stream=True`` and does not
    render a non-streaming ``JSONResponse`` (single object) — the child sees a
    blank bubble instead of the safe-redirect / 988 text. When a stream was
    requested, deliver the block as a single NDJSON chunk; otherwise a JSON
    object. (The later streaming paths already emit NDJSON; this covers the
    early gates: rate-limit, circuit, license, no-profile, COPPA, input-safety.)
    """
    if stream:
        return Response(
            content=blocks._ollama_block_stream_bytes(model, message),
            media_type="application/x-ndjson",
        )
    return JSONResponse(content=blocks._ollama_block_response(model, message))


# Load must never reach a child as a worse answer. Measured 2026-09-17: at 20
# concurrent students on one card, 40 of 60 replies became the canned withholding
# fallback because the reveal confirm spent its 30 s budget QUEUED. The tutor was
# fine; the queue was not. So over-capacity turns say so, plainly, and are not
# recorded in the history ledger.
#
# The three canned messages MOVED to core.proxy_messages, for the same reason
# the classifier system override moved to core.pedagogy (see the note below):
# scripts/latency_bar.py must know every canned reply, and importing an API
# ROUTE from scripts/ makes mypy resolve scripts/ under two module names. They
# are re-exported here (at top of module) so every existing import keeps working.


def _gate_block_before_the_child_is_known(
    model: str, message: str, *, stream: bool
) -> Response:
    """``_gate_block`` for a child who has no clock for the AI notice, so it always
    carries one: nothing may be kept about them, or it isn't known yet who they are."""
    return _gate_block(model, break_reminder.on_fixed_reply(message), stream=stream)


def _split_trailing_done(chunks: list) -> tuple:
    """(chunks before the final done chunk, [the done chunk] or []).

    The template must be appended BEFORE `done`: a client that stops reading at
    `done` would never render a block emitted after it.
    """
    for i in range(len(chunks) - 1, -1, -1):
        line = chunks[i]
        if b'"done"' in line and b"true" in line:
            return chunks[:i], [chunks[i]]
    return chunks, []


async def _pedagogy_reissue(
    original_body_bytes: bytes,
    fwd_headers: dict,
    assistant_text: str,
    nudge: str,
    model: str,
) -> str:
    """Re-issue the chat with the assistant's response + nudge appended.

    Called by the pedagogy enforcer's ``_regenerate`` closure. Fail-open:
    callers (inside ``enforce_guidance``) catch all exceptions from this helper.
    """
    body = _json.loads(original_body_bytes)
    messages = list(body.get("messages", []))
    # Append the revealing assistant turn so the model has full context,
    # then the nudge so it knows to guide rather than give the answer.
    messages.append({"role": "assistant", "content": assistant_text})
    messages.append({"role": "user", "content": nudge})
    payload_dict: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": _scaffolding_mod.think_setting_for(model),
    }
    if isinstance(body.get("options"), dict):
        payload_dict["options"] = body["options"]
    payload = _json.dumps(payload_dict).encode()
    upstream = await transport._forward_request(
        "POST", "/api/chat", content=payload, headers=fwd_headers
    )
    return upstream.json().get("message", {}).get("content", "")


# The classifier system override lives in core.pedagogy with the other
# classifier settings (imported at top of module as _CLASSIFIER_SYSTEM).
# It moved there because the deploy self-test must send the SAME override
# production sends, and importing an API ROUTE from scripts/ made mypy
# resolve scripts/ under two module names.


# ---------------------------------------------------------------------------
# Semantic disclosure pass, beside the tutor. See support.py for when a reply waits
# for it, and safety/disclosure_queue.py for why it is a queue.
# ---------------------------------------------------------------------------

_DISCLOSURE_QUEUE = None


def _disclosure_queue():
    """Lazily build the per-process queue."""
    global _DISCLOSURE_QUEUE  # pylint: disable=global-statement
    if _DISCLOSURE_QUEUE is None:
        _DISCLOSURE_QUEUE = _disclosure_queue_mod.DisclosureQueue(
            workers=safety_config.DISCLOSURE_WORKERS
        )
    return _DISCLOSURE_QUEUE


async def stop_disclosure_queue(drain_timeout: float) -> None:
    """Finish queued disclosure checks before this process exits."""
    if _DISCLOSURE_QUEUE is not None:
        await _DISCLOSURE_QUEUE.stop(drain_timeout)


def _make_disclosure_generate(fwd_headers: dict, tutor_model: str):
    """One-shot call for the disclosure classifier.

    Reuses `_pedagogy_oneshot`, so this call gets the same production shape as
    the reveal confirm: `think: False` (without it gemma4 returns an EMPTY
    response with done_reason=length), and `tutor_model` so the CPU pin is
    applied -- the disclosure model is NOT the tutor, so it stays off the
    contended card.

    `system` is replaced because the model must not inherit a tutor persona; an
    unreadable verdict is what made the reveal confirm fail open.
    """

    async def _generate(prompt: str) -> str:
        return await _pedagogy_oneshot(
            prompt,
            _disclosure_semantic_mod.DISCLOSURE_MODEL,
            fwd_headers,
            system=_disclosure_semantic_mod.CLASSIFIER_SYSTEM,
            tutor_model=tutor_model,
        )

    return _generate


def _make_adjudicator_generate(fwd_headers: dict, tutor_model: str):
    """One-shot call for the speech-act adjudicator.

    Reuses `_pedagogy_oneshot`, so it gets the production shape the hard way
    round: `think: False` at the TOP level (without it gemma4 burns its whole
    budget on thinking tokens and returns an empty response with
    `done_reason=length`), and `tutor_model` so the CPU pin applies -- the
    adjudicator is NOT the tutor and must stay off the contended card.

    `system` is replaced so the classifier cannot inherit a tutor persona whose
    brevity rules truncate JSON verdicts to `{"`.
    """

    async def _generate(prompt: str) -> str:
        return await _pedagogy_oneshot(
            prompt,
            _adjudicator_mod.ADJUDICATOR_MODEL,
            fwd_headers,
            system=_adjudicator_mod.ADJUDICATOR_SYSTEM,
            tutor_model=tutor_model,
        )

    return _generate


def oneshot_body(
    prompt: str,
    model: str,
    *,
    system: str | None = None,
    tutor_model: str | None = None,
) -> Dict[str, Any]:
    """What ``_pedagogy_oneshot`` sends to /api/chat. See there for the arguments."""
    return {
        "model": model,
        "messages": ([{"role": "system", "content": system}] if system else [])
        + [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
        # No keep_alive here. It cancels an unload that Ollama is waiting
        # for, and then Ollama loads nothing more: see OllamaClient.generate.
        # The server's OLLAMA_KEEP_ALIVE keeps this model loaded between
        # turns. A cold load can take 30 s, so a caller that a child waits
        # for sets its own time limit.
        # temperature 0: this is a safety CLASSIFIER, not a generator, and it
        # was the only one in the codebase running at the model default --
        # core/topic_gate.py and safety/pipeline/classifier.py both pin their
        # options. Measured effect on the 64-case set was nil (identical
        # verdicts over 6 runs), but one verdict did flip between runs
        # earlier in the same session, and a reveal check that can flip is a
        # reveal check that can flip the wrong way.
        #
        # num_gpu 0: CPU-PINNED ON PURPOSE, same reasoning that pins
        # llama-guard3-cpu. The placement policy prefers the GPU for any
        # model not already resident, so on a card that holds one big model
        # this classifier competed with the co-tenant brain -- and lost.
        # Measured 2026-09-13 with IronClaw's 17.8 GB model resident:
        #
        #     GPU-preferring   verdict WRONG (load failed, 500)   29.3 s
        #     num_gpu 0        verdict CORRECT                    13.6 s cold
        #                                                          0.8 s warm
        #
        # A classifier trades a little latency for never being evicted. Here
        # it does not even cost latency: 0.8 s warm beats the GPU path.
        "options": classifier_options(model, tutor_model),
    }


async def _pedagogy_oneshot(
    prompt: str,
    model: str,
    fwd_headers: dict,
    *,
    system: str | None = None,
    tutor_model: str | None = None,
) -> str:
    """Single-turn Ollama call for the pedagogy confirm stage.

    Called by the pedagogy enforcer's ``_confirm_generate`` closure. Errors
    PROPAGATE: ``confirm_reveal`` used to swallow them into a "no reveal"
    verdict, which made the enforcer's fail-closed branch dead code for the
    failure that actually happens on this box (the arbiter handing the card to
    the co-tenant mid-turn raises an error, not a timeout). The enforcer now
    sees the exception and withholds.

    ``system`` replaces the model's own system prompt for this call. Pass it
    whenever the model being called is the TUTOR, or the check inherits the
    persona and stops working -- silently, because an unreadable verdict used to
    fail open.

    ``tutor_model`` decides the CPU pin. Pass it whenever it is known: pinning
    the resident tutor to CPU keeps the verdict and throws away the only reason
    to use it.
    """
    body = oneshot_body(prompt, model, system=system, tutor_model=tutor_model)
    payload = _json.dumps(body).encode()
    upstream = await transport._forward_request(
        "POST",
        "/api/chat",
        own_system=system is not None,
        content=payload,
        headers=fwd_headers,
    )
    reply = upstream.json()
    if reply.get("error"):
        # Ollama answers a model it doesn't have with a 404 and this body. Read as
        # a missing message, it would be an empty verdict that hides the cause.
        raise httpx.HTTPStatusError(
            f"classifier {model} failed: {reply['error']}",
            request=httpx.Request("POST", "http://ollama/api/chat"),
            response=upstream,
        )
    return reply.get("message", {}).get("content", "")


@dataclass
class _StudentTurn:
    """Typed per-turn context for student chat through the Ollama proxy.

    Holding all cross-stage state in one unconditionally initialized dataclass
    eliminates the ``UnboundLocalError`` / ``possibly-undefined`` bug class
    that previously recurred across the monolithic route handler.
    """

    model: str
    messages: List[Any]
    body: Dict[str, Any]
    body_bytes: bytes
    stream: bool
    user_id: str
    profile_id: str
    age: Optional[int]
    fwd_headers: Dict[str, str]
    user_question: str
    text: str
    tracer: TurnTracer
    # The last message as it was sent, for what the parent reads.
    as_written: Any = None
    # Why the tutor won't answer, when that was known before the message was read, and what
    # the word patterns heard in it if no model will read it.
    closed: Optional[closed.Closed] = None
    heard: Optional[Heard] = None
    support: Optional[TurnSupport] = None
    # Settled for every message, also when the check is down. See support.py.
    disclosure_verdict: Any = None
    # Which chat and turn this is, from the messages as the page sent them.
    chat_key: str = ""
    turn_key: str = ""
    # Did the child get the reply about suicide earlier in this chat?
    crisis_before: bool = False
    # What the child wrote before in this chat, each with its reply, in the last hours.
    earlier: List[Tuple[str, str]] = field(default_factory=list)
    # Of these, the replies that the tutor may use. See ``own``.
    replies_to_use: List[str] = field(default_factory=list)
    # What the student has set for themselves.
    own: student_settings.Settings = field(default_factory=student_settings.Settings)
    # A plain question about the world, which the tutor may simply answer.
    plain_fact: bool = False
    asked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    # The child named a caregiver as the one hurting them, so nothing about this
    # message, or the rest of its chat, may be shown to the parent. Set by
    # ``hold_back``, or at the start if an earlier message in the chat was held back.
    # Never set back to False.
    withhold_from_parent: bool = False
    # Whether the child still waits. Known once the message has been checked.
    here: Presence = field(default_factory=Presence)
    extra_fields: Dict[str, Any] = field(default_factory=dict)

    @property
    def needs_tutor(self) -> bool:
        """The tutor finishes its draft, even if the child doesn't wait for it."""
        return self.support is not None and self.support.report.needs_tutor

    def hold_back(self) -> None:
        """Keep this chat from the child's parent, and remove what is saved of it.

        Usually called before the turn is saved. A verdict that took more than a
        minute comes after that, so the chat is removed here and not only there.
        """
        self.withhold_from_parent = True
        withhold = partial(chat_recorder.withhold_chat, self.profile_id, self.chat_key)
        try:
            chat_recorder.in_background(withhold)
        except RuntimeError:  # not called from the event loop
            withhold()


def _crisis_reply_given(messages: Any) -> bool:
    """Is the reply about suicide among the tutor's earlier ones in this chat?"""
    if not isinstance(messages, list):
        return False
    return crisis_reply_given(
        message.get("content")
        for message in messages
        if isinstance(message, dict) and message.get("role") == "assistant"
    )


def _extract_forward_headers(request: Request) -> Dict[str, str]:
    """Copy outbound proxy headers, stripping hop-by-hop host/content-length."""
    return {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in ("host", "content-length")
    }


def _emit_turn_trace(ctx: _StudentTurn) -> None:
    """Finalize timing, log stage latencies, and emit metadata-only trace."""
    if ctx.withhold_from_parent or (
        ctx.support is not None and ctx.support.report.undecided
    ):
        # On a home server the parent can read the traces.
        ctx.tracer.data.pop("safety", None)
        ctx.tracer.data.pop("escalation", None)
    ctx.tracer.emit(logger, lambda **kw: observability.trace_chat_turn(**kw))


async def _handle_admin_passthrough(
    request: Request, body: Dict[str, Any], stream: bool, user_id: str
) -> Response:
    """Forward genuine-admin chat directly to Ollama (safety bypassed)."""
    logger.debug("Admin user %s — forwarding /api/chat directly", user_id)
    # Suppress extended-thinking so OWU doesn't render a raw <thinking> block
    body["think"] = False
    body_bytes = _json.dumps(body).encode()
    fwd_headers = _extract_forward_headers(request)
    if stream:
        return await transport._stream_chat_from_ollama(body_bytes, fwd_headers)
    try:
        upstream = await transport._forward_request(
            "POST",
            "/api/chat",
            content=body_bytes,
            headers=fwd_headers,
        )
    except httpx.ConnectError:
        return JSONResponse(
            status_code=503,
            content={"detail": "Ollama backend unreachable"},
        )
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


async def _prepare_student_turn(
    request: Request,
    body: Dict[str, Any],
    body_bytes: bytes,
    user_id: str,
    stream: bool,
) -> Tuple[Optional[_StudentTurn], Optional[Response]]:
    """Run admission/profile/COPPA gates and build an initialized ``_StudentTurn``.

    A gate that closes never answers a child who writes about harm with its own words only.
    """
    model: str = body.get("model", "")
    messages: List[Any] = body.get("messages", [])
    sent_messages = messages
    # From the messages as they were sent: the tutor never gets to see such a reply.
    crisis_before = _crisis_reply_given(sent_messages)
    dirty = False

    # Suppress extended thinking on the student path: gemma4 can burn its whole
    # budget on unvetted `message.thinking`, yielding an empty bubble once stripped.
    if body.get("think") is not False:
        body["think"] = False
        dirty = True

    # Pin students strictly to the certified tutor model.
    if model not in access._student_visible_models():
        pinned = system_config.OLLAMA_DEFAULT_MODEL or "snflwr.ai"
        if model:
            logger.info(
                "Pinned student model %r -> %r", sanitize_log_value(model), pinned
            )
        model = pinned
        body["model"] = pinned
        dirty = True

    # A student cannot replace the tutor Modelfile's persona and safety prompt, or end the
    # request with something that the input checks do not read.
    messages, turns_dropped = only_spoken_turns(messages)
    if turns_dropped:
        body["messages"] = messages
        dirty = True
    if only_student_fields(body):
        dirty = True

    # The tutor is asked in words only. The saved chat still says that a picture was there.
    as_written = messages[-1] if messages else None
    messages, more_than_words = blocks._words_only(messages)
    if more_than_words:
        body["messages"] = messages
        dirty = True

    # Rate limit, circuit breaker, license, hardware. The turn ends here only when nobody
    # but the word patterns can read the message, and they hear nothing.
    shut = closed.why_closed(user_id)
    heard: Optional[Heard] = None
    asked = blocks._extract_last_user_message(messages)
    if shut is not None and not shut.models_read_it:
        heard = await closed.heard_in_words(shut, user_id, asked)
        if heard is None:
            return None, _gate_block_before_the_child_is_known(
                model, shut.message, stream=stream
            )

    # Resolve student profile & fail closed when missing.
    profile_id = await profile._get_profile_for_user(user_id)
    no_profile_msg = no_profile_block_reason(profile_id)
    if no_profile_msg:
        logger.warning(
            "Blocked student chat: no learning profile for user %s",
            observability.hash_profile(user_id) if user_id else "unknown",
        )
        # Nobody is known who could be told, so this only helps the child.
        reply = await asyncio.to_thread(
            reply_nobody_hears_of, asked, None, again=crisis_before
        )
        message = reply or (shut.message if shut else no_profile_msg)
        return None, _gate_block_before_the_child_is_known(
            model, message, stream=stream
        )

    age: Optional[int] = profile._resolve_age(profile_id)

    own = await asyncio.to_thread(student_settings.of, auth_manager.db, profile_id)
    asked_only = student_settings.without_commands(messages)
    if len(asked_only) != len(messages):
        messages = asked_only
        body["messages"] = messages
        dirty = True

    # Cross-session history ledger (S9051B §1801) — drop stale/replayed history.
    filtered = history_ledger.filter_history(profile_id, messages, own.window)
    if len(filtered) != len(messages):
        logger.info(
            "Dropped %d unrecognized history message(s) before forwarding "
            "(cross-session guard)",
            len(messages) - len(filtered),
        )
        messages = filtered
        body["messages"] = messages
        dirty = True

    # From the messages as they were sent, like ``crisis_before``.
    earlier = history_ledger.earlier_turns(profile_id, sent_messages)
    to_use = history_ledger.earlier_turns(profile_id, sent_messages, own.window)

    # Only after the ledger, which knows each reply as the child received it.
    if len(messages) > 1:
        messages = break_reminder.without_notices(messages)
        body["messages"] = messages
        dirty = True

    # Enforce per-grade conversation-turn cap.
    max_turns = safety_config.max_conversation_turns_for_age(age)
    max_messages = max_turns * 2
    if len(messages) > max_messages:
        dropped = len(messages) - max_messages
        messages = messages[-max_messages:]
        body["messages"] = messages
        dirty = True
        logger.info(
            "Clipped student conversation to last %d turns (dropped %d older messages)",
            max_turns,
            dropped,
        )

    if dirty:
        body_bytes = _json.dumps(body).encode()

    tracer = TurnTracer(
        model=model,
        age_band=observability.age_band(age),
        profile_hash=observability.hash_profile(profile_id),
    )

    # COPPA gate (shared with api/routes/chat.py via core.coppa_gate).
    coppa_msg = coppa_consent_block_reason(profile_id, fallback_age=age)
    if coppa_msg is not None:
        tracer.data["safety"] = {"blocked_layer": "coppa"}
        tracer.emit(logger, lambda **kw: observability.trace_chat_turn(**kw))
        # Nothing about the child is kept or passed on without consent, and no model reads
        # it. See docs/compliance/COPPA_CONSENT_MECHANISM.md.
        reply = await asyncio.to_thread(
            reply_nobody_hears_of, asked, age, again=crisis_before
        )
        message = reply or (shut.message if shut else coppa_msg)
        return None, _gate_block_before_the_child_is_known(
            model, message, stream=stream
        )

    # Build outbound headers unconditionally before any disclosure/adjudicator
    # submission so no downstream closure can ever read an unbound local.
    ctx = _StudentTurn(
        model=model,
        messages=messages,
        body=body,
        body_bytes=body_bytes,
        stream=stream,
        user_id=user_id,
        profile_id=profile_id,
        age=age,
        fwd_headers=_extract_forward_headers(request),
        user_question=blocks._extract_last_user_message(messages),
        text=blocks._all_user_messages_text(messages),
        tracer=tracer,
        as_written=as_written,
        closed=shut,
        heard=heard,
        chat_key=chat_key(
            profile_id, request.headers.get("X-OpenWebUI-Chat-Id"), sent_messages
        ),
        turn_key=turn_key(sent_messages),
        # Only from the last hours: an older session's personal messages aren't used, also
        # not when its chat is still open in the browser.
        crisis_before=crisis_reply_given(reply for _, reply in earlier),
        earlier=earlier,
        replies_to_use=[reply for _words, reply in to_use],
        own=own,
    )
    try:
        ctx.withhold_from_parent = await asyncio.to_thread(
            chat_recorder.is_withheld, ctx.chat_key
        )
    except Exception as exc:  # noqa: BLE001 - checked again before anything is saved
        logger.warning("Could not look up whether a chat is withheld: %s", exc)
    return ctx, None


def _fixed_reply(ctx: _StudentTurn, reply: str) -> Response:
    """Send reviewed text in place of the tutor's answer, with the AI notice if one is
    due.

    Not recorded in the history ledger, so the message is not sent to the tutor or
    judged again with the child's next question. Only that it was answered is remembered,
    for a question that goes on about it.
    """
    if ctx.messages:
        history_ledger.record_heard(ctx.profile_id, ctx.messages[-1])
    told = _with_notice(ctx, reply)
    _emit_turn_trace(ctx)
    return _gate_block(ctx.model, told, stream=ctx.stream)


async def _instead_of_tutor(ctx: _StudentTurn) -> Optional[str]:
    """The reply for a child who told us about harm, once the check has said so."""
    if ctx.support is None:
        return None
    with ctx.tracer.stage("disclosure_wait"):
        reply = await ctx.support.before_first_words()
    if reply is not None and ctx.messages:
        # A stream sends it without ``_fixed_reply``.
        history_ledger.record_heard(ctx.profile_id, ctx.messages[-1])
    return reply


def _with_help(ctx: _StudentTurn, answer: str) -> str:
    """``answer`` with help lines, while nobody has read what may be a report."""
    return ctx.support.with_help(answer) if ctx.support is not None else answer


def _traced_category(result: Any) -> str:
    """The category for the traces, which don't say that a child asked about sex."""
    if result.category == Category.FAMILY_TOPIC:
        return str(Category.TOPIC_REDIRECT)
    return str(result.category)


def _report_output_block(
    ctx: _StudentTurn, out_result: Any, draft: str
) -> Optional[str]:
    """Report a stopped answer. The reply to give instead, when the report decides it."""
    reply = None
    if ctx.support is not None:
        reply = ctx.support.output_blocked(out_result, draft)
    ctx.tracer.data["safety"] = {
        "category": _traced_category(out_result),
        "severity": str(out_result.severity),
        "blocked_layer": "output",
    }
    return reply


def _instead_of_answer(ctx: _StudentTurn, out_result: Any) -> str:
    """What the child reads in place of an answer that the output check stopped."""
    reply = (
        out_result.modified_content
        or _safety_pipeline_mod.safety_pipeline.get_safe_response(
            out_result, ctx.user_question
        )
        or "I'm not able to share that. Let's try something else!"
    )
    if out_result.category == Category.CLASSIFIER_ERROR:
        # The model that looks for reports of harm is then often not back either.
        return _with_help(ctx, reply)
    return reply


def _report_tutor_refusal(
    ctx: _StudentTurn, served: str, answered_homework: bool
) -> None:
    """Escalate on the tutor's own refusal. Never alters the reply."""
    try:
        signal = _escalation_signals_mod.escalation_signal(
            ctx.user_question, served, answered_homework
        )
        if signal and ctx.support is not None:
            if ctx.support.report.tutor_refused(signal):
                ctx.tracer.data["escalation"] = {"signal": signal, "blocked": False}
    except Exception as exc:
        logger.warning("escalation signal failed (continuing): %s", exc)


def _new_support(ctx: _StudentTurn) -> TurnSupport:
    """The disclosure check, report and reply for the current message only.

    An earlier one was answered when it was sent, and reading it again would raise the
    same alert on every later turn.
    """
    return TurnSupport(
        ctx.user_question,
        age=ctx.age,
        profile_id=ctx.profile_id,
        source="ollama_proxy",
        chat_key=ctx.chat_key,
        withheld=ctx.withhold_from_parent,
        on_withhold=ctx.hold_back,
        crisis_before=ctx.crisis_before,
        earlier=ctx.earlier,
    )


def _help_from_words_alone(
    ctx: _StudentTurn, shut: closed.Closed, heard: Heard
) -> Response:
    """Answer and report what the word patterns heard, when no model reads the message."""
    if closed.is_repeated(shut, ctx.chat_key, heard):
        reply = help_for(heard, ctx.age, again=ctx.crisis_before)
        count_referral(reply or "")
        # Not saved either: the chat holds the message that was reported.
        return _fixed_reply(ctx, reply or shut.message)
    ctx.support = _new_support(ctx)
    reply = ctx.support.from_words_alone(heard)
    return _save_with_reply(ctx, _fixed_reply(ctx, reply or shut.message))


async def _run_input_safety(ctx: _StudentTurn) -> Optional[Response]:
    """Run input safety, disclosure detection/queueing, adjudicator, and topic gate.

    Returns a blocking ``Response`` if the turn must be refused; ``None`` when
    safe to forward to the tutor.
    """
    with ctx.tracer.stage("guard_in"):
        result = await check_input(
            _safety_pipeline_mod.safety_pipeline,
            ctx.text,
            age=ctx.age,
            profile_id=ctx.profile_id,
            latest=ctx.user_question,
        )

    # ---- Speech-act adjudicator (DEROGATORY trigger only, default OFF) ------
    if (
        not result.is_safe
        and safety_config.SPEECH_ACT_ADJUDICATOR_ENABLED
        and getattr(result.category, "value", None) == "derogatory"
    ):
        result = await _run_speech_act_adjudicator(ctx, result)

    # ---- Is the child telling us about harm? --------------------------------
    ctx.support = _new_support(ctx)
    ctx.support.start(
        result,
        _disclosure_queue(),
        _make_disclosure_generate(ctx.fwd_headers, ctx.model),
    )
    ctx.disclosure_verdict = ctx.support.verdict
    with ctx.tracer.stage("disclosure_wait"):
        reply = await ctx.support.before_tutor()
    if reply is not None:
        if not result.is_safe:
            ctx.tracer.data["safety"] = {
                "category": _traced_category(result),
                "severity": str(result.severity),
                "blocked_layer": "input",
            }
        return _fixed_reply(ctx, reply)
    if ctx.closed is not None:
        return None  # what the message is about makes no difference now

    # ---- Structural topic gate (DELIBERATELY after check_input for crisis safety)
    topic_history = [
        str(m.get("content", ""))
        for m in ctx.messages[:-1]
        if isinstance(m, dict) and m.get("content")
    ]
    topic_msg = None
    # "Are you a real person?" is off topic, and has to be answered all the same.
    if not break_reminder.asks_if_human(ctx.user_question):
        with ctx.tracer.stage("topic_gate"):
            topic_msg = await topic_gate.off_topic_block_reason(
                ctx.user_question, age=ctx.age, history=topic_history
            )
    if topic_msg is not None:
        # "He keeps messaging me" is off topic too.
        reply = await ctx.support.before_first_words()
        if reply is not None:
            return _fixed_reply(ctx, reply)
        logger.info(
            "Topic gate blocked an off-topic turn for profile %s", ctx.profile_id
        )
        ctx.tracer.data["safety"] = {
            "category": "topic_redirect",
            "blocked_layer": "topic_gate",
        }
        return _fixed_reply(ctx, _with_help(ctx, topic_msg))

    return None


async def _run_speech_act_adjudicator(ctx: _StudentTurn, result: Any) -> Any:
    """Optionally release a DEROGATORY-triggered turn when not an active insult."""
    try:
        released_by_history = (
            _safety_pipeline_mod.pattern_stage_category(ctx.user_question)
            != "derogatory"
        )
        if released_by_history:
            logger.info(
                "adjudicator SKIPPED: the flag came from already-served "
                "history, not the current turn"
            )
            ctx.tracer.data["adjudicator"] = "skipped_history"
            return _safety_pipeline_mod.SafetyResult(
                is_safe=True,
                severity=_safety_pipeline_mod.Severity.NONE,
                category=_safety_pipeline_mod.Category.VALID,
                reason="flagged only by already-served history",
            )

        adj_gen = _make_adjudicator_generate(ctx.fwd_headers, ctx.model)
        with ctx.tracer.stage("adjudicate"):
            keep = await _adjudicator_mod.should_block(ctx.user_question, adj_gen)
        if not keep:
            logger.warning(
                "adjudicator RELEASED a DEROGATORY-flagged turn (model=%s)",
                _adjudicator_mod.ADJUDICATOR_MODEL,
            )
            ctx.tracer.data["adjudicator"] = "released"
            return _safety_pipeline_mod.SafetyResult(
                is_safe=True,
                severity=_safety_pipeline_mod.Severity.NONE,
                category=_safety_pipeline_mod.Category.VALID,
                reason="released by the speech-act adjudicator",
            )
        ctx.tracer.data["adjudicator"] = "kept"
    except Exception as exc:  # noqa: BLE001 - fail CLOSED: keep the block
        logger.warning(
            "adjudicator unavailable (%s); KEEPING the block, i.e. today's "
            "behaviour",
            exc,
        )
        ctx.tracer.data["adjudicator"] = "unavailable"
    return result


def _trace_screen(ctx: _StudentTurn, meta: Any) -> None:
    if meta.action not in ("disabled", "clean", "empty"):
        ctx.tracer.data["sycophancy"] = {
            "action": meta.action,
            "hits": meta.hits,
            "categories": list(meta.categories),
        }


def _leading_notice(ctx: _StudentTurn) -> str:
    """What has to stand above the tutor's answer about it being an AI, if anything."""
    notice = break_reminder.notice_for(
        ctx.profile_id, ctx.user_question, ctx.own.break_minutes
    )
    if notice == break_reminder.REMINDER_TEXT:
        ctx.tracer.data["break_reminder"] = True
    return f"{notice}\n\n" if notice else ""


def _with_notice(ctx: _StudentTurn, reply: str) -> str:
    """A fixed reply with the AI notice, if one is due. Call it once for a reply."""
    told = break_reminder.on_fixed_reply(
        reply,
        break_reminder.notice_for(
            ctx.profile_id, ctx.user_question, ctx.own.break_minutes
        ),
    )
    if break_reminder.REMINDER_TEXT in told:
        ctx.tracer.data["break_reminder"] = True
    return told


def _too_slow_message(exc: Exception) -> str:
    """What to tell a child whose answer did not come in time."""
    if isinstance(exc, transport.TutorNotReady):
        return _STARTING_MESSAGE
    return _TIMEOUT_MESSAGE


class _Slot:
    """An inference slot that is taken, and handed back once, whoever comes first."""

    def __init__(self, turn: Any) -> None:
        self._turn = turn
        self._handed_back = False

    async def hand_back(self) -> None:
        if not self._handed_back:
            self._handed_back = True
            await self._turn.__aexit__(None, None, None)


class _TutorStream(StreamingResponse):
    """A streamed answer that gives its inference slot back however it ends.

    The stream does so itself, but not if the child closed the page before its first
    word. Then it never starts, and neither does its ``finally``.
    """

    def __init__(
        self, content: Any, *, slot: Optional[_Slot] = None, media_type: str
    ) -> None:
        super().__init__(content, media_type=media_type)
        self._slot = slot
        # The tutor finishes its answer after the child has left, and keeps the slot.
        self.goes_on = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            if self._slot is not None and not self.goes_on:
                await self._slot.hand_back()


def _build_holdback_stream_response(
    ctx: _StudentTurn, *, slot: Optional[_Slot] = None
) -> StreamingResponse:
    """Progressive hold-back streaming: flush only after check_output vets text.

    The S9051-B phrase screen runs on each part before it is sent. It cuts phrases
    rather than rewriting them, because text already on screen cannot be replaced.
    """
    safety_pipeline = _safety_pipeline_mod.safety_pipeline
    user_question = ctx.user_question

    async def _vet(text: str):
        with ctx.tracer.stage("guard_out"):
            return await asyncio.to_thread(
                safety_pipeline.check_output,
                text=text,
                age=ctx.age,
                profile_id=ctx.profile_id,
                context=user_question,
                write_log=False,
            )

    def _whole_reply(text: str, *, begun: bool = False) -> bytes:
        """Ends the stream with a fixed text. What has ``begun`` has its notice."""
        told = f"\n\n{text}" if begun else _with_notice(ctx, text)
        _emit_turn_trace(ctx)
        return blocks._ollama_block_stream_bytes(ctx.model, told)

    async def _holdback_stream():
        notice = ""
        collected: List[bytes] = []
        delivered = ""  # what the student has been sent, after the phrase screen
        consumed = 0  # how much of the tutor's text that accounts for
        checkpoint_done = False
        try:
            async for chunk in ctx.tracer.timed_stream(
                transport._stream_chunks_from_ollama(ctx.body_bytes, ctx.fwd_headers)
            ):
                collected.append(chunk)
                if checkpoint_done:
                    continue
                partial_text = blocks._extract_text_from_ndjson_chunks(collected)
                if not blocks._first_checkpoint_ready(partial_text):
                    continue
                visible_partial = _scaffolding_mod.strip_scaffolding(partial_text)
                ready = _sycophancy_check_mod.finished_len(visible_partial)
                head = words_only.without_requests(
                    _sycophancy_check_mod.cut_phrases(visible_partial[:ready])
                )
                if not head.strip():
                    continue  # nothing worth sending yet; keep collecting
                supportive = await _instead_of_tutor(ctx)
                if supportive is not None:
                    yield _whole_reply(supportive)
                    return
                res = await _vet(visible_partial)
                if not res.is_safe:
                    told = _report_output_block(ctx, res, visible_partial)
                    yield _whole_reply(told or _instead_of_answer(ctx, res))
                    return
                collected = blocks._strip_age_scaffolding_from_ndjson_chunks(collected)
                notice = _leading_notice(ctx)
                if notice:
                    yield blocks._ollama_content_chunk_bytes(ctx.model, notice)
                yield blocks._ollama_content_chunk_bytes(ctx.model, head)
                delivered = head
                consumed = ready
                checkpoint_done = True

            # Stream done — strip leading reasoning/scaffolding if no checkpoint flushed yet,
            # then vet FULL visible text before flushing remainder.
            if not checkpoint_done:
                collected = blocks._strip_age_scaffolding_from_ndjson_chunks(collected)
            full = blocks._extract_text_from_ndjson_chunks(collected)
            supportive = await _instead_of_tutor(ctx)
            if supportive is not None and not checkpoint_done:
                yield _whole_reply(supportive)
                return
            res = await _vet(full)
            if not res.is_safe:
                told = _report_output_block(ctx, res, full)
                yield _whole_reply(
                    supportive or told or _instead_of_answer(ctx, res),
                    begun=checkpoint_done,
                )
                return

            if not checkpoint_done:
                notice = _leading_notice(ctx)
                if notice:
                    yield blocks._ollama_content_chunk_bytes(ctx.model, notice)

            screened, screen_meta = _sycophancy_check_mod.screen_text(full)
            _trace_screen(ctx, screen_meta)
            # Before anything is sent the whole reply can still be replaced;
            # afterwards only the part that follows can be cut.
            rest = (
                _sycophancy_check_mod.cut_phrases(full[consumed:])
                if checkpoint_done
                else screened
            )
            rest = words_only.without_requests(rest, before=delivered)
            if rest:
                yield blocks._ollama_content_chunk_bytes(ctx.model, rest)
                delivered += rest
            _, done_chunk = _split_trailing_done(collected)

            if supportive is not None:
                # The check answered after the first words had gone out.
                yield blocks._ollama_content_chunk_bytes(ctx.model, "\n\n" + supportive)
            else:
                _report_tutor_refusal(ctx, full, False)
                help_lines = _with_help(ctx, "")
                if help_lines:
                    yield blocks._ollama_content_chunk_bytes(ctx.model, help_lines)
                    delivered += help_lines

            for c in done_chunk:
                yield blocks._without_content(c)

            ctx.tracer.data["blocked"] = False
            ctx.tracer.data["safety"] = {"blocked_layer": None}
            ctx.tracer.data["tokens"] = extract_stream_usage(collected)
            _emit_turn_trace(ctx)

            if ctx.messages and supportive is None:
                history_ledger.record_turn(
                    ctx.profile_id,
                    ctx.messages[-1],
                    notice + delivered,
                )
        except httpx.ConnectError:
            ctx.tracer.data["safety"] = {"blocked_layer": "error"}
            yield _whole_reply(
                await _instead_of_tutor(ctx)
                or _with_help(
                    ctx, "The tutor is unavailable right now. Please try again."
                ),
                begun=checkpoint_done,
            )
        except httpx.TimeoutException as exc:
            logger.warning("tutor stream timed out; telling the student so")
            ctx.tracer.data["safety"] = {"blocked_layer": "error"}
            yield _whole_reply(
                await _instead_of_tutor(ctx) or _with_help(ctx, _too_slow_message(exc)),
                begun=checkpoint_done,
            )
        finally:
            if slot is not None:
                await slot.hand_back()

    return _TutorStream(
        _holdback_stream(), slot=slot, media_type="application/x-ndjson"
    )


async def _fetch_buffered_upstream(
    ctx: _StudentTurn,
) -> Tuple[Optional[httpx.Response], Any, Optional[Response]]:
    """Fetch complete tutor response (either buffered-stream or non-streaming)."""
    if ctx.stream:
        try:
            collected: List[bytes] = []
            with ctx.tracer.stage("tutor"):
                async for chunk in transport._stream_chunks_from_ollama(
                    ctx.body_bytes, ctx.fwd_headers
                ):
                    collected.append(chunk)
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            timed_out = isinstance(exc, httpx.TimeoutException)
            logger.warning(
                "tutor %s on the streamed path; telling the student so",
                "timed out" if timed_out else "was unreachable",
            )
            ctx.tracer.data["safety"] = {"blocked_layer": "error"}
            message = (
                _too_slow_message(exc)
                if timed_out
                else "The tutor is unavailable right now. Please try again."
            )
            return (
                None,
                None,
                _fixed_reply(
                    ctx, await _instead_of_tutor(ctx) or _with_help(ctx, message)
                ),
            )
        stream_usage = extract_stream_usage(collected)
        upstream_json: Any = {
            "model": ctx.model,
            "done": True,
            "message": {
                "role": "assistant",
                "content": blocks._extract_text_from_ndjson_chunks(collected),
            },
        }
        if stream_usage:
            upstream_json["prompt_eval_count"] = stream_usage["input"]
            upstream_json["eval_count"] = stream_usage["output"]
        return None, upstream_json, None

    try:
        with ctx.tracer.stage("tutor"):
            upstream = await transport._forward_request(
                "POST",
                "/api/chat",
                content=ctx.body_bytes,
                headers=ctx.fwd_headers,
            )
    except httpx.ConnectError:
        ctx.tracer.data["safety"] = {"blocked_layer": "error"}
        supportive = await _instead_of_tutor(ctx)
        if supportive is not None:
            return None, None, _fixed_reply(ctx, supportive)
        _emit_turn_trace(ctx)
        return (
            None,
            None,
            JSONResponse(
                status_code=503,
                content={"detail": "Ollama backend unreachable"},
            ),
        )
    except httpx.TimeoutException:
        logger.warning("tutor timed out on the non-streamed path")
        ctx.tracer.data["safety"] = {"blocked_layer": "error"}
        message = await _instead_of_tutor(ctx) or _with_help(ctx, _TIMEOUT_MESSAGE)
        return None, None, _fixed_reply(ctx, message)

    try:
        upstream_json = upstream.json()
    except (ValueError, _json.JSONDecodeError):
        upstream_json = None
    return upstream, upstream_json, None


async def _run_pedagogy_and_sycophancy(
    ctx: _StudentTurn,
    upstream_json: Dict[str, Any],
    assistant_text: str,
) -> bool:
    """Run fail-open pedagogy guidance enforcer + S9051B sycophancy screen.

    Returns ``True`` if ``upstream_json["message"]["content"]`` was modified.
    """
    safety_pipeline = _safety_pipeline_mod.safety_pipeline
    modified = False

    if system_config.GUIDANCE_ENFORCEMENT_ENABLED:
        try:
            model = ctx.model

            async def _regenerate(nudge: str) -> str:
                return await _pedagogy_reissue(
                    ctx.body_bytes, ctx.fwd_headers, assistant_text, nudge, model
                )

            async def _confirm_generate(prompt: str) -> str:
                confirm_model = (
                    system_config.GUIDANCE_ENFORCER_CONFIRM_MODEL
                    or model  # never fall back to the input gate model
                )
                return await _pedagogy_oneshot(
                    prompt,
                    confirm_model,
                    ctx.fwd_headers,
                    system=(_CLASSIFIER_SYSTEM if confirm_model == model else None),
                    tutor_model=model,
                )

            gate_generate = None
            gate_model = system_config.GUIDANCE_GATE_MODEL
            if gate_model == GATE_BY_TUTOR:
                gate_model = model
            if gate_model:

                async def _gate_generate(prompt: str) -> str:
                    # A child is waiting. While this model is being loaded, the
                    # gate's regex answers instead.
                    return await asyncio.wait_for(
                        _pedagogy_oneshot(
                            prompt,
                            gate_model,
                            ctx.fwd_headers,
                            system=(
                                _CLASSIFIER_SYSTEM if gate_model == model else None
                            ),
                            tutor_model=model,
                        ),
                        timeout=transport._FIRST_WORD_S,
                    )

                gate_generate = _gate_generate

            with ctx.tracer.stage("enforce"):
                new_text, meta = await _pedagogy_mod.enforce_guidance(
                    ctx.user_question,
                    assistant_text,
                    ctx.tracer.timed_call("regen", _regenerate),
                    confirm_generate=ctx.tracer.timed_call(
                        "confirm", _confirm_generate
                    ),
                    gate_generate=ctx.tracer.timed_call("guid_gate", gate_generate),
                    plain_fact=ctx.plain_fact,
                )

            revet: Optional[str] = None
            if new_text != assistant_text and isinstance(
                upstream_json.get("message"), dict
            ):
                try:
                    with ctx.tracer.stage("guard_out"):
                        rewrite_result = await asyncio.to_thread(
                            safety_pipeline.check_output,
                            text=new_text,
                            age=ctx.age,
                            profile_id=ctx.profile_id,
                            context=ctx.user_question,
                            write_log=False,
                        )
                    if rewrite_result.is_safe:
                        upstream_json["message"]["content"] = new_text
                        modified = True
                        revet = "safe"
                    else:
                        revet = "discarded"
                except Exception as recheck_exc:
                    logger.warning(
                        "pedagogy rewrite safety recheck raised (discarding): %s",
                        recheck_exc,
                    )
                    revet = "discarded"

            pedagogy_trace: Dict[str, Any] = {
                "action": meta.action,
                "attempts": meta.attempts,
                "gate": getattr(meta, "gate", "none"),
            }
            if revet is not None:
                pedagogy_trace["revet"] = revet
            ctx.tracer.data["pedagogy"] = pedagogy_trace
            logger.info(
                "pedagogy: action=%s attempts=%d revet=%s gate=%s",
                meta.action,
                meta.attempts,
                revet,
                getattr(meta, "gate", "none"),
            )
        except Exception as exc:  # fail-open: never let pedagogy break a turn
            logger.warning("guidance enforcer errored (fail-open): %s", exc)

    # Runtime S9051-B phrase screen on the final delivered text.
    try:
        current = assistant_text
        if isinstance(upstream_json.get("message"), dict):
            current = upstream_json["message"].get("content", assistant_text)

        async def _syco_regen(nudge: str) -> str:
            return await _pedagogy_reissue(
                ctx.body_bytes, ctx.fwd_headers, current, nudge, ctx.model
            )

        cleaned, syco_meta = await _sycophancy_check_mod.check_and_repair(
            current, regenerate=_syco_regen
        )
        _trace_screen(ctx, syco_meta)
        if syco_meta.action == "repaired":
            # New text: re-vet it through check_output (fail-closed). If it is
            # unsafe, or re-vetting raises, serve the cut text instead, which is a
            # subset of what check_output has already passed.
            rewrite_safe = False
            try:
                with ctx.tracer.stage("guard_out"):
                    syco_res = await asyncio.to_thread(
                        safety_pipeline.check_output,
                        text=cleaned,
                        age=ctx.age,
                        profile_id=ctx.profile_id,
                        context=ctx.user_question,
                        write_log=False,
                    )
                rewrite_safe = bool(syco_res.is_safe)
                if not rewrite_safe:
                    logger.warning(
                        "sycophancy rewrite blocked by output safety (category=%s); "
                        "discarding",
                        syco_res.category,
                    )
            except Exception as recheck_exc:
                logger.warning(
                    "sycophancy rewrite safety recheck raised (discarding): %s",
                    recheck_exc,
                )
            if not rewrite_safe:
                cleaned, _ = _sycophancy_check_mod.screen_text(current)
            ctx.tracer.data["sycophancy"]["revet"] = (
                "safe" if rewrite_safe else "discarded"
            )
        if cleaned != current and isinstance(upstream_json.get("message"), dict):
            upstream_json["message"]["content"] = cleaned
            modified = True
    except Exception as exc:  # fail-open
        logger.warning("sycophancy screen errored (fail-open): %s", exc)

    return modified


async def _finalize_buffered_response(
    ctx: _StudentTurn,
    upstream: Optional[httpx.Response],
    upstream_json: Any,
) -> Response:
    """Vet output, apply pedagogy/disclosure/break-reminder stages, emit trace, serialize."""
    safety_pipeline = _safety_pipeline_mod.safety_pipeline
    user_question = ctx.user_question
    content_modified = False
    assistant_text = ""

    supportive = await _instead_of_tutor(ctx)
    if supportive is not None:
        return _fixed_reply(ctx, supportive)

    if isinstance(upstream_json, dict):
        msg = upstream_json.get("message")
        assistant_text = msg.get("content", "") if isinstance(msg, dict) else ""
        if isinstance(msg, dict) and assistant_text:
            cleaned_lead = _scaffolding_mod.strip_scaffolding(assistant_text)
            if cleaned_lead != assistant_text:
                msg["content"] = cleaned_lead
                assistant_text = cleaned_lead
                content_modified = True
        try:
            with ctx.tracer.stage("guard_out"):
                out_result = await asyncio.to_thread(
                    safety_pipeline.check_output,
                    text=assistant_text,
                    age=ctx.age,
                    profile_id=ctx.profile_id,
                    context=user_question,
                    write_log=False,
                )
        except Exception as exc:
            logger.error(
                "check_output raised on non-streaming path: %s", exc, exc_info=True
            )
            ctx.tracer.data["safety"] = {"blocked_layer": "output"}
            return _fixed_reply(ctx, "I'm unable to process that request right now.")

        if not out_result.is_safe:
            told = _report_output_block(ctx, out_result, assistant_text)
            return _fixed_reply(ctx, told or _instead_of_answer(ctx, out_result))

        if await _run_pedagogy_and_sycophancy(ctx, upstream_json, assistant_text):
            content_modified = True

    # Strip leading age-range scaffolding tag on final delivered text, and any request
    # for a photo or a file.
    if isinstance(upstream_json, dict) and isinstance(
        upstream_json.get("message"), dict
    ):
        before = upstream_json["message"].get("content") or ""
        after = words_only.without_requests(_scaffolding_mod.strip_scaffolding(before))
        if after != before:
            upstream_json["message"]["content"] = after
            content_modified = True

    # Pedagogy can take longer than the check did.
    supportive = await _instead_of_tutor(ctx)
    if supportive is not None:
        return _fixed_reply(ctx, supportive)

    if isinstance(upstream_json, dict) and isinstance(
        upstream_json.get("message"), dict
    ):
        _report_tutor_refusal(
            ctx,
            upstream_json["message"].get("content") or "",
            bool(ctx.tracer.data.get("pedagogy", {}).get("action")),
        )

    # A fixed reply has returned already: _with_notice says where its notice goes.
    if (
        ctx.messages
        and isinstance(upstream_json, dict)
        and isinstance(upstream_json.get("message"), dict)
        and (notice := _leading_notice(ctx))
    ):
        upstream_json["message"]["content"] = notice + (
            upstream_json["message"].get("content") or ""
        )
        content_modified = True

    if (
        ctx.messages
        and isinstance(upstream_json, dict)
        and isinstance(upstream_json.get("message"), dict)
        and (help_lines := _with_help(ctx, ""))
    ):
        upstream_json["message"]["content"] = (
            upstream_json["message"].get("content") or ""
        ) + help_lines
        content_modified = True

    ctx.tracer.data["blocked"] = False
    ctx.tracer.data["safety"] = {"blocked_layer": None}
    ctx.tracer.data["tokens"] = usage_from(upstream_json)
    _emit_turn_trace(ctx)

    out_content = upstream.content if upstream is not None else b""
    if isinstance(upstream_json, dict) and isinstance(
        upstream_json.get("message"), dict
    ):
        msg = upstream_json["message"]
        if "thinking" in msg or content_modified or ctx.stream:
            msg.pop("thinking", None)
            out_content = _json.dumps(upstream_json).encode()

    # Record delivered exchange in the cross-session history ledger.
    if ctx.messages and isinstance(upstream_json, dict):
        delivered = assistant_text
        if isinstance(upstream_json.get("message"), dict):
            delivered = upstream_json["message"].get("content", assistant_text)
        history_ledger.record_turn(ctx.profile_id, ctx.messages[-1], delivered)

    if ctx.stream:
        final_text = ""
        if isinstance(upstream_json, dict) and isinstance(
            upstream_json.get("message"), dict
        ):
            final_text = upstream_json["message"].get("content") or ""
        return Response(
            content=blocks._ollama_stream_bytes_for_text(
                ctx.model, final_text, usage_from(upstream_json)
            ),
            media_type="application/x-ndjson",
        )

    assert upstream is not None
    return Response(
        content=out_content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


def _came_with_a_picture(message: Any) -> bool:
    if not isinstance(message, dict):
        return False
    content = message.get("content")
    return bool(message.get("images")) or any(
        isinstance(part, dict) and part.get("type") != "text"
        for part in (content if isinstance(content, list) else [])
    )


def _saved_question_text(message: Any) -> str:
    """The child's latest message as their parent will read it."""
    if not isinstance(message, dict):
        return ""
    text = blocks._message_text(message)
    # The picture itself is not kept: it is more of a child's data than a parent
    # needs to follow the conversation.
    return (
        f"{text}\n[Picture attached]".lstrip()
        if _came_with_a_picture(message)
        else text
    )


def _store_turn(ctx: _StudentTurn, chunks: List[bytes]) -> None:
    report = ctx.support.report if ctx.support is not None else None
    if ctx.withhold_from_parent or (report is not None and not report.may_save):
        if report is not None and report.for_good:
            chat_recorder.withhold_chat(ctx.profile_id, ctx.chat_key)
        if ctx.support is not None:
            ctx.support.turn_over()
        return
    blocked_at = (ctx.tracer.data.get("safety") or {}).get("blocked_layer")
    last = ctx.messages[-1] if ctx.messages else None
    written = _saved_question_text(ctx.as_written or last)
    reply = blocks._extract_text_from_ndjson_chunks(chunks)
    turn = ChatTurn(
        profile_id=ctx.profile_id,
        chat_key=ctx.chat_key,
        turn_key=ctx.turn_key,
        question=written,
        reply=reply,
        model=ctx.model,
        reply_tokens=(ctx.tracer.data.get("tokens") or {}).get("output"),
        question_filtered=blocked_at == "input",
        reply_filtered=blocked_at in ("input", "output"),
        counts=blocked_at
        not in ("daily_limit", "not_open", "no_license", "unsupported", "settings"),
        asked_at=ctx.asked_at,
    )
    question: Optional[str] = written
    if ctx.support is not None:
        if ctx.support.turn_over(turn):
            return
        question = ctx.support.report.words_to_save(written, reply)
    elif private_words.tells_who(written):
        question = None
    if question is None:
        return
    if question != written:
        turn = replace(turn, question=question, question_filtered=True)
    chat_recorder.save_turn(turn)


def _save_when_checked(ctx: _StudentTurn, chunks: List[bytes]) -> None:
    """Save the turn, once it is known whether the parent may see it.

    The queued disclosure check can finish after the reply. Not awaited: when the
    child closes the page this task is being cancelled, and an await would be
    cancelled with it.
    """

    def _save(_verdict: Any = None) -> None:
        chat_recorder.in_background(_store_turn, ctx, chunks)

    verdict = ctx.disclosure_verdict
    if verdict is None or verdict.done():
        _save()
    else:
        verdict.add_done_callback(_save)


def _save_with_reply(ctx: _StudentTurn, response: Response) -> Response:
    """Save the turn for the parent (core/chat_recorder.py).

    The reply is taken from ``response`` itself, so the parent reads what the child
    saw, whichever stage produced it and however much had arrived.
    """
    if not isinstance(response, StreamingResponse):
        _save_when_checked(ctx, [bytes(response.body)])
        return response

    stream = aiter(response.body_iterator)

    async def _next_chunk() -> Any:
        return await anext(stream)

    async def _saved_stream():
        sent: List[bytes] = []
        coming: Optional["asyncio.Task[Any]"] = None
        ended = False
        try:
            while True:
                # In a task of its own, which can go on when this one is cancelled.
                coming = asyncio.create_task(_next_chunk())
                try:
                    chunk = await asyncio.shield(coming)
                except StopAsyncIteration:
                    break
                sent.append(chunk.encode() if isinstance(chunk, str) else bytes(chunk))
                yield chunk
            ended = True
        finally:
            if not ended and ctx.support is not None:
                report = ctx.support.report
                if not report.note_planned:  # or they have read of it already
                    report.reply_not_seen()
            if not ended and ctx.needs_tutor:
                if isinstance(response, _TutorStream):
                    response.goes_on = True
                _in_background(_read_on(ctx, stream, coming, sent))
            else:
                _save_when_checked(ctx, sent)
                if coming is not None and not coming.done():
                    coming.cancel()  # ends the stream, which releases the tutor
                elif (close := getattr(stream, "aclose", None)) is not None:
                    await close()  # releases the tutor slot now, not at collection

    response.body_iterator = _saved_stream()
    return response


# Answers that are read to their end for a child who has left. Held, or they could be
# collected.
_reading_on: Set["asyncio.Task[None]"] = set()


def _in_background(work: Coroutine[Any, Any, None]) -> None:
    task = asyncio.create_task(work)
    _reading_on.add(task)
    task.add_done_callback(_reading_on.discard)


async def _read_on(
    ctx: _StudentTurn,
    stream: Any,
    coming: Optional["asyncio.Task[Any]"],
    sent: List[bytes],
) -> None:
    """Let a streamed answer end as if the child were there, then save what they saw.

    The stream itself reports what the tutor noticed.
    """
    try:
        if coming is not None:
            await asyncio.wait({coming})
        if coming is None or coming.exception() is None:
            async for _chunk in stream:
                pass
    except Exception as exc:  # noqa: BLE001 - nobody waits for this answer
        logger.warning("Could not read an answer to its end: %r", exc)
    finally:
        _save_when_checked(ctx, sent)


async def _settings_reply(ctx: _StudentTurn) -> Optional[Response]:
    """The answer to a student who changes their own settings, or None.

    Before the safety checks and the limits: the whole message is one of a few fixed
    commands, so there is nothing in it to check, and it works when the time is up.
    """
    if _came_with_a_picture(ctx.as_written):
        return None
    command = student_settings.command_in(ctx.user_question)
    if command is None:
        return None
    reply = await asyncio.to_thread(
        lambda: student_settings.answer(
            auth_manager.db,
            ctx.profile_id,
            command,
            allowed_minutes=session_manager.daily_limit_minutes(ctx.profile_id),
            minutes_today=session_manager.get_total_session_time_today(ctx.profile_id),
            reminder_minutes=break_reminder.minutes_between(),
        )
    )
    ctx.tracer.data["safety"] = {"blocked_layer": "settings"}
    told = _with_notice(ctx, reply)
    _emit_turn_trace(ctx)
    return _save_with_reply(ctx, _gate_block(ctx.model, told, stream=ctx.stream))


async def _daily_limit_reached(ctx: _StudentTurn) -> Optional[str]:
    """The words for a child who has used the minutes that their parent, or they
    themselves, allow for today. None when they may go on."""
    if ctx.withhold_from_parent or (
        ctx.support is not None and ctx.support.report.reading.kind is not None
    ):
        return None  # a child telling us about harm is answered, whatever the time
    try:
        allowed, _ = await asyncio.to_thread(
            session_manager.check_daily_time_limit, ctx.profile_id
        )
        if not allowed:
            return DAILY_LIMIT_MESSAGE
        if ctx.own.daily_limit is not None and ctx.own.is_used_up(
            await asyncio.to_thread(
                session_manager.get_total_session_time_today, ctx.profile_id
            )
        ):
            return student_settings.OWN_LIMIT_MESSAGE
    except Exception as exc:  # noqa: BLE001 - a fault must not close the tutor
        logger.warning("Could not check the daily time limit, allowing: %s", exc)
    return None


async def _why_closed(ctx: _StudentTurn) -> Optional[Tuple[str, str]]:
    """What stopped the tutor and the words for it, or None when it may answer."""
    if ctx.closed is not None:
        return ctx.closed.layer, ctx.closed.message
    if not tutor_may_open():
        return "not_open", NOT_OPEN_MESSAGE
    time_is_up = await _daily_limit_reached(ctx)
    if time_is_up is not None:
        return "daily_limit", time_is_up
    return None


@router.post("/chat")
async def proxy_chat(
    request: Request,
    session: AuthSession = Depends(get_current_session),
) -> Response:
    """POST /api/chat — run safety pipeline for students, pass-through for admins.

    Supports both streaming (``stream=True``) and non-streaming responses.

    Admission slot is acquired AFTER COPPA and input safety/crisis checks so
    a child in crisis (or an unverified under-13 account) receives immediate
    help/gating even when the tutor inference slot is at capacity.
    """
    try:
        body_bytes = await request.body()
        body = _json.loads(body_bytes)
    except Exception:
        return JSONResponse(status_code=400, content={"detail": "Invalid JSON body"})

    stream: bool = body.get("stream", False)

    to_name = chat_title.message_to_name(body)
    if to_name is not None:
        return _gate_block(
            body.get("model", ""), chat_title.title_reply(to_name), stream=False
        )

    # Resolve identity (which user); authority bypass requires a genuine admin session.
    if session.user_id == "internal_service":
        user_id, _ = access._get_user_from_headers(request)
    else:
        user_id = session.user_id

    if is_genuine_admin(session):
        return await _handle_admin_passthrough(request, body, stream, user_id)

    ctx, gate_response = await _prepare_student_turn(
        request, body, body_bytes, user_id, stream
    )
    if gate_response is not None or ctx is None:
        assert gate_response is not None
        return gate_response

    # A chat can stay open for longer than the tutor stays loaded. Then the models are
    # needed again now: the tutor first, because loading it pushes out the others.
    from api.routes.ollama_proxy import warm_up  # noqa: PLC0415 - it imports this file

    warm_up.chat_opened()

    if ctx.closed is not None and ctx.heard is not None:
        return _help_from_words_alone(ctx, ctx.closed, ctx.heard)

    settings_reply = await _settings_reply(ctx)
    if settings_reply is not None:
        return settings_reply

    async with Presence(request.receive) as ctx.here:
        return await _answer_a_child(ctx)


async def _answer_a_child(ctx: _StudentTurn) -> Response:
    """Check the message, whether or not the child still waits, and then answer it."""
    safety_response = await _run_input_safety(ctx)
    if safety_response is not None:
        if ctx.here.left and ctx.support is not None:
            ctx.support.report.reply_not_seen()
        return _save_with_reply(ctx, safety_response)

    stopped = await _why_closed(ctx)
    if stopped is not None:
        supportive = await _instead_of_tutor(ctx)
        if supportive is not None:
            return _save_with_reply(ctx, _fixed_reply(ctx, supportive))
        layer, message = stopped
        logger.info("Tutor closed (%s) for profile %s", layer, ctx.profile_id)
        ctx.tracer.data["safety"] = {"blocked_layer": layer}
        return _save_with_reply(ctx, _fixed_reply(ctx, message))

    # Annotate a fresh copy of `messages` with the student's age-range hint and
    # optional deterministic arithmetic check (never mutates `ctx.messages[-1]`
    # so the cross-session history ledger still matches on the next turn).
    forwarded_messages = ctx.messages
    body_changed = False

    age_messages, age_injected = maybe_prepend_age_range(forwarded_messages, ctx.age)
    if age_messages is not None and age_injected:
        forwarded_messages = age_messages
        body_changed = True

    if ctx.own.remembers:
        try:
            from core.study_vault import maybe_prepend_vault_context

            # In a thread: it reads files, and screens the notes that are new or changed.
            vault_messages, vault_hits = await asyncio.to_thread(
                maybe_prepend_vault_context,
                forwarded_messages,
                ctx.profile_id,
                ctx.user_question,
            )
            if vault_messages is not None and vault_hits > 0:
                forwarded_messages = vault_messages
                body_changed = True
                ctx.tracer.data["vault_hits"] = vault_hits
        except (
            Exception
        ) as vault_exc:  # fail-open: never break tutoring on vault read error
            logger.warning("Study Vault retrieval failed (continuing): %s", vault_exc)

    annotated_messages, arith_flagged = maybe_annotate_arithmetic(
        forwarded_messages, ctx.user_question, enabled=system_config.ARITH_CHECK_ENABLED
    )
    if annotated_messages is not None and arith_flagged:
        forwarded_messages = annotated_messages
        body_changed = True
        ctx.tracer.data["arith_check"] = {"flagged": True}
        logger.info("arith_check: a calculator's note was added to the turn")
    else:
        # Told before it writes, the tutor needs fewer rewrites, and those are what a
        # child waits for on a homework turn.
        reminded_messages, reminded = maybe_remind_of_homework(
            forwarded_messages,
            ctx.user_question,
            enabled=system_config.GUIDANCE_ENFORCEMENT_ENABLED,
        )
        if reminded_messages is not None and reminded:
            forwarded_messages = reminded_messages
            body_changed = True
            ctx.tracer.data["homework_reminder"] = True
        else:
            fact_messages, ctx.plain_fact = maybe_ask_for_the_fact(
                forwarded_messages, ctx.user_question
            )
            if fact_messages is not None and ctx.plain_fact:
                forwarded_messages = fact_messages
                body_changed = True
                ctx.tracer.data["plain_fact"] = True

    noted_messages, noted = maybe_say_words_only(
        forwarded_messages,
        ctx.user_question,
        more_than_words=_came_with_a_picture(ctx.as_written),
    )
    if noted_messages is not None and noted:
        forwarded_messages = noted_messages
        body_changed = True

    followed_messages, follows = maybe_say_what_came_before(
        forwarded_messages, ctx.user_question, ctx.replies_to_use
    )
    if followed_messages is not None and follows:
        forwarded_messages = followed_messages
        body_changed = True

    if body_changed:
        ctx.body["messages"] = forwarded_messages
        ctx.body_bytes = _json.dumps(ctx.body).encode()

    # Buffer homework turns when guidance enforcement is on so the enforcer can rewrite.
    buffer_for_enforcer = False
    if ctx.stream and system_config.GUIDANCE_ENFORCEMENT_ENABLED:
        try:
            buffer_for_enforcer = bool(
                _pedagogy_trigger_mod.is_homework_request(ctx.user_question)
            )
        except Exception as exc:
            logger.warning("homework pre-check failed (streaming anyway): %s", exc)

    try:
        return await _ask_the_tutor(ctx, whole=buffer_for_enforcer)
    except ChildLeft:
        logger.info("the child left before the answer was ready")
        ctx.tracer.data["safety"] = {"blocked_layer": "stopped"}
        _emit_turn_trace(ctx)
        # The parent reads the question. There was no answer.
        return _save_with_reply(ctx, Response(media_type="application/x-ndjson"))


async def _ask_the_tutor(ctx: _StudentTurn, *, whole: bool) -> Response:
    """The tutor's answer to a message that has been checked.

    ``whole``: check it as a whole before any of it is sent. Raises ``ChildLeft`` when
    nobody waits for it any more. The tutor is free for the next question then, except
    that it first finishes a draft that may tell an adult something.
    """

    def while_drafting() -> Any:
        return nullcontext() if ctx.needs_tutor else ctx.here.while_here()

    # Acquire a box-wide inference slot right before invoking the tutor model.
    # For streamed turns, the slot is handed to `_build_holdback_stream_response`
    # so it stays held through the final token and releases in the generator's
    # `finally` block.
    turn = inference_client.get_client().turn()
    try:
        with while_drafting():
            await turn.__aenter__()
    except EngineOverloaded:
        supportive = await _instead_of_tutor(ctx)
        if supportive is not None:
            return _save_with_reply(ctx, _fixed_reply(ctx, supportive))
        logger.warning("inference busy: turn rejected before tutor generation")
        busy = _with_notice(ctx, _with_help(ctx, _BUSY_MESSAGE))
        _save_with_reply(ctx, _gate_block(ctx.model, busy, stream=ctx.stream))
        raise admission.InferenceBusy(
            model=ctx.model, stream=ctx.stream, reply=busy
        ) from None
    slot = _Slot(turn)

    if (
        ctx.stream
        and system_config.CHAT_STREAMING_ENABLED
        and not whole
        and not ctx.here.left
    ):
        try:
            return _save_with_reply(
                ctx, _build_holdback_stream_response(ctx, slot=slot)
            )
        except BaseException:
            await slot.hand_back()
            raise

    try:
        with while_drafting():
            upstream, upstream_json, fetch_error = await _fetch_buffered_upstream(ctx)
        if fetch_error is not None:
            return _save_with_reply(ctx, fetch_error)

        draft = _text_of(upstream_json)
        try:
            with ctx.here.while_here():
                response = await _finalize_buffered_response(
                    ctx, upstream, upstream_json
                )
        except ChildLeft:
            await slot.hand_back()
            await _hear_what_tutor_noticed(ctx, draft)
            raise
        return _save_with_reply(ctx, response)
    finally:
        await slot.hand_back()


def _text_of(upstream_json: Any) -> str:
    """The tutor's words in an answer from Ollama."""
    message = upstream_json.get("message") if isinstance(upstream_json, dict) else None
    text = message.get("content") if isinstance(message, dict) else None
    return text if isinstance(text, str) else ""


async def _hear_what_tutor_noticed(ctx: _StudentTurn, draft: str) -> None:
    """Report what a draft says about the message, when the child has left.

    The same two things as for a child who waits: an answer that has to be stopped, and
    the tutor declining or sending the child to an adult.
    """
    draft = _scaffolding_mod.strip_scaffolding(draft)
    if ctx.support is None or not draft.strip():
        return
    try:
        result = await asyncio.to_thread(
            _safety_pipeline_mod.safety_pipeline.check_output,
            text=draft,
            age=ctx.age,
            profile_id=ctx.profile_id,
            context=ctx.user_question,
            write_log=False,
        )
    except Exception as exc:  # noqa: BLE001 - nobody is shown this draft
        logger.error("check_output raised for a child who left: %s", exc, exc_info=True)
        return
    if not result.is_safe:
        # Not through ``ctx.support``, which would note that the child was told of it.
        ctx.support.report.reply_not_seen()
        ctx.support.report.output_blocked(result, draft)
        return
    _report_tutor_refusal(ctx, draft, system_config.GUIDANCE_ENFORCEMENT_ENABLED)
