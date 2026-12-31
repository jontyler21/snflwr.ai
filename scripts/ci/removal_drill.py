#!/usr/bin/env python3
"""Prove on real containers that removing snflwr.ai takes all of it, and nothing else.

    python3 scripts/ci/removal_drill.py home|school

1. Starts a home or a school server from the compose files. The AI models and the chat
   page are small stand-ins, because only their containers, volumes and images matter here.
2. Starts another program under the same Compose project name, "compose", with a volume
   that has a name of ours.
3. Tries the removal without a terminal, and with a wrong sentence. Nothing may change.
4. Removes snflwr.ai as a person does, at a terminal.
5. Looks at what is left: everything of the other program, and nothing of ours.

Run it on a clean checkout with the image snflwr-api:latest built. It needs Docker and Linux,
and it refuses to start where snflwr.ai, or anything else called "compose", is there.
"""

from __future__ import annotations

import os
import pty
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Set

ROOT = Path(__file__).resolve().parents[2]
SENTENCE = "remove snflwr.ai and all data"
STAND_IN = """
FROM snflwr-api:latest
USER root
COPY stand_in.py /stand_in.py
RUN printf '#!/bin/sh\\nexec python /stand_in.py ollama "$@"\\n' > /usr/local/bin/ollama \\
    && chmod +x /usr/local/bin/ollama
ENV OLLAMA_HOST=0.0.0.0 SNFLWR_STAND_IN=/root/.ollama
HEALTHCHECK NONE
ENTRYPOINT []
CMD ["ollama", "serve"]
"""
STAND_INS = """
services:
  ollama:
    image: snflwr-ollama:drill
    build: !reset null
    entrypoint: !override ["ollama", "serve"]
  open-webui:
    image: snflwr-open-webui:drill
    build: !reset null
    entrypoint: !override ["python", "-m", "http.server", "8080"]
    command: !override []
    healthcheck: !override
      test: ["CMD", "true"]
      interval: 2s
"""
# "grafana-data" is a volume of our monitoring too.
OTHER_PROGRAM = """
services:
  web:
    image: redis:7.4-alpine
    container_name: other-web
    volumes: ["grafana-data:/data", "mine:/mine"]
volumes:
  grafana-data:
  mine:
"""
COMPOSE = {
    "home": ("docker/compose/docker-compose.home.yml", ".env.home"),
    "school": ("docker/compose/docker-compose.yml", ".env.production"),
}


def fail(why: str) -> None:
    raise SystemExit(f"DRILL FAILED: {why}")


def step(text: str) -> None:
    print(f"\n== {text}", flush=True)


def docker(*args: str) -> str:
    done = subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        fail(f"docker {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def there() -> Dict[str, Set[str]]:
    """What Docker holds now."""
    return {
        "containers": set(docker("ps", "-a", "--format", "{{.Names}}").split()),
        "running": set(docker("ps", "--format", "{{.Names}}").split()),
        "volumes": set(docker("volume", "ls", "-q").split()),
        "networks": set(docker("network", "ls", "--format", "{{.Name}}").split()),
        "images": set(
            docker("image", "ls", "--format", "{{.Repository}}:{{.Tag}}").split()
        ),
    }


def write_home_settings() -> None:
    names = (
        "JWT_SECRET_KEY",
        "INTERNAL_API_KEY",
        "DB_ENCRYPTION_KEY",
        "CHAT_DB_ENCRYPTION_KEY",
        "MASTER_KEY_PASSPHRASE",
        "WEBUI_SECRET_KEY",
    )
    lines = [f"{name}={secrets.token_hex(32)}" for name in names]
    lines.append("HOME_LAN_HOST=192.168.1.10")
    path = ROOT / ".env.home"
    path.touch(mode=0o600)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_school_settings() -> None:
    # The same answers as in school_stack_smoke.sh, which explains them.
    answers = ["2", "y", "school.example.org", "admin@example.org", "1", "y", "y", "3"]
    answers += ["smtp.example.org", "587", "mailer", "secret", "alerts@example.org"]
    answers += ["counselor@example.org", "counselor@example.org", "y"]
    subprocess.run(
        [sys.executable, "scripts/setup_production.py"],
        input="\n".join(answers) + "\n",
        text=True,
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        check=True,
    )
    subprocess.run(
        ["enterprise/nginx/ssl/generate-self-signed.sh"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )


def stack(kind: str, work: Path) -> List[str]:
    compose_file, env_file = COMPOSE[kind]
    return [
        *("compose", "--env-file", str(ROOT / env_file)),
        *("-f", str(ROOT / compose_file), "-f", str(work / "stand_ins.yml")),
    ]


def start(kind: str, work: Path) -> None:
    stand_in = ROOT / "scripts" / "ci" / "home_walk" / "stand_in.py"
    (work / "stand_in.py").write_bytes(stand_in.read_bytes())
    (work / "Dockerfile").write_text(STAND_IN, encoding="utf-8")
    docker("build", "-q", "-t", "snflwr-ollama:drill", str(work))
    docker("tag", "snflwr-ollama:drill", "snflwr-open-webui:drill")
    (work / "stand_ins.yml").write_text(STAND_INS, encoding="utf-8")
    if kind == "home":
        write_home_settings()
    else:
        write_school_settings()
    docker(*stack(kind, work), "up", "-d", "--quiet-pull")


def clean_up(kind: str, work: Path) -> None:
    """After a drill that failed half way. After a good one, only the other program is left."""
    env_file = ROOT / COMPOSE[kind][1]
    commands = [["compose", "-f", str(work / "compose/docker-compose.yml")]]
    if env_file.exists():
        commands.append(stack(kind, work))
    for command in commands:
        subprocess.run(
            ["docker", *command, "down", "--volumes"], capture_output=True, check=False
        )
    env_file.unlink(missing_ok=True)


def start_other_program(work: Path) -> None:
    folder = work / "compose"
    folder.mkdir()
    path = folder / "docker-compose.yml"
    path.write_text(OTHER_PROGRAM, encoding="utf-8")
    docker("compose", "-f", str(path), "up", "-d")
    for place in ("/data", "/mine"):
        docker("exec", "other-web", "sh", "-c", f"echo precious > {place}/file")


def at_a_terminal(command: List[str], answer: str) -> int:
    """Type the answer where a person would, and show what they see."""
    child, terminal = pty.fork()
    if child == 0:
        os.chdir(ROOT)
        os.execvp(command[0], command)
    seen = b""
    while True:
        try:
            part = os.read(terminal, 4096)
        except OSError:  # Linux says so when the program has ended
            break
        if not part:
            break
        seen += part
        sys.stdout.write(part.decode(errors="replace").replace("\r", ""))
        sys.stdout.flush()
        if seen.endswith(b"  > "):
            os.write(terminal, answer.encode() + b"\n")
    return os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])


def check(kind: str, before: Dict[str, Set[str]], ours: Dict[str, Set[str]]) -> None:
    left = there()
    for what in ("containers", "volumes", "networks"):
        if left[what] & ours[what]:
            fail(f"{what} are left: {sorted(left[what] & ours[what])}")
        if before[what] - left[what]:
            fail(f"{what} of others are gone: {sorted(before[what] - left[what])}")
    if images := [i for i in left["images"] if i.startswith("snflwr-")]:
        fail(f"images are left: {sorted(images)}")
    if "other-web" not in left["running"]:
        fail("the other program was stopped")
    for place in ("/data", "/mine"):
        if docker("exec", "other-web", "cat", f"{place}/file") != "precious\n":
            fail(f"the other program's {place} was changed")
    if (ROOT / COMPOSE[kind][1]).exists():
        fail("the file with the keys is left")


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in COMPOSE:
        raise SystemExit(__doc__)
    kind = sys.argv[1]
    env_file = COMPOSE[kind][1]
    first = there()
    in_use = [n for n in first["containers"] if n.startswith("snflwr-")]
    in_use += first["containers"] & {"other-web"}
    in_use += [n for n in first["volumes"] | first["networks"] if "compose_" in n]
    if in_use or (ROOT / env_file).exists():
        fail(f"something is here already: {in_use or env_file}")
    command = ["./deploy.sh", "--remove"]
    if kind == "school":
        command = [sys.executable, "scripts/remove_snflwr.py"]

    with tempfile.TemporaryDirectory(prefix="snflwr-removal-drill-") as folder:
        work = Path(folder)
        try:
            step(f"Start a {kind} server")
            start(kind, work)
            running = there()
            ours = {what: running[what] - first[what] for what in running}
            step("Start another program with the same project name")
            start_other_program(work)
            before = there()

            step("Without a terminal it does nothing")
            done = subprocess.run(
                command, cwd=ROOT, stdin=subprocess.DEVNULL, check=False
            )
            if done.returncode == 0 or there() != before:
                fail("the removal started without a person")

            step("With another sentence it does nothing")
            if at_a_terminal(command, "yes") == 0 or there() != before:
                fail("the removal started with a wrong sentence")

            step("Remove it")
            begin = time.monotonic()
            at_a_terminal(command, SENTENCE)
            print(f"It took {time.monotonic() - begin:.0f} seconds.")
            others = {what: before[what] - ours[what] for what in before}
            check(kind, others, ours)
        finally:
            clean_up(kind, work)
    print(f"\nPASS: the {kind} server is gone, and the other program is as it was.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
