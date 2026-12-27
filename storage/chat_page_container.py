# storage/chat_page_container.py
"""
Reaches the chat page's data where it lives in a Docker volume that is not mounted here.

An install started with start_snflwr runs snflwr.ai on the computer itself and only Open
WebUI in Docker. Its accounts, chats and uploaded files are in a volume that no program
outside Docker can read. So a short-lived container with the same volume and the same
image copies them to a folder, where scripts/backup_database.py saves them as in every
other install, and puts a restored folder back.
"""

import json
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
from pathlib import Path
from typing import Any, List, Optional, Tuple

from storage.app_data_backup import AppDataBackupError
from utils.logger import get_logger

logger = get_logger(__name__)

DATA_FOLDER = "/app/backend/data"
# The files that were uploaded can be many. A container that hangs must still end.
_TIMEOUT_SECONDS = 1800.0
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

# SQLite's own copy, because a copy of the file misses what is still in its -wal file.
_SAVE = """
import os, sqlite3, sys, tarfile, tempfile

data = sys.argv[1]
db = os.path.join(data, "webui.db")
uploads = os.path.join(data, "uploads")

def plain_only(member):
    return member if member.isfile() or member.isdir() else None

with tempfile.TemporaryDirectory() as folder:
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as out:
        if os.path.isfile(db):
            copy = os.path.join(folder, "webui.db")
            reader = sqlite3.connect(db, timeout=30)
            writer = sqlite3.connect(copy)
            reader.backup(writer)
            writer.close()
            reader.close()
            out.add(copy, "webui.db")
        if os.path.isdir(uploads):
            out.add(uploads, "uploads", filter=plain_only)
"""

# Everything is written next to the old data first, so that a transfer that breaks off
# changes nothing. A -wal file belongs to the database that it was written for.
_PUT_BACK = """
import os, shutil, sys, tarfile

data, kind = sys.argv[1:3]
staging = os.path.join(data, ".snflwr-restore")
shutil.rmtree(staging, ignore_errors=True)
os.mkdir(staging, 0o700)
try:
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as saved:
        saved.extractall(staging, filter="data")
    incoming = os.path.join(staging, kind)
    current = os.path.join(data, kind)
    if not os.path.exists(incoming):
        sys.exit("nothing arrived")
    if kind == "webui.db":
        for suffix in ("-wal", "-shm", "-journal"):
            if os.path.exists(current + suffix):
                os.remove(current + suffix)
        os.replace(incoming, current)
    else:
        replaced = os.path.join(staging, "replaced")
        if os.path.exists(current):
            os.rename(current, replaced)
        os.rename(incoming, current)
finally:
    shutil.rmtree(staging, ignore_errors=True)
"""


def _docker() -> str:
    program = shutil.which("docker")
    if program is None:
        raise AppDataBackupError("the program docker was not found")
    return program


def _inspect(container: str) -> Tuple[str, bool]:
    """The image of the container, and whether it is running."""
    if not _NAME.match(container):
        raise AppDataBackupError(f"not the name of a container: {container!r}")
    try:
        done = subprocess.run(
            [_docker(), "container", "inspect", container],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AppDataBackupError(f"Docker does not answer: {exc}") from exc
    if done.returncode != 0:
        raise AppDataBackupError(
            f"the chat page's container {container} cannot be reached: "
            f"{done.stderr.strip() or 'docker gave no reason'}"
        )
    found = json.loads(done.stdout)[0]
    return str(found["Image"]), bool(found["State"]["Running"])


def _command(container: str, image: str, script: str, *arguments: str) -> List[str]:
    """Python in the chat page's own image, with its volume and without a network."""
    command = [_docker(), "run", "--rm", "--interactive", "--network", "none"]
    command += ["--volumes-from", container, "--entrypoint", "python", image]
    return [*command, "-c", script, DATA_FOLDER, *arguments]


class _Run:
    """A container whose input or output is a stream. Raises if it did not succeed."""

    def __init__(self, command: List[str], sending: bool) -> None:
        self._errors = tempfile.TemporaryFile()
        try:
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE if sending else subprocess.DEVNULL,
                stdout=subprocess.DEVNULL if sending else subprocess.PIPE,
                stderr=self._errors,
            )
        except OSError as exc:
            self._errors.close()
            raise AppDataBackupError(f"docker cannot be started: {exc}") from exc
        self.stream: Any = self._process.stdin if sending else self._process.stdout
        self._late = False
        self._timer = threading.Timer(_TIMEOUT_SECONDS, self._give_up)
        self._timer.daemon = True
        self._timer.start()

    def _give_up(self) -> None:
        self._late = True
        self._process.kill()

    def __enter__(self) -> "_Run":
        return self

    def __exit__(self, kind: Any, problem: Optional[BaseException], _: Any) -> None:
        try:
            try:
                self.stream.close()
            except OSError as exc:  # the container ended before it had read it all
                problem = problem or exc
            if problem is not None and not isinstance(problem, _STREAM_ERRORS):
                self._process.kill()
            status = self._process.wait()
            reason = self._reason()
        finally:
            self._timer.cancel()
            self._errors.close()
        if problem is not None and not isinstance(problem, _STREAM_ERRORS):
            return
        if self._late:
            raise AppDataBackupError("copying the chat page's data took too long")
        if status != 0:
            raise AppDataBackupError(f"the chat page's data: {reason}") from problem
        if problem is not None:
            raise AppDataBackupError(
                f"the chat page's data did not arrive whole: {problem}"
            ) from problem

    def _reason(self) -> str:
        self._errors.seek(0)
        lines = self._errors.read().decode("utf-8", "replace").strip().splitlines()
        return lines[-1] if lines else "docker gave no reason"


_STREAM_ERRORS = (tarfile.TarError, OSError, EOFError)


def fetch(container: str, folder: Path) -> None:
    """Copy webui.db and the uploads into `folder`. The chat page can stay in use."""
    image, _ = _inspect(container)
    with _Run(_command(container, image, _SAVE), sending=False) as run:
        with tarfile.open(fileobj=run.stream, mode="r|") as archive:
            archive.extractall(folder, filter="data")
        # Until its end, or the container can't finish writing.
        while run.stream.read(1 << 16):
            pass


def put_back(container: str, folder: Path, name: str) -> None:
    """Replace `name` (webui.db or uploads) by the one in `folder`."""
    if name not in ("webui.db", "uploads"):
        raise ValueError(f"not part of the chat page's data: {name}")
    image, _ = _inspect(container)
    with _Run(_command(container, image, _PUT_BACK, name), sending=True) as run:
        with tarfile.open(fileobj=run.stream, mode="w|") as archive:
            archive.add(folder / name, name, filter=_owned_by_root)


def _owned_by_root(member: tarfile.TarInfo) -> tarfile.TarInfo:
    """As Open WebUI's image writes it, not as the person who restores it."""
    member.uid = member.gid = 0
    member.uname = member.gname = "root"
    return member


def refuse_while_running(container: str) -> None:
    """A database can't be replaced under a program that has it open."""
    if _inspect(container)[1]:
        raise AppDataBackupError(
            f"the chat page is running. Stop it first: docker stop {container}"
        )
