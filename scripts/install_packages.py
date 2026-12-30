#!/usr/bin/env python3
"""Install the Python packages that snflwr.ai needs, if they aren't what it needs now.

    venv/bin/python scripts/install_packages.py

The start scripts run this at every start, so that an update gets the packages of the
new version. The list that was installed last is remembered inside the virtual
environment, and nothing happens while requirements.txt is the same. It runs before any
package is there, so it uses only what comes with Python.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

REQUIREMENTS = Path(__file__).resolve().parent.parent / "requirements.txt"
REMEMBERED = "snflwr-packages.sha256"


def main() -> int:
    if sys.prefix == sys.base_prefix:
        print("This has to run with the Python in the venv folder.", file=sys.stderr)
        return 2
    remembered = Path(sys.prefix) / REMEMBERED
    wanted = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    try:
        if remembered.read_text(encoding="ascii").strip() == wanted:
            return 0
    except (OSError, UnicodeDecodeError):
        pass  # the first time

    print("Installing Python packages. This can take a few minutes...", flush=True)
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check", "install", "-q"]
    done = subprocess.run([*pip, "-r", str(REQUIREMENTS)], check=False)
    if done.returncode != 0:
        print(
            "ERROR: The Python packages could not be installed. Check the internet "
            "connection\nand the free disk space, and then run this again.",
            file=sys.stderr,
        )
        return 1
    remembered.write_text(wanted + "\n", encoding="ascii")
    print("Python packages installed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
