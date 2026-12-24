"""One email when a safety model stops or recovers, not one per process.

Found on 2026-12-23 on a home server: each start sent the owner nine copies of
"Safety classifier recovered", one per process, though nothing had been wrong.
"""

import threading
from unittest.mock import MagicMock, patch

import pytest

from safety.disclosure_health import AVAILABLE, UNAVAILABLE, DisclosureCheckHealth
from safety.pipeline.classifier import _SemanticClassifier
from utils import once, shared_state
from utils.cache import RedisCache
from utils.shared_state import SharedState

# conftest.py replaces it during a test.
_REAL_WIDEST_STORE = shared_state.widest_store


@pytest.fixture
def shared(tmp_path, monkeypatch):
    """The file that eight workers on one server share."""
    store = SharedState(str(tmp_path / "s.db"), secret=b"x")
    monkeypatch.setattr(shared_state, "widest_store", lambda: store)
    return store


@pytest.fixture
def email():
    with patch("core.email_service.email_service") as service:
        yield service.send_operator_alert


def _subjects(email):
    return [c.kwargs["subject"] for c in email.call_args_list]


def _worker(models=("granite4.1-guardian:8b-q4_K_M",)):
    """A process starting, with the real constructor."""
    client = MagicMock()
    client.check_connection.return_value = (True, "0.30.9")
    client.list_models.return_value = (True, [{"name": m} for m in models], None)
    with patch("utils.ollama_client.OllamaClient", return_value=client):
        clf = _SemanticClassifier()
    clf.alert_if_unavailable()
    return clf


# --- the safety model ----------------------------------------------------------


def test_a_normal_start_sends_nothing(shared, email):
    for _ in range(9):
        assert _worker().available
    email.assert_not_called()


def test_an_outage_and_its_end_send_one_email_each(shared, email):
    workers = [_worker() for _ in range(8)]
    for w in workers:
        w._transition_state("degraded")
    assert _subjects(email) == ["Safety classifier degraded"]
    for w in workers:
        w._transition_state("available")
    assert _subjects(email)[1:] == ["Safety classifier recovered"]


def test_a_second_outage_is_reported_too(shared, email):
    w = _worker()
    for state in ("degraded", "available", "degraded", "available"):
        w._transition_state(state)
    assert len(_subjects(email)) == 4


def test_a_start_without_the_model_and_its_recovery_send_one_email_each(shared, email):
    workers = [_worker(models=()) for _ in range(8)]
    assert _subjects(email) == ["Safety classifier DISABLED"]
    for w in workers:
        w._transition_state("available")
    assert _subjects(email)[1:] == ["Safety classifier recovered"]


def test_a_failing_mail_server_does_not_stop_the_check(shared, email):
    email.side_effect = OSError("no mail server")
    w = _worker()
    w._transition_state("degraded")
    w._transition_state("available")
    assert w.available


# --- the disclosure check ------------------------------------------------------


@pytest.fixture
def healths(shared):
    record, alert = MagicMock(), MagicMock()
    workers = [
        DisclosureCheckHealth(recorder=record, alerter=alert) for _ in range(8)
    ]
    return workers, record, alert


def test_a_missing_disclosure_model_sends_one_email_from_all_workers(healths):
    workers, _record, alert = healths
    for w in workers:
        w.model_missing("gemma4:e4b")
    assert alert.call_count == 1
    for w in workers:
        w.model_present()
    assert [c.args[0] for c in alert.call_args_list] == [
        "Disclosure check is missing messages",
        "Disclosure check is running again",
    ]


def test_every_worker_reports_the_same_state(healths):
    """/health said "available" in 10 of 12 requests with the model removed."""
    workers, _record, _alert = healths
    for w in workers:
        w.model_present()
    workers[3].turn_not_checked("p1", "HTTP 404")
    assert {w.status()["state"] for w in workers} == {UNAVAILABLE}
    assert len({w.status()["since"] for w in workers}) == 1
    workers[5].turn_checked()
    assert {w.status()["state"] for w in workers} == {AVAILABLE}


def test_a_child_gets_one_row_an_hour_from_all_workers(healths):
    workers, record, _alert = healths
    for w in workers:
        w.turn_not_checked("p1", "HTTP 404")
    workers[0].turn_not_checked("p2", "HTTP 404")
    assert [c.args[0] for c in record.call_args_list] == ["p1", "p2"]


def test_a_check_that_comes_and_goes_sends_one_warning_an_hour(healths):
    workers, _record, alert = healths
    for w in workers:
        w.turn_not_checked("p1", "timeout")
        w.turn_checked()
    warnings = [c for c in alert.call_args_list if "missing" in c.args[0]]
    assert len(warnings) == 1


# --- the claim -----------------------------------------------------------------


def test_only_one_of_many_simultaneous_claims_wins(shared):
    barrier, won = threading.Barrier(8), []

    def _claim():
        barrier.wait()
        if once.claim("k", 60):
            won.append(1)

    threads = [threading.Thread(target=_claim) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(won) == 1


def test_a_claim_expires_and_can_be_given_back(shared):
    now = [1000.0]
    shared._now = lambda: now[0]
    assert once.claim("k", 60) and not once.claim("k", 60)
    now[0] += 61
    assert once.claim("k", 60) and not once.claim("k", 60)
    once.release("k")
    assert once.claim("k", 60)


def test_a_broken_store_repeats_a_warning_rather_than_losing_it(monkeypatch):
    store = MagicMock()
    store.set_if_absent.side_effect = OSError("disk full")
    monkeypatch.setattr(shared_state, "widest_store", lambda: store)
    assert once.claim("k", 60)
    assert not once.claim("k", 60)  # still once in this process


def test_redis_sets_the_key_and_its_expiry_in_one_step():
    cache = RedisCache.__new__(RedisCache)
    cache.enabled = True
    cache._client = MagicMock()
    cache._client.set.side_effect = [True, None]
    assert cache.set_if_absent("k", "1", 60) is True
    assert cache.set_if_absent("k", "1", 60) is False
    assert cache._client.set.call_args.kwargs == {"nx": True, "ex": 60}


def test_without_redis_or_a_file_the_process_keeps_its_own_record(monkeypatch):
    from utils import cache

    monkeypatch.setattr(cache.cache, "enabled", False)
    monkeypatch.setattr(shared_state, "get_shared_state", lambda: None)
    assert _REAL_WIDEST_STORE() is shared_state.process_state


def test_redis_is_used_only_while_it_works(shared, monkeypatch):
    from utils import cache

    monkeypatch.setattr(shared_state, "get_shared_state", lambda: shared)
    working = MagicMock(enabled=True, is_degraded=False)
    monkeypatch.setattr(cache, "cache", working)
    assert _REAL_WIDEST_STORE() is working
    working.is_degraded = True
    assert _REAL_WIDEST_STORE() is shared
