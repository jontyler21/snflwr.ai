"""Proves Sentinel failover + app reconnect end-to-end against real containers.

Brings up 1 master + 2 replicas + 3 sentinels (docker-compose.sentinel-ci.yml),
connects via the app's Sentinel client, kills the master, and asserts a replica
is promoted and the client transparently reconnects to the new master.
"""

import os
import subprocess
import time

import pytest

pytest.importorskip("redis")
pytestmark = pytest.mark.integration

COMPOSE = [
    "docker",
    "compose",
    "-p",  # else it shares the project, and its networks, with an installed snflwr.ai
    "snflwr-sentinel-test",
    "-f",
    "docker/compose/docker-compose.sentinel-ci.yml",
]
PASSWORD = "ci_redis_pw"
SENTINELS = ("sentinel-1", "sentinel-2", "sentinel-3")


def _run(env, *args):
    return subprocess.run([*COMPOSE, *args], capture_output=True, text=True, env=env)


def _master_connected_slaves(env):
    out = _run(
        env,
        "exec",
        "-T",
        "redis-master",
        "redis-cli",
        "-a",
        PASSWORD,
        "--no-auth-warning",
        "info",
        "replication",
    )
    for line in out.stdout.splitlines():
        if line.strip().startswith("connected_slaves:"):
            return int(line.split(":", 1)[1].strip())
    return 0


def _sentinel_count(env, sentinel, field):
    """A counter from one sentinel's own view of the master, 0 if absent."""
    out = _run(
        env,
        "exec",
        "-T",
        sentinel,
        "redis-cli",
        "-p",
        "26379",
        "-a",
        PASSWORD,
        "--no-auth-warning",
        "sentinel",
        "master",
        "mymaster",
    )
    toks = out.stdout.split()
    return int(toks[toks.index(field) + 1]) if field in toks else 0


def _wait_until(fn, target, what, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if fn() >= target:
                return
        except Exception:  # noqa: BLE001 - containers still coming up
            pass
        time.sleep(3)
    raise RuntimeError(f"timed out waiting for {what} (>= {target})")


@pytest.fixture(scope="module")
def sentinel_stack():
    env = {**os.environ, "REDIS_PASSWORD": PASSWORD}
    subprocess.run([*COMPOSE, "up", "-d"], check=True, env=env)
    try:
        # Wait for sentinels to agree on a master (bounded).
        deadline = time.time() + 60
        while time.time() < deadline:
            out = subprocess.run(
                [
                    *COMPOSE,
                    "exec",
                    "-T",
                    "sentinel-1",
                    "redis-cli",
                    "-p",
                    "26379",
                    "-a",
                    PASSWORD,
                    "--no-auth-warning",
                    "sentinel",
                    "get-master-addr-by-name",
                    "mymaster",
                ],
                capture_output=True,
                text=True,
                env=env,
            )
            if out.returncode == 0 and out.stdout.strip():
                break
            time.sleep(2)
        else:
            raise RuntimeError("Sentinels never reported a master")
        # Wait until replicas have attached AND every sentinel has discovered
        # them and its two peers. Each sentinel learns the replicas from its own
        # INFO poll of the master, every 10 seconds, so one can know them while
        # the others do not. If the master dies in that window, the others can
        # win the failover election with no replica to promote, and the client
        # sees "No master found for 'mymaster'" until it gives up.
        _wait_until(lambda: _master_connected_slaves(env), 2, "master connected_slaves")
        for field in ("num-slaves", "num-other-sentinels"):
            _wait_until(
                lambda field=field: min(
                    _sentinel_count(env, name, field) for name in SENTINELS
                ),
                2,
                f"{field} on every sentinel",
            )
        yield env
    finally:
        subprocess.run([*COMPOSE, "down", "-v"], env=env)


def _cache(monkeypatch):
    from config import system_config

    monkeypatch.setattr(system_config, "REDIS_ENABLED", True)
    monkeypatch.setattr(system_config, "REDIS_SENTINEL_ENABLED", True)
    monkeypatch.setattr(system_config, "REDIS_SENTINEL_MASTER", "mymaster")
    monkeypatch.setattr(system_config, "REDIS_PASSWORD", PASSWORD)
    monkeypatch.setenv("REDIS_ENABLED", "true")
    monkeypatch.setenv(
        "REDIS_SENTINEL_HOSTS", "localhost:26379,localhost:26380,localhost:26381"
    )
    from utils.cache import RedisCache

    return RedisCache(
        enabled=True,
        use_sentinel=True,
        sentinel_master="mymaster",
        sentinel_hosts=[
            ("localhost", 26379),
            ("localhost", 26380),
            ("localhost", 26381),
        ],
        password=PASSWORD,
    )


def test_sentinel_failover_reconnects(sentinel_stack, monkeypatch):
    env = sentinel_stack
    cache = _cache(monkeypatch)
    client = cache.get_client()
    assert client is not None
    client.set("ha_probe", "before")
    assert client.get("ha_probe") == "before"

    # Kill the master; Sentinel should promote a replica within ~5-10s.
    subprocess.run([*COMPOSE, "kill", "redis-master"], check=True, env=env)

    deadline = time.time() + 90
    last_err = None
    while time.time() < deadline:
        try:
            # master_for() transparently re-resolves the promoted master.
            cache.get_client().set("ha_probe", "after")
            if cache.get_client().get("ha_probe") == "after":
                return  # reconnected to the new master
        except Exception as e:  # noqa: BLE001 - retry until failover completes
            last_err = e
        time.sleep(2)
    raise AssertionError(f"client did not reconnect after failover: {last_err}")
