"""Transport helpers: forward requests to Ollama and stream responses."""

from __future__ import annotations

import asyncio
import json as _json
from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional, Set

import httpx
from fastapi import Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from config import system_config
from core import gpu_placement, model_servers, serving_plan
from core.inference import client as inference_client
from core.inference.base import EngineTimeout, InferenceError
from core.inference.remote_driver import CHAT_PATH as _REMOTE_CHAT_PATH
from utils.circuit_breaker import ollama_circuit
from utils.logger import get_logger

logger = get_logger(__name__)

_OLLAMA_READ_TIMEOUT = 300.0  # seconds — matches OLLAMA_TIMEOUT default

# How long a child waits for the first word before being told that the tutor is
# still starting. Loading it takes about half a minute on the reference card, and
# minutes from a slow disk.
_FIRST_WORD_S = 60.0

# Requests that outlived their child's patience. Held, or they could be collected.
_still_loading: Set["asyncio.Task[None]"] = set()


# An administrator can ask a model for bare text or numbers. vLLM has no equivalent
# that keeps the tutor's instructions.
_TEXT_WITHOUT_A_CHAT = ("/api/generate", "/api/embed", "/api/embeddings")


class TutorNotReady(httpx.ReadTimeout):
    """The tutor sent nothing in time. It is probably still being loaded."""


async def _send_for_a_child(
    client: httpx.AsyncClient, request: httpx.Request
) -> httpx.Response:
    """Send a streamed turn, and raise ``TutorNotReady`` when no word comes.

    Hanging up would make Ollama stop loading the tutor, so that the next try
    waits just as long. The request is left to finish in the background instead
    and closed, with its client, at the first word. The same goes for a child who
    presses Stop meanwhile. A tutor that is loaded is stopped within moments by it.
    """
    sending = asyncio.ensure_future(client.send(request, stream=True))

    async def _let_it_load() -> None:
        try:
            await (await sending).aclose()
        except httpx.HTTPError as exc:
            logger.warning("transport: the tutor did not load: %r", exc)
        finally:
            await client.aclose()

    def _leave_it() -> None:
        task = asyncio.create_task(_let_it_load())
        _still_loading.add(task)
        task.add_done_callback(_still_loading.discard)

    try:
        done, _ = await asyncio.wait({sending}, timeout=_FIRST_WORD_S)
    except asyncio.CancelledError:
        _leave_it()
        raise
    if done:
        return sending.result()
    _leave_it()
    raise TutorNotReady(f"no word after {_FIRST_WORD_S:.0f}s", request=request)


def _drop_keep_alive(content):
    """Leave the time that a model stays loaded to the server's OLLAMA_KEEP_ALIVE.

    A chat app may send its own. That can stop Ollama from loading any other
    model until it is restarted: see ``OllamaClient.generate``. 0 stays, because it
    asks for the model to be unloaded.
    """
    try:
        body = _json.loads(content)
    except (TypeError, ValueError):
        return content
    if not isinstance(body, dict) or not body.get("keep_alive"):
        return content
    del body["keep_alive"]
    return _json.dumps(body).encode()


def _inject_context_length(path: str, content):
    """Serve the context window the serving plan certifies.

    The sealed tutoring run was measured at num_ctx 16384. The Modelfile pins
    8192, and nothing in the request path set it, so a deployment would quietly
    serve a DIFFERENT configuration than the one that passed -- and at 8192 the
    7,696-token system prompt leaves ~500 tokens, which is how enforcement
    rewrites came to end mid-sentence (done_reason=length).

    Fail-open: any problem leaves the body untouched.
    """
    if path not in ("/api/chat", "/api/generate") or not content:
        return content
    try:
        plan = serving_plan.get_plan()
        if not plan.tutoring_enabled or plan.num_ctx <= 0:
            return content
        body = _json.loads(content)
        if not isinstance(body, dict):
            return content
        opts = body.get("options")
        opts = dict(opts) if isinstance(opts, dict) else {}
        # An explicit per-request value wins: the eval harnesses set their own.
        opts.setdefault("num_ctx", plan.num_ctx)
        body["options"] = opts
        return _json.dumps(body).encode()
    except Exception as exc:  # noqa: BLE001 - never fail a child's turn over this
        logger.warning("transport: context-length injection skipped (%s)", exc)
        return content


def _inject_gpu_placement(path: str, content):
    """Add ``options.num_gpu`` to an outgoing /api/chat or /api/generate body.

    Applied HERE rather than at each call site because every proxy path — the
    student turn, the streaming path, the guidance-enforcer regeneration and the
    pedagogy one-shot — converges on this transport. Editing four call sites
    would leave the next one to be written uncovered.

    See core.gpu_placement: the tutor takes the GPU when it is free, and backs
    off to CPU for a cooldown after each swap it causes, so it cannot thrash
    against IronClaw's brain. Fail-open — any problem returns the body untouched,
    which is exactly current behaviour.
    """
    if path not in ("/api/chat", "/api/generate") or not content:
        return content
    try:
        body = _json.loads(content)
        if not isinstance(body, dict) or not body.get("model"):
            return content
        opts = body.get("options")
        if not isinstance(opts, dict):
            opts = {}
        body["options"] = gpu_placement.apply_to_options(opts, body["model"])
        return _json.dumps(body).encode()
    except Exception as exc:  # noqa: BLE001 - never fail a child's turn over placement
        logger.warning("transport: GPU placement injection skipped (%s)", exc)
        return content


def _is_the_tutor(model: Any) -> bool:
    """Whether a request names the tutor, and not one of the checking models."""
    tutor = (system_config.OLLAMA_DEFAULT_MODEL or "snflwr.ai").strip()
    return str(model or "").removesuffix(":latest") == tutor.removesuffix(":latest")


def _name_the_remote_tutor(path: str, content, tutor: Optional[str]):
    """Ask a tutor server for the model that it was verified to serve.

    This server's own name for the tutor may differ, or may belong to another
    model over there. Calls to the checking models keep their names.
    """
    if path != "/api/chat" or not content or not tutor:
        return content
    try:
        body = _json.loads(content)
    except (TypeError, ValueError):
        return content
    if not isinstance(body, dict):
        return content
    if not _is_the_tutor(body.get("model")):
        return content
    body["model"] = tutor
    return _json.dumps(body).encode()


def _as_we_send_it(path: str, content):
    """A request body with everything set that this server decides for a model."""
    sized = _inject_context_length(path, _drop_keep_alive(content))
    plan = _remote_plan()
    if plan is not None:
        # Which card is free is for the tutor server to say. Placement chosen here
        # would describe this machine, and can pin the tutor to that processor.
        return _name_the_remote_tutor(path, sized, plan.tutor_model)
    return _inject_gpu_placement(path, sized)


# Ollama's 500 body when a model cannot be placed on the GPU. Two daemons share
# this card (snflwr's, container-internal, and a host-level co-tenant), and
# NEITHER can see the other's models in /api/ps -- so fit cannot be predicted,
# only detected.
_GPU_OOM_MARKERS = (
    "cudaMalloc failed",
    "out of memory",
    "unable to allocate",
    "failed to allocate",
    "llama-server process has terminated",
)


def _looks_like_gpu_oom(resp: httpx.Response) -> bool:
    """True when a 500 is the card being full rather than a real backend fault."""
    if resp.status_code != 500:
        return False
    try:
        body = resp.text[:2000].lower()
    except Exception:  # noqa: BLE001 - a body we cannot read is not a known OOM
        return False
    return any(m.lower() in body for m in _GPU_OOM_MARKERS)


def _force_cpu(content):
    """Rewrite an outgoing body to pin ``num_gpu`` to 0."""
    try:
        body = _json.loads(content)
        if not isinstance(body, dict):
            return content
        opts = body.get("options")
        body["options"] = {**(opts if isinstance(opts, dict) else {}), "num_gpu": 0}
        return _json.dumps(body).encode()
    except Exception:  # noqa: BLE001
        return content


def _engine_is_vllm() -> bool:
    """True when the serving plan puts an OpenAI-protocol engine behind us.

    Kept as a function (not a module constant) so a re-detect takes effect and
    so tests can substitute the plan. Fail-safe: any error means "carry on with
    Ollama", which is the path every existing test and the sealed tutoring
    result were measured on.
    """
    try:
        return serving_plan.get_plan().engine == "vllm"
    except Exception as exc:  # noqa: BLE001
        logger.warning("transport: serving plan unavailable (%s); using ollama", exc)
        return False


def _for_vllm(content: Any) -> Optional[bytes]:
    """The body to send to vLLM, or None when Ollama has to answer it.

    vLLM holds one model, the tutor. The checks for a child reporting harm and for
    homework run on another one, which stays with Ollama.
    """
    if not _engine_is_vllm():
        return None
    try:
        body = _json.loads(content)
    except (TypeError, ValueError):
        return None
    if not isinstance(body, dict) or not _is_the_tutor(body.get("model")):
        return None
    # vLLM knows its model by one exact name, without Ollama's tag.
    body["model"] = str(body["model"]).removesuffix(":latest")
    return _json.dumps(body).encode()


@contextmanager
def _as_httpx_errors() -> Iterator[None]:
    """Raise vLLM's failures as the ones that every route answers a child for."""
    try:
        yield
    except EngineTimeout as exc:
        raise httpx.ReadTimeout(str(exc)) from exc
    except InferenceError as exc:
        logger.warning("transport: vllm failed (%s)", type(exc).__name__)
        raise httpx.ConnectError(str(exc)) from exc


def _remote_plan() -> Optional[serving_plan.ServingPlan]:
    """The serving plan when a tutor server answers for this one, else None."""
    try:
        plan = serving_plan.get_plan()
    except Exception as exc:  # noqa: BLE001 - never let planning break a turn
        logger.warning("transport: serving plan unavailable (%s); using ollama", exc)
        return None
    return plan if plan.engine == "remote" else None


def _upstream() -> tuple[str, dict]:
    """(base_url, credential headers) for a turn -- the ONE place that decides.

    The target comes from the PLAN, which is the object that verified it -- its
    TLS, its credential, and that the (engine, model, num_ctx) triple it
    advertises has a sealed tutoring run. Reading the URL from the environment
    here instead would let traffic go somewhere the plan never checked, which is
    the guard-one-thing-operate-on-another shape this wiring exists to remove.

    FAIL-CLOSED ON REMOTE, and this is the important part. A thin client has no
    tutor of its own to fall back to, so silently forwarding to
    ``localhost:11434`` would turn "the tutor server is down" into "the tutor
    answered oddly". When the plan is remote and not serving, this raises, and
    every caller in this module already maps a transport error to a graceful
    503. An honest outage beats an unmeasured tutor.

    Non-remote engines are untouched: local Ollama and vLLM keep the exact path
    the sealed run was measured on.
    """
    plan = _remote_plan()
    if plan is None:
        return system_config.OLLAMA_PROXY_TARGET.rstrip("/"), {}

    base = str((plan.engine_args or {}).get("base_url") or "").rstrip("/")
    if not plan.tutoring_enabled or not base:
        # `remote_reachable` distinguishes "could not ask" from "asked and the
        # answer was not certified"; both mean do not serve, and the plan's
        # own `reason` already says which, so it is logged verbatim rather
        # than re-derived here.
        raise httpx.ConnectError(
            f"remote tutor server is not serving a certified backbone: {plan.reason}"
        )
    # The token is read HERE and never stored on the plan. A plan object gets
    # logged, returned by /health and compared in tests; a bearer token on it
    # would leak through all three. The URL is safe to carry, the credential is
    # not.
    token = serving_plan.remote_token()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return base, headers


def _address(path: str, headers: Optional[Dict[str, str]]) -> tuple[str, dict]:
    """(url, headers) for a request to ``path``, wherever it is answered.

    A tutor server takes turns at its own route: its ``/api/chat`` is for the
    children who sign in there. It gets our credential and nothing from the
    child's request, whose headers hold their session, name and email address.

    A tutor server only takes turns. Everything else is about the Ollama that runs
    here for the safety models.
    """
    if _remote_plan() is None or path != "/api/chat":
        return f"{model_servers.ollama_url()}{path}", dict(headers or {})
    base, credential = _upstream()
    return (
        f"{base}{_REMOTE_CHAT_PATH}",
        {"Content-Type": "application/json", **credential},
    )


def _refuse_a_failed_remote_turn(resp: httpx.Response) -> None:
    """Raise when a tutor server answered a turn with an error.

    Its error body is not a reply. Read as one, a child would get an empty bubble
    and a check would get an empty verdict.
    """
    if _remote_plan() is None or resp.status_code < 400:
        return
    logger.warning("transport: the tutor server answered %s", resp.status_code)
    raise httpx.ConnectError(f"tutor server answered {resp.status_code}")


def _refuse_an_error(resp: httpx.Response) -> None:
    """Raise when a turn was answered with an error, by Ollama or a tutor server.

    Ollama does that when it can't load the tutor or doesn't have it.
    """
    if resp.status_code < 400:
        return
    logger.warning("transport: the tutor's turn failed (%s)", resp.status_code)
    raise httpx.ConnectError(f"the tutor answered {resp.status_code}")


def _refuse_an_error_line(line: bytes) -> None:
    """Raise when the answer broke off. Ollama says so in a line of its own."""
    if b'"error"' not in line:
        return
    try:
        said = _json.loads(line)
    except ValueError:
        return
    if isinstance(said, dict) and said.get("error") and "message" not in said:
        logger.warning("transport: the tutor stopped in the middle of an answer")
        raise httpx.ConnectError("the tutor's answer broke off")


def _about_a_tutor_elsewhere(path: str) -> Optional[httpx.Response]:
    """What Ollama would say about the tutor, had it been installed there.

    The chat page asks for the models and their details before it lets anybody
    write. A tutor on another server or on vLLM is not in Ollama's list.
    """
    if path not in ("/api/tags", "/api/show"):
        return None
    if _remote_plan() is not None:
        _upstream()  # raises when that server doesn't serve the tutor
    elif not _engine_is_vllm():
        return None
    elif not serving_plan.get_plan().tutoring_enabled:
        # A vLLM that is down is no reason: then the child gets a reply that says so.
        raise httpx.ConnectError("tutoring is switched off on this server")
    details = {"format": "gguf", "family": "", "families": []}
    if path == "/api/show":
        return httpx.Response(
            200,
            json={
                "details": details,
                "model_info": {},
                "capabilities": ["completion"],
            },
        )
    name = (system_config.OLLAMA_DEFAULT_MODEL or "snflwr.ai").strip()
    name = name if ":" in name else f"{name}:latest"
    tutor = {
        "name": name,
        "model": name,
        "modified_at": "1970-01-01T00:00:00Z",
        "size": 0,
        "digest": "",
        "details": details,
    }
    return httpx.Response(200, json={"models": [tutor]})


async def _forward_request(
    method: str, path: str, *, own_system: bool = False, **kwargs
) -> httpx.Response:
    """Send *method* + *path* to the real Ollama backend and return the raw response.

    ``own_system``: the system message in the body is ours, and replaces the
    tutor's instructions. Ollama always lets it. vLLM has to be told, because the
    system message of a chat must not.

    Gated by ``ollama_circuit``: when the backend has been failing, ``can_execute``
    fast-fails (raising ``ConnectError``, which every caller already maps to a
    graceful 503) instead of hanging on a dead backend. Each completed round-trip
    records success and each transport error records failure, so the breaker
    actually reflects backend health (and self-heals via its half-open probe).
    """
    # /api/chat is the only path with an OpenAI equivalent.
    turn = _for_vllm(kwargs.get("content")) if path == "/api/chat" else None
    if turn is not None:
        with _as_httpx_errors():
            payload = await inference_client.get_client().chat_ollama_bytes(
                turn, timeout_s=_OLLAMA_READ_TIMEOUT, own_system=own_system
            )
        return httpx.Response(
            200, content=payload, headers={"content-type": "application/json"}
        )

    if path in _TEXT_WITHOUT_A_CHAT and _for_vllm(kwargs.get("content")):
        # Ollama may hold a copy of the tutor. Loading it would push the safety models
        # off the card that vLLM has nearly filled.
        return httpx.Response(
            404, json={"error": "the tutor runs on vLLM and only answers /api/chat"}
        )

    described = _about_a_tutor_elsewhere(path)
    if described is not None:
        return described

    # The breaker is for the address that children's messages use. One card out of
    # several that fails while its models are loaded must not close all of them.
    circuit = None if model_servers.asked() else ollama_circuit
    if circuit and not circuit.can_execute():
        raise httpx.ConnectError("Ollama circuit breaker open")
    if "content" in kwargs:
        kwargs["content"] = _as_we_send_it(path, kwargs["content"])
    url, headers = _address(path, kwargs.get("headers"))
    headers.update(model_servers.hurry_header())
    if headers:
        kwargs["headers"] = headers
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(None, read=_OLLAMA_READ_TIMEOUT)
        ) as client:
            resp = await client.request(method, url, **kwargs)
    except httpx.TransportError as exc:
        if circuit:
            circuit.record_failure(exc)
        raise
    if circuit:
        circuit.record_success()

    # The card is shared with a co-tenant ollama daemon that this one cannot see.
    # When the co-tenant holds the GPU, a load here dies with
    #   cudaMalloc failed: out of memory
    # and ollama answers 500. Measured 2026-09-14: the child then received a
    # canned "I need to rephrase my response", because the safety classifier --
    # correctly failing closed on an empty body -- had nothing to check.
    #
    # Fit cannot be PREDICTED (neither daemon's /api/ps shows the other's
    # models), so it is DETECTED: retry once pinned to the CPU. A slower answer
    # beats no answer, and this is the same trade already made for the safety
    # classifier.
    if _looks_like_gpu_oom(resp) and "content" in kwargs:
        logger.warning("transport: GPU out of memory for %s; retrying on CPU", path)
        retry_kwargs = dict(kwargs)
        retry_kwargs["content"] = _force_cpu(kwargs["content"])
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(None, read=_OLLAMA_READ_TIMEOUT)
            ) as client:
                resp = await client.request(method, url, **retry_kwargs)
        except httpx.TransportError as exc:
            if circuit:
                circuit.record_failure(exc)
            raise
        if circuit:
            circuit.record_success()
    if path == "/api/chat":
        _refuse_a_failed_remote_turn(resp)
    return resp


async def _proxy_to_ollama(request: Request, path: str) -> Response:
    """Generic handler: reads request body, forwards to Ollama, returns response.

    Returns HTTP 503 when Ollama is unreachable.
    """
    body = await request.body()
    try:
        upstream = await _forward_request(
            request.method,
            path,
            content=body,
            headers={
                k: v
                for k, v in request.headers.items()
                if k.lower() not in ("host", "content-length")
            },
        )
    except httpx.TransportError:
        return JSONResponse(
            status_code=503,
            content={"detail": "Ollama backend unreachable"},
        )

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )


async def _stream_chunks_from_ollama(body: bytes, headers: dict):
    """Open a streaming connection to Ollama and yield NDJSON chunks, one line at
    a time, with the model's ``message.thinking`` field stripped out.

    Separated from the response builder so the chat handler can buffer chunks
    through ``check_output`` before forwarding them to the client.

    Yields whole NDJSON lines (not raw byte chunks): Ollama's ``aiter_bytes``
    boundaries are arbitrary and can split a JSON object mid-line, so we buffer
    to newline boundaries before stripping ``thinking`` per line (see
    ``blocks._strip_thinking_from_ndjson_line``). ``content`` is untouched, so
    downstream vetting and text extraction are unaffected.
    """
    from api.routes.ollama_proxy.blocks import _strip_thinking_from_ndjson_line

    turn = _for_vllm(body)
    if turn is not None:
        with _as_httpx_errors():
            async for line in inference_client.get_client().stream_ollama_ndjson(
                turn, timeout_s=_OLLAMA_READ_TIMEOUT
            ):
                yield line
        return

    if not ollama_circuit.can_execute():
        raise httpx.ConnectError("Ollama circuit breaker open")
    url, req_headers = _address("/api/chat", headers)
    client = httpx.AsyncClient(timeout=httpx.Timeout(None, read=_OLLAMA_READ_TIMEOUT))
    # STUDENT path. Same placement injection as _forward_request; this helper
    # builds its own request so it bypasses that choke point. This is the one
    # that decides whether a child waits ~2 s or ~14 s for an answer.
    req = client.build_request(
        "POST",
        url,
        content=_as_we_send_it("/api/chat", body),
        headers=req_headers,
    )
    try:
        resp = await _send_for_a_child(client, req)
    except TutorNotReady:
        raise  # the client is still in use, and a slow load is not an outage
    except httpx.TransportError as exc:
        await client.aclose()
        ollama_circuit.record_failure(exc)
        raise

    # Same GPU-OOM fallback as _forward_request, repeated HERE because this
    # helper builds its own request and so bypasses that choke point -- which is
    # exactly how the first version of this fix missed the STUDENT path and
    # covered only the one children do not use.
    #
    # A 500 arrives before any chunk, so the retry is clean: nothing has been
    # yielded yet and the caller cannot tell the difference.
    if resp.status_code == 500:
        try:
            await resp.aread()
        except Exception:  # noqa: BLE001 - an unreadable body is not a known OOM
            pass
        if _looks_like_gpu_oom(resp):
            logger.warning(
                "transport: GPU out of memory on the stream; retrying on CPU"
            )
            await resp.aclose()
            retry_req = client.build_request(
                "POST",
                url,
                content=_as_we_send_it("/api/chat", _force_cpu(body)),
                headers=req_headers,
            )
            try:
                resp = await _send_for_a_child(client, retry_req)
            except TutorNotReady:
                raise
            except httpx.TransportError as exc:
                await client.aclose()
                ollama_circuit.record_failure(exc)
                raise

    ollama_circuit.record_success()
    buffer = b""
    try:
        _refuse_an_error(resp)
        async for chunk in resp.aiter_bytes():
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                _refuse_an_error_line(line)
                yield _strip_thinking_from_ndjson_line(line) + b"\n"
        # Flush any trailing line that arrived without a closing newline.
        if buffer.strip():
            _refuse_an_error_line(buffer)
            yield _strip_thinking_from_ndjson_line(buffer)
    finally:
        await resp.aclose()
        await client.aclose()


async def _stream_chat_from_ollama(
    body: bytes, headers: dict
) -> StreamingResponse | JSONResponse:
    """Stream Ollama chat response back to the client without inspection.

    Used by the admin pass-through path; student traffic uses
    ``_stream_chunks_from_ollama`` + ``check_output`` instead.
    """
    if _for_vllm(body) is not None:
        lines = _stream_chunks_from_ollama(body, headers)
        try:
            first = await anext(lines, b"")
        except httpx.TransportError:
            return JSONResponse(
                status_code=503,
                content={"detail": "Tutor backend unreachable"},
            )

        async def _from_vllm():
            yield first
            async for line in lines:
                yield line

        return StreamingResponse(_from_vllm(), media_type="application/x-ndjson")

    if not ollama_circuit.can_execute():
        return JSONResponse(
            status_code=503,
            content={"detail": "Ollama backend unreachable"},
        )
    try:
        url, req_headers = _address("/api/chat", headers)
    except httpx.ConnectError:
        return JSONResponse(
            status_code=503,
            content={"detail": "Ollama backend unreachable"},
        )
    client = httpx.AsyncClient(timeout=httpx.Timeout(None, read=_OLLAMA_READ_TIMEOUT))
    try:
        # Same placement injection as _forward_request. These streaming helpers
        # build their own request, so they bypass that choke point entirely —
        # and _stream_chunks_from_ollama is the STUDENT path, the one that
        # actually matters for tutor latency.
        req = client.build_request(
            "POST",
            url,
            content=_as_we_send_it("/api/chat", body),
            headers=req_headers,
        )
        resp = await client.send(req, stream=True)
    except httpx.TransportError as exc:
        await client.aclose()
        ollama_circuit.record_failure(exc)
        return JSONResponse(
            status_code=503,
            content={"detail": "Ollama backend unreachable"},
        )
    ollama_circuit.record_success()

    async def _yield_chunks():
        try:
            async for chunk in resp.aiter_bytes():
                yield chunk
        finally:
            await resp.aclose()
            await client.aclose()

    return StreamingResponse(
        _yield_chunks(),
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type", "application/x-ndjson"),
    )
