"""What the app does about a graphics card that is rented and stands somewhere else.

This server does the safety checks itself while the card is slow, off or gone, so its own
models are kept ready and watched, too. The card follows a timetable. Being off outside of
it is no fault, and being on is one.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from api.routes.metrics import PrometheusMetrics
from api.routes.ollama_proxy import chat, warm_up
from config import system_config
from core import card_watch, model_servers
from core.proxy_messages import HELP_ANY_TIME, TUTOR_OFF_MESSAGE
from safety.disclosure_semantic import DISCLOSURE_MODEL
from tests.test_several_cards import (  # noqa: F401 - fixtures
    GUARD,
    Cards,
    _run_until,
    cards,
    clock,
    told,
)

SPARE = "http://ollama:11434"
TUTORS = ("http://cards:8101", "http://cards:8102")
CHECKS = ("http://cards:11501", "http://cards:11502")
CHEAP, FULL_PRICE = {TUTORS[0], CHECKS[0]}, {TUTORS[1], CHECKS[1]}
BOTH = {GUARD, DISCLOSURE_MODEL}


class Rented(Cards):
    """Two cards, of which one is on, and the Ollama of this server."""

    def __init__(self):
        super().__init__()
        self.checks = (*CHECKS, SPARE)
        self.loaded = {server: set(BOTH) for server in self.checks}
        self.installed = {server: set(BOTH) for server in self.checks}
        self.read_ahead = {server: [] for server in self.checks}
        self.version = {}
        self.down = set(FULL_PRICE)
        self.limits = {}

    def reply(self, request):
        server = f"{request.url.scheme}://{request.url.host}:{request.url.port}"
        path = request.url.path
        if server in TUTORS and server not in self.down:
            if path == "/v1/chat/completions":
                return self.write(server, request)
            return httpx.Response(200)
        if path == "/on" and server not in self.down:
            assert server != SPARE
            return httpx.Response(204)
        if path == "/api/generate":
            self.limits[server] = request.extensions["timeout"]["read"]
        reply = super().reply(request)
        if path != "/api/tags":
            return reply
        models = [
            {**model, "digest": self.version.get(server, "sha256:1")}
            for model in reply.json()["models"]
        ]
        return httpx.Response(200, json={"models": models})


def _at(text):
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo("America/Chicago"))


@pytest.fixture
def rented(cards, clock, monkeypatch):  # noqa: F811
    fake = Rented()
    cards.reply = fake.reply  # what the client of the other tests asks
    cards.loaded = fake.loaded
    for name, value in {
        "CARD_TUTOR_SERVERS": TUTORS,
        "CARD_CHECK_SERVERS": CHECKS,
        "SPARE_CHECK_SERVER": SPARE,
        "CARD_IS_RENTED": True,
        "CARD_HOURS": "mon-fri 08:00-15:00",
        "CARD_DAYS_OFF": "",
        "CARD_KEYS_END": "2030-01-01",
        "HOUSEHOLD_TIMEZONE": "America/Chicago",
    }.items():
        monkeypatch.setattr(system_config, name, value)
    clock.now = _at("2027-01-11T10:00").timestamp()
    return fake


def _status():
    return {(c["card"], c["part"]): c["up"] for c in card_watch.status()}


class TestLoading:
    async def test_this_server_has_the_safety_models_loaded_too(self, rented):
        for models in rented.loaded.values():
            models.clear()
        await _run_until(
            warm_up.keep_ready(),
            lambda: rented.loaded[SPARE] == BOTH == rented.loaded[CHECKS[0]],
        )

    async def test_the_check_after_an_install_asks_this_server(
        self, rented, monkeypatch
    ):
        monkeypatch.setattr(warm_up, "_BETWEEN_TRIES_S", 0)
        rented.loaded[SPARE].clear()
        assert await warm_up.load_all(5) == {}
        assert rented.loaded[SPARE] == BOTH

    async def test_it_names_this_server(self, rented, monkeypatch):
        monkeypatch.setattr(warm_up, "_BETWEEN_TRIES_S", 0)
        guard = warm_up_guard()
        guard.warm_up.side_effect = lambda: model_servers.ollama_url() != SPARE
        assert list(await warm_up.load_all(5)) == [f"{GUARD} on this server"]

    async def test_a_card_that_is_off_is_no_fault_of_the_install(
        self, rented, monkeypatch
    ):
        monkeypatch.setattr(warm_up, "_BETWEEN_TRIES_S", 0)
        rented.down |= CHEAP
        assert await warm_up.load_all(5) == {}

    async def test_a_dead_server_is_one(self, rented, monkeypatch):
        monkeypatch.setattr(warm_up, "_BETWEEN_TRIES_S", 0)
        rented.down.add(SPARE)
        with pytest.raises(httpx.ConnectError):
            await warm_up.load_all(5)


def warm_up_guard():
    from safety.pipeline import safety_pipeline

    return safety_pipeline._classifier


class TestDuringLessons:
    async def test_one_card_is_enough(self, rented, told, clock):  # noqa: F811
        await card_watch.look()
        assert _status() == {
            (1, "tutor"): True,
            (1, "safety models"): True,
            ("school", "safety models"): True,
        }
        clock.now += card_watch.FIRST_START_S + 1
        await card_watch.look()
        assert told == []

    async def test_nobody_hears_of_the_change_to_the_other_card(
        self, rented, told, clock  # noqa: F811
    ):
        await card_watch.look()
        rented.down |= CHEAP
        await card_watch.look()
        assert _status()[(1, "tutor")] is False
        clock.now += 15 * 60
        rented.down = set(CHEAP)
        await card_watch.look()
        assert _status()[(1, "tutor")] is True
        assert told == []

    async def test_a_card_that_stays_away_is_reported(
        self, rented, told, clock  # noqa: F811
    ):
        await card_watch.look()
        rented.down |= CHEAP
        await card_watch.look()
        clock.now += card_watch.TELL_OF_A_RENTED_CARD_AFTER_S + 1
        await card_watch.look()
        assert [subject for subject, _ in told] == [
            "The rented graphics card: the tutor doesn't answer",
            "The rented graphics card: the safety models don't answer",
        ]
        tutor, checks = (text for _, text in told)
        assert "students are told that the tutor is away" in tutor
        assert "This server does the safety checks" in checks
        for text in (tutor, checks):
            assert "nvidia-smi" not in text  # there is no card in this server
            assert "docs/deployment/RENTED_CARD.md" in text

    async def test_with_neither_the_email_says_so(
        self, rented, told, clock  # noqa: F811
    ):
        await card_watch.look()
        rented.down |= CHEAP | {SPARE}
        await card_watch.look()
        clock.now += card_watch.TELL_OF_A_RENTED_CARD_AFTER_S + 1
        await card_watch.look()
        checks = dict(told)["The rented graphics card: the safety models don't answer"]
        assert "alerts about children can come late" in checks

    async def test_this_servers_own_models_are_watched(
        self, rented, told, clock  # noqa: F811
    ):
        """Nobody would notice, until the card is gone as well."""
        await card_watch.look()
        rented.hung.add(SPARE)
        await card_watch.look()
        assert _status()[("school", "safety models")] is False
        clock.now += card_watch.TELL_AFTER_S + 1
        await card_watch.look()
        ((subject, text),) = told
        assert subject == "This server's own safety models don't answer"
        assert "The rented card does the safety checks" in text

    async def test_this_server_may_use_its_processor_and_take_its_time(
        self, rented, told, clock  # noqa: F811
    ):
        rented.on_the_processor.add(SPARE)
        await card_watch.look()
        assert _status()[("school", "safety models")] is True
        assert rented.limits[SPARE] > rented.limits[CHECKS[0]]

    async def test_different_safety_models_are_reported_once_a_week(
        self, rented, told, clock  # noqa: F811
    ):
        """The same name can mean another model later."""
        rented.version[CHECKS[0]] = "sha256:2"
        await card_watch.look()
        await card_watch.look()
        ((subject, text),) = told
        assert subject == "The rented graphics card has other safety models"
        assert GUARD in text


class TestOutsideTheHours:
    async def test_a_card_that_is_off_is_no_fault(
        self, rented, told, clock  # noqa: F811
    ):
        await card_watch.look()
        rented.down |= CHEAP
        clock.now = _at("2027-01-11T15:01").timestamp()
        await card_watch.look()
        clock.now = _at("2027-01-11T23:00").timestamp()
        await card_watch.look()
        assert told == []
        assert _status() == {
            (1, "tutor"): None,
            (1, "safety models"): None,
            ("school", "safety models"): True,
        }
        assert {c["reason"] for c in card_watch.status() if c["up"] is None} == {
            "off by its timetable"
        }
        text = "\n".join(await PrometheusMetrics().get_card_metrics())
        assert 'snflwr_card_up{card="school",part="safety models"} 1' in text
        assert 'card="1"' not in text

    async def test_the_night_doesnt_count_as_an_outage(
        self, rented, told, clock  # noqa: F811
    ):
        rented.down |= CHEAP
        clock.now = _at("2027-01-12T07:59").timestamp()
        await card_watch.look()
        clock.now = _at("2027-01-12T08:01").timestamp()
        await card_watch.look()
        clock.now += 10 * 60
        await card_watch.look()
        assert told == []

    async def test_a_card_that_was_left_on_is_reported_every_day(
        self, rented, told, clock, monkeypatch  # noqa: F811
    ):
        clock.now = _at("2027-01-15T16:00").timestamp()  # Friday, just a bit late
        await card_watch.look()
        assert told == []
        clock.now = _at("2027-01-15T17:05").timestamp()
        await card_watch.look()
        await card_watch.look()
        ((subject, text),) = told
        assert subject == "The rented graphics card is still on"
        assert "costs money" in text and "Azure" in text

    async def test_the_second_card_is_noticed_as_well(
        self, rented, told, clock  # noqa: F811
    ):
        rented.down = set(CHEAP)
        clock.now = _at("2027-01-15T18:00").timestamp()
        await card_watch.look()
        assert len(told) == 1

    async def test_without_a_timetable_it_is_never_left_on(
        self, rented, told, clock, monkeypatch  # noqa: F811
    ):
        monkeypatch.setattr(system_config, "CARD_HOURS", "")
        clock.now = _at("2027-01-16T03:00").timestamp()
        await card_watch.look()
        assert told == []
        assert _status()[(1, "tutor")] is True


class TestTheKeys:
    @pytest.mark.parametrize(
        "last_day, emails", [("2027-02-11", 0), ("2027-02-09", 1), ("2027-01-01", 1)]
    )
    async def test_the_administrator_hears_a_month_before_they_end(
        self, rented, told, clock, monkeypatch, last_day, emails  # noqa: F811
    ):
        monkeypatch.setattr(system_config, "CARD_KEYS_END", last_day)
        await card_watch.look()
        await card_watch.look()
        assert len(told) == emails
        for subject, text in told:
            assert last_day in subject
            assert "--new-keys" in text


class TestWhatAChildReads:
    @pytest.mark.parametrize(
        "now, off", [("2027-01-11T10:00", False), ("2027-01-11T20:00", True)]
    )
    def test_outside_the_hours_the_tutor_is_off(self, rented, clock, now, off):  # noqa
        from core import card_hours

        assert card_hours.is_on(_at(now)) is not off
        message = chat._no_tutor_message(httpx.ConnectError("gone"), _at(now))
        assert (message == TUTOR_OFF_MESSAGE) is off

    def test_it_names_help(self):
        """The message may be the only answer that a child gets this evening."""
        assert TUTOR_OFF_MESSAGE.endswith(HELP_ANY_TIME)
