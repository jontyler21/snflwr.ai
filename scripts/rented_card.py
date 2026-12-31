#!/usr/bin/env python3
"""Set up a school server whose graphics card is rented and stands somewhere else.

    python3 scripts/rented_card.py --address card.example.org \\
        --hours "mon-fri 07:30-16:30" --days-off "2027-03-15/2027-03-19"

writes two sets of files to docker/compose/rented-card:

* docker-compose.rented-card.yml, haproxy.cfg and keys/ are for this server. Add the
  first one to every Compose command, after docker-compose.yml.
* for-the-card/ is for the rented computer, and all that it gets.

The accounts, the database, the alerts and the emails stay on this server. What a message
needs from a model crosses the line to the card: the text and pictures of that chat, never
who wrote it. The line is encrypted. Each side has a key of its own and talks to nobody but
the other one, so whoever finds the card's address gets no answer from it. At the card
nothing of a message is written to a disk or a log.

The safety checks run on the card, because it needs a second for what takes this server's
processor several. This server keeps both safety models loaded as well, and does the checks
itself while the card is slow, off or gone. Only the tutor waits for the card.

Until a tutoring run has certified the tutor on vLLM, the app keeps tutoring switched off
with this setup (core/serving_plan.py).

This needs nothing but Python and openssl.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import card_hours  # noqa: E402
from scripts import several_cards  # noqa: E402

FOLDER = ROOT / "docker" / "compose" / "rented-card"

# The same as in docker/Dockerfile.ollama. A test compares them.
OLLAMA_IMAGE = "ollama/ollama:0.40.26"

# The usual safety models, as in docker-compose.yml.
_MODELS = {
    "OLLAMA_DEFAULT_MODEL": "",
    "SAFETY_MODEL": "granite4.1-guardian:8b-q4_K_M",
    "DISCLOSURE_MODEL": "gemma4:e4b",
}

# The names in the certificates. They aren't looked up anywhere, so the card's address
# may change without new keys.
_SCHOOL, _CARD = "snflwr-school", "snflwr-card"
_KEYS_LAST = timedelta(days=3 * 365)

Address = Tuple[str, int]

_NAME_OR_ADDRESS = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")

# ---------------------------------------------------------------------------
# On the school's server
# ---------------------------------------------------------------------------

_SCHOOL_HEAD = """\
# Written by scripts/rented_card.py. Run it again to change something, and don't edit this
# file. Usage is explained there.

services:
  # The line to the rented card, and who does a check when it is gone. See haproxy.cfg.
  cards:
    image: {image}
    container_name: snflwr-cards
    restart: unless-stopped
    labels:
      # Compose makes a new container for new settings or keys only when this changes.
      ai.snflwr.files: "{files}"
    user: "0:0"  # to read the key. HAProxy gives this up before it opens a port.
    cap_drop: [ALL]
    cap_add: [DAC_READ_SEARCH, KILL, SETGID, SETUID]
    security_opt: ["no-new-privileges:true"]
    read_only: true
    volumes:
      - ./rented-card/haproxy.cfg:{config}:ro
      - ./rented-card/keys:/keys:ro
    environment:
      TUTOR: ${{OLLAMA_DEFAULT_MODEL:?Not set. Pass --env-file .env.production (see enterprise/README.md)}}
      SAFETY_MODEL: ${{SAFETY_MODEL:-granite4.1-guardian:8b-q4_K_M}}
    networks: [snflwr-ollama-net, card-line]
    expose: [{ports}]
    healthcheck:
      test: ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8081/"]
      interval: 10s
      timeout: 5s
      retries: 3

  # Does the safety checks on this server's processor while the card is slow, off or gone.
  ollama:
    environment:
      # Loading them would take longer than a child's message can wait.
      OLLAMA_KEEP_ALIVE: "-1"
"""

_SCHOOL_MORE = """\
      # Does the checks when the card can't, and has its models loaded for that.
      SPARE_CHECK_SERVER: http://ollama:11434
      CARD_IS_RENTED: "true"
      CARD_HOURS: "{hours}"
      CARD_DAYS_OFF: "{days_off}"
      CARD_KEYS_END: "{keys_end}"
"""

_SCHOOL_NETWORKS = """\
networks:
  # The only way out to the card, and nobody else is on it.
  card-line:
    driver: bridge
"""

# {tls}: HAProxy shows the school's certificate, and takes no other than the card's.
_TLS = (
    f"ssl verify required ca-file /keys/card.crt crt /keys/school.pem "
    f"ssl-min-ver TLSv1.3 sni str({_CARD}) check-sni {_CARD} verifyhost {_CARD}"
)

# Only what these headers name goes to the card. Whatever else comes with a message, such
# as who writes it, stays on this server.
_ONLY_THE_MESSAGE = (
    "http-request del-header "
    "^(?!(host|content-type|content-length|transfer-encoding|connection|accept)$) -m reg"
)

# {tutor_1_is_up}: a condition for each card. HAProxy reads several lines with the same
# name as "one of them".
_SCHOOL_HAPROXY = """
frontend for_tutors
    bind *:8000
    {only_the_message}
{a_tutor_is_up}
    # When the card fails its test, it may only have too much to do.
    use_backend tutor_at_any_card unless a_card_is_up
    default_backend tutors

frontend for_checks
    bind *:11434
    # What waits for this server's processor is taken in this order. The API says which
    # is which (core/model_servers.py).
    http-request set-priority-class int(-2) if {{ req.hdr(x-snflwr-hurry) may-need-help }}
    http-request set-priority-class int(-1) if {{ req.hdr(x-snflwr-hurry) child-waits }}
    {only_the_message}
{a_check_is_up}
    use_backend checks if a_card_is_up
    use_backend checks_here if {{ nbsrv(checks_here) gt 0 }}
    default_backend checks_at_any_card
{watched}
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
    # A card that works takes a few seconds, also with a full class. The API waits 45. One
    # check that takes longer or fails is asked again elsewhere, and from then on so are
    # all others, until the card has passed its test.
    timeout server 20s
    retries {cards}  # enough to come to this server after every card
    retry-on conn-failure empty-response response-timeout 500 502 503 504
    option httpchk
    http-check send meth POST uri /api/generate ver HTTP/1.1 hdr Host cards hdr Content-Type application/json body "{test_of_the_checks}"
    http-check expect status 200
{checks}
    timeout queue 60s
    server here ollama:11434 backup maxconn {at_once}

backend checks_here
    # The processor reads one message after the other. The API decides how long to wait.
    timeout server 330s
    retry-on conn-failure empty-response
    option httpchk GET /api/version
    http-check expect status 200
    timeout queue 330s
    server here ollama:11434 check maxconn {at_once}

backend tutor_at_any_card
    # Until the next word. When the card hangs, students hear soon that the tutor is away.
    timeout server 30s
{any_card}

backend checks_at_any_card
    timeout server 330s
{any_card}
"""

_WATCHED = """
# Card {n} itself, for loading its models and noticing when it fails.
frontend watch_tutor_{n}
    bind *:{tutor_port}
    {only_the_message}
    default_backend tutor_{n}

frontend watch_checks_{n}
    bind *:{checks_port}
    {only_the_message}
    default_backend checks_{n}

backend tutor_{n}
    retries 0  # the API waits 5 s to hear that a card is off
    timeout server 330s
    {server}

backend checks_{n}
    retries 0
    # Reading a model from the disk takes minutes.
    timeout server 660s
    {server}
"""


# How many checks this server's Ollama gets at once. The processor needs all its cores for
# one, and a second would only make both slower and hold up who may need help.
_AT_ONCE_HERE = 1


def _tutor_port(card: int) -> int:
    return 8100 + card


def _checks_port(card: int) -> int:
    return 11500 + card


# ---------------------------------------------------------------------------
# On the rented computer
# ---------------------------------------------------------------------------

_CARD_HEAD = """\
# Written by scripts/rented_card.py for the rented computer. Start it there with
#
#     docker compose up -d
#
# Nothing that a child writes is kept here: the models have no disk to write to, no way to
# the internet and no log.

services:
  # The only door. It opens for the school's key, and passes on what a message needs.
  gateway:
    image: {image}
    restart: unless-stopped
    labels:
      # Compose makes a new container for new settings or keys only when this changes.
      ai.snflwr.files: "{files}"
    user: "0:0"  # to read the key. HAProxy gives this up before it opens a port.
    cap_drop: [ALL]
    cap_add: [DAC_READ_SEARCH, KILL, SETGID, SETUID]
    security_opt: ["no-new-privileges:true"]
    read_only: true
    volumes:
      - ./haproxy.cfg:{config}:ro
      - ./keys:/keys:ro
    networks: [snflwr-ollama-net, door]
    ports: ["{port}:8443"]
    logging: &small-log
      driver: local
      options: {{max-size: 5m, max-file: "2"}}
    healthcheck:
      test: ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8081/"]
      interval: 10s
      timeout: 5s
      retries: 3
"""

# {folders}: what a program has to write while it runs. It is in memory.
_KEEPS_NOTHING = """\
    # For a fault before any student uses this: LOGS_OF_THE_MODELS=local
    logging:
      driver: ${{LOGS_OF_THE_MODELS:-none}}
    read_only: true
    tmpfs: [{folders}]
    security_opt: ["no-new-privileges:true"]
"""

_CARD_CHECK_MODELS = """\
  # One-shot: downloads both safety models (15 GB) at the first start, then does nothing.
  check-models:
    image: {image}
    restart: on-failure
    entrypoint: ["/bin/sh", "-ec"]
    command:
      - |
        ollama serve &
        until ollama list >/dev/null 2>&1; do sleep 1; done
        for model in "$$SAFETY_MODEL" "$$DISCLOSURE_MODEL"; do
          ollama show "$$model" >/dev/null 2>&1 || ollama pull "$$model"
        done
    environment:
      SAFETY_MODEL: ${{SAFETY_MODEL:?}}
      DISCLOSURE_MODEL: ${{DISCLOSURE_MODEL:?}}
      OLLAMA_MODELS: /models
    volumes:
      - check-models:/models
    networks: [downloads]
"""

_CARD_OLLAMA = """\
    image: {image}
    restart: unless-stopped
    networks: [snflwr-ollama-net]
    expose: ["11434"]
    volumes:
      - check-models:/models
    depends_on:
      check-models:
        condition: service_completed_successfully
    healthcheck:
      test: ["CMD", "ollama", "list"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 60s
{more}"""

_CARD_NETWORKS = """\
volumes:
  tutor-weights:
  check-models:

networks:
  # The models. Without a way out, nothing they are told can leave.
  snflwr-ollama-net:
    internal: true
  # The school's side of the gateway.
  door:
  # Only while a model is downloaded.
  downloads:
"""

_CARD_HAPROXY = f"""
frontend door
    bind *:8443 ssl crt /keys/card.pem ca-file /keys/school.crt verify required ssl-min-ver TLSv1.3 alpn http/1.1
    acl to_the_tutor path /v1/chat/completions /v1/models /health
    acl to_the_checks path /api/chat /api/generate /api/ps /api/show /api/tags /api/version
    # For the school to notice a card that was left on.
    http-request return status 204 if {{ path /on }}
    http-request deny deny_status 403 unless to_the_tutor or to_the_checks
    use_backend tutor if to_the_tutor
    default_backend checks

backend tutor
    timeout server 660s
    server card tutor-1:8000

backend checks
    timeout server 660s
    server card ollama:11434
"""


def _without_privileges(base: str) -> str:
    """HAProxy starts as root to read its key, and goes on as nobody in particular."""
    return base.replace("global\n", "global\n    uid 99\n    gid 99\n", 1)


def school_compose(
    cards: int, hours: str, days_off: str, keys_end: date, files: str = ""
) -> str:
    """The Compose file that is added to docker-compose.yml on the school's server."""
    numbers = range(1, cards + 1)
    ports = [8000, 11434]
    ports += [port(n) for n in numbers for port in (_tutor_port, _checks_port)]
    return "\n".join(
        [
            _SCHOOL_HEAD.format(
                image=several_cards.HAPROXY_IMAGE,
                config=several_cards.CONFIG_IN_IMAGE,
                files=files,
                ports=", ".join(f'"{port}"' for port in sorted(ports)),
            ),
            several_cards.app_services(
                1,  # only one of them is on at a time
                tutors=",".join(f"http://cards:{_tutor_port(n)}" for n in numbers),
                checks=",".join(f"http://cards:{_checks_port(n)}" for n in numbers),
                more=_SCHOOL_MORE.format(
                    hours=hours, days_off=days_off, keys_end=keys_end.isoformat()
                ),
            ),
            _SCHOOL_NETWORKS,
        ]
    )


def school_balancer(addresses: List[Address]) -> str:
    """haproxy.cfg on the school's server."""
    cards = {
        n: f"server card-{n} {name}:{port} {_TLS}"
        for n, (name, port) in enumerate(addresses, 1)
    }

    def tested(more: str = "") -> str:
        """The first card, and the others for when it is gone."""
        return "\n".join(
            f"    {server} check{more}{' backup' if n > 1 else ''}"
            for n, server in cards.items()
        )

    def up(backend: str) -> str:
        return "\n".join(
            f"    acl a_card_is_up srv_is_up({backend}/card-{n})" for n in cards
        )

    return (
        "# Written by scripts/rented_card.py. The line to the rented graphics card.\n"
        + _without_privileges(several_cards.BALANCER_BASE)
        + _SCHOOL_HAPROXY.format(
            cards=len(cards),
            at_once=_AT_ONCE_HERE,
            only_the_message=_ONLY_THE_MESSAGE,
            a_tutor_is_up=up("tutors"),
            a_check_is_up=up("checks"),
            watched="".join(
                _WATCHED.format(
                    n=n,
                    tutor_port=_tutor_port(n),
                    checks_port=_checks_port(n),
                    only_the_message=_ONLY_THE_MESSAGE,
                    server=server,
                )
                for n, server in cards.items()
            ),
            tutors=tested(),
            checks=tested(" observe layer7 error-limit 1 on-error mark-down"),
            any_card="\n".join(f"    {server}" for server in cards.values()),
            test_of_the_tutor=several_cards.quoted(several_cards.TEST_OF_THE_TUTOR),
            test_of_the_checks=several_cards.quoted(several_cards.TEST_OF_THE_CHECKS),
        )
    )


def card_compose(port: int, files: str = "") -> str:
    """docker-compose.yml on the rented computer."""
    return "\n".join(
        [
            _CARD_HEAD.format(
                image=several_cards.HAPROXY_IMAGE,
                config=several_cards.CONFIG_IN_IMAGE,
                port=port,
                files=files,
            ),
            several_cards.weights_service("downloads"),
            _CARD_CHECK_MODELS.format(image=OLLAMA_IMAGE),
            several_cards.tutor_service(
                1, "0", more=_KEEPS_NOTHING.format(folders="/tmp, /root/.cache")
            ),
            several_cards.checks_service(
                "ollama",
                "0",
                own=_CARD_OLLAMA.format(
                    image=OLLAMA_IMAGE,
                    more=_KEEPS_NOTHING.format(folders="/tmp, /root/.ollama"),
                ),
            ).replace(
                "    environment:\n", "    environment:\n      OLLAMA_MODELS: /models\n"
            ),
            _CARD_NETWORKS,
        ]
    )


def card_gateway() -> str:
    """haproxy.cfg on the rented computer."""
    return (
        "# Written by scripts/rented_card.py. Lets the school in, and nobody else.\n"
        + _without_privileges(several_cards.BALANCER_BASE)
        + _CARD_HAPROXY
    )


# ---------------------------------------------------------------------------
# The keys
# ---------------------------------------------------------------------------


def write_private(path: Path, text: str) -> None:
    """A file that only its owner can read, from its first byte on."""
    path.unlink(missing_ok=True)
    with open(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as private:
        private.write(text)


def _new_pair(name: str) -> Tuple[str, str]:
    """A new key, and the certificate that shows who has it."""
    with tempfile.TemporaryDirectory() as folder:
        key, certificate = Path(folder, "key"), Path(folder, "crt")
        subprocess.run(
            [
                *("openssl", "req", "-x509", "-nodes", "-newkey", "ec"),
                *("-pkeyopt", "ec_paramgen_curve:P-256"),
                *("-keyout", str(key), "-out", str(certificate)),
                *("-days", str(_KEYS_LAST.days), "-subj", f"/CN={name}"),
                *("-addext", f"subjectAltName=DNS:{name}"),
                *("-addext", "basicConstraints=critical,CA:FALSE"),
            ],
            check=True,
            capture_output=True,
        )
        return key.read_text(), certificate.read_text()


def _last_day(certificate: Path) -> date:
    shown = subprocess.run(
        ["openssl", "x509", "-in", str(certificate), "-noout", "-enddate"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    end = datetime.strptime(shown.strip(), "notAfter=%b %d %H:%M:%S %Y %Z")
    return end.replace(tzinfo=timezone.utc).date()


def _keys(here: Path, at_the_card: Path, new: bool) -> date:
    """Make both pairs unless they are there. Returns the last day that they work."""
    files = {
        here / "school.pem",
        here / "card.crt",
        at_the_card / "card.pem",
        at_the_card / "school.crt",
    }
    if new or not all(path.exists() for path in files):
        for folder in (here, at_the_card):
            folder.mkdir(parents=True, exist_ok=True)
            folder.chmod(0o700)
        for own, other, name in (
            (here, at_the_card, "school"),
            (at_the_card, here, "card"),
        ):
            key, certificate = _new_pair(f"snflwr-{name}")
            write_private(own / f"{name}.pem", key + certificate)
            (other / f"{name}.crt").write_text(certificate, encoding="utf-8")
    return min(_last_day(here / "card.crt"), _last_day(at_the_card / "school.crt"))


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


def models(env_file: Path) -> Dict[str, str]:
    """The names of the three models in the school's settings."""
    found = dict(_MODELS)
    for line in env_file.read_text(encoding="utf-8").splitlines():
        name, equals, value = line.strip().partition("=")
        value = re.sub(r"\s+#.*$", "", value).strip().strip("\"'")
        if equals and name in found and value:
            found[name] = value
    return found


def not_set_up_yet(env_file: Path) -> str:
    return (
        f"{env_file} doesn't name the tutor (OLLAMA_DEFAULT_MODEL). Set this server up "
        "first, with enterprise/build.sh --rented-card if it has no card of its own: "
        "docs/deployment/RENTED_CARD.md says how."
    )


def _fingerprint(config: str, keys: Path) -> str:
    """Changes with what a gateway reads when it starts."""
    read = hashlib.sha256(config.encode())
    for path in sorted(keys.iterdir()):
        read.update(path.read_bytes())
    return read.hexdigest()[:16]


def write(
    addresses: List[Address],
    names: Dict[str, str],
    hours: str,
    days_off: str,
    folder: Optional[Path] = None,
    new_keys: bool = False,
) -> List[Path]:
    """Write everything for both sides, and return the files that aren't keys.

    A second address is a card that is only on while the first one is gone. It gets the
    same files.
    """
    folder = folder or FOLDER
    at_the_card = folder / "for-the-card"
    keys_end = _keys(folder / "keys", at_the_card / "keys", new_keys)
    balancer, gateway = school_balancer(addresses), card_gateway()
    files = {
        folder
        / "docker-compose.rented-card.yml": school_compose(
            len(addresses),
            hours,
            days_off,
            keys_end,
            _fingerprint(balancer, folder / "keys"),
        ),
        folder / "haproxy.cfg": balancer,
        at_the_card
        / "docker-compose.yml": card_compose(
            addresses[0][1], _fingerprint(gateway, at_the_card / "keys")
        ),
        at_the_card / "haproxy.cfg": gateway,
        at_the_card / ".env": "".join(f"{n}={v}\n" for n, v in names.items()),
    }
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
    return list(files)


def _address(text: str) -> Address:
    name, colon, port = text.partition(":")
    if not _NAME_OR_ADDRESS.fullmatch(name) or (colon and not port.isdecimal()):
        raise argparse.ArgumentTypeError(
            "write a name or an IPv4 address, such as card.example.org or "
            "203.0.113.7:8443"
        )
    number = int(port) if colon else 443
    if not 1 <= number <= 65535:
        raise argparse.ArgumentTypeError("a port goes from 1 to 65535")
    return name, number


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Set up a school server whose graphics card is rented."
    )
    parser.add_argument(
        "--address",
        type=_address,
        action="append",
        required=True,
        help="where the rented computer is reached, with :PORT if it isn't 443. Give it "
        "twice if a second card stands in when the first is gone",
    )
    parser.add_argument(
        "--hours",
        default="",
        help='when the provider has it on, such as "mon-fri 07:30-16:30" (default: always)',
    )
    parser.add_argument(
        "--days-off",
        default="",
        help='when it stays off, such as "2027-03-15/2027-03-19, 2027-05-31"',
    )
    parser.add_argument(
        "--new-keys",
        action="store_true",
        help="replace the keys on both sides, before they end or when one got out",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=ROOT / ".env.production",
        help="this server's settings (default: .env.production)",
    )
    asked = parser.parse_args(argv)
    try:
        card_hours.read_hours(asked.hours)
        card_hours.read_days_off(asked.days_off)
    except ValueError as exc:
        parser.error(str(exc))
    if asked.days_off and not asked.hours:
        parser.error("--days-off needs --hours")
    if len({port for _name, port in asked.address}) > 1:
        parser.error("both cards get the same files, so they need the same port")
    if shutil.which("openssl") is None:
        print("This needs openssl, to make the keys.", file=sys.stderr)
        return 1
    names = models(asked.env_file) if asked.env_file.is_file() else {}
    if not names.get("OLLAMA_DEFAULT_MODEL"):
        print(not_set_up_yet(asked.env_file), file=sys.stderr)
        return 1
    for path in write(
        asked.address, names, asked.hours, asked.days_off, new_keys=asked.new_keys
    ):
        print(f"Wrote {path}")
    print(
        f"\nCopy {FOLDER / 'for-the-card'} to the rented computer, with its hidden .env, "
        "and start it there:\n"
        "  docker compose up -d\n\n"
        "Then start this server with both files, and without docker-compose.gpu.yml:\n"
        "  docker compose --env-file .env.production \\\n"
        "    -f docker/compose/docker-compose.yml \\\n"
        "    -f docker/compose/rented-card/docker-compose.rented-card.yml up -d"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
