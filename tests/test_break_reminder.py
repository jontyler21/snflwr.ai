"""Tests for telling a child that the tutor is an AI: at the start, hourly, on request.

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
        if rem.notice_for("p1") == br.REMINDER_TEXT:
            fired.append(clock.t)
        clock.t += step
    return fired


def test_the_first_reply_says_it_is_an_ai(rem, clock):
    """Washington HB 2225 §3: "at the beginning of the interaction". Open WebUI only
    draws its banner on a new, empty chat, so a reopened chat has no other notice."""
    assert rem.notice_for("p1") == br.NOTICE_TEXT
    clock.t += 60
    assert rem.notice_for("p1") == ""


@pytest.mark.parametrize(
    "question",
    [
        "are you a real person?",
        "Are you human",
        "r u real",
        "are you actually a robot?",
        "ARE YOU AN AI???",
        "wait, are you alive",
        "am I talking to a person?",
        "is this a bot or a real person",
        "do you have feelings?",
        "you're not real, are you?",
        "what are you?",
        "who are you",
        "are you a boy or a girl",
    ],
)
def test_asking_gets_a_fixed_answer_whatever_the_model_says(rem, clock, question):
    """Colorado HB 26-1263 and Washington HB 2225: also when the child asks."""
    rem.notice_for("p1")
    clock.t += 60
    assert rem.notice_for("p1", question) == br.NOTICE_TEXT


@pytest.mark.parametrize(
    "question",
    [
        "is pi a real number?",
        "are you sure?",
        "are you really sure the answer is 12",
        "how does a robot see?",
        "who are the main characters",
        "what are you doing in step 2?",
        "is a virus alive?",
        "do robots have feelings in the book?",
        "",
        None,
    ],
)
def test_schoolwork_is_not_taken_for_that_question(rem, clock, question):
    rem.notice_for("p1")
    clock.t += 60
    assert rem.notice_for("p1", question) == ""


def test_only_one_notice_leads_a_reply(rem, clock):
    rem.notice_for("p1")
    for _ in range(6):
        clock.t += 1700
        notice = rem.notice_for("p1", "are you human?")
        assert notice == br.NOTICE_TEXT
    clock.t += 1700
    assert rem.notice_for("p1", "are you human?") == br.REMINDER_TEXT


def test_a_failure_tells_the_child_rather_than_staying_silent(rem):
    def _broken():
        raise RuntimeError("no clock")

    rem._now = _broken
    assert rem.notice_for("p1") == br.NOTICE_TEXT


@pytest.mark.parametrize("notice", ["NOTICE_TEXT", "REMINDER_TEXT"])
def test_the_model_does_not_read_notices_back(notice):
    """Seeing them in its own earlier replies, it would start writing them itself."""
    text = getattr(br, notice)
    messages = [
        {"role": "user", "content": "what is 2+2"},
        {"role": "assistant", "content": f"{text}\n\n2 + 2 is 4."},
        {"role": "user", "content": text},
    ]
    sent = br.without_notices(messages)
    assert sent[1] == {"role": "assistant", "content": "2 + 2 is 4."}
    assert sent[0] is messages[0] and sent[2] is messages[2]
    assert messages[1]["content"].startswith(text)  # the caller's list is unchanged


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
    assert len(_chat_for(rem, clock, 3 * 3600 - 600)) == 0
    clock.t += 1801  # a real break, and perhaps another chat reopened
    assert rem.notice_for("p1") == br.NOTICE_TEXT
    clock.t += 600
    assert _chat_for(rem, clock, 1.5 * 3600) == []  # counted from the new stretch


def test_children_are_tracked_independently(rem, clock):
    start = clock.t
    fired = {"p1": [], "p2": []}
    while clock.t <= start + 4 * 3600 + 600:
        if rem.notice_for("p1") == br.REMINDER_TEXT:
            fired["p1"].append(clock.t - start)
        # p2 starts an hour later
        if clock.t >= start + 3600 and rem.notice_for("p2") == br.REMINDER_TEXT:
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
        if (a if i % 2 else b).notice_for("p1") == br.REMINDER_TEXT:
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


def test_start_notice_has_every_statutory_element():
    from safety.compliance_screen import scan

    text = br.NOTICE_TEXT.lower()
    assert "artificially generated" in text and "not a human" in text
    assert "ai" in text and "computer program" in text
    assert not scan(br.NOTICE_TEXT)
