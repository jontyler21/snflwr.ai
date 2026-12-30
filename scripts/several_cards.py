#!/usr/bin/env python3
"""Set up a school server whose graphics cards share the students.

    python3 scripts/several_cards.py --cards 2

writes docker/compose/cards/docker-compose.cards.yml and nginx.conf for this server.
Add the first one to every Compose command, after docker-compose.yml and instead of
docker-compose.gpu.yml:

    docker compose --env-file .env.production \\
        -f docker/compose/docker-compose.yml \\
        -f docker/compose/cards/docker-compose.cards.yml up -d

Each card gets a tutor of its own (vLLM) and an Ollama of its own for the two safety
models. ``cards``, a small nginx, gives each message to the card with the least to do
and passes over one that doesn't answer. With --cards 1 the server has one card and
the same tutor.

Only 96 GB cards have been tried. Until a tutoring run has certified the tutor on vLLM,
the app keeps tutoring switched off with this setup (core/serving_plan.py).

This needs nothing but Python, so that it runs on a server before anything is installed.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

FOLDER = Path(__file__).resolve().parents[1] / "docker" / "compose" / "cards"

# vllm/vllm-openai:v0.32.0. Everything measured was measured with this version.
VLLM_IMAGE = (
    "vllm/vllm-openai@sha256:"
    "befccf0e7e4089aa23926bb6f887a85c0d46c2a99e6de5c5ffdf5cb7957c5b34"
)
# Gemma 4 31B in 8 bits, Apache 2.0, 31 GB. A certificate belongs to these files.
WEIGHTS = "RedHatAI/gemma-4-31B-it-FP8-dynamic"
WEIGHTS_REVISION = "260f2143947c491ee6c2885706df5564d80473b7"

# What nvidia-smi says for a "96 GB" card is 97,887 MiB.
_CARD_MIB = 90_000

# How much of a card vLLM takes. The rest is for the two safety models, which need
# about 20 GB with eight questions at a time.
_TUTORS_SHARE = 0.72

# Turns that one card takes at once. 240 students who each write every 75 seconds had
# about 60 under way on one card, and waited 18 seconds. Beyond that a student is asked
# to try again, because a check that waits too long withholds a good answer.
_TURNS_FOR_EACH_CARD = 64

# The stack's PostgreSQL has room for this many connections from the API.
_API_CONNECTIONS = 128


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


_HEAD = """\
# Written by scripts/several_cards.py for {cards} graphics card{s}. Run it again to change
# the number of cards, and don't edit this file. Usage is explained there.

services:
"""

_CARDS = """\
  # Gives each message to the card with the least to do. See nginx.conf.
  cards:
    image: nginx:1.30.9-alpine
    container_name: snflwr-cards
    restart: unless-stopped
    volumes:
      - ./cards/nginx.conf:/etc/nginx/nginx.conf:ro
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
    networks: [snflwr-ollama-net]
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
{gpu}"""

_CHECKS = """\
  {name}:
{own}    environment:
      # Both safety models stay on the card and read eight messages at a time.
      OLLAMA_NUM_PARALLEL: "8"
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
      SAFETY_MODEL_NUM_GPU: "999"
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

  celery-worker:
    environment:
      OLLAMA_BASE_URL: http://cards:11434

volumes:
  tutor-weights:
"""


def compose_file(cards: int, devices: List[str]) -> str:
    """The Compose file that is added to docker-compose.yml."""
    parts = [
        _HEAD.format(cards=cards, s="" if cards == 1 else "s"),
        _CARDS,
        _WEIGHTS.format(
            image=VLLM_IMAGE, weights=WEIGHTS, revision=WEIGHTS_REVISION
        ),
    ]
    for card, device in zip(_numbers(cards), devices, strict=True):
        gpu = _GPU.format(device=device)
        parts.append(
            _TUTOR.format(
                card=card,
                image=VLLM_IMAGE,
                revision=WEIGHTS_REVISION,
                share=_TUTORS_SHARE,
                gpu=gpu,
            )
        )
        name = _ollama(card)
        own = "" if card == 1 else _ANOTHER_OLLAMA.format(name=name)
        parts.append(_CHECKS.format(name=name, own=own, gpu=gpu))
    workers = api_workers(cards)
    parts.append(
        _APP.format(
            tutors=",".join(f"http://tutor-{card}:8000" for card in _numbers(cards)),
            checks=",".join(f"http://{_ollama(card)}:11434" for card in _numbers(cards)),
            turns=_TURNS_FOR_EACH_CARD * cards,
            workers=workers,
            connections=_API_CONNECTIONS // workers,
            memory=workers // 2,
        )
    )
    return "\n".join(parts)


_NGINX = """\
# Written by scripts/several_cards.py. Shares the work between the graphics cards.
worker_processes auto;
error_log /dev/stderr warn;

events {{
    worker_connections 8192;
}}

http {{
    # What children write passes through here. Nothing of it is kept.
    access_log off;

    # Docker's own. A card that is started again gets a new address.
    resolver 127.0.0.11 valid=5s ipv6=off;

    # The card with the fewest questions under way gets the next one. One that can't be
    # reached is left alone for 5 seconds at a time.
    upstream tutors {{
        zone tutors 256k;
        least_conn;
{tutors}
    }}
    upstream checks {{
        zone checks 256k;
        least_conn;
{checks}
    }}

    client_max_body_size 32m;
    client_body_buffer_size 1m;

    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_set_header Host $http_host;
    proxy_connect_timeout 2s;
    # Longer than the API waits, so that it is the API that gives up.
    proxy_read_timeout 330s;
    proxy_send_timeout 60s;
    # Each word goes to the child as it is written.
    proxy_buffering off;

    # Asking another card is safe: a question changes nothing. Only for the first
    # seconds, so that a question that nobody can answer in time isn't asked twice.
    proxy_next_upstream error timeout http_502 http_503 non_idempotent;
    proxy_next_upstream_timeout 10s;

    server {{
        listen 8000;
        location / {{
            proxy_pass http://tutors;
            error_page 502 504 = @no_card_left;
        }}
        # The API knows a closed connection as a server that is down. It would take an
        # error page for an answer.
        location @no_card_left {{
            return 444;
        }}
    }}

    server {{
        listen 11434;
        location / {{
            proxy_pass http://checks;
            error_page 502 504 = @no_card_left;
        }}
        location @no_card_left {{
            return 444;
        }}
    }}

    # For Docker: does this nginx itself run?
    server {{
        listen 127.0.0.1:8081;
        return 200;
    }}
}}
"""


def balancer_config(cards: int) -> str:
    """nginx.conf for the ``cards`` service."""
    server = "        server {} resolve max_fails=1 fail_timeout=5s;"
    return _NGINX.format(
        tutors="\n".join(server.format(f"tutor-{n}:8000") for n in _numbers(cards)),
        checks="\n".join(
            server.format(f"{_ollama(n)}:11434") for n in _numbers(cards)
        ),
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
        folder / "nginx.conf": balancer_config(cards),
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
