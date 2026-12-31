#!/usr/bin/env python3
"""Remove snflwr.ai from a home server or a school server, with all of its data.

    ./deploy.sh --remove                       a home server
    python3 scripts/remove_snflwr.py           a school server (or a home server)
    python3 scripts/remove_snflwr.py --show    only list what would be removed

The guide is docs/guides/REMOVING.md. The install for one computer (start_snflwr) and
Kubernetes are removed differently, and the guide has their steps.

What this must never do:

* **Start by accident.** It lists everything first and then waits for a sentence typed at a
  terminal. No option skips that, so no script and no scheduled job can start it.
* **Touch what snflwr.ai did not make.** Containers, volumes and networks count only with a
  name from this file *and* the label that Docker Compose gave them. "compose" is a common
  project name, so a volume with a common name, such as ``postgres-data``, also has to be
  tied to this install (see ``Finder._volumes``). What isn't certain stays, and is listed at
  the end. Nothing is removed by force, and the programs that were downloaded stay too.
* **Say anything about a report of harm.** The person at the keyboard may be the one a child
  wrote about. Emails to the safety contact get time to go out first, the time is always the
  same, and every word here is the same for every family.

The file with the keys goes last: if something fails half way, the rest can still be opened.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]

CONFIRMATION = "remove snflwr.ai and all data"

PROJECT = "com.docker.compose.project"
SERVICE = "com.docker.compose.service"
VOLUME = "com.docker.compose.volume"
NETWORK = "com.docker.compose.network"

# The database volume of a home server and of a school server. Each install has one of them.
MAIN_VOLUMES = {"snflwr-home-data": "home", "snflwr-data": "school"}

# Every volume of the files in docker/compose, with what a family or a school calls it.
# tests/test_remove_snflwr.py compares this list with those files.
VOLUMES = {
    "snflwr-home-data": "profiles, saved chats, keys and backups",
    "snflwr-data": "keys and settings",
    "postgres-data": "profiles, saved chats and chat sign-ins (the database)",
    "snflwr-backups": "backups",
    "open-webui-data": "the chat page's own copy of the chats, and uploaded files",
    "snflwr-vault-data": "Study Vault notes",
    "snflwr-home-logs": "log files",
    "snflwr-logs": "log files",
    "chat-sessions-data": "who is signed in to the chat page",
    "redis-data": "work in progress",
    "postgres-tls": "the database's certificate",
    "snflwr-gateway-data": "the certificate for phones and tablets",
    "ollama-data": "the AI models, about 35 GB, with any you added yourself",
    "tutor-weights": "the AI model for several graphics cards",
    "snflwr-caddy-data": "certificates of the learning tools",
    "snflwr-caddy-config": "settings of the learning tools",
    "snflwr-voice-cache": "the voice that reads aloud",
    "snflwr-uptime-data": "the status page",
    "prometheus-data": "monitoring",
    "alertmanager-data": "monitoring",
    "grafana-data": "monitoring",
}
NETWORKS = (
    "snflwr-frontend-net",
    "snflwr-backend-net",
    "snflwr-chat-sessions-net",
    "snflwr-net",
    "snflwr-ollama-net",
)
# Built on this computer from this folder. Everything else was downloaded.
IMAGES = ("snflwr-api", "snflwr-open-webui", "snflwr-ollama", "snflwr-whiteboard")

# Compose puts the old container's number in front while it makes a new one.
_CONTAINER = re.compile(r"^(?:[0-9a-f]{12}_)?snflwr-[a-z0-9-]+$")
# One `docker compose up` makes its volumes within seconds.
_TOGETHER = timedelta(minutes=2)

# The parts that children and parents open. Stopped first, so that nobody writes into data
# that is about to go.
_FRONT_DOORS = ("snflwr-gateway", "snflwr-nginx", "snflwr-proxy", "snflwr-frontend")
# These can reach a copy of the backups in another place.
_BACKUP_CONTAINERS = ("snflwr-backup-cron", "snflwr-celery-worker")
# As in scripts/backup_database.py.
_REMOTE = re.compile(r"^[A-Za-z0-9_-]+:[A-Za-z0-9_./-]*$")

ENV_FILES = (".env.home", ".env.production")
RENEWAL_JOB = Path("/etc/cron.daily/certbot-renew")

# Longer than safety/finish_up.py ever takes.
_FINISH_TIMEOUT_S = 15 * 60


class Docker:
    """The ``docker`` program."""

    def run(
        self, *args: str, timeout: Optional[float] = 600
    ) -> "subprocess.CompletedProcess[str]":
        return subprocess.run(
            ["docker", *args],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )

    def ask(self, *args: str) -> str:
        """The answer to a question. Without one, this install can't be judged."""
        result = self.run(*args)
        if result.returncode != 0:
            raise CannotGoOn(f"Docker said: {result.stderr.strip()}")
        return result.stdout

    def inspect(self, kind: str, names: Sequence[str]) -> List[Dict[str, Any]]:
        """Details of the things that still exist by now."""
        found = []
        for name in names:
            result = self.run(kind, "inspect", name)
            if result.returncode == 0:
                found.extend(json.loads(result.stdout))
        return found


class CannotGoOn(Exception):
    """Said to the person at the keyboard, before anything was changed."""


@dataclass
class Thing:
    name: str
    what: str = ""
    why: str = ""  # why it stays


@dataclass
class Found:
    """What belongs to one install, and what looks like it and may not."""

    project: str
    kind: str
    containers: List[str] = field(default_factory=list)
    running: List[str] = field(default_factory=list)
    volumes: List[Thing] = field(default_factory=list)
    networks: List[str] = field(default_factory=list)
    images: List[str] = field(default_factory=list)
    files: List[Thing] = field(default_factory=list)
    unsure: List[Thing] = field(default_factory=list)  # volumes
    copies: List[Thing] = field(default_factory=list)  # files that a person made
    downloaded: List[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.containers or self.volumes or self.networks or self.images)


# --- finding -----------------------------------------------------------------------------


class Finder:
    """Looks at Docker once, and tells this install's things from everything else."""

    def __init__(self, docker: Docker):
        self._docker = docker
        self.containers = docker.inspect(
            "container", docker.ask("ps", "--all", "--quiet", "--no-trunc").split()
        )
        self.volumes = docker.inspect(
            "volume", docker.ask("volume", "ls", "--quiet").split()
        )
        self.networks = docker.inspect(
            "network", docker.ask("network", "ls", "--quiet", "--no-trunc").split()
        )

    def projects(self) -> Dict[str, str]:
        """The Compose projects that are an install of snflwr.ai, and which kind."""
        found = {}
        for volume in self.volumes:
            labels = volume.get("Labels") or {}
            kind = MAIN_VOLUMES.get(labels.get(VOLUME, ""))
            if kind and PROJECT in labels:
                found[labels[PROJECT]] = kind
        for container in self.containers:
            labels = _labels(container)
            if _name(container) == "snflwr-api" and PROJECT in labels:
                found.setdefault(labels[PROJECT], "")
        return found

    def find(self, project: str, kind: str) -> Found:
        ours = [c for c in self.containers if self._is_ours(c, project)]
        found = Found(project, kind)
        found.containers = sorted(_name(c) for c in ours)
        found.running = sorted(
            _name(c) for c in ours if (c.get("State") or {}).get("Running")
        )
        self._volumes(found, ours)
        self._networks(found)
        self._images(found, ours)
        return found

    @staticmethod
    def _is_ours(container: Dict[str, Any], project: str) -> bool:
        labels = _labels(container)
        return (
            labels.get(PROJECT) == project
            and SERVICE in labels
            and bool(_CONTAINER.match(_name(container)))
        )

    def _volumes(self, found: Found, ours: List[Dict[str, Any]]) -> None:
        """Sort the volumes with one of our names into ours and not certain.

        Another project may be called "compose" too, and have a "grafana-data". So a volume
        without snflwr in its name has to be used by one of our containers, and be no older
        than the install, or be made in the same moment as one that has it.
        """
        named = {f"{found.project}_{key}": key for key in VOLUMES}
        volumes = {v["Name"]: v for v in self.volumes if v["Name"] in named}
        our_names = {_name(c) for c in ours}
        used_by_us = {m for c in ours for m in _mounted(c)}
        made = [
            when
            for name, volume in volumes.items()
            if "snflwr" in named[name]
            and self._has_our_labels(volume, found.project, named[name])
            and (when := _when(volume.get("CreatedAt"))) is not None
        ]
        for name, volume in sorted(volumes.items()):
            key = named[name]
            others = sorted(
                _name(c)
                for c in self.containers
                if name in _mounted(c) and _name(c) not in our_names
            )
            why = ""
            if others:
                why = f"another program uses it: {', '.join(others)}"
            elif not self._has_our_labels(volume, found.project, key):
                why = "it was not made by snflwr.ai's setup"
            elif "snflwr" not in key:
                when = _when(volume.get("CreatedAt"))
                if when is None or not made:
                    why = "nothing shows who made it"
                elif when < min(made) - _TOGETHER:
                    why = "it is older than snflwr.ai on this computer"
                elif name not in used_by_us and not any(
                    abs(when - other) <= _TOGETHER for other in made
                ):
                    why = "another program with the same project name may have made it"
            thing = Thing(name, VOLUMES[key], why)
            (found.unsure if why else found.volumes).append(thing)

    @staticmethod
    def _has_our_labels(volume: Dict[str, Any], project: str, key: str) -> bool:
        labels = volume.get("Labels") or {}
        return labels.get(PROJECT) == project and labels.get(VOLUME) == key

    def _networks(self, found: Found) -> None:
        names = {f"{found.project}_{key}": key for key in NETWORKS}
        for network in self.networks:
            labels = network.get("Labels") or {}
            key = names.get(network["Name"])
            if (
                key
                and labels.get(PROJECT) == found.project
                and labels.get(NETWORK) == key
            ):
                found.networks.append(network["Name"])
        found.networks.sort()

    def _images(self, found: Found, ours: List[Dict[str, Any]]) -> None:
        listed = self._docker.ask(
            "image", "ls", "--format", "{{.Repository}}:{{.Tag}}"
        ).split()
        found.images = sorted(i for i in listed if i.rpartition(":")[0] in IMAGES)
        found.downloaded = sorted(
            {
                image
                for c in ours
                if (image := (c.get("Config") or {}).get("Image", ""))
                and image.rpartition(":")[0] not in IMAGES
            }
        )


def _name(container: Dict[str, Any]) -> str:
    return str(container.get("Name", "")).lstrip("/")


def _labels(container: Dict[str, Any]) -> Dict[str, str]:
    return (container.get("Config") or {}).get("Labels") or {}


def _mounted(container: Dict[str, Any]) -> List[str]:
    return [
        m["Name"]
        for m in container.get("Mounts") or []
        if m.get("Type") == "volume" and m.get("Name")
    ]


def _when(text: Optional[str]) -> Optional[datetime]:
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else None


# --- files on this computer --------------------------------------------------------------


def find_files(root: Path, kind: str, tmp: Path) -> Tuple[List[Thing], List[Thing]]:
    """The files that snflwr.ai wrote, and those next to them that a person made.

    The keys come last (see the top of this file).
    """
    files = [
        Thing(str(path), what)
        for path, what in (
            (root / "logs" / "gpu_watchdog.log", "log of the graphics card check"),
            (root / "logs" / ".gpu_watchdog.last", "log of the graphics card check"),
            (tmp / "snflwr_gpu_watchdog.last", "log of the graphics card check"),
        )
        if path.is_file()
    ]
    files += [
        Thing(str(path), "a copy of the chats from an earlier upgrade")
        for path in sorted(tmp.glob("snflwr-owui-webui.db.pre-upgrade.*.bak"))
        if path.is_file()
    ]
    other = {"home": ".env.production", "school": ".env.home"}.get(kind)
    copies: List[Thing] = []
    for name in ENV_FILES:
        for path in sorted(root.glob(f"{name}*"), reverse=True):
            if path.name == f"{name}.example" or not path.is_file():
                continue
            # `sed -i.bak` in deploy.sh leaves the second one when it is interrupted.
            if path.name in (name, f"{name}.bak") and name != other:
                files.append(Thing(str(path), "settings, passwords and keys"))
            else:
                copies.append(Thing(str(path), "it holds passwords and keys"))
    for path in sorted(root.glob("snflwr-backups*")):
        copies.append(Thing(str(path), "it looks like a copy of the backups"))
    return files, copies


def read_settings(path: Path) -> Dict[str, str]:
    settings = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    for line in text.splitlines():
        name, equals, value = line.strip().partition("=")
        if equals and re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            settings[name] = value.strip().strip("\"'")
    return settings


def renewal_job(root: Path, path: Path = RENEWAL_JOB) -> Optional[str]:
    """The school's domain, when the job that renews its certificate is this install's."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if f"{root}/docker/compose/docker-compose.yml" not in text:
        return None
    domain = re.search(r"/etc/letsencrypt/live/([A-Za-z0-9.-]+)/", text)
    return domain.group(1) if domain else ""


# --- removing ----------------------------------------------------------------------------


class Removal:
    """One run, from the list to the last file."""

    def __init__(
        self,
        docker: Docker,
        root: Path = ROOT,
        tmp: Optional[Path] = None,
        ask: Callable[[str], str] = input,
        renewal: Path = RENEWAL_JOB,
    ):
        self.docker = docker
        self.root = root
        self.tmp = tmp or Path(tempfile.gettempdir())
        self.ask = ask
        self.renewal = renewal
        self.failed: List[Thing] = []

    def look(self, project: Optional[str]) -> Found:
        finder = Finder(self.docker)
        projects = finder.projects()
        if project is not None:
            if project not in projects:
                raise CannotGoOn(f"There is no snflwr.ai with the name {project} here.")
            chosen = project
        elif len(projects) > 1:
            raise CannotGoOn(
                "There is more than one snflwr.ai here. Choose one with --project: "
                + ", ".join(sorted(projects))
            )
        else:
            chosen = next(iter(projects), "compose")
        kind = projects.get(chosen) or self._kind_by_settings()
        found = finder.find(chosen, kind)
        found.files, found.copies = find_files(self.root, kind, self.tmp)
        return found

    def look_again(self, before: Found) -> Found:
        """What is left. Nothing may be there any more to recognize the install by."""
        found = Finder(self.docker).find(before.project, before.kind)
        found.files, found.copies = find_files(self.root, before.kind, self.tmp)
        return found

    def _kind_by_settings(self) -> str:
        there = [n for n in ENV_FILES if (self.root / n).is_file()]
        if len(there) != 1:
            return ""
        return "home" if there[0] == ".env.home" else "school"

    def settings(self, kind: str) -> Dict[str, str]:
        name = ".env.production" if kind == "school" else ".env.home"
        return read_settings(self.root / name)

    # Each step says what it does. None of them uses force.

    def stop_front_doors(self, found: Found) -> None:
        for name in _FRONT_DOORS:
            if name in found.running:
                self.docker.run("stop", name)

    def finish_up(self, found: Found) -> bool:
        """Let the harm check read what waits, and emails go out. See safety/finish_up.py.

        False when snflwr.ai doesn't run. What happened in it stays unsaid.
        """
        if "snflwr-api" not in found.running:
            return False
        command = ("exec", "-u", "snflwr", "snflwr-api")
        try:
            self.docker.run(
                *command, "python", "-m", "safety.finish_up", timeout=_FINISH_TIMEOUT_S
            )
        except subprocess.TimeoutExpired:
            pass  # the removal was asked for, and doesn't depend on a mail server
        return True

    def remove(self, found: Found) -> None:
        if found.running:
            print("  Stopping snflwr.ai...")
            self.docker.run("stop", *found.running, timeout=900)
        # -v takes the unnamed volumes of these containers along, and no other.
        self._remove("containers", ["rm", "-v"], found.containers)
        self._remove("networks", ["network", "rm"], found.networks)
        # The one that shows whose the others are goes last, and only after them, so that
        # a second run still finds everything.
        mine = [v.name for v in found.volumes]
        mine.sort(key=lambda name: ("snflwr" in name, name))
        last = [f"{found.project}_{key}" for key in MAIN_VOLUMES]
        self._remove("data", ["volume", "rm"], [n for n in mine if n not in last])
        if not self.failed:
            self._remove("database", ["volume", "rm"], [n for n in mine if n in last])
            self._remove("programs", ["image", "rm"], found.images)
        self._remove_watchdog()
        if self.failed:
            print("  The files with the keys stay until everything else is gone.")
            return
        for thing in found.files:
            self._remove_file(Path(thing.name), thing.what)
        try:
            (self.root / "logs").rmdir()
        except OSError:
            pass  # not there, or it holds something else

    def _remove(self, what: str, command: List[str], names: Sequence[str]) -> None:
        if not names:
            return
        print(f"  Removing the {what}...")
        for name in names:
            result = self.docker.run(*command, name)
            error = result.stderr.strip()
            if result.returncode != 0 and "no such" not in error.lower():
                reason = error.splitlines()[-1] if error else "Docker gave no reason"
                self.failed.append(Thing(name, what, reason))

    def _remove_watchdog(self) -> None:
        """The check of the graphics card, in the crontab or a systemd timer."""
        script = self.root / "scripts" / "install_gpu_watchdog.sh"
        if not script.is_file():
            return
        result = subprocess.run(
            ["env", "SNFLWR_GPU_WATCHDOG=off", "bash", str(script)],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode != 0:
            self.failed.append(
                Thing(
                    "the graphics card check",
                    "scheduled job",
                    "run  SNFLWR_GPU_WATCHDOG=off scripts/install_gpu_watchdog.sh",
                )
            )

    def _remove_file(self, path: Path, what: str) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            self.failed.append(Thing(str(path), what, exc.strerror or str(exc)))

    # Copies of the backups in another place, such as a cloud drive.

    def offhost_remote(self, found: Found) -> Optional[str]:
        settings = self.settings(found.kind)
        if settings.get("OFFHOST_BACKUP_ENABLED", "").lower() != "true":
            return None
        remote = settings.get("RCLONE_REMOTE", "")
        return remote if _REMOTE.match(remote) else None

    def offhost(
        self, found: Found, remote: str, action: str
    ) -> "Optional[subprocess.CompletedProcess[str]]":
        """Run rclone for the backups there, or None when no container can."""
        container = next((c for c in _BACKUP_CONTAINERS if c in found.running), None)
        if container is None:
            return None
        config = self.settings(found.kind).get("RCLONE_CONFIG", "")
        if not config and found.kind == "school":
            config = "/etc/rclone/rclone.conf"
        command = ["rclone", action, remote, "--max-depth", "1"]
        command += ["--include", "snflwr_*"]
        command += ["--config", config] if config else []
        try:
            return self.docker.run("exec", "-u", "snflwr", container, *command)
        except subprocess.TimeoutExpired:
            return None


# --- the conversation --------------------------------------------------------------------


def heading(text: str) -> None:
    print(f"\n  {text}\n  {'-' * len(text)}")


def show(found: Found) -> None:
    where = {"home": "home server", "school": "school server"}.get(found.kind, "server")
    heading(f"What will be removed from this {where}")
    for volume in found.volumes:
        print(f"    {volume.name}\n        {volume.what}")
    for name in found.containers:
        print(f"    {name} (program)")
    for name in found.networks:
        print(f"    {name} (network)")
    for name in found.images:
        print(f"    {name} (program built here)")
    for file in found.files:
        print(f"    {file.name}\n        {file.what}")
    if found.unsure:
        heading("What stays, because it may not be snflwr.ai's")
        _show(found.unsure)
        if any(v.why.startswith("another program with") for v in found.unsure):
            print("    To be certain, start snflwr.ai once and run this again.")
    if found.copies:
        heading("What stays, because you or somebody else made it")
        _show(found.copies)


def _show(things: Sequence[Thing]) -> None:
    for thing in things:
        print(
            f"    {thing.name}\n        {'; '.join(filter(None, (thing.what, thing.why)))}"
        )


BEFORE = """
  This deletes every profile, chat, note, safety record, account and backup on this
  computer. Nobody can bring them back, and neither can we.

  Before you go on:
    - Save what you want to keep. In the parent dashboard, open Children and use
      Export. A school first asks its own lawyer which records it has to keep, and
      answers any open request to see a student's records.
    - Tell the children that the tutor is going away, and who helps them now: they can
      call or text 988 at any time, or call Childhelp at 1-800-422-4453.
    - Tell the adult who gets the reports of harm that no more emails will come.
"""

# The same for everybody, because nobody may learn from it whether an email waits.
NOT_RUNNING = """
    - snflwr.ai isn't running. Alerts that could not be sent before it stopped are lost
      with it. Start it first if you want them to go out.
"""

AFTER = """
    - Emails that were sent. They are in the mailboxes of the people who got them, and
      your mail provider may keep a copy in the mailbox that sent them.
    - Files that somebody saved: exports, printed password slips, and copies of the
      backups or the keys on another disk or a USB stick.
    - Copies of this whole computer, such as Time Machine, a disk image or a snapshot.
"""


def confirm(ask: Callable[[str], str]) -> bool:
    print("  To go on, type this sentence and press Enter. Anything else stops here.\n")
    print(f"    {CONFIRMATION}\n")
    try:
        return " ".join(ask("  > ").split()) == CONFIRMATION
    except EOFError:
        return False


def ask_about_copies(removal: Removal, found: Found, remote: str) -> bool:
    """Should the copies of the backups in another place go too? Not unless they say so."""
    listed = removal.offhost(found, remote, "lsf")
    if listed is None or listed.returncode != 0:
        print(f"\n  Copies of the backups may also be at {remote}. They can't be")
        print("  reached from here right now, so they stay.")
        return False
    count = len(listed.stdout.split())
    if not count:
        return False
    print(f"\n  There are also {count} files with backups at {remote}.")
    print("  If another snflwr.ai saves its backups in the same place, answer no.")
    try:
        answer = removal.ask("  Delete these files too? Type yes or no: ")
    except EOFError:
        return False
    return answer.strip().lower() == "yes"


def report(removal: Removal, found: Found, left: Found, remote: Optional[str]) -> int:
    """What stays, and what the person still has to do. The exit code."""
    if removal.failed:
        heading("NOT REMOVED")
        for thing in removal.failed:
            print(f"    {thing.name}\n        {thing.why}")
        print(
            "\n  Your data is not completely gone. Fix the reason and run this again."
        )
    if left.unsure:
        heading("Still here, for you to check")
        _show(left.unsure)
        print(
            "\n  If one of these is snflwr.ai's, it can hold data about children. Delete it:"
        )
        print("    docker volume rm NAME")
    if left.copies:
        heading("Still here, because you or somebody else made it")
        _show(left.copies)
    if not removal.failed:
        heading("snflwr.ai and its data are removed")
    heading("What is still somewhere else")
    print(AFTER.strip("\n"))
    if remote:
        print(f"    - The backups at {remote}. Nothing deletes them by age any more.")
        print(f'      rclone delete {shlex.quote(remote)} --include "snflwr_*"')
    print(
        "    - Deleted data can sometimes be recovered from a disk. Before you give the"
    )
    print("      computer away, erase the whole disk, unless it was encrypted.")

    heading("What you still have to do")
    if found.kind != "school":
        print(
            "    - Take the certificate off each phone, tablet and laptop. It is called"
        )
        print("      snflwr.ai Home. docs/guides/REMOVING.md has the steps.")
    domain = renewal_job(removal.root, removal.renewal)
    if domain is not None:
        print("    - Stop the job that renews the certificate, and delete that:")
        print(f"      sudo rm {removal.renewal}")
        if domain:
            print(f"      sudo certbot delete --cert-name {domain}")
    print(
        "    - Delete the mailbox or the app password that snflwr.ai used, if nothing"
    )
    print("      else needs it.")
    if found.downloaded:
        print(
            "    - These programs were downloaded and hold no data. Other software may"
        )
        print("      use them too. To delete them:")
        print(f"      docker image rm {' '.join(found.downloaded)}")
    if not removal.failed:
        print(
            "    - Last, delete the snflwr.ai folder, if you keep nothing else in it:"
        )
        print(f"      cd ~ && rm -rf {shlex.quote(str(removal.root))}")
    print()
    return 1 if removal.failed or left.unsure else 0


def run(removal: Removal, project: Optional[str], only_show: bool) -> int:
    found = removal.look(project)
    if found.is_empty and not found.files:
        print("\n  There is no home server or school server of snflwr.ai here.")
        if found.unsure:
            print(
                "  These have a name that it uses. If they are left from it, delete them"
            )
            print("  with  docker volume rm NAME:")
            _show(found.unsure)
        print("  Did you start it with start_snflwr? See docs/guides/REMOVING.md.\n")
        return 0
    show(found)
    if only_show:
        print("\n  Nothing was changed.\n")
        return 0
    if not sys.stdin.isatty():
        raise CannotGoOn("Run this in a terminal. It has to ask you before it deletes.")
    heading("PLEASE READ")
    print(BEFORE.strip("\n"))
    if "snflwr-api" not in found.running:
        print(NOT_RUNNING.strip("\n"))
    print()
    if not confirm(removal.ask):
        print("\n  Stopped. Nothing was changed.\n")
        return 1

    # Asked before anything goes, because only the running containers can reach them.
    remote = removal.offhost_remote(found)
    delete_copies = bool(remote) and ask_about_copies(removal, found, str(remote))

    heading("Removing snflwr.ai")
    print("  Closing the chat page...")
    removal.stop_front_doors(found)
    if "snflwr-api" in found.running:
        print(
            "  Finishing work that is under way. This always takes two minutes, and up to"
        )
        print("  ten more while messages wait for their safety check...")
        removal.finish_up(found)
    if delete_copies and remote:
        print(f"  Deleting the backups at {remote}...")
        deleted = removal.offhost(found, remote, "delete")
        if deleted is not None and deleted.returncode == 0:
            remote = None
        else:
            print("  That didn't work, so they are still there.")
    removal.remove(found)
    return report(removal, found, removal.look_again(found), remote)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Remove snflwr.ai from a home or school server, with all its data."
    )
    parser.add_argument(
        "--show", action="store_true", help="only list what would be removed"
    )
    parser.add_argument(
        "--project", help="the Compose project, if there is more than one snflwr.ai"
    )
    args = parser.parse_args(argv)
    try:
        return run(Removal(Docker()), args.project, args.show)
    except FileNotFoundError:
        print("\n  Docker is not installed here, so there is no server to remove.\n")
        return 1
    except CannotGoOn as problem:
        print(f"\n  {problem}\n", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n\n  Stopped. Run it again to go on.\n")
        return 130


if __name__ == "__main__":
    sys.exit(main())
