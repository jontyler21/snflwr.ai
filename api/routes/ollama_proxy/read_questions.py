"""Have the harm check's model read its questions before a child writes.

The harm check (safety/disclosure_semantic.py) asks its model one to seven questions
about a message. Each is a page of instructions with the child's message at its end, and
the model runs on the processor, where reading a page takes far longer than answering.

Ollama's model server keeps the pages it has read, but it can go on only from places
that it marked while reading: just before the end of a request, and 512 tokens before
that. Both miss the start of the child's message, so a page was read again from the top
for nearly every message, 9 to 20 seconds each time. A child who wrote every 20 seconds
was faster than the check, and the reply and the alert came too late.

So each page is sent once by itself, cut off where the child's message begins. The
server marks that place and later reads only the message and the few lines after it.
Not a word of any question changes, so neither does what the check recognizes.

Measured with gemma4:e4b and Ollama 0.30.9: docs/architecture/inference-engines.md.
"""

import asyncio
import json
import logging
import time
from typing import Awaitable, Callable

import httpx

from api.routes.ollama_proxy import transport
from api.routes.ollama_proxy.chat import oneshot_body
from safety import disclosure_semantic

logger = logging.getLogger(__name__)

# Begins <<Q>> and <<WHO>>, which stand for what is different in every message.
_FILLED_IN = "<<"

# One page. A slow processor that also checks a child's message needs a minute.
_TIMEOUT_S = 300.0


class CannotReadAhead(RuntimeError):
    """This Ollama doesn't say how it writes out a request. Trying again won't help."""


async def _send(client: httpx.AsyncClient, path: str, body: dict) -> dict:
    """With the settings of a real question, or Ollama would load the model again."""
    content = await asyncio.to_thread(
        transport._as_we_send_it, path, json.dumps(body).encode()
    )
    response = await client.post(path, content=content)
    response.raise_for_status()
    return response.json()


async def _unchanging_part(client: httpx.AsyncClient, body: dict) -> str:
    """What the model is sent for every message alike, with the model's own markers."""
    reply = await _send(client, "/api/chat", {**body, "_debug_render_only": True})
    written_out = (reply.get("_debug_info") or {}).get("rendered_template") or ""
    start, found, _ = written_out.partition(_FILLED_IN)
    if not found:
        raise CannotReadAhead("Ollama did not write out the request")
    return start


async def read_ahead(
    server: str, tutor_model: str, may_go_on: Callable[[], Awaitable[bool]]
) -> bool:
    """Have the model on the Ollama at ``server`` read every question.

    ``may_go_on`` is awaited before each one and can take its time: a child's message goes
    first. Its False ends this, and is the result. A question that is still kept costs the
    model under a second, so doing this again does no harm. Another Ollama server doesn't
    learn of it.
    """
    started = time.monotonic()
    async with httpx.AsyncClient(base_url=server, timeout=_TIMEOUT_S) as client:
        for question in disclosure_semantic.QUESTIONS:
            if not await may_go_on():
                return False
            body = oneshot_body(
                question,
                disclosure_semantic.DISCLOSURE_MODEL,
                system=disclosure_semantic.CLASSIFIER_SYSTEM,
                tutor_model=tutor_model,
            )
            page = {
                "model": body["model"],
                "prompt": await _unchanging_part(client, body),
                "raw": True,
                "stream": False,
                "options": {**body["options"], "num_predict": 1},
            }
            await _send(client, "/api/generate", page)
    logger.info(
        "The harm check has read its %d questions (%.1fs)",
        len(disclosure_semantic.QUESTIONS),
        time.monotonic() - started,
    )
    return True
