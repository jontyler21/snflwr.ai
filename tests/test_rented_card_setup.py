"""scripts/rented_card.py sets a school server up whose graphics card is rented.

The first part compares what it writes with the rest of the stack. The second runs both
HAProxys it writes, the school's and the one at the card, with the keys it makes and with
servers that stand in for the models.
"""

import http.client
import json
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest
import yaml

from scripts import rented_card, several_cards
from tests.test_nginx_gateway import _free_port
from tests.test_several_cards_setup import _QUICKER, STACK, Server, _haproxy

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {
    "OLLAMA_DEFAULT_MODEL": "snflwr.ai-31b",
    "SAFETY_MODEL": "granite4.1-guardian:8b-q4_K_M",
    "DISCLOSURE_MODEL": "gemma4:e4b",
}


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    folder = tmp_path_factory.mktemp("rented")
    rented_card.write([("card.example.org", 443)], SETTINGS, "", "", folder)
    return folder


def _yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture
def school(written):
    return _yaml(written / "docker-compose.rented-card.yml")


@pytest.fixture
def card(written):
    return _yaml(written / "for-the-card" / "docker-compose.yml")


# ---------------------------------------------------------------------------
# At the school
# ---------------------------------------------------------------------------


def test_the_school_runs_everything_but_the_models(school):
    assert set(school["services"]) == {
        "cards",
        "ollama",
        "snflwr-api",
        "open-webui",
        "celery-worker",
    }
    api = school["services"]["snflwr-api"]["environment"]
    assert api["VLLM_BASE_URL"] == "http://cards:8000"
    assert api["OLLAMA_BASE_URL"] == api["OLLAMA_PROXY_TARGET"] == "http://cards:11434"
    assert api["INFERENCE_ENGINE"] == "vllm"


def test_the_school_keeps_both_safety_models_ready_for_when_the_card_is_gone(school):
    api = school["services"]["snflwr-api"]["environment"]
    assert api["SPARE_CHECK_SERVER"] == "http://ollama:11434"
    ollama = school["services"]["ollama"]
    assert ollama["environment"]["OLLAMA_KEEP_ALIVE"] == "-1"
    # A small card in the school's server would be too small for what the API asks.
    assert "deploy" not in ollama


@pytest.mark.parametrize("cards", [1, 2])
def test_each_card_is_watched_without_the_others_answering_for_it(tmp_path, cards):
    addresses = [(f"card-{n}.example.org", 443) for n in range(1, cards + 1)]
    rented_card.write(addresses, SETTINGS, "", "", tmp_path)
    config = (tmp_path / "haproxy.cfg").read_text()
    school = _yaml(tmp_path / "docker-compose.rented-card.yml")
    api = school["services"]["snflwr-api"]["environment"]
    for setting in ("CARD_TUTOR_SERVERS", "CARD_CHECK_SERVERS"):
        watched = api[setting].split(",")
        assert len(watched) == cards
        for url, (address, _port) in zip(watched, addresses):
            host, port = url.removeprefix("http://").split(":")
            assert host == "cards"
            assert port in school["services"]["cards"]["expose"]
            backend = re.search(
                rf"bind \*:{port}\n.*?default_backend (\w+)\n", config, re.S
            )[1]
            section = re.search(rf"^backend {backend}\n((?: +.*\n)+)", config, re.M)[1]
            assert re.findall(r"server \S+ (\S+)", section) == [f"{address}:443"]


def test_nothing_at_the_school_opens_a_port_or_needs_another_network(school):
    """Docker could give another network the range that the stack's own ones need, and
    then the stack does not start."""
    assert "networks" not in school
    services = school["services"]
    assert services["cards"]["networks"] == ["snflwr-ollama-net"]
    for name, service in services.items():
        assert "ports" not in service, name


def test_the_app_knows_the_timetable_and_when_the_keys_end(tmp_path):
    rented_card.write(
        [("203.0.113.7", 443)],
        SETTINGS,
        "mon-fri 07:30-16:30",
        "2027-03-15/2027-03-19",
        tmp_path,
    )
    api = _yaml(tmp_path / "docker-compose.rented-card.yml")["services"]["snflwr-api"]
    assert api["environment"]["CARD_IS_RENTED"] == "true"
    assert api["environment"]["CARD_HOURS"] == "mon-fri 07:30-16:30"
    assert api["environment"]["CARD_DAYS_OFF"] == "2027-03-15/2027-03-19"
    assert re.fullmatch(r"20\d\d-\d\d-\d\d", api["environment"]["CARD_KEYS_END"])


# ---------------------------------------------------------------------------
# At the card
# ---------------------------------------------------------------------------


def test_only_the_gateway_can_be_reached_from_outside(card):
    assert [n for n, s in card["services"].items() if "ports" in s] == ["gateway"]
    assert card["services"]["gateway"]["ports"] == ["443:8443"]


def test_the_models_have_no_way_out(card):
    networks = card["networks"]
    assert networks["snflwr-ollama-net"]["internal"] is True
    for name in ("tutor-1", "ollama"):
        assert card["services"][name]["networks"] == ["snflwr-ollama-net"]


def test_what_downloads_the_models_never_meets_a_message(card):
    for name in ("tutor-weights", "check-models"):
        service = card["services"][name]
        assert service["networks"] == ["downloads"]
        assert service["restart"] == "on-failure"
        for other in ("tutor-1", "ollama", "gateway"):
            assert "downloads" not in card["services"][other]["networks"]
    assert card["services"]["ollama"]["depends_on"]["check-models"] == {
        "condition": "service_completed_successfully"
    }


def test_nothing_is_kept_at_the_card(card):
    for name in ("tutor-1", "ollama"):
        service = card["services"][name]
        assert service["logging"]["driver"] == "${LOGS_OF_THE_MODELS:-none}"
        assert service["read_only"] is True
        assert service["tmpfs"]
        # What can be written to a disk holds the models and nothing else.
        assert [v.split(":")[0] for v in service["volumes"]] == [
            {"tutor-1": "tutor-weights", "ollama": "check-models"}[name]
        ]
    assert card["services"]["gateway"]["read_only"] is True


def test_the_card_runs_what_was_measured(card):
    tutor = card["services"]["tutor-1"]
    ours = yaml.safe_load(several_cards.compose_file(1, ["0"]))["services"]
    assert tutor["image"] == ours["tutor-1"]["image"]
    assert tutor["command"] == ours["tutor-1"]["command"]
    environment = card["services"]["ollama"]["environment"]
    assert ours["ollama"]["environment"].items() <= environment.items()


def test_the_card_has_the_ollama_that_the_school_has(card):
    dockerfile = (ROOT / "docker/Dockerfile.ollama").read_text()
    image = re.search(r"^FROM (\S+)", dockerfile, re.M)[1]
    assert card["services"]["ollama"]["image"] == image
    assert card["services"]["check-models"]["image"] == image


def test_the_card_gets_the_names_of_the_models_and_no_other_setting(written):
    lines = (written / "for-the-card" / ".env").read_text().splitlines()
    assert dict(line.split("=", 1) for line in lines if "=" in line) == SETTINGS


# ---------------------------------------------------------------------------
# The keys
# ---------------------------------------------------------------------------


def _files(folder):
    return {str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()}


def test_each_side_has_its_own_key_and_only_the_others_certificate(written):
    assert _files(written / "keys") == {"school.pem", "card.crt"}
    assert _files(written / "for-the-card" / "keys") == {"card.pem", "school.crt"}
    for own in ("keys/school.pem", "for-the-card/keys/card.pem"):
        assert "PRIVATE KEY" in (written / own).read_text()
        assert stat.S_IMODE((written / own).stat().st_mode) == 0o600
    for others in ("keys/card.crt", "for-the-card/keys/school.crt"):
        assert "PRIVATE KEY" not in (written / others).read_text()


def test_the_keys_stay_when_the_script_runs_again(tmp_path):
    rented_card.write([("a.example.org", 443)], SETTINGS, "", "", tmp_path)
    before = (tmp_path / "keys/school.pem").read_text()
    rented_card.write([("b.example.org", 443)], SETTINGS, "", "", tmp_path)
    assert (tmp_path / "keys/school.pem").read_text() == before
    config = (tmp_path / "haproxy.cfg").read_text()
    assert set(re.findall(r"server card-1 (\S+)", config)) == {"b.example.org:443"}
    rented_card.write(
        [("b.example.org", 443)], SETTINGS, "", "", tmp_path, new_keys=True
    )
    assert (tmp_path / "keys/school.pem").read_text() != before


def test_new_keys_or_settings_make_a_new_gateway(tmp_path):
    """Compose doesn't notice when only a file changes that a container reads."""

    def labels():
        return [
            _yaml(tmp_path / file)["services"][name]["labels"]
            for file, name in (
                ("docker-compose.rented-card.yml", "cards"),
                ("for-the-card/docker-compose.yml", "gateway"),
            )
        ]

    rented_card.write([("a.example.org", 443)], SETTINGS, "", "", tmp_path)
    first = labels()
    rented_card.write([("a.example.org", 443)], SETTINGS, "", "", tmp_path)
    assert labels() == first
    rented_card.write([("b.example.org", 443)], SETTINGS, "", "", tmp_path)
    assert labels()[0] != first[0]
    rented_card.write(
        [("b.example.org", 443)], SETTINGS, "", "", tmp_path, new_keys=True
    )
    assert labels()[1] != first[1]


def test_git_never_sees_the_keys():
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", str(rented_card.FOLDER / "keys/school.pem")],
        cwd=ROOT,
    )
    assert ignored.returncode == 0


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [
        ["--address", "https://card.example.org"],
        ["--address", "card.example.org\n    server x"],
        ["--address", "card.example.org:0"],
        ["--address", "card.example.org", "--hours", "weekdays 8-4"],
        ["--address", "card.example.org", "--hours", "mon-fri 16:30-07:30"],
        ["--address", "card.example.org", "--days-off", "15.3.2027"],
        ["--address", "card.example.org", "--days-off", "2027-03-15"],
    ],
)
def test_what_makes_no_sense_is_refused(arguments, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rented_card, "FOLDER", tmp_path / "out")
    env = tmp_path / "env"
    env.write_text("OLLAMA_DEFAULT_MODEL=snflwr.ai-31b\n")
    with pytest.raises(SystemExit):
        rented_card.main([*arguments, "--env-file", str(env)])
    assert not (tmp_path / "out").exists()


def test_the_names_of_the_models_come_from_the_schools_settings(tmp_path):
    env = tmp_path / "env"
    env.write_text(
        '# comment\nOLLAMA_DEFAULT_MODEL="snflwr.ai-31b"\nPOSTGRES_PASSWORD=secret\n'
        "SAFETY_MODEL=\nDISCLOSURE_MODEL=gemma4:e4b  # comment\n"
    )
    assert rented_card.models(env) == SETTINGS


def test_the_usual_safety_models_are_those_of_the_stack(tmp_path):
    env = tmp_path / "env"
    env.write_text("OLLAMA_DEFAULT_MODEL=snflwr.ai-31b\n")
    in_the_stack = dict(
        re.match(r"(\w+)=\$\{\w+:-(.*)\}", line).groups()
        for line in STACK["snflwr-api"]["environment"]
        if re.match(r"(SAFETY|DISCLOSURE)_MODEL=", line)
    )
    found = rented_card.models(env)
    assert {name: found[name] for name in in_the_stack} == in_the_stack


def test_a_server_that_is_not_set_up_yet_is_told_so(tmp_path, capsys):
    assert (
        rented_card.main(
            ["--address", "card.example.org", "--env-file", str(tmp_path / "none")]
        )
        == 1
    )
    assert "docs/deployment/RENTED_CARD.md" in capsys.readouterr().err


def test_compose_accepts_both_sides(written, tmp_path):
    if (
        shutil.which("docker") is None
        or subprocess.run(
            ["docker", "compose", "version"], capture_output=True
        ).returncode
    ):
        pytest.skip("needs docker compose")
    stack = ROOT / "docker/compose/docker-compose.yml"
    names = re.findall(r"\$\{([A-Z0-9_]+):\?", stack.read_text(encoding="utf-8"))
    settings = tmp_path / "env"
    settings.write_text("".join(f"{name}=x\n" for name in sorted(set(names))))
    at_the_school = [
        *("--env-file", str(settings), "-f", str(stack)),
        *("-f", str(written / "docker-compose.rented-card.yml")),
    ]
    at_the_card = ["-f", str(written / "for-the-card" / "docker-compose.yml")]
    for files in (at_the_school, at_the_card):
        result = subprocess.run(
            ["docker", "compose", *files, "config", "--format", "json"],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
    tutor = json.loads(result.stdout)["services"]["tutor-1"]
    assert "--served-model-name=snflwr.ai-31b" in tutor["command"]


# ---------------------------------------------------------------------------
# Both HAProxys, with real keys
# ---------------------------------------------------------------------------


class Line:
    """The way from the school to the card, which can be cut."""

    def __init__(self, to):
        self.port, self._to = _free_port(), to
        self.swallows = False
        self.seen = bytearray()
        self._open = []
        self._listener = socket.create_server(("127.0.0.1", self.port))
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                here, _ = self._listener.accept()
                there = socket.create_connection(("127.0.0.1", self._to))
            except OSError:
                return
            self._open += [here, there]
            for a, b in ((here, there), (there, here)):
                threading.Thread(target=self._carry, args=(a, b), daemon=True).start()

    def _carry(self, a, b):
        try:
            while data := a.recv(65536):
                self.seen += data
                if not self.swallows:
                    b.sendall(data)
        except OSError:
            pass
        for end in (a, b):
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def cut(self):
        for end in (self._listener, *self._open):  # close() wouldn't wake its thread
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # it has ended by itself


def _put(config, changes):
    for real, instead in changes.items():
        assert real in config, real
        config = config.replace(real, instead)
    return config


_NOBODY = {"    uid 99\n    gid 99\n": ""}


class Card:
    """One rented computer: its gateway, its models and the way to it."""

    def __init__(self, folder, tutor, checks):
        self.tutor, self.checks = tutor, checks
        self.gateway, self._own = _free_port(), _free_port()
        self.line = Line(self.gateway)
        self._folder = folder / "for-the-card"

    def running(self):
        config = _put(
            (self._folder / "haproxy.cfg").read_text(),
            {
                "bind *:8443": f"bind 127.0.0.1:{self.gateway}",
                "/keys/": f"{self._folder}/keys/",
                "tutor-1:8000": f"127.0.0.1:{self.tutor.port}",
                "ollama:11434": f"127.0.0.1:{self.checks.port}",
                "127.0.0.1:8081": f"127.0.0.1:{self._own}",
                "init-addr none": "",
                **_NOBODY,
            },
        )
        return _haproxy(self._folder, config, self._own)


class Setup:
    """The school, its card, and the second card if it has one."""

    def __init__(self, folder, cards=1):
        names = [""] + ["-2"] * (cards - 1)
        self.cards = [
            Card(folder, Server(f"tutor{name}"), Server(f"checks{name}"))
            for name in names
        ]
        self.tutor, self.checks = self.cards[0].tutor, self.cards[0].checks
        self.gateway, self.line = self.cards[0].gateway, self.cards[0].line
        self.spare = Server("spare")
        inside = re.findall(r"bind \*:(\d+)\n", (folder / "haproxy.cfg").read_text())
        self.ports = {port: _free_port() for port in inside}
        self.folder = folder
        self._own = _free_port()

    def stop(self):
        servers = [self.spare]
        for card in self.cards:
            servers += [card.tutor, card.checks]
            card.line.cut()
        for server in servers:
            server.works.set()
            server.free.set()
            server.stop()

    @contextmanager
    def running(self, keys_of_the_school=None):
        school = _put(
            (self.folder / "haproxy.cfg").read_text(),
            {
                **{
                    f"card{name}.example.org:443": f"127.0.0.1:{card.line.port}"
                    for name, card in zip(("", "-2"), self.cards)
                },
                "/keys/": f"{keys_of_the_school or self.folder / 'keys'}/",
                "ollama:11434": f"127.0.0.1:{self.spare.port}",
                "127.0.0.1:8081": f"127.0.0.1:{self._own}",
                "init-addr none": "",
                **{
                    f"bind *:{p}\n": f"bind 127.0.0.1:{n}\n"
                    for p, n in self.ports.items()
                },
                **_QUICKER,
                "timeout server 30s": "timeout server 1s",
                **_NOBODY,
            },
        )
        with ExitStack() as open_ones:
            for card in self.cards:
                open_ones.enter_context(card.running())
            open_ones.enter_context(_haproxy(self.folder, school, self._own))
            time.sleep(0.5)  # until the card has answered its first test
            yield self


@pytest.fixture
def setup(tmp_path):
    rented_card.write([("card.example.org", 443)], SETTINGS, "", "", tmp_path)
    one = Setup(tmp_path)
    yield one
    one.stop()


@pytest.fixture
def running(setup):
    with setup.running():
        yield setup


def _ask(port, path="/api/generate", body=b"{}", headers=None, method="POST"):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, path, body, headers or {})
        response = connection.getresponse()
        return response.status, response.read().decode()
    finally:
        connection.close()


CHAT = "/v1/chat/completions"


def test_the_models_at_the_card_answer(running):
    assert _ask(running.ports["8000"], CHAT) == (200, "tutor")
    assert _ask(running.ports["11434"]) == (200, "checks")
    assert running.spare.asked == []


def test_nobody_on_the_way_can_read_a_message(running):
    _ask(running.ports["8000"], CHAT, b"a child wrote this")
    assert running.tutor.asked[-1][1] == b"a child wrote this"
    assert len(running.line.seen) > 100
    assert b"a child wrote" not in running.line.seen
    assert b"Hello" not in running.line.seen


def _knock(port, *keys):
    """What somebody gets who knows the card's address."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    if keys:
        context.load_cert_chain(*keys)
    with socket.create_connection(("127.0.0.1", port), timeout=5) as plain:
        with context.wrap_socket(plain) as line:
            line.sendall(b"GET /api/tags HTTP/1.1\r\nHost: x\r\n\r\n")
            return line.recv(1000)


def test_the_card_answers_nobody_but_the_school(running, tmp_path):
    other = tmp_path / "other"
    rented_card.write([("card.example.org", 443)], SETTINGS, "", "", other)
    for keys in ((), (other / "keys/school.pem",)):
        with pytest.raises((ssl.SSLError, ConnectionError)):
            assert not _knock(running.gateway, *keys)
            raise ConnectionError
    assert b"200" in _knock(running.gateway, running.folder / "keys/school.pem")


def test_the_school_sends_nothing_to_another_computer(setup, tmp_path):
    """Somebody who takes over the address doesn't have the card's key."""
    other = tmp_path / "other"
    rented_card.write([("card.example.org", 443)], SETTINGS, "", "", other)
    mixed = tmp_path / "mixed"
    mixed.mkdir()
    shutil.copy(setup.folder / "keys/school.pem", mixed)
    shutil.copy(other / "keys/card.crt", mixed)
    with setup.running(keys_of_the_school=mixed):
        assert _ask(setup.ports["11434"]) == (200, "spare")
        with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
            _ask(setup.ports["8000"], CHAT)
    assert setup.tutor.asked == setup.checks.asked == []


def test_who_the_child_is_stays_at_the_school(running):
    """Who writes a message is nobody's business at the card."""
    named = {
        "X-OpenWebUI-User-Name": "Maria",
        "X-OpenWebUI-User-Email": "maria@school.example",
        "Authorization": "Bearer secret",
        "Cookie": "token=secret",
        "User-Agent": "python",
        "X-Forwarded-For": "10.0.0.5",
        "Content-Type": "application/json",
    }
    heard = []
    for server in (running.tutor, running.checks):
        reply = server.handler.do_POST

        def listen(handler, reply=reply):
            heard.append((handler.path, {k.lower() for k in handler.headers}))
            reply(handler)

        server.handler.do_POST = listen
    _ask(running.ports["8000"], CHAT, headers=named)
    _ask(running.ports["11434"], "/api/chat", headers=named)
    _ask(running.ports["11501"], "/api/chat", headers=named)
    assert len(heard) >= 3
    for path, names in heard:
        assert names <= {
            *("host", "content-type", "content-length", "accept", "accept-encoding"),
            *("connection", "transfer-encoding"),
        }, path


@pytest.mark.parametrize(
    "path", ["/api/pull", "/api/delete", "/api/create", "/", "/metrics"]
)
def test_the_card_only_answers_what_a_message_needs(running, path):
    status, _text = _ask(running.ports["11501"], path)
    assert status == 403
    assert path not in [asked for asked, _body in running.checks.asked]


def test_a_check_is_done_at_the_school_when_the_card_is_off(running):
    running.line.cut()
    started = time.monotonic()
    assert {_ask(running.ports["11434"]) for _ in range(5)} == {(200, "spare")}
    assert time.monotonic() - started < 3
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        _ask(running.ports["8000"], CHAT)


def test_a_check_is_done_at_the_school_when_the_card_hangs(running):
    running.checks.works.clear()
    with ThreadPoolExecutor(4) as pool:
        first = list(pool.map(lambda _n: _ask(running.ports["11434"]), range(4)))
    assert set(first) == {(200, "spare")}
    started = time.monotonic()
    assert _ask(running.ports["11434"]) == (200, "spare")
    assert time.monotonic() - started < 0.5  # nobody else waits for the card


def test_a_check_is_done_at_the_school_when_the_line_goes_dead(running):
    """The internet is gone without a word: packets are lost, and nothing is closed."""
    _ask(running.ports["11434"])
    running.line.swallows = True
    assert _ask(running.ports["11434"]) == (200, "spare")


@pytest.mark.parametrize("status", [500, 503])
def test_a_check_is_done_at_the_school_when_the_card_reports_a_fault(running, status):
    running.checks.status = status
    assert {_ask(running.ports["11434"]) for _ in range(5)} == {(200, "spare")}


def test_the_card_does_the_checks_again_once_it_is_back(running):
    running.checks.works.clear()
    assert _ask(running.ports["11434"]) == (200, "spare")
    running.checks.works.set()
    deadline = time.monotonic() + 5
    while _ask(running.ports["11434"]) != (200, "checks"):
        assert time.monotonic() < deadline
        time.sleep(0.1)


def test_the_schools_server_may_take_its_time(running):
    """Its processor reads one message after the other, so a class waits in line."""
    running.line.cut()
    _ask(running.ports["11434"])
    time.sleep(1.5)
    running.spare.free.clear()
    threading.Timer(2, running.spare.free.set).start()  # the card would have 1 s
    assert _ask(running.ports["11434"]) == (200, "spare")


def test_the_school_first_checks_who_may_need_help(running):
    """Its processor does one check after the other. When a whole class writes, somebody
    has to wait, and that should not be the child who tells about harm."""
    running.line.cut()
    _ask(running.ports["11434"])
    running.spare.asked.clear()
    running.spare.free.clear()

    def check(hurry, who):
        headers = {"X-Snflwr-Hurry": hurry} if hurry else {}
        return _ask(running.ports["11434"], body=who, headers=headers)

    in_line = [
        (None, b"has begun"),
        (None, b"later"),
        ("child-waits", b"second"),
        ("may-need-help", b"first"),
    ]
    with ThreadPoolExecutor(4) as pool:
        asked = []
        for one in in_line:
            asked.append(pool.submit(check, *one))
            time.sleep(0.2)
        assert [body for _path, body in running.spare.asked] == [b"has begun"]
        running.spare.one_by_one(0.1)
        assert {one.result() for one in asked} == {(200, "spare")}
    assert [body for _path, body in running.spare.asked][1:] == [
        b"first",
        b"second",
        b"later",
    ]


def test_a_child_does_not_wait_for_a_tutor_that_hangs(running):
    """The API would wait five minutes, and look at some messages only after that."""
    running.tutor.works.clear()
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        _ask(running.ports["8000"], CHAT)
    started = time.monotonic()
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        _ask(running.ports["8000"], CHAT)
    assert time.monotonic() - started < 3


def test_with_neither_the_check_fails_and_is_not_answered(running):
    """The API blocks the reply then, and checks the message again later."""
    running.line.cut()
    running.spare.stop()
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        _ask(running.ports["11434"])
    running.spare.start()


def test_the_watcher_sees_the_card_itself(running):
    assert _ask(running.ports["11501"]) == (200, "checks")
    assert _ask(running.ports["8101"], CHAT) == (200, "tutor")
    running.line.cut()
    for port, path in (("11501", "/api/generate"), ("8101", CHAT)):
        with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
            _ask(running.ports[port], path)


def test_the_watcher_hears_soon_that_a_card_is_switched_off(running):
    """Nothing closes the connection then. The API waits 5 s for a look at a server, and
    takes one that needs longer for a busy one."""
    running.line.swallows = True
    started = time.monotonic()
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        _ask(running.ports["11501"], "/api/tags", method="GET")
    assert time.monotonic() - started < 3


def test_the_card_says_that_it_is_on_whatever_its_models_do(running):
    """A card that was left on costs as much when its models don't run."""
    running.checks.stop()
    assert _ask(running.ports["11501"], "/on", method="GET")[0] == 204
    running.line.cut()
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        _ask(running.ports["11501"], "/on", method="GET")
    running.checks.start()


def test_words_arrive_as_they_are_written(running):
    connection = http.client.HTTPConnection(
        "127.0.0.1", running.ports["8000"], timeout=10
    )
    connection.request("POST", "/v1/completions", b"{}")
    connection.getresponse().read()
    running.tutor.slow.add(CHAT)
    connection.request("POST", CHAT, b"{}")
    started = time.monotonic()
    response = connection.getresponse()
    assert response.read(5) == b"word "
    assert time.monotonic() - started < 1
    response.close()
    connection.close()
    assert running.tutor.hung_up.wait(5)  # a child who stops the answer frees the card


# ---------------------------------------------------------------------------
# A second card, which is only on while the first one is gone
# ---------------------------------------------------------------------------


@pytest.fixture
def two(tmp_path):
    addresses = [("card.example.org", 443), ("card-2.example.org", 443)]
    rented_card.write(addresses, SETTINGS, "", "", tmp_path)
    one = Setup(tmp_path, cards=2)
    with one.running():
        yield one
    one.stop()


def test_the_second_card_has_nothing_to_do_while_the_first_works(two):
    for _ in range(4):
        assert _ask(two.ports["8000"], CHAT) == (200, "tutor")
        assert _ask(two.ports["11434"]) == (200, "checks")


def test_the_second_card_goes_on_when_the_first_is_taken_away(two):
    two.line.cut()
    assert {_ask(two.ports["11434"]) for _ in range(4)} == {(200, "checks-2")}
    time.sleep(3)  # until the tests have found out
    assert {_ask(two.ports["8000"], CHAT) for _ in range(4)} == {(200, "tutor-2")}
    assert two.spare.asked == []


def test_a_check_is_done_at_the_school_until_the_second_card_is_on(two):
    for card in two.cards:
        card.line.cut()
    assert {_ask(two.ports["11434"]) for _ in range(4)} == {(200, "spare")}


def test_a_check_on_its_way_when_the_card_is_switched_off_is_done(two):
    """Azure switches it off without asking who is waiting for an answer."""
    two.cards[1].line.cut()
    two.checks.works.clear()
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(_ask, two.ports["11434"])
        time.sleep(0.3)
        two.line.cut()
        assert waiting.result(5) == (200, "spare")
