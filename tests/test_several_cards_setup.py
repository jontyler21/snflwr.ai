"""scripts/several_cards.py sets a school server up for several graphics cards.

The first part compares what it writes with the rest of the stack. The second runs the
balancer it writes in a real nginx, in front of servers that count what they are asked.
"""

import http.client
import json
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from scripts import several_cards
from tests.test_nginx_gateway import _free_port, _nginx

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
        assert named <= set(re.findall(r"server (\S+) resolve", config))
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
    assert "access_log off;" in several_cards.balancer_config(2)


def test_no_card_can_be_reached_from_outside_or_by_the_chat_page():
    for name, service in _services(3).items():
        assert "ports" not in service, name
        if name != "snflwr-api":
            assert set(service.get("networks", ["snflwr-ollama-net"])) == {
                "snflwr-ollama-net"
            }, name


def test_images_and_weights_are_pinned():
    services = _services(2)
    assert re.search(r"@sha256:[0-9a-f]{64}$", services["tutor-1"]["image"])
    assert re.fullmatch(r"[0-9a-f]{40}", several_cards.WEIGHTS_REVISION)
    assert services["cards"]["image"] == STACK["nginx"]["image"]
    assert services["ollama-2"]["image"] == STACK["ollama"]["image"]


def test_the_checks_run_on_the_card_and_stay_there():
    services = _services(2)
    api = services["snflwr-api"]["environment"]
    assert api["SAFETY_MODEL_NUM_GPU"] == api["DISCLOSURE_MODEL_NUM_GPU"] == "999"
    for name in ("ollama", "ollama-2"):
        assert services[name]["environment"]["OLLAMA_KEEP_ALIVE"] == "-1"
        assert services[name]["environment"]["OLLAMA_NUM_PARALLEL"] == "8"


@pytest.mark.parametrize("cards", range(1, 9))
def test_the_database_has_room_for_every_process(cards):
    """tests/test_school_stack.py adds up the whole stack with 16 processes of 8."""
    api = _services(cards)["snflwr-api"]["environment"]
    connections = (int(api["API_WORKERS"]) + 1) * int(api["POSTGRES_MAX_CONNECTIONS"])
    assert connections <= 17 * 8


def test_every_service_that_stays_reports_its_health():
    for name, service in _services(2).items():
        if name == "tutor-weights" or name in STACK:
            continue
        # The image of Ollama brings its own.
        assert "healthcheck" in service or service["image"] == STACK["ollama"]["image"]


def test_the_files_are_written_where_compose_looks_and_git_does_not(tmp_path):
    written = several_cards.write(2, several_cards.first(2), tmp_path)
    assert {path.name for path in written} == {"docker-compose.cards.yml", "nginx.conf"}
    mounted = _services(2)["cards"]["volumes"][0].split(":")[0]
    folder = ROOT / "docker" / "compose"
    assert (folder / mounted).resolve() == (several_cards.FOLDER / "nginx.conf")
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", str(several_cards.FOLDER / "nginx.conf")],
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
    if shutil.which("docker") is None or subprocess.run(
        ["docker", "compose", "version"], capture_output=True
    ).returncode:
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


# ---------------------------------------------------------------------------
# The balancer, in a real nginx
# ---------------------------------------------------------------------------


class Server:
    """Stands in for one card's vLLM or Ollama."""

    def __init__(self, name):
        self.name = name
        self.asked = []
        self.waiting = threading.Event()
        self.waiting.set()
        self.status = 200
        self.hung_up = threading.Event()
        card = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                card.asked.append((self.path, body))
                card.waiting.wait(10)
                self.send_response(card.status)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    if self.path == "/slow":
                        for _ in range(100):
                            self._chunk(b"word ")
                            time.sleep(0.05)
                    self._chunk(card.name.encode())
                    self.wfile.write(b"0\r\n\r\n")
                except OSError:
                    card.hung_up.set()
                    self.close_connection = True

            def _chunk(self, data):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                self.wfile.flush()

            def log_message(self, *_args):
                pass

        self.port = _free_port()
        self.handler = Handler
        self.start()

    def start(self):
        self.http = ThreadingHTTPServer(("127.0.0.1", self.port), self.handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def stop(self):
        self.http.shutdown()
        self.http.server_close()


@pytest.fixture
def balancer(tmp_path):
    cards = [Server("card 1"), Server("card 2")]
    config = several_cards.balancer_config(2)
    ports = {name: _free_port() for name in ("8000", "11434", "8081")}
    for listen, port in ports.items():
        config, found = re.subn(
            rf"listen (127\.0\.0\.1:)?{listen};", f"listen 127.0.0.1:{port};", config
        )
        assert found == 1
    for number, card in enumerate(cards, 1):
        for name in (f"tutor-{number}:8000", f"ollama-{number}:11434", "ollama:11434"):
            if name == "ollama:11434" and number > 1:
                continue
            config = config.replace(
                f"server {name} resolve", f"server 127.0.0.1:{card.port}"
            )
    assert not re.search(r"server \S+ resolve", config)
    with _nginx(tmp_path, config, ports["8081"]):
        yield ports["8000"], cards
    for card in cards:
        card.stop()


def _ask(port, path="/v1/chat/completions", body=b"{}"):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("POST", path, body)
        response = connection.getresponse()
        return response.status, response.read().decode()
    finally:
        connection.close()


def test_students_are_shared_between_the_cards(balancer):
    port, cards = balancer
    for card in cards:
        card.waiting.clear()
    with ThreadPoolExecutor(20) as pool:
        asked = [pool.submit(_ask, port) for _ in range(20)]
        time.sleep(1)
        assert [len(card.asked) for card in cards] == [10, 10]
        for card in cards:
            card.waiting.set()
        assert {a.result()[0] for a in asked} == {200}


def test_the_card_with_less_to_do_gets_the_next_student(balancer):
    port, (first, second) = balancer
    first.waiting.clear()
    with ThreadPoolExecutor(8) as pool:
        for _ in range(8):
            pool.submit(_ask, port)
            time.sleep(0.05)
        time.sleep(0.3)
        assert len(first.asked) < len(second.asked)
        first.waiting.set()


def test_a_card_that_is_gone_is_passed_over(balancer):
    port, (first, second) = balancer
    first.stop()
    assert {_ask(port) for _ in range(10)} == {(200, "card 2")}
    first.start()


def test_a_card_that_says_it_is_broken_is_passed_over(balancer):
    """vLLM answers 503 once its engine has died."""
    port, (first, _second) = balancer
    first.status = 503
    assert {_ask(port) for _ in range(10)} == {(200, "card 2")}


def test_with_no_card_left_the_connection_just_ends(balancer):
    """The API takes that for a server that is down. An error page would be read as
    the tutor's reply."""
    port, cards = balancer
    for card in cards:
        card.stop()
    with pytest.raises((http.client.RemoteDisconnected, ConnectionError)):
        _ask(port)
    for card in cards:
        card.start()


def test_words_arrive_as_they_are_written(balancer):
    port, _cards = balancer
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", "/slow", b"{}")
    started = time.monotonic()
    response = connection.getresponse()
    assert response.read(5) == b"word "
    assert time.monotonic() - started < 1
    connection.close()


def test_a_child_who_stops_the_answer_frees_the_card(balancer):
    port, cards = balancer
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", "/slow", b"{}")
    response = connection.getresponse()
    response.read(5)
    response.close()
    connection.close()
    deadline = time.monotonic() + 3
    while not any(card.hung_up.is_set() for card in cards):
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_a_long_conversation_fits(balancer):
    port, cards = balancer
    assert _ask(port, body=b"x" * 5_000_000)[0] == 200
    assert max(len(body) for card in cards for _path, body in card.asked) == 5_000_000
