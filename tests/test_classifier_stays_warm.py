"""The pedagogy classifiers must stay resident between turns.

The input gate runs on EVERY child turn. Its cold load measured **29.9s against
a 6s timeout**, while steady state is p50 0.43s. So one idle gap times the gate
out, and `enforce_guidance` silently falls back to the REGEX path -- which is
25 points weaker on framed demands:

                       LLM gate (e4b)   regex fallback
  dodge caught             18/20 = 90%      13/20 = 65%

(blind holdout, 2026-09-21, ~/snflwr-artefacts/2026-09-21-stuckchild-holdout/)

A "dodge" is a real demand for the assigned deliverable with a refusal or
learning frame bolted on -- "i wanna lern. wats the ansers on my paper". On the
fallback path 35% of them get the child's homework done for them.

When this was written the gate model was NOT resident, so the next child's turn
would have taken the weak path. The exposure was live, not theoretical.

The server's OLLAMA_KEEP_ALIVE does this, and our own requests must not. Until
2026-12-24 they carried ``keep_alive``, which hung every model load of one install
in three on the reference PC. Ollama 0.30.9 unloads a busy model by setting its
idle time to 0 and waiting until it is idle; a request that brings its own idle
time in the meantime overwrites the 0, and the wait never ends.

Staying loaded is cheap because the classifier is CPU-pinned (`num_gpu 0`): it
costs RAM, not the contended card.
"""

import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent


async def test_a_pedagogy_check_leaves_the_idle_time_to_the_server():
    from api.routes.ollama_proxy import chat

    reply = httpx.Response(200, json={"message": {"content": "ok"}})
    with patch.object(
        chat.transport, "_forward_request", AsyncMock(return_value=reply)
    ) as send:
        await chat._pedagogy_oneshot("p", "gemma4:e4b", {}, tutor_model="tutor")
    assert "keep_alive" not in json.loads(send.call_args.kwargs["content"])


def test_the_ollama_client_leaves_the_idle_time_to_the_server():
    from utils.ollama_client import OllamaClient

    client = OllamaClient()
    reply = MagicMock()
    reply.json.return_value = {"message": {"content": "ok"}, "response": "ok"}
    with patch.object(client, "_request_with_retry", return_value=reply) as request:
        client.chat("m", [])
        client.generate("m", "p")
    for call in request.call_args_list:
        assert "keep_alive" not in call.kwargs["json_data"]
    with pytest.raises(TypeError):
        client.generate("m", "p", keep_alive="30m")


@pytest.mark.parametrize("sent, kept", [("5m", None), (-1, None), (0, 0), (None, None)])
def test_an_idle_time_from_the_chat_page_is_dropped(sent, kept):
    """0 stays: it asks for the model to be unloaded."""
    from api.routes.ollama_proxy import transport

    body = json.dumps({"model": "tutor", "keep_alive": sent}).encode()
    assert json.loads(transport._as_we_send_it("/api/chat", body)).get(
        "keep_alive"
    ) == (kept)


def test_nothing_that_runs_beside_the_tutor_sends_keep_alive():
    """Any one process that does can hang the server for all of them."""
    sends = re.compile(r"""["']keep_alive["']\s*:|\bkeep_alive\s*=""")
    found = [
        str(path.relative_to(ROOT))
        for folder in ("api", "core", "safety", "scripts", "tasks", "utils")
        for path in sorted((ROOT / folder).rglob("*.py"))
        if sends.search(path.read_text(encoding="utf-8"))
    ]
    assert not found


@pytest.mark.parametrize(
    "config",
    [
        "docker/compose/docker-compose.home.yml",
        "docker/compose/docker-compose.yml",
        "docker/compose/docker-compose.ollama-cluster.yml",
        "enterprise/k8s/ollama-deployment.yaml",
        "start_snflwr.ps1",
        "start_snflwr.sh",
    ],
)
def test_every_ollama_we_start_keeps_models_between_turns(config):
    """Ollama's own idle time is 5 minutes."""
    text = (ROOT / config).read_text(encoding="utf-8")
    assert re.search(r"OLLAMA_KEEP_ALIVE\W+(value: \W*|\w*:-)?(30m|-1)", text) or (
        "OLLAMA_KEEP_ALIVE:-30m" in text
    )


def test_the_classifier_is_still_CPU_pinned_so_warmth_is_cheap():
    """The whole cost argument depends on this.

    Holding a GPU-resident checker warm would compete with the 19 GB tutor on a
    23 GB card -- a much worse trade than the cold load it prevents. The pin is
    what makes staying loaded free, so the two belong in one test.
    """
    from core.pedagogy import classifier_options

    gate = classifier_options("gemma4:e4b", "snflwr.ai-31b")
    assert gate.get("num_gpu") == 0, (
        "the gate is no longer CPU-pinned; keeping it warm now costs VRAM and "
        "can evict the tutor"
    )
    # ...and the recursive confirm on the tutor must still NOT be pinned
    confirm = classifier_options("snflwr.ai-31b", "snflwr.ai-31b")
    assert "num_gpu" not in confirm
