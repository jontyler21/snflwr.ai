"""Files that nobody but their owner may read, on each system.

Linux and Mac use the file mode. Windows has none: Python reports 0o666 there for
every file that can be written, and ``os.chmod`` only sets the read-only flag. What
counts is the file's access list, which it normally inherits from its folder.
"""

import os
import re
import subprocess  # nosec B404
import tempfile
from pathlib import Path

ON_WINDOWS = os.name == "nt"

_SECONDS = 30
_SYSTEM = "S-1-5-18"
# The short names of an access list for Windows itself, its administrators, who can open
# every file anyway, like root elsewhere, and whoever owns the file.
_EXPECTED = {"SY", "BA", "OW"}


class NotPrivateError(RuntimeError):
    """Others could read the file, and that can't be changed here."""


def make_private(path: Path) -> None:
    """Let only the owner read and write this file, or raise NotPrivateError."""
    if ON_WINDOWS:
        _make_private_on_windows(path)
        return
    os.chmod(path, 0o600)
    # Some mounts, such as a FAT stick or a container volume, ignore the mode.
    others = others_may_access(path)
    if others:
        raise NotPrivateError(
            f"its permissions are {others}, so others can read it. Use a disk or "
            "a volume that keeps file permissions"
        )


def others_may_access(path: Path, forbidden: int = 0o077) -> str:
    """The file's mode if it has one of the forbidden bits, otherwise nothing.

    Always nothing on Windows, where the mode doesn't say who can read a file.
    """
    if ON_WINDOWS:
        return ""
    mode = _mode_of(path) & 0o777
    return oct(mode) if mode & forbidden else ""


def _mode_of(path: Path) -> int:
    return os.stat(path).st_mode


def _make_private_on_windows(path: Path) -> None:
    try:
        me = re.search(rb"S-1-[0-9-]+", _run("whoami.exe", "/user", "/fo", "csv"))
        if me is None:
            raise OSError("whoami didn't name the user")
        _run(
            "icacls.exe",
            str(path),
            "/inheritance:r",
            "/grant:r",
            f"*{me.group().decode()}:F",
            f"*{_SYSTEM}:F",
        )
        access_list = _access_list(path)
    except (OSError, subprocess.SubprocessError) as exc:
        raise NotPrivateError(
            f"Windows can't limit who reads it ({exc}). The drive must be NTFS"
        ) from exc
    if not _only_the_owner_is_listed(access_list):
        listed = " ".join(access_list.split()[1:]) or "nothing"
        raise NotPrivateError(
            f"others can read it (access list: {listed}). The drive must be NTFS"
        )


def _run(program: str, *arguments: str) -> bytes:
    folder = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    done = subprocess.run(  # nosec B603
        [str(folder / program), *arguments],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=_SECONDS,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if done.returncode != 0:
        raise OSError(f"{program} ended with code {done.returncode}")
    return done.stdout


def _access_list(path: Path) -> str:
    """The access list in the form that is the same in every language of Windows."""
    with tempfile.TemporaryDirectory(prefix="snflwr_acl_") as folder:
        saved = Path(folder) / "list"
        _run("icacls.exe", str(path), "/save", str(saved))
        return saved.read_text(encoding="utf-16-le")


def _only_the_owner_is_listed(access_list: str) -> bool:
    # "D:P" means that nothing is inherited from the folder. An entry looks like
    # (A;;FA;;;SY), with the account at the end.
    if not re.search(r"D:P", access_list):
        return False
    accounts = {
        entry.split(";")[-1] for entry in re.findall(r"\(([^()]*)\)", access_list)
    }
    return len(accounts - _EXPECTED) == 1
