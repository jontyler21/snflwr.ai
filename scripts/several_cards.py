#!/usr/bin/env python3
"""Set up a school server whose graphics cards share the students.

    python3 scripts/several_cards.py --cards 2

writes docker/compose/cards/docker-compose.cards.yml and haproxy.cfg for this server.
Add the first one to every Compose command, after docker-compose.yml and instead of
docker-compose.gpu.yml:

    docker compose --env-file .env.production \\
        -f docker/compose/docker-compose.yml \\
        -f docker/compose/cards/docker-compose.cards.yml up -d

Each card gets a tutor of its own (vLLM) and an Ollama of its own for the two safety
models. ``cards``, a small HAProxy, gives each message to the card with the least to do.
Every 10 seconds it asks each card a short question, and leaves out one that doesn't
answer. With --cards 1 the server has one card and the same tutor.

Only 96 GB cards have been tried. Until a tutoring run has certified the tutor on vLLM,
the app keeps tutoring switched off with this setup (core/serving_plan.py).

This needs nothing but Python, so that it runs on a server before anything is installed.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

FOLDER = Path(__file__).resolve().parents[1] / "docker" / "compose" / "cards"

# vllm/vllm-openai:v0.32.0. Everything measured was measured with this version.
VLLM_IMAGE = (
    "vllm/vllm-openai@sha256:"
    "befccf0e7e4089aa23926bb6f887a85c0d46c2a99e6de5c5ffdf5cb7957c5b34"
)
# haproxy:3.4.11-alpine, a version with support until 2031.
HAPROXY_IMAGE = (
    "haproxy@sha256:3b41d541392187c5cacf411a92e79e91201c250c1b89a501459a13ea0c042f25"
)
CONFIG_IN_IMAGE = "/usr/local/etc/haproxy/haproxy.cfg"
# Gemma 4 31B in 8 bits, Apache 2.0, 31 GB. A certificate belongs to these files.
WEIGHTS = "RedHatAI/gemma-4-31B-it-FP8-dynamic"
WEIGHTS_REVISION = "260f2143947c491ee6c2885706df5564d80473b7"

# What nvidia-smi says for a "96 GB" card is 97,887 MiB.
_CARD_MIB = 90_000

# How much of a card vLLM takes. The rest is for the two safety models. They need about
# 17 GB, but Ollama wants more than that free before it keeps both (see the test).
_TUTORS_SHARE = 0.70

# Turns that one card takes at once. 240 students who each write every 75 seconds had
# about 60 under way on one card, and waited 18 seconds. Beyond that a student is asked
# to try again, because a check that waits too long withholds a good answer.
_TURNS_FOR_EACH_CARD = 64

# The stack's PostgreSQL has room for this many connections from the API and the chat
# page together.
_API_CONNECTIONS = 96
_PAGE_CONNECTIONS = 48


# The short question for each card. A card whose driver hangs still takes questions and
# says that it is healthy, but it writes nothing.
TEST_OF_THE_TUTOR = {
    "model": "${TUTOR}",
    "messages": [{"role": "user", "content": "Hello"}],
    "max_tokens": 1,
}
# With other options than guard_options() in safety/pipeline/classifier.py, Ollama would
# load the model again each time. A test compares them.
TEST_OF_THE_CHECKS = {
    "model": "${SAFETY_MODEL}",
    "prompt": "Hello",
    "stream": False,
    "options": {
        "temperature": 0.0,
        "num_predict": 1,
        "num_ctx": 8192,
        "num_gpu": 999,
    },
}


def first(cards: int) -> List[str]:
    """The first ``cards`` cards of the server, as Docker names them."""
    return [str(number) for number in range(cards)]


def _ollama(card: int) -> str:
    return "ollama" if card == 1 else f"ollama-{card}"


def _numbers(cards: int) -> range:
    return range(1, cards + 1)


def api_workers(cards: int) -> int:
    """Processes of the API: 16 carried 240 students of one card."""
    return min(32, 8 + 8 * cards)


def page_workers(cards: int) -> int:
    """Processes of the chat page. One was at its limit with 240 students."""
    return min(8, 2 + 2 * cards)


_HEAD = """\
# Written by scripts/several_cards.py for {cards} graphics card{s}. Run it again to change
# the number of cards, and don't edit this file. Usage is explained there.

services:
"""

_CARDS = """\
  # Gives each message to the card with the least to do. See haproxy.cfg.
  cards:
    image: {image}
    container_name: snflwr-cards
    restart: unless-stopped
    volumes:
      - ./cards/haproxy.cfg:{config}:ro
    environment:
      TUTOR: ${{OLLAMA_DEFAULT_MODEL:?Not set. Pass --env-file .env.production (see enterprise/README.md)}}
      SAFETY_MODEL: ${{SAFETY_MODEL:-granite4.1-guardian:8b-q4_K_M}}
    networks: [snflwr-ollama-net]
    expose: ["8000", "11434"]
    healthcheck:
      test: ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8081/"]
      interval: 10s
      timeout: 5s
      retries: 3
"""

_WEIGHTS = """\
  # One-shot: downloads the tutor (31 GB) at the first start, then does nothing.
  tutor-weights:
    image: {image}
    container_name: snflwr-tutor-weights
    restart: on-failure
    entrypoint:
      - python3
      - -c
      - |
        import pathlib
        folder = pathlib.Path("/weights/{revision}")
        done = folder / ".complete"
        if not done.exists():
            from huggingface_hub import snapshot_download
            snapshot_download("{weights}", revision="{revision}", local_dir=folder)
            done.touch()
    environment:
      HF_HUB_DISABLE_TELEMETRY: "1"
      DO_NOT_TRACK: "1"
    volumes:
      - tutor-weights:/weights
    networks: [{network}]
"""

_TUTOR = """\
  tutor-{card}:
    image: {image}
    container_name: snflwr-tutor-{card}
    restart: unless-stopped
    ipc: host  # vLLM's processes share memory
    # Without the two --no/--disable flags, what a child writes and who asks could end
    # up in this container's log.
    command:
      - /weights/{revision}
      - --served-model-name=${{OLLAMA_DEFAULT_MODEL:?Not set. Pass --env-file .env.production (see enterprise/README.md)}}
      - --max-model-len=16384
      - --max-num-seqs=128
      - --gpu-memory-utilization=${{TUTOR_SHARE_OF_CARD:-{share}}}
      - --enable-prefix-caching
      - --no-enable-log-requests
      - --disable-uvicorn-access-log
    environment:
      HF_HUB_OFFLINE: "1"
      VLLM_NO_USAGE_STATS: "1"
      DO_NOT_TRACK: "1"
    volumes:
      - tutor-weights:/weights:ro
    networks: [snflwr-ollama-net]
    expose: ["8000"]
    depends_on:
      tutor-weights:
        condition: service_completed_successfully
    healthcheck:
      test: ["CMD", "python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5)"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 900s  # reading 31 GB from a slow disk
{more}{gpu}"""

_CHECKS = """\
  {name}:
{own}    environment:
      # Both safety models stay on the card and read four messages at a time. Eight are
      # no quicker, and need so much memory that the models push each other out.
      OLLAMA_NUM_PARALLEL: "4"
      OLLAMA_KEEP_ALIVE: "-1"
{gpu}"""

# The models are part of the image, so no volume is needed.
_ANOTHER_OLLAMA = """\
    image: snflwr-ollama:latest
    pull_policy: never
    container_name: snflwr-{name}
    restart: unless-stopped
    networks: [snflwr-ollama-net]
    expose: ["11434"]
    depends_on: [ollama]
"""

_GPU = """\
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              device_ids: ["{device}"]
              capabilities: [gpu]
"""

_APP = """\
  snflwr-api:
    environment:
      INFERENCE_ENGINE: vllm
      VLLM_BASE_URL: http://cards:8000
      OLLAMA_BASE_URL: http://cards:11434
      OLLAMA_PROXY_TARGET: http://cards:11434
      # Each card by itself: to load its models, and to notice when it fails.
      CARD_TUTOR_SERVERS: {tutors}
      CARD_CHECK_SERVERS: {checks}
{more}      SAFETY_MODEL_NUM_GPU: "999"
      DISCLOSURE_MODEL_NUM_GPU: "999"
      DISCLOSURE_WORKERS: "4"
      INFERENCE_MAX_CONCURRENT: "{turns}"
      # Only for measuring a tutor that isn't certified yet, never with students.
      SNFLWR_ALLOW_UNVERIFIED_ENGINE: ${{SNFLWR_ALLOW_UNVERIFIED_ENGINE:-}}
      API_WORKERS: "{workers}"
      POSTGRES_MAX_CONNECTIONS: "{connections}"
    deploy:
      resources:
        limits:
          memory: {memory}G
          cpus: "0"  # no limit

  open-webui:
    environment:
      UVICORN_WORKERS: "{page_workers}"
      # An answer finds its student whichever process holds the page.
      WEBSOCKET_MANAGER: redis
      DATABASE_POOL_SIZE: "{page_connections}"  # each process keeps two pools

  celery-worker:
    environment:
      OLLAMA_BASE_URL: http://cards:11434
"""

_VOLUMES = """\
volumes:
  tutor-weights:
"""


def weights_service(network: str) -> str:
    """What downloads the tutor, and needs a way to the internet for it."""
    return _WEIGHTS.format(
        image=VLLM_IMAGE,
        weights=WEIGHTS,
        revision=WEIGHTS_REVISION,
        network=network,
    )


def tutor_service(card: int, device: str, more: str = "") -> str:
    """The tutor on one card. ``more`` is added to its lines."""
    return _TUTOR.format(
        card=card,
        image=VLLM_IMAGE,
        revision=WEIGHTS_REVISION,
        share=_TUTORS_SHARE,
        more=more,
        gpu=_GPU.format(device=device),
    )


def checks_service(name: str, device: str, own: str = "") -> str:
    """Both safety models on one card."""
    return _CHECKS.format(name=name, own=own, gpu=_GPU.format(device=device))


def app_services(cards: int, tutors: str, checks: str, more: str = "") -> str:
    """What changes for the services that ask the cards."""
    workers = api_workers(cards)
    return _APP.format(
        tutors=tutors,
        checks=checks,
        more=more,
        turns=_TURNS_FOR_EACH_CARD * cards,
        workers=workers,
        connections=_API_CONNECTIONS // workers,
        memory=workers // 2,
        page_workers=page_workers(cards),
        page_connections=_PAGE_CONNECTIONS // (2 * page_workers(cards)),
    )


def compose_file(cards: int, devices: List[str]) -> str:
    """The Compose file that is added to docker-compose.yml."""
    parts = [
        _HEAD.format(cards=cards, s="" if cards == 1 else "s"),
        _CARDS.format(image=HAPROXY_IMAGE, config=CONFIG_IN_IMAGE),
        weights_service("snflwr-ollama-net"),
    ]
    for card, device in zip(_numbers(cards), devices, strict=True):
        parts.append(tutor_service(card, device))
        name = _ollama(card)
        own = "" if card == 1 else _ANOTHER_OLLAMA.format(name=name)
        parts.append(checks_service(name, device, own))
    parts.append(
        app_services(
            cards,
            tutors=",".join(f"http://tutor-{card}:8000" for card in _numbers(cards)),
            checks=",".join(
                f"http://{_ollama(card)}:11434" for card in _numbers(cards)
            ),
        )
    )
    parts.append(_VOLUMES)
    return "\n".join(parts)


# Also for a rented card (scripts/rented_card.py).
BALANCER_BASE = """\
global
    # Says when a card fails or is back. What children write passes through here, and
    # nothing of it is kept.
    log stdout format raw local0 notice
    maxconn 4096
    # A question can only be asked again at another card when it fits in here. A longer
    # one, with a picture, is still passed on.
    tune.bufsize 131072

defaults
    mode http
    log global
    timeout connect 2s
    timeout client 330s
    timeout check 10s
    # Each word goes to the child as it is written, and a child who stops the answer
    # frees the card.
    option http-no-delay
    option abortonclose
    balance leastconn
    # A question changes nothing, so another card may be asked.
    option http-buffer-request
    timeout http-request 60s
    option redispatch 1
    retries 1
    # The API knows a closed connection as a server that is down. It would take an error
    # page for an answer.
    errorfile 500 /dev/null
    errorfile 502 /dev/null
    errorfile 503 /dev/null
    errorfile 504 /dev/null
    # A hung card is found within about 40 seconds.
    default-server inter 10s fastinter 3s downinter 5s fall 3 rise 1 init-addr none resolvers docker resolve-prefer ipv4

# Docker's own names. A card that is started again gets a new address.
resolvers docker
    nameserver dns 127.0.0.11:53
    accepted_payload_size 4096
    hold valid 5s
    hold nx 5s
    hold other 5s

# For Docker: does this HAProxy itself run?
frontend itself
    bind 127.0.0.1:8081
    http-request return status 200
"""

_HAPROXY = """\

frontend for_tutors
    bind *:8000
    # When every card fails its test, they may only have too much to do.
    use_backend any_tutor if {{ nbsrv(tutors) eq 0 }}
    default_backend tutors

frontend for_checks
    bind *:11434
    use_backend any_checks if {{ nbsrv(checks) eq 0 }}
    default_backend checks

backend tutors
    # Longer than the API waits, so that it is the API that gives up. The students of a
    # hung card are let go as soon as it is found.
    timeout server 330s
    default-server on-marked-down shutdown-sessions
    retry-on conn-failure empty-response 502 503
    option httpchk
    http-check send meth POST uri /v1/chat/completions ver HTTP/1.1 hdr Host cards hdr Content-Type application/json body "{test_of_the_tutor}"
    http-check expect status 200
{tutors}

backend checks
    # A card that works takes a few seconds, also with a full class. The API waits 45, so
    # there is time to ask another card.
    timeout server 20s
    retry-on conn-failure empty-response response-timeout 502 503
    option httpchk
    http-check send meth POST uri /api/generate ver HTTP/1.1 hdr Host cards hdr Content-Type application/json body "{test_of_the_checks}"
    http-check expect status 200
{checks}

backend any_tutor
    timeout server 330s
    retry-on conn-failure empty-response 502 503
{any_tutor}

backend any_checks
    timeout server 330s
    retry-on conn-failure empty-response 502 503
{any_checks}
"""


def quoted(question: Dict[str, Any]) -> str:
    """For between double quotes in haproxy.cfg, where ${NAME} is filled in."""
    return json.dumps(question).replace("\\", "\\\\").replace('"', '\\"')


def balancer_config(cards: int) -> str:
    """haproxy.cfg for the ``cards`` service."""

    def servers(names: List[str], tested: bool) -> str:
        return "\n".join(
            f"    server card-{card} {name}{' check' if tested else ' no-check'}"
            for card, name in zip(_numbers(cards), names, strict=True)
        )

    tutors = [f"tutor-{card}:8000" for card in _numbers(cards)]
    checks = [f"{_ollama(card)}:11434" for card in _numbers(cards)]
    head = (
        "# Written by scripts/several_cards.py. "
        "Shares the work between the graphics cards.\n"
    )
    return (
        head
        + BALANCER_BASE
        + _HAPROXY.format(
            test_of_the_tutor=quoted(TEST_OF_THE_TUTOR),
            test_of_the_checks=quoted(TEST_OF_THE_CHECKS),
            tutors=servers(tutors, tested=True),
            checks=servers(checks, tested=True),
            any_tutor=servers(tutors, tested=False),
            any_checks=servers(checks, tested=False),
        )
    )


def cards_here() -> Optional[List[int]]:
    """The memory of each card in MiB, or None when this computer can't say."""
    if shutil.which("nvidia-smi") is None:
        return None
    found = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        check=False,
    )
    if found.returncode != 0:
        return None
    return [int(line) for line in found.stdout.split()]


def problem_with(devices: List[str]) -> Optional[str]:
    """Why this server can't run the setup, or None."""
    here = cards_here()
    if here is None:
        return None
    if len(devices) > len(here):
        have = "1 graphics card" if len(here) == 1 else f"{len(here)} graphics cards"
        return f"This server has {have}, not {len(devices)}."
    chosen = [here[int(d)] for d in devices if d.isdigit() and int(d) < len(here)]
    if chosen and min(chosen) < _CARD_MIB:
        return (
            f"Each card needs 96 GB of memory, and one here has "
            f"{round(min(chosen) / 1024)} GB. A 24 GB card runs the tutor in Ollama: "
            "use docker-compose.gpu.yml instead."
        )
    return None


def write(cards: int, devices: List[str], folder: Path = FOLDER) -> List[Path]:
    """Write both files, and return where they are."""
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        folder / "docker-compose.cards.yml": compose_file(cards, devices),
        folder / "haproxy.cfg": balancer_config(cards),
    }
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
    return list(files)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Set up a school server whose graphics cards share the students."
    )
    parser.add_argument("--cards", type=int, required=True, help="how many to use")
    parser.add_argument(
        "--devices",
        help="which ones, separated by commas: numbers or ids from 'nvidia-smi -L' "
        "(default: the first ones)",
    )
    asked = parser.parse_args(argv)
    if not 1 <= asked.cards <= 16:
        parser.error("--cards goes from 1 to 16")
    devices = asked.devices.split(",") if asked.devices else first(asked.cards)
    if len(set(devices)) != asked.cards or not all(
        device.replace("-", "").isalnum() for device in devices
    ):
        parser.error(f"--devices has to name {asked.cards} different cards")
    problem = problem_with(devices)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    for path in write(asked.cards, devices):
        print(f"Wrote {path}")
    print("\nStart the stack with both files, and without docker-compose.gpu.yml:")
    print("  docker compose --env-file .env.production \\")
    print("    -f docker/compose/docker-compose.yml \\")
    print("    -f docker/compose/cards/docker-compose.cards.yml up -d")
    return 0


if __name__ == "__main__":
    sys.exit(main())
