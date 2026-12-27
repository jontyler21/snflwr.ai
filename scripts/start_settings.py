#!/usr/bin/env python3
"""Give an install that starts with start_snflwr the secrets of its own that it lacks.

The start scripts run this before anything else reads the settings. It adds a line to
.env for each value that is missing and never changes one that is there:

- MASTER_KEY_PASSPHRASE locks the key to names, emails and chats. Without it a backup
  can't contain that key, and nobody could read the backup on another computer.
- WEBUI_SECRET_KEY signs the chat page's logins.
- INTERNAL_API_KEY is what snflwr.ai's own programs show the API. With email turned on
  the API doesn't start without it (validate_production_security in config.py).

deploy.sh does the same for the home install with Docker.
"""

import os
import secrets
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# This program is the answer to that warning.
warnings.filterwarnings("ignore", message="INTERNAL_API_KEY not set")

import config  # noqa: E402 - it also loads .env into the environment

_WRAPPED_KEY = b"snflwr-wrapped-v1:"
_MEANING = {
    "MASTER_KEY_PASSPHRASE": "Opens the key to names, emails and chats, here and in "
    "backups. Never change it.",
    "WEBUI_SECRET_KEY": "Signs the logins of the chat page.",
    "INTERNAL_API_KEY": "What snflwr.ai's own programs show the API.",
}


def missing() -> list[str]:
    names = [name for name in _MEANING if not os.getenv(name, "").strip()]
    if "MASTER_KEY_PASSPHRASE" in names and _key_is_locked():
        # It was made with a passphrase that is no longer here. A new one can't open it.
        names.remove("MASTER_KEY_PASSPHRASE")
        print(
            "WARNING: MASTER_KEY_PASSPHRASE is missing, and the encryption key needs the "
            "one it was locked with. Put your copy of it back into .env.",
            file=sys.stderr,
        )
    return names


def _key_is_locked() -> bool:
    key_file = Path(config.system_config.APP_DATA_DIR) / ".encryption_key"
    try:
        with open(key_file, "rb") as key:
            return key.read(len(_WRAPPED_KEY)) == _WRAPPED_KEY
    except FileNotFoundError:
        return False


def add(names: list[str], env_file: Path) -> None:
    lines = [
        line
        for name in names
        for line in (f"# {_MEANING[name]}", f"{name}={secrets.token_urlsafe(32)}")
    ]
    descriptor = os.open(env_file, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "r+b") as env:
        env.seek(0)
        before = env.read()
        # One write, so that a full disk doesn't leave half a secret behind.
        gap = b"" if not before or before.endswith(b"\n") else b"\n"
        env.write(gap + ("\n".join(["", *lines]) + "\n").encode("utf-8"))
        env.flush()
        os.fsync(env.fileno())


def main() -> int:
    env_file = ROOT / ".env"
    names = missing()
    if not names:
        return 0
    try:
        add(names, env_file)
    except OSError as exc:
        print(f"ERROR: {env_file} can't be written: {exc}", file=sys.stderr)
        return 1
    print(f"Added to .env: {', '.join(names)}")
    print(
        "Keep a copy of .env in a safe place, but not together with the backups. "
        "Without it a backup can't be read on another computer."
    )
    # Imported only now: the package logs to the screen, and most starts add nothing.
    from utils import private_files

    try:
        private_files.make_private(env_file)
    except private_files.NotPrivateError as exc:
        print(f"WARNING: others may be able to read .env: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
