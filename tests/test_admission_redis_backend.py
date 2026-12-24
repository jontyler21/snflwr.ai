"""Inference slots shared through Redis, for API copies that share no disk.

The SQLite table makes `slots=N` true for one machine. In Kubernetes each API pod
has its own disk, so three pods with one slot each would put three turns on a GPU
that holds one. These tests run against a real Redis because the guarantee lives
in a server-side script.
"""

import asyncio
import contextvars
import shutil
import socket
import subprocess
import time

import pytest
import redis

from core.inference import admission
from core.inference.admission import Admission, _RedisSlots
from core.inference.base import EngineOverloaded


@pytest.fixture(scope="module")
def redis_server(tmp_path_factory):
    binary = shutil.which("redis-server")
    if not binary:
        pytest.skip("redis-server is not installed")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen(
        [
            binary,
            *("--port", str(port), "--bind", "127.0.0.1"),
            *("--save", "", "--appendonly", "no"),
            *("--dir", str(tmp_path_factory.mktemp("redis"))),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = redis.Redis(port=port, decode_responses=True)
    try:
        for _ in range(100):
            try:
                client.ping()
                break
            except redis.ConnectionError:
                time.sleep(0.05)
        yield client
    finally:
        client.close()
        process.terminate()
        process.wait(timeout=10)


@pytest.fixture
def client(redis_server):
    redis_server.flushall()
    return redis_server


def _slots(client, lease_s=60.0):
    return _RedisSlots(lambda: client, lease_s=lease_s)


async def _turn(pod):
    """A turn from another student.

    A fresh context, because a call made inside a running turn counts as part of
    that turn and takes no slot of its own.
    """

    async def run():
        async with pod.slot():
            return pod.stats()

    return await asyncio.create_task(run(), context=contextvars.Context())


def _admission(client, monkeypatch, *, wait_s=0.3, lease_s=60.0):
    """One API pod: its own Admission, sharing only Redis with the others."""
    monkeypatch.setattr(
        admission, "_shared_slots", lambda: _slots(client, lease_s=lease_s)
    )
    return Admission(max_concurrent=1, queue_wait_s=wait_s, max_queue=10)


def test_capacity_is_shared_between_instances(client):
    pod_a, pod_b = _slots(client), _slots(client)
    held = pod_a.reserve(1)
    assert held
    assert pod_b.reserve(1) is None

    pod_a.release(held)
    assert pod_b.reserve(1)


def test_more_slots_admit_more_turns(client):
    slots = _slots(client)
    assert [bool(slots.reserve(2)) for _ in range(3)] == [True, True, False]


def test_a_dead_pods_slot_is_freed_after_its_lease(client):
    _slots(client, lease_s=0.2).reserve(1)
    survivor = _slots(client)
    assert survivor.reserve(1) is None
    time.sleep(0.25)
    assert survivor.reserve(1)


def test_renewing_keeps_the_slot_past_its_first_lease(client):
    holder = _slots(client, lease_s=0.4)
    held = holder.reserve(1)
    for _ in range(3):
        time.sleep(0.2)
        holder.renew(held)
    assert _slots(client).reserve(1) is None


def test_renewing_after_release_does_not_take_the_slot_back(client):
    slots = _slots(client)
    held = slots.reserve(1)
    slots.release(held)
    slots.renew(held)
    assert slots.reserve(1)


def test_an_idle_key_expires(client):
    slots = _slots(client, lease_s=0.2)
    slots.reserve(1)
    time.sleep(0.3)
    assert client.keys("*") == []


def test_unreachable_redis_admits_instead_of_refusing_a_child():
    dead = redis.Redis(port=1, socket_connect_timeout=0.2)
    slots = _RedisSlots(lambda: dead, lease_s=60.0)
    held = slots.reserve(1)
    assert held is not None
    slots.renew(held)
    slots.release(held)


def test_disabled_while_there_is_no_client():
    assert _RedisSlots(lambda: None, lease_s=60.0).enabled is False


@pytest.mark.asyncio
async def test_two_pods_do_not_run_turns_at_the_same_time(client, monkeypatch):
    pod_a = _admission(client, monkeypatch)
    pod_b = _admission(client, monkeypatch)
    async with pod_a.slot():
        with pytest.raises(EngineOverloaded):
            await _turn(pod_b)
    assert (await _turn(pod_b))["cross_process"] is True


@pytest.mark.asyncio
async def test_a_turn_longer_than_the_lease_keeps_its_slot(client, monkeypatch):
    pod_a = _admission(client, monkeypatch, lease_s=0.4)
    pod_b = _admission(client, monkeypatch, wait_s=0.1)
    async with pod_a.slot():
        await asyncio.sleep(1.0)
        with pytest.raises(EngineOverloaded):
            await _turn(pod_b)


@pytest.mark.asyncio
async def test_a_failed_turn_gives_its_slot_back(client, monkeypatch):
    pod = _admission(client, monkeypatch)
    with pytest.raises(ValueError):
        async with pod.slot():
            raise ValueError("model error")
    assert _slots(client).reserve(1)


def test_backend_is_chosen_by_setting(monkeypatch, tmp_path):
    monkeypatch.setenv("INFERENCE_SLOT_DB", str(tmp_path / "slots.db"))
    monkeypatch.delenv("INFERENCE_SLOT_BACKEND", raising=False)
    assert isinstance(admission._shared_slots(), admission._SharedSlots)
    monkeypatch.setenv("INFERENCE_SLOT_BACKEND", "redis")
    assert isinstance(admission._shared_slots(), admission._RedisSlots)


def test_unknown_backend_is_refused(monkeypatch):
    monkeypatch.setenv("INFERENCE_SLOT_BACKEND", "postgres")
    with pytest.raises(ValueError, match="INFERENCE_SLOT_BACKEND"):
        admission._shared_slots()
