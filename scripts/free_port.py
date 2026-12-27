#!/usr/bin/env python3
"""Make sure that a port is free before start_snflwr uses it.

    python scripts/free_port.py 39150 --stop-earlier-snflwr
    python scripts/free_port.py 3000

The start scripts run this for the port of the server and the port of the chat page.
With --stop-earlier-snflwr it ends a snflwr.ai server that is still running, because its
window was closed for example. It never touches any other program: a parent may have
something else on that port. It then says which program that is.

Exit codes: 0 the port is free, 1 another program uses it.
"""

from __future__ import annotations

import argparse
import socket
import sys
import time
from pathlib import Path
from typing import List

import psutil

ROOT = Path(__file__).resolve().parent.parent

# A server finishes the answers in progress before it ends
# (API_SHUTDOWN_TIMEOUT_SECONDS), and Docker needs a moment to give a port back.
STOP_SECONDS = 30
RELEASE_SECONDS = 10


def in_use(port: int) -> bool:
    """Whether a program answers on the port of this computer."""
    for family, address in (
        (socket.AF_INET, "127.0.0.1"),
        (socket.AF_INET6, "::1"),
    ):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as probe:
                probe.settimeout(1)
                if probe.connect_ex((address, port)) == 0:
                    return True
        except OSError:  # no IPv6 on this computer
            continue
    return False


def listeners(port: int) -> List[psutil.Process]:
    """The programs that wait for connections on the port.

    A browser with a page of that port open isn't one of them. Programs of other
    users can't be seen, so an empty list doesn't mean that the port is free.
    """
    found = []
    for process in psutil.process_iter():
        try:
            connections = process.net_connections(kind="tcp")
        except (psutil.Error, OSError):
            continue
        if any(
            c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port
            for c in connections
        ):
            found.append(process)
    return found


def is_snflwr(process: psutil.Process) -> bool:
    """Whether this is snflwr.ai's own server, or a worker that outlived it."""
    try:
        command = process.cmdline()
        if "api.server" in command:
            return True
        return (
            any("multiprocessing" in part for part in command)
            and Path(process.cwd()) == ROOT
        )
    except (psutil.Error, OSError):
        return False


def stop(processes: List[psutil.Process]) -> None:
    """End these programs and what they started, first by asking them to."""
    everything = {}
    for process in processes:
        try:
            for one in [process, *process.children(recursive=True)]:
                everything[one.pid] = one
        except psutil.Error:
            continue
    # The server ends its own workers. Windows has no way to ask it, so all end at once.
    for process in everything.values() if psutil.WINDOWS else processes:
        try:
            process.terminate()
        except psutil.Error:
            continue
    _, left = psutil.wait_procs(list(everything.values()), timeout=STOP_SECONDS)
    for process in left:
        try:
            process.kill()
        except psutil.Error:
            continue
    psutil.wait_procs(left, timeout=5)


def _names(processes: List[psutil.Process]) -> str:
    names = []
    for process in processes:
        try:
            names.append(f"{process.name()} (process {process.pid})")
        except psutil.Error:
            continue
    return ", ".join(names)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("port", type=int)
    parser.add_argument(
        "--stop-earlier-snflwr",
        action="store_true",
        help="end a snflwr.ai server that is still running on the port",
    )
    args = parser.parse_args(argv)

    if args.stop_earlier_snflwr:
        earlier = [process for process in listeners(args.port) if is_snflwr(process)]
        if earlier:
            print("snflwr.ai is still running from before. Stopping it first...")
            stop(earlier)

    give_up = time.monotonic() + RELEASE_SECONDS
    while in_use(args.port):
        if time.monotonic() > give_up:
            who = _names(listeners(args.port)) or "another program"
            print(
                f"ERROR: snflwr.ai needs port {args.port}, but {who} uses it.\n"
                "Close that program and start snflwr.ai again.",
                file=sys.stderr,
            )
            return 1
        time.sleep(0.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
