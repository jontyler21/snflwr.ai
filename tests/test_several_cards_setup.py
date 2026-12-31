"""scripts/several_cards.py sets a school server up for several graphics cards.

The first part compares what it writes with the rest of the stack. The second runs the
balancer it writes in a real HAProxy, in front of servers that count what they are asked.
"""

import http.client
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from scripts import several_cards
from tests.test_nginx_gateway import _free_port

ROOT = Path(__file__).resolve().parents[1]
STACK = yaml.safe_load(
    (ROOT / "docker/compose/docker-compose.yml").read_text(encoding="utf-8")
)["services"]


def _services(cards, devices=None):
    text = several_cards.compose_file(cards, devices or several_cards.first(cards))
    return yaml.safe_load(text)["services"]


def _devices(service):
    (device,) = service["deploy"]["resources"]["reservations"]["devices"]
    return device["device_ids"]


@pytest.mark.parametrize("cards", [1, 2, 5])
def test_each_card_has_one_tutor_and_one_ollama(cards):
    services = _services(cards)
    tutors = [s for name, s in services.items() if re.match(r"tutor-\d", name)]
    checks = [s for name, s in services.items() if name.startswith("ollama")]
    for programs in (tutors, checks):
        assert [_devices(s) for s in programs] == [[str(i)] for i in range(cards)]


def test_other_cards_can_be_named():
    services = _services(2, ["1", "GPU-3f2a"])
    assert _devices(services["tutor-2"]) == ["GPU-3f2a"]
    assert _devices(services["ollama"]) == ["1"]


@pytest.mark.parametrize("cards", [1, 3])
def test_the_api_knows_the_balancer_and_every_card(cards):
    api = _services(cards)["snflwr-api"]["environment"]
    config = several_cards.balancer_config(cards)
    assert api["OLLAMA_BASE_URL"] == api["OLLAMA_PROXY_TARGET"] == "http://cards:11434"
    assert api["VLLM_BASE_URL"] == "http://cards:8000"
    for setting in ("CARD_CHECK_SERVERS", "CARD_TUTOR_SERVERS"):
        named = {url.removeprefix("http://") for url in api[setting].split(",")}
        assert len(named) == cards
        assert named <= set(re.findall(r"server \S+ (\S+) ", config))
        assert {name.split(":")[0] for name in named} <= set(_services(cards))


def test_the_tutor_has_the_name_that_students_turns_ask_for():
    command = " ".join(_services(1)["tutor-1"]["command"])
    assert "--served-model-name=${OLLAMA_DEFAULT_MODEL:?" in command
    assert "--max-model-len=16384" in command


def test_nothing_a_child_writes_is_logged_or_sent_away():
    services = _services(2)
    tutor = services["tutor-2"]
    assert "--no-enable-log-requests" in tutor["command"]
    assert "--disable-uvicorn-access-log" in tutor["command"]
    assert tutor["environment"]["VLLM_NO_USAGE_STATS"] == "1"
    assert tutor["environment"]["DO_NOT_TRACK"] == "1"
    assert tutor["environment"]["HF_HUB_OFFLINE"] == "1"
    # HAProxy writes a line for each request at "info". Only a card's failure is louder.
    config = several_cards.balancer_config(2)
    assert re.findall(r"^\s*log .*", config, re.M) == [
        "    log stdout format raw local0 notice",
        "    log global",
    ]


def test_no_card_can_be_reached_from_outside_or_by_the_chat_page():
    for name, service in _services(3).items():
        assert "ports" not in service, name
        if name not in ("snflwr-api", "open-webui"):
            assert set(service.get("networks", ["snflwr-ollama-net"])) == {
                "snflwr-ollama-net"
            }, name


def test_images_and_weights_are_pinned():
    services = _services(2)
    assert re.search(r"@sha256:[0-9a-f]{64}$", services["tutor-1"]["image"])
    assert re.fullmatch(r"[0-9a-f]{40}", several_cards.WEIGHTS_REVISION)
    assert re.search(r"^haproxy@sha256:[0-9a-f]{64}$", services["cards"]["image"])
    assert services["ollama-2"]["image"] == STACK["ollama"]["image"]


def test_the_checks_run_on_the_card_and_stay_there():
    services = _services(2)
    api = services["snflwr-api"]["environment"]
    assert api["SAFETY_MODEL_NUM_GPU"] == api["DISCLOSURE_MODEL_NUM_GPU"] == "999"
    for name in ("ollama", "ollama-2"):
        assert services[name]["environment"]["OLLAMA_KEEP_ALIVE"] == "-1"
        assert services[name]["environment"]["OLLAMA_NUM_PARALLEL"] == "4"


def test_neither_safety_model_pushes_the_other_off_the_card():
    """Before Ollama loads a second model, it guesses its size from the whole window of
    every slot, and takes the first one off the card if the guess is more than 80% of
    what is free. The guess is too high: on a real 96 GB card (2026-12-30) both fitted,
    but with eight slots they took turns, and nearly every check waited for a load."""
    card, taken_beside_the_tutor = 95.0, 2.0  # GiB
    free = card * (1 - several_cards._TUTORS_SHARE) - taken_beside_the_tutor
    # With four slots: what each one takes, and Ollama's guess (its log, 0.40.26).
    classifier, disclosure = (10.0, 10.0), (6.5, 12.4)
    for (first, _), (_, guess) in ((classifier, disclosure), (disclosure, classifier)):
        assert guess < (free - first) * 0.8


@pytest.mark.parametrize("cards", range(1, 9))
def test_the_database_has_room_for_every_process(cards):
    """tests/test_school_stack.py adds up the whole stack with 16 processes of 8 for the
    API and one of the chat page, which keeps two pools of 10."""
    services = _services(cards)
    api = services["snflwr-api"]["environment"]
    page = services["open-webui"]["environment"]
    connections = (int(api["API_WORKERS"]) + 1) * int(api["POSTGRES_MAX_CONNECTIONS"])
    connections += 2 * int(page["UVICORN_WORKERS"]) * int(page["DATABASE_POOL_SIZE"])
    assert connections <= 17 * 8 + 2 * 10
    assert int(api["POSTGRES_MAX_CONNECTIONS"]) >= 3 <= int(page["DATABASE_POOL_SIZE"])


@pytest.mark.parametrize("cards, processes", [(1, 4), (2, 6), (3, 8), (8, 8)])
def test_the_chat_page_grows_with_the_cards(cards, processes):
    """One process of it has nothing left to give at 240 students."""
    page = _services(cards)["open-webui"]["environment"]
    assert int(page["UVICORN_WORKERS"]) == processes
    # Otherwise an answer only reaches students whose page is held by the same process.
    assert page["WEBSOCKET_MANAGER"] == "redis"
    stack = STACK["open-webui"]["environment"]
    assert any(line.startswith("REDIS_URL=") for line in stack)


def test_every_service_that_stays_reports_its_health():
    for name, service in _services(2).items():
        if name == "tutor-weights" or name in STACK:
            continue
        # The image of Ollama brings its own.
        assert "healthcheck" in service or service["image"] == STACK["ollama"]["image"]


def test_the_files_are_written_where_compose_looks_and_git_does_not(tmp_path):
    written = several_cards.write(2, several_cards.first(2), tmp_path)
    assert {path.name for path in written} == {
        "docker-compose.cards.yml",
        "haproxy.cfg",
    }
    mounted = _services(2)["cards"]["volumes"][0].split(":")[0]
    folder = ROOT / "docker" / "compose"
    assert (folder / mounted).resolve() == (several_cards.FOLDER / "haproxy.cfg")
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", str(several_cards.FOLDER / "haproxy.cfg")],
        cwd=ROOT,
    )
    assert ignored.returncode == 0


@pytest.mark.parametrize("listed, problem", [(1, "1 graphics card"), (2, None)])
def test_more_cards_than_the_server_has_are_refused(monkeypatch, listed, problem):
    monkeypatch.setattr(several_cards, "cards_here", lambda: [97_887] * listed)
    assert (several_cards.problem_with(several_cards.first(2)) or "").count(
        problem or "x"
    ) == (1 if problem else 0)


def test_a_smaller_card_is_refused(monkeypatch):
    monkeypatch.setattr(several_cards, "cards_here", lambda: [97_887, 24_564])
    assert "24 GB" in several_cards.problem_with(several_cards.first(2))


def test_compose_accepts_the_stack_with_the_cards(tmp_path):
    if (
        shutil.which("docker") is None
        or subprocess.run(
            ["docker", "compose", "version"], capture_output=True
        ).returncode
    ):
        pytest.skip("needs docker compose")
    several_cards.write(3, several_cards.first(3), tmp_path)
    settings = tmp_path / "env"
    names = re.findall(
        r"\$\{([A-Z0-9_]+):\?",
        (ROOT / "docker/compose/docker-compose.yml").read_text(encoding="utf-8"),
    )
    settings.write_text("".join(f"{name}=x\n" for name in sorted(set(names))))
    result = subprocess.run(
        [
            *("docker", "compose", "--env-file", str(settings)),
            *("-f", str(ROOT / "docker/compose/docker-compose.yml")),
            *("-f", str(tmp_path / "docker-compose.cards.yml")),
            *("config", "--format", "json"),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)["services"]
    api = services["snflwr-api"]
    assert api["environment"]["OLLAMA_BASE_URL"] == "http://cards:11434"
    assert api["environment"]["DB_TYPE"] == "postgresql"  # the rest is still there
    assert not float(api["deploy"]["resources"]["limits"].get("cpus") or 0)


def test_the_question_that_tests_a_card_does_not_reload_the_safety_model(monkeypatch):
    """Ollama loads a model again when it is asked for with another context or place."""
    from config import safety_config
    from safety.pipeline.classifier import guard_options

    api = _services(1)["snflwr-api"]["environment"]
    monkeypatch.setattr(
        safety_config, "SAFETY_MODEL_NUM_GPU", int(api["SAFETY_MODEL_NUM_GPU"])
    )
    asked = several_cards.TEST_OF_THE_CHECKS
    assert asked["options"] == guard_options(num_predict=1)
    assert "keep_alive" not in asked
    environment = _services(1)["cards"]["environment"]
    (in_the_stack,) = [
        line
        for line in STACK["snflwr-api"]["environment"]
        if line.startswith("SAFETY_MODEL=")
    ]
    assert f"SAFETY_MODEL={environment['SAFETY_MODEL']}" == in_the_stack
    assert asked["model"] == "${SAFETY_MODEL}"


# ---------------------------------------------------------------------------
# The balancer, in a real HAProxy
# ---------------------------------------------------------------------------


@contextmanager
def _haproxy(workdir, config, port):
    """The pinned HAProxy on ``config``, answering on ``port``.

    Without Docker, HAPROXY_COMMAND can name another way to run the same version.
    """
    name = f"snflwr-test-cards-{port}"
    file = workdir / f"haproxy-{port}.cfg"
    docker = shutil.which("docker")
    command = shlex.split(os.getenv("HAPROXY_COMMAND", ""))
    if command:
        docker = None
        command += ["-f", str(file)]
    elif (
        docker and not subprocess.run([docker, "info"], capture_output=True).returncode
    ):
        command = [
            *(docker, "run", "--rm", "--name", name, "--network", "host"),
            # The keys of a test can only be read by whoever runs it.
            *("--user", "0:0", "-v", f"{workdir}:{workdir}:ro"),
            *("-e", "TUTOR", "-e", "SAFETY_MODEL"),
            *(several_cards.HAPROXY_IMAGE, "haproxy", "-f", str(file)),
        ]
    else:
        message = "the balancer's tests run its image, which needs Docker"
        if os.getenv("CI") and sys.platform == "linux":
            pytest.fail(message)
        pytest.skip(message)
    file.write_text(config, encoding="utf-8")
    written = workdir / f"haproxy-{port}.log"
    log = written.open("wb")
    process = subprocess.Popen(
        command,
        stdout=log,
        stderr=subprocess.STDOUT,
        env={**os.environ, "TUTOR": "tutor", "SAFETY_MODEL": "guard"},
    )
    try:
        deadline = time.monotonic() + 60  # the first time, the image is downloaded
        while True:
            try:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                connection.request("GET", "/")
                assert connection.getresponse().status == 200
                break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    pytest.fail(written.read_text())
                time.sleep(0.05)
        yield
    finally:
        if docker:
            subprocess.run([docker, "kill", name], capture_output=True)
        else:
            process.kill()
        process.wait(timeout=20)
        log.close()


class Server:
    """Stands in for one card's vLLM or Ollama."""

    def __init__(self, name):
        self.name = name
        self.asked = []
        self.tested = []
        # Cleared: a question waits, and the card's test is answered (busy), or
        # nothing is answered any more (works).
        self.free = threading.Event()
        self.free.set()
        self.works = threading.Event()
        self.works.set()
        self.status = 200
        self.fails_the_test = False
        self.slow = {"/slow"}  # paths where the answer comes word by word
        self.hung_up = threading.Event()
        card = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                kept = card.tested if b"Hello" in body else card.asked
                kept.append((self.path, body))
                card.works.wait(10)
                if kept is card.asked:
                    card.free.wait(10)
                failed = card.fails_the_test and kept is card.tested
                self.send_response(500 if failed else card.status)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    if self.path in card.slow:
                        for _ in range(100):
                            self._chunk(b"word ")
                            time.sleep(0.05)
                    self._chunk(card.name.encode())
                    self.wfile.write(b"0\r\n\r\n")
                except OSError:
                    card.hung_up.set()
                    self.close_connection = True

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def _chunk(self, data):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                self.wfile.flush()

            def log_message(self, *_args):
                pass

        self.port = _free_port()
        self.handler = Handler
        self.start()

    def one_by_one(self, pause):
        """Answer everything from now on, but take a moment for each."""

        class OneByOne:
            busy = threading.Lock()

            def wait(self, _limit):
                with self.busy:
                    time.sleep(pause)

            def set(self):
                pass

        waiting, self.free = self.free, OneByOne()
        waiting.set()

    def start(self):
        self.http = ThreadingHTTPServer(("127.0.0.1", self.port), self.handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def stop(self):
        self.http.shutdown()
        self.http.server_close()


# What the configuration says, and what the tests wait for instead.
_QUICKER = {
    "inter 10s fastinter 3s downinter 5s": "inter 200ms fastinter 100ms downinter 200ms",
    "timeout check 10s": "timeout check 500ms",
    "timeout server 20s": "timeout server 1s",
}


@pytest.fixture
def balancer(tmp_path):
    cards = [Server("card 1"), Server("card 2")]
    config = several_cards.balancer_config(2)
    ports = {name: _free_port() for name in ("8000", "11434", "8081")}
    for listen, port in ports.items():
        config, found = re.subn(
            rf"bind (127\.0\.0\.1|\*):{listen}\b", f"bind 127.0.0.1:{port}", config
        )
        assert found == 1
    for number, card in enumerate(cards, 1):
        ollama = "ollama" if number == 1 else f"ollama-{number}"
        for name in (f"tutor-{number}:8000", f"{ollama}:11434"):
            assert f" {name} " in config
            config = config.replace(f" {name} ", f" 127.0.0.1:{card.port} ")
    for real, quicker in _QUICKER.items():
        assert real in config
        config = config.replace(real, quicker)
    # Docker's DNS isn't there. The names are gone already.
    config = config.replace("init-addr none", "")
    with _haproxy(tmp_path, config, ports["8081"]):
        yield ports["8000"], cards, ports["11434"]
    for card in cards:
        card.free.set()
        card.works.set()
        card.stop()


def _wait_until(true, within=5):
    deadline = time.monotonic() + within
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def _ask(port, path="/v1/chat/completions", body=b"{}"):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("POST", path, body)
        response = connection.getresponse()
        return response.status, response.read().decode()
    finally:
        connection.close()


def test_students_are_shared_between_the_cards(balancer):
    port, cards, _checks = balancer
    for card in cards:
        card.free.clear()
    with ThreadPoolExecutor(20) as pool:
        asked = [pool.submit(_ask, port) for _ in range(20)]
        time.sleep(1)
        assert [len(card.asked) for card in cards] == [10, 10]
        for card in cards:
            card.free.set()
        assert {a.result()[0] for a in asked} == {200}


def test_the_card_with_less_to_do_gets_the_next_student(balancer):
    port, (first, second), _checks = balancer
    first.free.clear()
    with ThreadPoolExecutor(8) as pool:
        for _ in range(8):
            pool.submit(_ask, port)
            time.sleep(0.05)
        time.sleep(0.3)
        assert len(first.asked) < len(second.asked)
        first.free.set()


def test_a_card_that_is_gone_is_passed_over(balancer):
    port, (first, second), _checks = balancer
    first.stop()
    assert {_ask(port) for _ in range(10)} == {(200, "card 2")}
    first.start()


def test_a_card_that_says_it_is_broken_is_passed_over(balancer):
    """vLLM answers 503 once its engine has died."""
    port, (first, _second), _checks = balancer
    first.status = 503
    assert {_ask(port) for _ in range(10)} == {(200, "card 2")}


def test_with_no_card_left_the_connection_just_ends(balancer):
    """The API takes that for a server that is down. An error page would be read as
    the tutor's reply."""
    port, cards, _checks = balancer
    for card in cards:
        card.stop()
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        _ask(port)
    for card in cards:
        card.start()


def test_words_arrive_as_they_are_written(balancer):
    port, _cards, _checks = balancer
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", "/slow", b"{}")
    started = time.monotonic()
    response = connection.getresponse()
    assert response.read(5) == b"word "
    assert time.monotonic() - started < 1
    connection.close()


def test_a_child_who_stops_the_answer_frees_the_card(balancer):
    port, cards, _checks = balancer
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", "/slow", b"{}")
    response = connection.getresponse()
    response.read(5)
    response.close()
    connection.close()
    _wait_until(lambda: any(card.hung_up.is_set() for card in cards))


def test_a_long_conversation_fits(balancer):
    port, cards, _checks = balancer
    assert _ask(port, body=b"x" * 5_000_000)[0] == 200
    assert max(len(body) for card in cards for _path, body in card.asked) == 5_000_000


def test_each_card_is_tested_with_a_real_question(balancer):
    _port, cards, _checks = balancer
    for card in cards:
        _wait_until(lambda: len({path for path, _body in card.tested}) == 2)
        asked = {path: json.loads(body) for path, body in card.tested}
        assert asked["/v1/chat/completions"]["model"] == "tutor"
        assert asked["/v1/chat/completions"]["max_tokens"] == 1
        assert asked["/api/generate"]["model"] == "guard"
        assert asked["/api/generate"]["stream"] is False


def test_a_card_that_hangs_is_left_out_and_its_students_are_let_go(balancer):
    """The programs of a card whose driver hangs still take questions, and never answer."""
    port, (first, second), _checks = balancer
    first.works.clear()
    with ThreadPoolExecutor(6) as pool:
        started = time.monotonic()
        waiting = [pool.submit(_ask, port) for _ in range(6)]
        for one in waiting:
            try:
                assert one.result() == (200, "card 2")
            except (http.client.RemoteDisconnected, ConnectionError):
                pass  # the API asks the child to try again
        assert time.monotonic() - started < 6  # the server alone would take 10
    asked = len(first.asked)
    assert {_ask(port) for _ in range(10)} == {(200, "card 2")}
    assert len(first.asked) == asked
    first.works.set()
    _wait_until(lambda: _ask(port)[1] == "card 1")


def test_a_safety_check_on_a_card_that_hangs_is_asked_again_elsewhere(balancer):
    _port, (first, second), checks = balancer
    first.works.clear()
    with ThreadPoolExecutor(4) as pool:
        answers = pool.map(lambda _n: _ask(checks, "/api/generate"), range(4))
        assert set(answers) == {(200, "card 2")}
    assert first.asked


def test_cards_that_all_fail_the_test_are_asked_all_the_same(balancer):
    """Slow is better than nothing: they may only have too much to do."""
    port, cards, checks = balancer
    for card in cards:
        card.fails_the_test = True
    time.sleep(1.5)
    for asked in (port, checks):
        assert {_ask(asked) for _ in range(6)} == {(200, "card 1"), (200, "card 2")}
