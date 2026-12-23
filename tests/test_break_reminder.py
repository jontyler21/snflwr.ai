"""Tests for the hourly "take a break, this is an AI" reminder.

Washington HB 2225 and Connecticut Public Act 26-15 (both in force 2027-01-01)
require a minor to be told at least once an hour that the chatbot is not human.
California SB 243 (Bus. & Prof. Code §22602(c)(2)) requires the same notice plus a
prompt to take a break at least every three hours. One hourly notice carrying both
meets all three.

The interval is shorter than an hour because the notice rides on a reply: it goes
out with the first reply after the interval, and that reply has to land in time.
"""

import pytest

from api.routes.ollama_proxy import break_reminder as br


class _Clock:
    def __init__(self, t: float = 1_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock():
    return _Clock()


@pytest.fixture
def rem(clock):
    r = br.BreakReminder(
        interval_seconds=3 * 3600, idle_reset_seconds=1800, cache=None, use_shared=False
    )
    r._now = clock
    return r


def _chat_for(rem, clock, seconds, step=600):
    """Simulate continuous turns every `step` seconds; return the due times."""
    fired = []
    end = clock.t + seconds
    while clock.t <= end:
        if rem.due("p1"):
            fired.append(clock.t)
        clock.t += step
    return fired


def test_first_turn_is_not_due(rem):
    # Session start is covered by the persistent disclosure banner.
    assert rem.due("p1") is False


def test_fires_once_at_three_hours_of_continuous_chat(rem, clock):
    start = clock.t
    fired = _chat_for(rem, clock, 3 * 3600 + 1200)
    assert len(fired) == 1
    assert fired[0] - start >= 3 * 3600


def test_recurs_every_three_hours(rem, clock):
    start = clock.t
    fired = _chat_for(rem, clock, 9 * 3600 + 600)
    assert len(fired) == 3
    gaps = [b - a for a, b in zip([start] + fired, fired)]
    # Never later than one turn step past the statutory 3 hours.
    assert all(3 * 3600 <= g <= 3 * 3600 + 600 for g in gaps)


def test_idle_gap_starts_a_new_stretch(rem, clock):
    rem.due("p1")
    clock.t += 2 * 3600
    rem.due("p1")
    clock.t += 1801  # a real break
    assert rem.due("p1") is False
    clock.t += 1.5 * 3600
    assert rem.due("p1") is False  # only 1.5h into the new stretch


def test_children_are_tracked_independently(rem, clock):
    start = clock.t
    fired = {"p1": [], "p2": []}
    while clock.t <= start + 4 * 3600 + 600:
        if rem.due("p1"):
            fired["p1"].append(clock.t - start)
        if clock.t >= start + 3600 and rem.due("p2"):  # p2 starts an hour later
            fired["p2"].append(clock.t - start)
        clock.t += 600
    assert len(fired["p1"]) == 1 and 3 * 3600 <= fired["p1"][0] < 3 * 3600 + 600
    assert len(fired["p2"]) == 1 and 4 * 3600 <= fired["p2"][0] < 4 * 3600 + 600


@pytest.mark.parametrize(
    "configured, effective",
    [
        (None, 50 * 60),
        ("garbage", 50 * 60),
        ("0", 50 * 60),
        ("1800", 1800),
        ("3600", 3600),
        ("10800", 3600),  # the old three-hour value can no longer be configured
    ],
)
def test_interval_is_never_longer_than_an_hour(monkeypatch, configured, effective):
    if configured is None:
        monkeypatch.delenv("BREAK_REMINDER_INTERVAL_S", raising=False)
    else:
        monkeypatch.setenv("BREAK_REMINDER_INTERVAL_S", configured)
    assert br._interval_from_env() == effective


def test_default_interval_puts_a_reminder_in_every_hour(clock, monkeypatch):
    """A child who writes every ten minutes sees one at least once an hour."""
    monkeypatch.delenv("BREAK_REMINDER_INTERVAL_S", raising=False)
    r = br.BreakReminder(cache=None, use_shared=False)
    r._now = clock
    start = clock.t
    fired = _chat_for(r, clock, 4 * 3600)
    gaps = [b - a for a, b in zip([start] + fired, fired)]
    assert len(fired) >= 4
    assert max(gaps) <= 3600


def test_cache_failure_falls_back_to_local_state(clock):
    class _Broken:
        def get(self, *a, **k):
            raise RuntimeError("redis down")

        def set(self, *a, **k):
            raise RuntimeError("redis down")

    r = br.BreakReminder(
        interval_seconds=3 * 3600, idle_reset_seconds=1800, cache=_Broken()
    )
    r._now = clock
    fired = _chat_for(r, clock, 3 * 3600 + 600)
    assert len(fired) == 1  # still enforced — an outage must not silence it


def test_uses_shared_cache_when_available(clock):
    class _Dict:
        def __init__(self):
            self.d = {}

        def get(self, key, namespace="x"):
            return self.d.get((namespace, key))

        def set(self, key, value, ttl=None, namespace="x"):
            self.d[(namespace, key)] = value
            return True

    shared = _Dict()
    a = br.BreakReminder(
        interval_seconds=3 * 3600, idle_reset_seconds=1800, cache=shared
    )
    b = br.BreakReminder(
        interval_seconds=3 * 3600, idle_reset_seconds=1800, cache=shared
    )
    a._now = b._now = clock
    start = clock.t
    fired = []
    for i in range(20):  # workers alternate every 10 minutes
        if (a if i % 2 else b).due("p1"):
            fired.append(clock.t - start)
        clock.t += 600
    assert shared.d  # state lived in the shared store
    assert fired == [3 * 3600]  # one reminder, on time, despite switching workers


def test_reminder_text_has_every_statutory_element():
    from safety.compliance_screen import scan

    text = br.REMINDER_TEXT.lower()
    assert "break" in text  # California
    # "artificially generated and not human" (California, Washington, Colorado)
    assert "artificially generated" in text and "not a human" in text
    assert "ai" in text and "computer program" in text  # in words a child knows
    assert not scan(br.REMINDER_TEXT)


def test_with_reminder_prefixes_text():
    out = br.with_reminder("Here is the answer.")
    assert out.startswith(br.REMINDER_TEXT)
    assert out.endswith("Here is the answer.")
