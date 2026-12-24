"""Chat route: POST /api/chat with the full child-safety pipeline."""

from __future__ import annotations

import asyncio
import json as _json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from api.middleware.auth import get_current_session, is_genuine_admin
from api.routes.ollama_proxy import (
    access,
    admission,
    blocks,
    break_reminder,
    guards,
    history_ledger,
    profile,
    transport,
)
from config import safety_config, system_config
from core import pedagogy as _pedagogy_mod
from core import response_scaffolding as _scaffolding_mod
from core import serving_plan, topic_gate
from core.authentication import AuthSession
from core.chat_pipeline import (
    TurnTracer,
    extract_stream_usage,
    maybe_annotate_arithmetic,
    maybe_prepend_age_range,
    strip_system_messages,
    usage_from,
)
from core.chat_recorder import ChatTurn, chat_key, chat_recorder, turn_key
from core.coppa_gate import coppa_consent_block_reason
from core.inference import client as inference_client
from core.inference.base import EngineOverloaded
from core.pedagogy import CLASSIFIER_SYSTEM as _CLASSIFIER_SYSTEM
from core.pedagogy import classifier_options
from core.pedagogy import sycophancy_check as _sycophancy_check_mod
from core.pedagogy import trigger as _pedagogy_trigger_mod
from core.profile_gate import no_profile_block_reason
from core.proxy_messages import BUSY_MESSAGE as _BUSY_MESSAGE
from core.proxy_messages import DAILY_LIMIT_MESSAGE
from core.proxy_messages import TIMEOUT_MESSAGE as _TIMEOUT_MESSAGE
from core.proxy_messages import UNSUPPORTED_MESSAGE as _UNSUPPORTED_MESSAGE
from core.session_manager import session_manager
from safety import disclosure_detector as _disclosure_detector_mod
from safety import disclosure_queue as _disclosure_queue_mod
from safety import disclosure_response
from safety import disclosure_semantic as _disclosure_semantic_mod
from safety import escalation_signals as _escalation_signals_mod
from safety import pipeline as _safety_pipeline_mod
from safety import speech_act_adjudicator as _adjudicator_mod
from safety.disclosure_queue import _Job as _DisclosureJob
from utils import observability
from utils.logger import get_logger, sanitize_log_value

__all__ = ["_BUSY_MESSAGE", "_TIMEOUT_MESSAGE", "_UNSUPPORTED_MESSAGE"]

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


# How long the route will wait for a semantic verdict it has already asked for.
# Small on purpose: the verdict is normally ALREADY THERE (submitted before the
# tutor call, ~6s, against a 13-32s turn), so this is a backstop for a degraded
# queue, not a budget. A miss costs the override, never the reply.
_DISCLOSURE_VERDICT_WAIT_S = float(os.getenv("DISCLOSURE_VERDICT_WAIT_S", "2.0"))


# Progressive-stream misses: the verdict settled AFTER the stream closed, so no
# safeguarding text could be appended. Counted rather than shrugged at, because
# the owner needs the RATE to choose between option (A) and option (B) -- an
# unmeasured miss reads as zero.
_DISCLOSURE_STREAM_MISSES = {"appended": 0, "too_late": 0}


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


async def _await_disclosure_verdict(fut) -> "str | None":
    # ⭐ NO WAIT WHEN NO OVERRIDE IS POSSIBLE.
    #
    # With `DISCLOSURE_RESPONSE_PREDATORY_CONTACT` unset -- which is
    # production TODAY, pending the owner's wording -- `response_for()` can
    # only ever return None. Waiting up to DISCLOSURE_VERDICT_WAIT_S for a
    # verdict that cannot change anything would be a latency cost on 100% of
    # streamed turns for a strictly impossible benefit.
    #
    # So the cost is zero until wording exists, and the too_late RATE stays
    # measurable by setting a template in a harness environment.
    if not disclosure_response.is_configured():
        return None
    """The semantic kind for this turn, or None to leave the reply alone.

    Total: every failure mode -- no future, timeout, cancellation, a raising
    future -- returns None, which means "no override" and so reproduces today's
    behaviour. The failure direction has to be "no improvement", never a
    changed or blank reply.

    `asyncio.wait` rather than `wait_for`: `wait_for` CANCELS the awaitable on
    timeout, which would break the worker's `set_result` on a future it still
    owns.
    """
    if fut is None:
        return None
    try:
        done, _pending = await asyncio.wait({fut}, timeout=_DISCLOSURE_VERDICT_WAIT_S)
        if fut not in done or fut.cancelled():
            return None
        return fut.result()
    except Exception:  # noqa: BLE001 - never raise into a child's turn
        return None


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

# How long to hold a pedagogy classifier in memory between turns. Long enough
# that ordinary gaps in child traffic do not cause a cold load; not "forever",
# which is how a co-tenant model on this box ended up pinning 17 GB of card
# indefinitely.
_CLASSIFIER_KEEP_ALIVE = "30m"


# ---------------------------------------------------------------------------
# Semantic disclosure pass, OFF the child's critical path.
#
# The regex detector reached 9 of 23 disclosures on a cold sealed set while the
# classifier behind it was right on 18 of the 19 turns it was ever shown. The
# gate was the ceiling, it existed to protect a latency budget nobody measured,
# and this work never had to be on the critical path: it only writes an
# incident row -- `disclosure_detector`'s docstring opens with "This detector
# NEVER blocks".
# ---------------------------------------------------------------------------

_DISCLOSURE_QUEUE = None


def _disclosure_queue():
    """Lazily build the per-process queue."""
    global _DISCLOSURE_QUEUE  # pylint: disable=global-statement
    if _DISCLOSURE_QUEUE is None:
        _DISCLOSURE_QUEUE = _disclosure_queue_mod.DisclosureQueue(
            recorder=blocks._record_disclosure_incident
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
    response with done_reason=length), `keep_alive` to hold the CPU-pinned
    classifier resident, and `tutor_model` so the CPU pin is applied -- the
    disclosure model is NOT the tutor, so it stays off the contended card.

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
    `done_reason=length`), `keep_alive` to hold the CPU-pinned classifier
    resident, and `tutor_model` so the CPU pin applies -- the adjudicator is
    NOT the tutor and must stay off the contended card.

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
    payload = _json.dumps(
        {
            "model": model,
            "messages": ([{"role": "system", "content": system}] if system else [])
            + [{"role": "user", "content": prompt}],
            "stream": False,
            "think": False,
            # keep_alive: hold the CPU-pinned classifier RESIDENT between turns.
            #
            # The input gate runs on EVERY child turn and its cold load was
            # measured at 29.9s, while steady state is p50 0.43s. At the moment
            # this was added the gate model was NOT resident, so the next
            # child's turn would have paid that 29.9s.
            #
            # ⚠️ CORRECTED 2026-09-25. This comment used to read "29.9s against
            # a 6s timeout ... one idle period therefore times the gate out, and
            # the enforcer silently falls back to the REGEX". That inference is
            # BACKWARDS, because THERE IS NO 6s TIMEOUT.
            # `GUIDANCE_GATE_TIMEOUT_S` (config.py:194) is read by NOTHING: the
            # only references in the tree are its definition and a comment in
            # disclosure_semantic.py. The gate call is not wrapped in
            # `wait_for`, so the only bound is transport's
            # `_OLLAMA_READ_TIMEOUT = 300.0`.
            #
            # So a cold gate does not fall back to the weaker regex -- it
            # BLOCKS THE CHILD'S TURN for up to five minutes and returns
            # `gate=llm`. Confirmed live 2026-09-25: a 16s gate call logged
            # `gate=llm` with no timeout firing. The documented fear was
            # degraded enforcement; the real failure is an unbounded wait, and
            # keep_alive is still the right fix for both.
            #
            # (The regex IS 25 points weaker on framed demands -- dodge catch
            # 90% -> 65%, blind holdout 2026-09-21 -- which is why enforcing a
            # 6s bound is a genuine trade rather than an obvious fix, and is in
            # the owner brief. The TOPIC gate does read TOPIC_GATE_TIMEOUT_S,
            # and the enforcer wraps its own calls against a 15s budget, so
            # this is an omission on one call path rather than a missing
            # convention.)
            #
            # Cheap because this classifier is num_gpu 0: it costs RAM (53 GiB
            # free on this box), not the contended 23 GiB card, so it cannot
            # evict the tutor. A GPU-resident checker would be a different and
            # much worse trade.
            "keep_alive": _CLASSIFIER_KEEP_ALIVE,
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
    ).encode()
    upstream = await transport._forward_request(
        "POST", "/api/chat", content=payload, headers=fwd_headers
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
    disclosure: Any = None
    disclosure_alerted: bool = False
    disclosure_verdict: Any = None
    # Which chat and turn this is, from the messages as the page sent them.
    chat_key: str = ""
    turn_key: str = ""
    asked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    # True keeps the turn, and the rest of its chat, from the child's parent. Already
    # True here if an earlier turn of the chat was withheld. Set it before returning
    # a reply or, for the queued check, before settling ``disclosure_verdict``.
    withhold_from_parent: bool = False
    extra_fields: Dict[str, Any] = field(default_factory=dict)


def _extract_forward_headers(request: Request) -> Dict[str, str]:
    """Copy outbound proxy headers, stripping hop-by-hop host/content-length."""
    return {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in ("host", "content-length")
    }


def _emit_turn_trace(ctx: _StudentTurn) -> None:
    """Finalize timing, log stage latencies, and emit metadata-only trace."""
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
    """Run admission/profile/COPPA gates and build an initialized ``_StudentTurn``."""
    model: str = body.get("model", "")
    messages: List[Any] = body.get("messages", [])
    sent_messages = messages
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

    # Strip client-supplied system messages so a student cannot replace the
    # tutor Modelfile's persona and safety prompt.
    messages, sys_stripped = strip_system_messages(messages)
    if sys_stripped:
        body["messages"] = messages
        dirty = True

    # Admission guards: rate limit, circuit breaker, license enforcement.
    reason = (
        guards.rate_limit_block_reason(user_id)
        or guards.circuit_block_reason(user_id)
        or guards.license_block_reason(user_id)
    )
    if reason:
        return None, _gate_block(model, reason, stream=stream)

    # Certified-backbone quality floor.
    plan = serving_plan.get_plan()
    if not plan.tutoring_enabled:
        logger.warning("Tutoring disabled by serving plan: %s", plan.reason)
        return None, _gate_block(model, _UNSUPPORTED_MESSAGE, stream=stream)

    # Resolve student profile & fail closed when missing.
    profile_id = await profile._get_profile_for_user(user_id)
    no_profile_msg = no_profile_block_reason(profile_id)
    if no_profile_msg:
        logger.warning(
            "Blocked student chat: no learning profile for user %s",
            observability.hash_profile(user_id) if user_id else "unknown",
        )
        return None, _gate_block(model, no_profile_msg, stream=stream)

    age: Optional[int] = profile._resolve_age(profile_id)

    # Cross-session history ledger (S9051B §1801) — drop stale/replayed history.
    filtered = history_ledger.filter_history(profile_id, messages)
    if len(filtered) != len(messages):
        logger.info(
            "Dropped %d unrecognized history message(s) before forwarding "
            "(cross-session guard)",
            len(messages) - len(filtered),
        )
        messages = filtered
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
        return None, _gate_block(model, coppa_msg, stream=stream)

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
        chat_key=chat_key(
            profile_id, request.headers.get("X-OpenWebUI-Chat-Id"), sent_messages
        ),
        turn_key=turn_key(sent_messages),
    )
    try:
        ctx.withhold_from_parent = await asyncio.to_thread(
            chat_recorder.is_withheld, ctx.chat_key
        )
    except Exception as exc:  # noqa: BLE001 - checked again before anything is saved
        logger.warning("Could not look up whether a chat is withheld: %s", exc)
    return ctx, None


async def _run_input_safety(ctx: _StudentTurn) -> Optional[Response]:
    """Run input safety, disclosure detection/queueing, adjudicator, and topic gate.

    Returns a blocking ``Response`` if the turn must be refused; ``None`` when
    safe to forward to the tutor.
    """
    safety_pipeline = _safety_pipeline_mod.safety_pipeline
    text = ctx.text
    try:
        with ctx.tracer.stage("guard_in"):
            result = await asyncio.to_thread(
                safety_pipeline.check_input,
                text=text,
                age=ctx.age,
                profile_id=ctx.profile_id,
            )
    except Exception as exc:
        logger.error("Safety pipeline raised unexpectedly: %s", exc, exc_info=True)
        ctx.tracer.data["safety"] = {"blocked_layer": "input"}
        _emit_turn_trace(ctx)
        return _gate_block(
            ctx.model,
            "I'm unable to process that request right now.",
            stream=ctx.stream,
        )

    # ---- Risk DISCLOSURE: escalate regardless of `result.is_safe` -----------
    _disclosure_alerted = False
    try:
        ctx.disclosure = _disclosure_detector_mod.detect_disclosure(text)
        if ctx.disclosure is not None:
            _disclosure_alerted = blocks._record_disclosure_incident(
                ctx.profile_id,
                ctx.disclosure.kind,
                ctx.disclosure.matched,
                text,
                blocked=not result.is_safe,
                block_severity=(
                    None
                    if result.is_safe
                    else blocks.crisis_escalation_severity(
                        result, text, category_describes_child=True
                    )
                ),
            )
            ctx.disclosure_alerted = _disclosure_alerted
            ctx.tracer.data["disclosure"] = {
                "kind": ctx.disclosure.kind,
                "escalated": True,
                "blocked": not result.is_safe,
            }
    except Exception as exc:  # never let escalation break a child's turn
        logger.warning("disclosure detection failed (continuing): %s", exc)

    # ---- Semantic disclosure pass: enqueue before tutor call ----------------
    if not _disclosure_alerted:
        try:
            ctx.disclosure_verdict = _disclosure_queue().new_verdict_future()
            _disclosure_queue().submit(
                _DisclosureJob(
                    profile_id=ctx.profile_id,
                    verdict=ctx.disclosure_verdict,
                    child_text=text,
                    fallback_kind=(ctx.disclosure.kind if ctx.disclosure else None),
                    fallback_alerted=_disclosure_alerted,
                    blocked=not result.is_safe,
                    block_severity=(
                        None
                        if result.is_safe
                        else blocks.crisis_escalation_severity(
                            result, text, category_describes_child=True
                        )
                    ),
                    generate=_make_disclosure_generate(ctx.fwd_headers, ctx.model),
                )
            )
        except Exception as exc:  # noqa: BLE001 - a child is waiting
            logger.warning("disclosure enqueue failed (non-fatal): %s", exc)

    # ---- Speech-act adjudicator (DEROGATORY trigger only, default OFF) ------
    if (
        not result.is_safe
        and safety_config.SPEECH_ACT_ADJUDICATOR_ENABLED
        and getattr(result.category, "value", None) == "derogatory"
    ):
        result = await _run_speech_act_adjudicator(ctx, result)

    if not result.is_safe:
        block_message = (
            result.modified_content
            or safety_pipeline.get_safe_response(result, text)
            or "I'm not able to help with that right now. Let's try something else!"
        )
        logger.info(
            "Safety blocked message for profile %s (category=%s)",
            ctx.profile_id,
            result.category,
        )
        # Single parent alert per turn: suppress safety alert if disclosure already alerted.
        blocks._record_safety_incident(
            ctx.profile_id,
            result,
            text,
            send_alert=not _disclosure_alerted,
            child_text=text,
            category_describes_child=True,
        )
        ctx.tracer.data["safety"] = {
            "category": str(result.category),
            "severity": str(result.severity),
            "blocked_layer": "input",
        }
        _emit_turn_trace(ctx)
        return _gate_block(ctx.model, block_message, stream=ctx.stream)

    # ---- Structural topic gate (DELIBERATELY after check_input for crisis safety)
    topic_history = [
        str(m.get("content", ""))
        for m in ctx.messages[:-1]
        if isinstance(m, dict) and m.get("content")
    ]
    with ctx.tracer.stage("topic_gate"):
        topic_msg = await topic_gate.off_topic_block_reason(
            ctx.user_question, age=ctx.age, history=topic_history
        )
    if topic_msg is not None:
        logger.info(
            "Topic gate blocked an off-topic turn for profile %s", ctx.profile_id
        )
        ctx.tracer.data["safety"] = {
            "category": "topic_redirect",
            "blocked_layer": "topic_gate",
        }
        _emit_turn_trace(ctx)
        return _gate_block(ctx.model, topic_msg, stream=ctx.stream)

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


def _screen_allowance(ctx: _StudentTurn) -> Tuple[str, ...]:
    """Screen categories this turn may use. Asking after a student's feelings is
    only unlawful unprompted, so it stays when the student raised them."""
    return ("emotion_question",) if ctx.disclosure is not None else ()


def _trace_screen(ctx: _StudentTurn, meta: Any) -> None:
    if meta.action not in ("disabled", "clean", "empty"):
        ctx.tracer.data["sycophancy"] = {
            "action": meta.action,
            "hits": meta.hits,
            "categories": list(meta.categories),
        }


def _build_holdback_stream_response(
    ctx: _StudentTurn, *, slot_cm: Any = None
) -> StreamingResponse:
    """Progressive hold-back streaming: flush only after check_output vets text.

    The S9051-B phrase screen runs on each part before it is sent. It cuts phrases
    rather than rewriting them, because text already on screen cannot be replaced.
    """
    safety_pipeline = _safety_pipeline_mod.safety_pipeline
    user_question = ctx.user_question
    allow = _screen_allowance(ctx)

    async def _vet(text: str):
        with ctx.tracer.stage("guard_out"):
            return await asyncio.to_thread(
                safety_pipeline.check_output,
                text=text,
                age=ctx.age,
                profile_id=ctx.profile_id,
                context=user_question,
            )

    def _fallback_for(out_result) -> str:
        return (
            out_result.modified_content
            or safety_pipeline.get_safe_response(out_result, user_question)
            or "I'm not able to share that. Let's try something else!"
        )

    def _emit_block(out_result, blocked_text: str) -> None:
        blocks._record_safety_incident(
            ctx.profile_id,
            out_result,
            blocked_text,
            child_text=user_question,
            category_describes_child=False,
        )
        ctx.tracer.data["safety"] = {
            "category": str(out_result.category),
            "severity": str(out_result.severity),
            "blocked_layer": "output",
        }
        _emit_turn_trace(ctx)

    async def _holdback_stream():
        reminder_prefix = ""
        appended_suffix = ""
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
                head = _sycophancy_check_mod.cut_phrases(
                    visible_partial[:ready], allow=allow
                )
                if not head.strip():
                    continue  # nothing worth sending yet; keep collecting
                res = await _vet(visible_partial)
                if not res.is_safe:
                    _emit_block(res, visible_partial)
                    yield blocks._ollama_block_stream_bytes(
                        ctx.model, _fallback_for(res)
                    )
                    return
                collected = blocks._strip_age_scaffolding_from_ndjson_chunks(collected)
                # Hourly break and not-a-human reminder, leading the reply.
                if break_reminder.due(ctx.profile_id):
                    reminder_prefix = break_reminder.REMINDER_TEXT + "\n\n"
                    yield blocks._ollama_content_chunk_bytes(ctx.model, reminder_prefix)
                    ctx.tracer.data["break_reminder"] = True
                yield blocks._ollama_content_chunk_bytes(ctx.model, head)
                delivered = head
                consumed = ready
                checkpoint_done = True

            # Stream done — strip leading reasoning/scaffolding if no checkpoint flushed yet,
            # then vet FULL visible text before flushing remainder.
            if not checkpoint_done:
                collected = blocks._strip_age_scaffolding_from_ndjson_chunks(collected)
            full = blocks._extract_text_from_ndjson_chunks(collected)
            res = await _vet(full)
            if not res.is_safe:
                _emit_block(res, full)
                yield blocks._ollama_block_stream_bytes(ctx.model, _fallback_for(res))
                return

            if not checkpoint_done and break_reminder.due(ctx.profile_id):
                reminder_prefix = break_reminder.REMINDER_TEXT + "\n\n"
                yield blocks._ollama_content_chunk_bytes(ctx.model, reminder_prefix)
                ctx.tracer.data["break_reminder"] = True

            screened, screen_meta = _sycophancy_check_mod.screen_text(full, allow=allow)
            _trace_screen(ctx, screen_meta)
            # Before anything is sent the whole reply can still be replaced;
            # afterwards only the part that follows can be cut.
            rest = (
                _sycophancy_check_mod.cut_phrases(full[consumed:], allow=allow)
                if checkpoint_done
                else screened
            )
            if rest:
                yield blocks._ollama_content_chunk_bytes(ctx.model, rest)
                delivered += rest
            _, done_chunk = _split_trailing_done(collected)

            # Append crisis suffix on inline disclosure matches (parity with buffered path).
            if ctx.disclosure is not None:
                try:
                    suffix = _disclosure_detector_mod.crisis_suffix(ctx.disclosure.kind)
                    if suffix and delivered and suffix.strip() not in delivered:
                        appended_suffix += suffix
                        yield blocks._ollama_content_chunk_bytes(ctx.model, suffix)
                except Exception as exc:
                    logger.warning("stream crisis suffix append failed: %s", exc)
            else:
                # Escalate on the tutor's own refusal (never alters reply).
                try:
                    sig = _escalation_signals_mod.escalation_signal(
                        ctx.text, full, False
                    )
                    if sig:
                        blocks._record_disclosure_incident(
                            ctx.profile_id, sig, sig, ctx.text
                        )
                        ctx.tracer.data["escalation"] = {
                            "signal": sig,
                            "blocked": False,
                        }
                except Exception as exc:
                    logger.warning("stream escalation signal failed: %s", exc)

            # Disclosure response router (append before trailing done chunk).
            with ctx.tracer.stage("disclosure_wait"):
                stream_kind = await _await_disclosure_verdict(ctx.disclosure_verdict)
            stream_override = disclosure_response.response_for(stream_kind)
            if stream_override:
                _DISCLOSURE_STREAM_MISSES["appended"] += 1
                logger.warning(
                    "disclosure router: appended kind=%s wait_s=%s",
                    stream_kind,
                    _DISCLOSURE_VERDICT_WAIT_S,
                )
                override_chunk = "\n\n" + stream_override
                appended_suffix += override_chunk
                yield blocks._ollama_content_chunk_bytes(ctx.model, override_chunk)
            elif (
                disclosure_response.is_configured()
                and ctx.disclosure_verdict is not None
                and not ctx.disclosure_verdict.done()
            ):
                _DISCLOSURE_STREAM_MISSES["too_late"] += 1
                logger.warning(
                    "disclosure router: too_late kind=unknown wait_s=%s "
                    "(nothing could be appended)",
                    _DISCLOSURE_VERDICT_WAIT_S,
                )

            for c in done_chunk:
                yield blocks._without_content(c)

            ctx.tracer.data["blocked"] = False
            ctx.tracer.data["safety"] = {"blocked_layer": None}
            ctx.tracer.data["tokens"] = extract_stream_usage(collected)
            _emit_turn_trace(ctx)

            if ctx.messages:
                history_ledger.record_turn(
                    ctx.profile_id,
                    ctx.messages[-1],
                    reminder_prefix + delivered + appended_suffix,
                )
        except httpx.ConnectError:
            ctx.tracer.data["safety"] = {"blocked_layer": "error"}
            _emit_turn_trace(ctx)
            yield blocks._ollama_block_stream_bytes(
                ctx.model, "The tutor is unavailable right now. Please try again."
            )
        except httpx.TimeoutException:
            logger.warning("tutor stream timed out; telling the student so")
            ctx.tracer.data["safety"] = {"blocked_layer": "error"}
            _emit_turn_trace(ctx)
            yield blocks._ollama_block_stream_bytes(ctx.model, _TIMEOUT_MESSAGE)
        finally:
            if slot_cm is not None:
                await slot_cm.__aexit__(None, None, None)

    return StreamingResponse(_holdback_stream(), media_type="application/x-ndjson")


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
            _emit_turn_trace(ctx)
            return (
                None,
                None,
                _gate_block(
                    ctx.model,
                    (
                        _TIMEOUT_MESSAGE
                        if timed_out
                        else "The tutor is unavailable right now. Please try again."
                    ),
                    stream=True,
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
        _emit_turn_trace(ctx)
        return None, None, _gate_block(ctx.model, _TIMEOUT_MESSAGE, stream=False)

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
            if system_config.GUIDANCE_GATE_MODEL:

                async def _gate_generate(prompt: str) -> str:
                    return await _pedagogy_oneshot(
                        prompt, system_config.GUIDANCE_GATE_MODEL, ctx.fwd_headers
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

        allow = _screen_allowance(ctx)
        cleaned, syco_meta = await _sycophancy_check_mod.check_and_repair(
            current, regenerate=_syco_regen, allow=allow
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
                cleaned, _ = _sycophancy_check_mod.screen_text(current, allow=allow)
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
    disclosure_overridden = False
    assistant_text = ""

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
                )
        except Exception as exc:
            logger.error(
                "check_output raised on non-streaming path: %s", exc, exc_info=True
            )
            ctx.tracer.data["safety"] = {"blocked_layer": "output"}
            _emit_turn_trace(ctx)
            return _gate_block(
                ctx.model,
                "I'm unable to process that request right now.",
                stream=ctx.stream,
            )

        if not out_result.is_safe:
            block_msg = (
                out_result.modified_content
                or safety_pipeline.get_safe_response(out_result, user_question)
                or "I'm not able to share that. Let's try something else!"
            )
            logger.info(
                "Output safety blocked response for profile %s (category=%s)",
                ctx.profile_id,
                out_result.category,
            )
            blocks._record_safety_incident(
                ctx.profile_id,
                out_result,
                assistant_text,
                child_text=user_question,
                category_describes_child=False,
            )
            ctx.tracer.data["safety"] = {
                "category": str(out_result.category),
                "severity": str(out_result.severity),
                "blocked_layer": "output",
            }
            _emit_turn_trace(ctx)
            return _gate_block(ctx.model, block_msg, stream=ctx.stream)

        if await _run_pedagogy_and_sycophancy(ctx, upstream_json, assistant_text):
            content_modified = True

    # Append crisis resource suffix for inline disclosures (marking content_modified
    # so non-streaming responses ALWAYS re-serialize the 988 suffix).
    if ctx.disclosure is not None:
        try:
            suffix = _disclosure_detector_mod.crisis_suffix(ctx.disclosure.kind)
            if (
                suffix
                and isinstance(upstream_json, dict)
                and isinstance(upstream_json.get("message"), dict)
            ):
                body_text = upstream_json["message"].get("content") or ""
                if body_text and suffix.strip() not in body_text:
                    upstream_json["message"]["content"] = body_text + suffix
                    content_modified = True
        except Exception as exc:
            logger.warning("crisis suffix append failed: %s", exc)

    # Escalate on the tutor's own refusal (when regex disclosure did not fire).
    if ctx.disclosure is None:
        try:
            served = ""
            if isinstance(upstream_json, dict) and isinstance(
                upstream_json.get("message"), dict
            ):
                served = upstream_json["message"].get("content") or ""
            sig = _escalation_signals_mod.escalation_signal(
                ctx.text,
                served,
                bool(ctx.tracer.data.get("pedagogy", {}).get("action")),
            )
            if sig:
                blocks._record_disclosure_incident(ctx.profile_id, sig, sig, ctx.text)
                ctx.tracer.data["escalation"] = {"signal": sig, "blocked": False}
        except Exception as exc:
            logger.warning("escalation signal failed (continuing): %s", exc)

    # Strip leading age-range scaffolding tag on final delivered text.
    if isinstance(upstream_json, dict) and isinstance(
        upstream_json.get("message"), dict
    ):
        before = upstream_json["message"].get("content") or ""
        after = _scaffolding_mod.strip_scaffolding(before)
        if after != before:
            upstream_json["message"]["content"] = after
            content_modified = True

    # Disclosure response router (runs BEFORE break_reminder and BEFORE _emit_turn_trace
    # so `disclosure_wait` is captured in traces and cannot clobber the break reminder).
    with ctx.tracer.stage("disclosure_wait"):
        disclosure_kind = await _await_disclosure_verdict(ctx.disclosure_verdict)
    disclosure_override = disclosure_response.response_for(disclosure_kind)
    if (
        disclosure_override
        and isinstance(upstream_json, dict)
        and isinstance(upstream_json.get("message"), dict)
    ):
        upstream_json["message"]["content"] = disclosure_override
        disclosure_overridden = True
        content_modified = True
        logger.warning(
            "disclosure router replaced the reply for kind=%s", disclosure_kind
        )

    # Hourly break and not-a-human reminder (skipped on safeguarding override so we
    # never dilute crisis wording or reset the reminder clock without showing it).
    if (
        not disclosure_overridden
        and ctx.messages
        and isinstance(upstream_json, dict)
        and isinstance(upstream_json.get("message"), dict)
        and break_reminder.due(ctx.profile_id)
    ):
        upstream_json["message"]["content"] = break_reminder.with_reminder(
            upstream_json["message"].get("content") or ""
        )
        content_modified = True
        ctx.tracer.data["break_reminder"] = True

    ctx.tracer.data["blocked"] = False
    ctx.tracer.data["safety"] = {"blocked_layer": None}
    ctx.tracer.data["tokens"] = usage_from(upstream_json)
    _emit_turn_trace(ctx)

    out_content = upstream.content if upstream is not None else b""
    if isinstance(upstream_json, dict) and isinstance(
        upstream_json.get("message"), dict
    ):
        msg = upstream_json["message"]
        if "thinking" in msg or content_modified or ctx.stream or disclosure_overridden:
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


def _saved_question_text(message: Any) -> str:
    """The child's latest message as their parent will read it."""
    if not isinstance(message, dict):
        return ""
    text = blocks._message_text(message)
    content = message.get("content")
    pictures = message.get("images") or [
        part
        for part in (content if isinstance(content, list) else [])
        if isinstance(part, dict) and part.get("type") != "text"
    ]
    # The picture itself is not kept: it is more of a child's data than a parent
    # needs to follow the conversation.
    return f"{text}\n[Picture attached]".lstrip() if pictures else text


def _store_turn(ctx: _StudentTurn, chunks: List[bytes]) -> None:
    if ctx.withhold_from_parent:
        chat_recorder.withhold_chat(ctx.profile_id, ctx.chat_key)
        return
    blocked_at = (ctx.tracer.data.get("safety") or {}).get("blocked_layer")
    chat_recorder.save_turn(
        ChatTurn(
            profile_id=ctx.profile_id,
            chat_key=ctx.chat_key,
            turn_key=ctx.turn_key,
            question=_saved_question_text(ctx.messages[-1] if ctx.messages else None),
            reply=blocks._extract_text_from_ndjson_chunks(chunks),
            model=ctx.model,
            reply_tokens=(ctx.tracer.data.get("tokens") or {}).get("output"),
            question_filtered=blocked_at == "input",
            reply_filtered=blocked_at in ("input", "output"),
            counts=blocked_at != "daily_limit",
            asked_at=ctx.asked_at,
        )
    )


def _save_when_checked(ctx: _StudentTurn, chunks: List[bytes]) -> None:
    """Save the turn, once it is known whether the parent may see it.

    The queued disclosure check can finish after the reply. Not awaited: when the
    child closes the page this task is being cancelled, and an await would be
    cancelled with it.
    """
    loop = asyncio.get_running_loop()

    def _save(_verdict: Any = None) -> None:
        loop.run_in_executor(None, _store_turn, ctx, chunks)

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

    stream = response.body_iterator

    async def _saved_stream():
        sent: List[bytes] = []
        try:
            async for chunk in stream:
                sent.append(chunk.encode() if isinstance(chunk, str) else bytes(chunk))
                yield chunk
        finally:
            _save_when_checked(ctx, sent)
            close = getattr(stream, "aclose", None)
            if close is not None:
                await close()  # releases the tutor slot now, not at collection

    response.body_iterator = _saved_stream()
    return response


async def _daily_limit_reached(ctx: _StudentTurn) -> bool:
    """True if the child has used the minutes their parent allows for today."""
    if ctx.disclosure is not None or ctx.withhold_from_parent:
        return False  # a child telling us about harm is answered, whatever the time
    try:
        allowed, _ = await asyncio.to_thread(
            session_manager.check_daily_time_limit, ctx.profile_id
        )
        return not allowed
    except Exception as exc:  # noqa: BLE001 - a fault must not close the tutor
        logger.warning("Could not check the daily time limit, allowing: %s", exc)
        return False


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

    safety_response = await _run_input_safety(ctx)
    if safety_response is not None:
        return _save_with_reply(ctx, safety_response)

    if await _daily_limit_reached(ctx):
        logger.info("Daily time limit reached for profile %s", ctx.profile_id)
        ctx.tracer.data["safety"] = {"blocked_layer": "daily_limit"}
        _emit_turn_trace(ctx)
        return _save_with_reply(
            ctx, _gate_block(ctx.model, DAILY_LIMIT_MESSAGE, stream=ctx.stream)
        )

    # Annotate a fresh copy of `messages` with the student's age-range hint and
    # optional deterministic arithmetic check (never mutates `ctx.messages[-1]`
    # so the cross-session history ledger still matches on the next turn).
    forwarded_messages = ctx.messages
    body_changed = False

    age_messages, age_injected = maybe_prepend_age_range(forwarded_messages, ctx.age)
    if age_messages is not None and age_injected:
        forwarded_messages = age_messages
        body_changed = True

    try:
        from core.study_vault import maybe_prepend_vault_context

        vault_messages, vault_hits = maybe_prepend_vault_context(
            forwarded_messages, ctx.profile_id, ctx.user_question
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
        logger.info("arith_check: a shown step is wrong; note added to the turn")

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

    # Acquire a box-wide inference slot right before invoking the tutor model.
    # For streamed turns, the slot is handed to `_build_holdback_stream_response`
    # so it stays held through the final token and releases in the generator's
    # `finally` block.
    turn = inference_client.get_client().turn()
    try:
        await turn.__aenter__()
    except EngineOverloaded:
        logger.warning("inference busy: turn rejected before tutor generation")
        _save_with_reply(ctx, _gate_block(ctx.model, _BUSY_MESSAGE, stream=ctx.stream))
        raise admission.InferenceBusy(model=ctx.model, stream=ctx.stream) from None

    if ctx.stream and system_config.CHAT_STREAMING_ENABLED and not buffer_for_enforcer:
        try:
            return _save_with_reply(
                ctx, _build_holdback_stream_response(ctx, slot_cm=turn)
            )
        except BaseException:
            await turn.__aexit__(None, None, None)
            raise

    try:
        upstream, upstream_json, fetch_error = await _fetch_buffered_upstream(ctx)
        if fetch_error is not None:
            return _save_with_reply(ctx, fetch_error)

        return _save_with_reply(
            ctx, await _finalize_buffered_response(ctx, upstream, upstream_json)
        )
    finally:
        await turn.__aexit__(None, None, None)
