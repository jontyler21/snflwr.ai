"""The production gateway must never share one person's reply with another, and
must send every path to the service that owns it.

2026-12-23: enterprise/nginx/nginx.conf cached ``/api/`` replies under a key that
ignored who was asking, so for five minutes after a parent opened their account a
signed-out request for the same URL received that parent's email address. The
same block sent *all* of ``/api/`` to snflwr-api, but Open WebUI has its own
``/api/`` namespace (``/api/config``, ``/api/v1/*``, ``/api/chat/completions``),
so the student chat UI got 404s; and the parent and admin dashboards, which
snflwr-api serves, were sent to Open WebUI.

These tests run the shipped nginx.conf in a real nginx in front of two recording
stub services. Only machine-specific values (ports, certificate and log paths,
upstream addresses) are substituted, and each substitution must match, so a
config change cannot silently detach the test from the file that ships.
"""

import asyncio
import gzip
import json
import os
import re
import shutil
import ssl
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socket import AF_INET, SOCK_STREAM, socket

import pytest
import yaml

from tests.test_plain_links import OPENS, WRITES

ROOT = Path(__file__).resolve().parents[1]
NGINX_DIR = ROOT / "enterprise" / "nginx"
NGINX_CONF = NGINX_DIR / "nginx.conf"
COMPOSE = ROOT / "docker" / "compose" / "docker-compose.yml"
K8S = ROOT / "enterprise" / "k8s"

API = "snflwr-api"
OWUI = "open-webui"

# Both services define these two. The browser's caller is Open WebUI's own UI;
# snflwr-api's versions exist for Open WebUI's server-to-server Ollama calls,
# which stay on the internal network and never cross the gateway.
OWUI_WINS = {"/api/version", "/api/embeddings"}

# Open WebUI v0.14.3 (the pinned image): one path per /api/ route family declared
# in open_webui/main.py, plus the non-/api/ surfaces its UI depends on.
OWUI_REQUESTS = [
    ("GET", "/"),
    ("GET", "/auth/"),  # its sign-in page
    ("GET", "/api/config"),
    ("GET", "/api/models"),
    ("GET", "/api/models/base"),
    ("POST", "/api/embeddings"),
    ("POST", "/api/chat/completions"),
    ("POST", "/api/chat/completed"),
    ("POST", "/api/chat/actions/some-action"),
    ("POST", "/api/message"),
    ("POST", "/api/v1/chats/chat-1/runs/cancel"),
    ("GET", "/api/v1/runs"),
    ("GET", "/api/events"),
    ("GET", "/api/version"),
    ("GET", "/api/version/updates"),
    ("GET", "/api/changelog"),
    ("GET", "/api/usage"),
    ("GET", "/api/v1/auths/"),
    ("POST", "/api/v1/auths/signin"),
    ("POST", "/api/v1/auths/signout"),
    ("GET", "/api/v1/chats/"),
    ("POST", "/api/v1/chat/completions"),
    # Same words as snflwr-api's prefixes, but under Open WebUI's /api/v1/.
    ("GET", "/api/v1/analytics/summary"),
    ("GET", "/ollama/api/tags"),
    ("GET", "/ws/socket.io/"),
    ("GET", "/static/favicon.png"),
    ("GET", "/static/fonts/NotoSans-Regular.ttf"),
    # Near misses: a longer word must not be captured by a snflwr-api prefix.
    ("GET", "/api/authors"),
    ("GET", "/administrator"),
]

PARENT_A = "Bearer parent-a-session"
PARENT_B = "Bearer parent-b-session"


def _snflwr_requests():
    """Every (method, path) snflwr-api really serves that the gateway exposes."""
    from api.server import app

    requests = {("GET", "/api/ws/monitor")}  # WebSocket: absent from OpenAPI
    for template, operations in app.openapi()["paths"].items():
        if template in OWUI_WINS or template in {"/", "/metrics"}:
            continue  # "/" is the chat UI; /metrics is scraped internally only
        path = re.sub(r"\{[^}]+\}", "id-1", template)
        requests.update((method.upper(), path) for method in operations)
    requests.update(
        ("GET", asset)
        for asset in (
            "/admin/static/app.js",
            "/dashboard/static/app.js",
            "/dashboard/fonts/Roboto-Variable.ttf",
            "/static/fonts/Roboto-Variable.ttf",
        )
    )
    return sorted(requests)


class _StubService:
    """Answers every request with who it is and exactly what it received."""

    def __init__(self, name):
        self.name = name
        self.received = []  # every path, in order
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _reply(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                stub.received.append(self.path)
                if "hold" in self.path:
                    time.sleep(1)  # long enough for a burst to be in flight at once
                caller = self.headers.get("Authorization") or self.headers.get("Cookie")
                body = json.dumps(
                    {
                        "service": stub.name,
                        "path": self.path,
                        "caller": caller,
                        "upgrade": self.headers.get("Upgrade"),
                        "connection": self.headers.get("Connection"),
                    }
                ).encode()
                # Always 200 and no Cache-Control: the most cacheable reply there
                # is, so only the gateway's own behavior is under test.
                self.send_response(200)
                # Open WebUI answers an unknown name with its start page
                kind = "text/html" if "unknown" in self.path else "application/json"
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _reply

            def log_message(self, format, *args):  # noqa: A002 - stdlib signature
                pass

        class Server(ThreadingHTTPServer):
            request_queue_size = 1024  # a school connects at once

        self._server = Server(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()


class _Gateway:
    def __init__(self, port, owui, workdir):
        self._port = port
        self._workdir = workdir
        self.owui = owui
        self._tls = ssl.create_default_context()
        self._tls.check_hostname = False
        self._tls.verify_mode = ssl.CERT_NONE

    def request(self, method, path, headers=None):
        connection = HTTPSConnection(
            "127.0.0.1", self._port, timeout=10, context=self._tls
        )
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def logged(self, browser):
        """The lines of every access log about requests of ``browser``. nginx writes
        them after it has answered, so the first one can take a moment."""
        until = time.monotonic() + 10
        while True:
            lines = [
                line
                for log in self._workdir.glob("*access.log")
                for line in log.read_text().splitlines()
                if browser in line
            ]
            if lines or time.monotonic() > until:
                return lines
            time.sleep(0.05)

    def statuses(self, method, paths, workers=40):
        """The status of each path. Every worker keeps its connection, so that
        thousands of requests take seconds."""
        paths = list(paths)

        def work(first):
            connection = HTTPSConnection(
                "127.0.0.1", self._port, timeout=60, context=self._tls
            )
            found = []
            try:
                for path in paths[first::workers]:
                    connection.request(method, path)
                    response = connection.getresponse()
                    response.read()
                    found.append(response.status)
            finally:
                connection.close()
            return found

        with ThreadPoolExecutor(max_workers=workers) as pool:
            return [s for found in pool.map(work, range(workers)) for s in found]

    def in_progress(self, path, count):
        """The status of each of ``count`` requests that are all open together."""
        head = f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"

        async def one(everyone_connected):
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", self._port, ssl=self._tls
            )
            try:
                await everyone_connected.wait()
                writer.write(head.encode())
                return int((await reader.readline()).split()[1])
            finally:
                writer.close()

        async def everyone():
            connected = asyncio.Barrier(count)
            return await asyncio.gather(*(one(connected) for _ in range(count)))

        return asyncio.run(everyone())

    def json(self, method, path, headers=None):
        status, _, body = self.request(method, path, headers)
        assert status == 200, f"{method} {path} -> {status}: {body[:200]!r}"
        return json.loads(body)


def _free_port():
    with socket(AF_INET, SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _write_self_signed_certificate(directory):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "snflwr.example.com")])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem = certificate.public_bytes(serialization.Encoding.PEM)
    (directory / "fullchain.pem").write_bytes(pem)
    (directory / "chain.pem").write_bytes(pem)
    (directory / "privkey.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


def _render_config(workdir, https_port, api_port, owui_port, throttled):
    """The shipped nginx.conf with only machine-specific values replaced."""
    config = NGINX_CONF.read_text()

    def substitute(pattern, replacement):
        nonlocal config
        config, count = re.subn(pattern, lambda _: replacement, config, flags=re.M)
        assert count, f"nginx.conf no longer contains {pattern!r}; update this test"

    substitute(r"server snflwr-api:8000 resolve;", f"server 127.0.0.1:{api_port};")
    substitute(r"server open-webui:8080 resolve;", f"server 127.0.0.1:{owui_port};")
    substitute(r"listen 80;", f"listen 127.0.0.1:{_free_port()};")
    substitute(r"listen 443 ssl", f"listen 127.0.0.1:{https_port} ssl")
    substitute(r"/etc/nginx/ssl/", f"{workdir}/")
    substitute(r"/var/log/nginx/", f"{workdir}/")
    if not throttled:
        # Every request here comes from one address, faster than any limit allows.
        substitute(r"rate=\d+r/[sm]", "rate=10000r/s")
    temp_paths = "".join(
        f"    {kind}_temp_path {workdir}/{kind}_temp;\n"
        for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi")
    )
    substitute(r"^http \{$", "http {\n" + temp_paths)
    if os.geteuid() == 0:
        # Started as root, workers would drop to an account that cannot enter
        # pytest's private temporary directory.
        config = "user root;\n" + config
    return config.replace("/var/cache/nginx", str(workdir / "cache"))


@contextmanager
def _nginx(workdir, config, port):
    """A real nginx on ``config``, answering on ``port``."""
    nginx = shutil.which("nginx") or shutil.which("nginx", path="/usr/sbin")
    if nginx is None:
        message = "nginx is not installed; the gateway tests need the real binary"
        if os.getenv("CI"):
            pytest.fail(message)
        pytest.skip(message)

    config_file = workdir / "nginx.conf"
    config_file.write_text(config)
    startup_log = workdir / "startup.log"
    # The config itself may name a pid file, as the one for Kubernetes does.
    pid = "" if re.search(r"^pid ", config, re.M) else f" pid {workdir}/nginx.pid;"
    with startup_log.open("wb") as output:
        process = subprocess.Popen(
            [
                nginx,
                *("-e", str(workdir / "error.log")),
                *("-c", str(config_file)),
                *("-g", f"daemon off;{pid}"),
            ],
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        deadline = time.monotonic() + 15
        while True:
            with socket(AF_INET, SOCK_STREAM) as probe:
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    break
            if process.poll() is not None or time.monotonic() > deadline:
                pytest.fail(f"nginx did not start:\n{startup_log.read_text()}")
            time.sleep(0.05)
        yield
    finally:
        process.terminate()
        process.wait(timeout=10)


@contextmanager
def _running_gateway(tmp_path_factory, throttled):
    workdir = tmp_path_factory.mktemp("nginx")
    workdir.chmod(0o755)
    (workdir / "cache").mkdir()
    _write_self_signed_certificate(workdir)
    api, owui = _StubService(API), _StubService(OWUI)
    port = _free_port()
    config = _render_config(workdir, port, api.port, owui.port, throttled)
    try:
        with _nginx(workdir, config, port):
            yield _Gateway(port, owui, workdir)
    finally:
        api.close()
        owui.close()


@pytest.fixture(scope="module")
def gateway(tmp_path_factory):
    with _running_gateway(tmp_path_factory, throttled=False) as running:
        yield running


@pytest.fixture
def throttled_gateway(tmp_path_factory):
    """The shipped rate limits, with nothing counted against them yet."""
    with _running_gateway(tmp_path_factory, throttled=True) as running:
        yield running


# ---------------------------------------------------------------------------
# One person's reply is never served to another
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/auth/account",
        "/api/profiles/parent/id-1",
        "/api/nonexistent",
        "/api/v1/auths/",
        "/dashboard",
        "/parent/overview",
        "/docs",
    ],
)
@pytest.mark.parametrize("credential", ["Authorization", "Cookie"])
def test_signed_in_reply_is_never_replayed_to_someone_else(gateway, path, credential):
    # A URL of its own per case, so no other test can have primed a cache for it.
    url = f"{path}?case={credential}"
    first = gateway.json("GET", url, {credential: PARENT_A})
    assert first["caller"] == PARENT_A

    signed_out = gateway.json("GET", url)
    assert signed_out["caller"] is None, "a signed-out caller got parent A's reply"

    other_parent = gateway.json("GET", url, {credential: PARENT_B})
    assert other_parent["caller"] == PARENT_B, "parent B got someone else's reply"


def test_gateway_starts_on_a_host_without_ipv6():
    assert not re.search(r"^\s*listen\s+\[", NGINX_CONF.read_text(), re.M)


def test_program_files_are_fetched_once_and_without_saying_for_whom(gateway):
    """Open WebUI hands out 400 files a second, and a first visit needs 165."""
    path = "/_app/immutable/chunks/fetched-once.js"
    signed_in = {"Authorization": PARENT_A, "Cookie": "token=parent-a-session"}
    first = gateway.json("GET", path, signed_in)
    assert first["service"] == OWUI
    assert first["caller"] is None, "the stored copy came from a signed-in request"

    assert set(gateway.statuses("GET", [path, f"{path}?busting=1"] * 50)) == {200}
    assert gateway.owui.received.count(path) == 1
    assert f"{path}?busting=1" not in gateway.owui.received

    _, headers, _ = gateway.request("GET", path)
    assert headers["Cache-Control"] == "max-age=31536000"
    assert "max-age=" in headers["Strict-Transport-Security"]


def test_a_start_page_is_not_kept_as_a_program_file(gateway):
    path = "/_app/immutable/unknown"
    for _ in range(2):
        _, headers, _ = gateway.request("GET", path)
        assert "Cache-Control" not in headers
    assert gateway.owui.received.count(path) == 2


def test_program_files_cannot_be_written(gateway):
    status, _, _ = gateway.request("POST", "/_app/immutable/chunks/a.js")
    assert status == 403


def _without_program_files(config):
    """The config without the one place that may keep replies."""
    config = re.sub(
        r"location \^~ /_app/immutable/ \{.*?\n        \}\n", "", config, flags=re.S
    )
    return re.sub(
        r"\n    proxy_cache_path \S+ keys_zone=program_files:[^;]*;", "", config
    )


def test_no_nginx_config_caches_anything_but_program_files():
    """Also covers the configs the running gateway does not load."""
    configs = [p for p in NGINX_DIR.rglob("*.conf*") if p.is_file()]
    assert NGINX_CONF in configs
    directive = re.compile(r"^\s*((?:proxy|fastcgi|uwsgi|scgi)_(?:cache\w*|store)\b.*)")
    found = [
        f"{path.relative_to(ROOT)}: {match.group(1)}"
        for path in configs
        for line in _without_program_files(path.read_text()).splitlines()
        if (match := directive.match(line))
    ]
    assert not found, f"response caching is enabled: {found}"


def test_compose_does_not_persist_gateway_state():
    """A named volume kept cached personal replies on disk across upgrades."""
    compose = yaml.safe_load(COMPOSE.read_text())
    mounts = [str(v) for v in compose["services"]["nginx"]["volumes"]]
    assert not [m for m in mounts if "/var/cache/nginx" in m]


def test_api_replies_forbid_storage_by_browsers_and_other_proxies():
    """Covers every deployment, including Kubernetes and the Caddy gateway."""
    from fastapi.testclient import TestClient

    from api.server import app

    client = TestClient(app)
    refused = client.get("/api/auth/account")
    assert refused.status_code == 401
    assert refused.headers["cache-control"] == "no-store"
    # Public assets carry nothing personal and stay cacheable.
    asset = client.get("/dashboard/static/app.js")
    assert asset.status_code == 200
    assert "no-store" not in asset.headers.get("cache-control", "")


# ---------------------------------------------------------------------------
# Every path reaches the service that owns it
# ---------------------------------------------------------------------------


def test_every_snflwr_route_reaches_snflwr_api(gateway):
    """Derived from the app, so a new router cannot be forgotten in nginx.conf."""
    requests = _snflwr_requests()
    assert ("GET", "/api/auth/account") in requests
    assert ("POST", "/api/chat") in requests
    misrouted = [
        f"{method} {path}"
        for method, path in requests
        if gateway.json(method, path)["service"] != API
    ]
    assert not misrouted, f"sent to Open WebUI instead of snflwr-api: {misrouted}"


@pytest.mark.parametrize("method,path", OWUI_REQUESTS)
def test_open_webui_route_reaches_open_webui(gateway, method, path):
    assert gateway.json(method, path)["service"] == OWUI


@pytest.mark.parametrize("path", ["/api/ws/monitor", "/ws/socket.io/"])
def test_websocket_upgrade_is_forwarded(gateway, path):
    received = gateway.json(
        "GET", path, {"Upgrade": "websocket", "Connection": "Upgrade"}
    )
    assert received["upgrade"] == "websocket"
    assert received["connection"] == "upgrade"


@pytest.mark.parametrize("path", ["/c/0b0f7e", "/dashboard/static/app.js"])
def test_page_load_burst_from_one_address_is_not_refused(gateway, path):
    """One page load opens dozens of requests; a school shares one address."""
    with ThreadPoolExecutor(max_workers=40) as pool:
        replies = list(
            pool.map(lambda _: gateway.request("GET", f"{path}?hold"), range(40))
        )
    assert {status for status, _, _ in replies} == {200}


# What one student's browser asks for, recorded with Open WebUI 0.11.3 and Chrome.
# The program files are left out: nginx has them.
OPENS_THE_PAGE = ["/", "/api/config", "/api/version", "/static/loader.js"] * 2
SIGNS_IN = ["/api/v1/chats/", "/api/v1/folders/", "/api/models"] * 6
ASKS = ["/api/v1/chats/"] * 8


def test_a_whole_school_can_sign_in_at_once(throttled_gateway):
    """Students, then staff, from one address; and one source is still capped."""
    # Students above the first 20 go in one after another, five a second
    students = throttled_gateway.statuses("POST", ["/api/v1/auths/signin"] * 40)
    assert students == [200] * 40

    staff = throttled_gateway.statuses("POST", ["/api/auth/login"] * 1300)
    assert set(staff) == {200, 429}
    assert 900 < staff.count(200) < 1100
    # A used-up sign-in allowance does not affect people who are already in.
    assert throttled_gateway.json("GET", "/api/config")["service"] == OWUI


def test_a_school_opening_the_chat_page_together_is_not_refused(throttled_gateway):
    """8 students at once were: over HTTP/2 one page is 100 requests in progress."""
    files = [f"/_app/immutable/chunks/{n}.js" for n in range(165)]
    assert set(throttled_gateway.statuses("GET", files * 30)) == {200}
    assert set(throttled_gateway.in_progress("/c/0b0f7e?hold", 600)) == {200}


def test_a_school_working_in_the_chat_is_not_refused(throttled_gateway):
    """What 40 students do in their first minute, in a few seconds."""
    requests = (OPENS_THE_PAGE + SIGNS_IN + ASKS) * 40
    started = time.monotonic()
    assert set(throttled_gateway.statuses("GET", requests)) == {200}
    # The first 500 at once, the others 100 a second: one address cannot keep Open
    # WebUI busy for everybody else.
    assert time.monotonic() - started > (len(requests) - 500) / 100 - 5


def test_open_chats_do_not_use_up_the_allowance_for_requests():
    config = NGINX_CONF.read_text()
    chats = config[config.index("location ^~ /ws/ {") :].split("\n        }", 1)[0]
    assert re.search(r"limit_conn open_chats (\d+);", chats)
    assert "in_progress" not in chats


def test_too_many_requests_is_what_a_refused_visitor_is_told(throttled_gateway):
    """503 told people that the server was down."""
    statuses = throttled_gateway.statuses("GET", ["/api/auth/account"] * 1500)
    assert set(statuses) == {200, 429}


def test_dashboards_load_for_many_staff_behind_one_address(throttled_gateway):
    paths = [
        "/api/auth/account",
        "/api/profiles/parent/id-1",
        "/api/safety/alerts/id-1",
        "/api/safety/incidents/id-1",
        "/api/vault/status",
    ] * 150
    assert set(throttled_gateway.statuses("GET", paths)) == {200}


@pytest.mark.parametrize(
    "path", ["/api/v1/auths/signup", "//api/v1//auths/signup", "/api/v1/auths/%73ignup"]
)
def test_nobody_makes_an_account_on_the_chat_page_from_outside(gateway, path):
    """The first one there becomes its administrator."""
    status, _, body = gateway.request("POST", path)
    assert status == 403
    assert "administrator" in json.loads(body)["detail"]


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/auths/oauth/oidc/token/exchange",
        "/api/v1//auths/%6fauth/oidc/token/exchange",
    ],
)
def test_the_api_signs_in_to_the_chat_page_only_from_inside(gateway, path):
    assert gateway.request("POST", path)[0] == 404


def test_what_the_chat_page_asks_the_api_is_not_open_to_the_network(gateway):
    answer = gateway.json("GET", "/api/chat-page/userinfo")
    assert answer["service"] == OWUI


def test_a_link_opens_the_chat_page_but_does_not_write_in_it(gateway):
    for link in [*WRITES, "//?q=hello"]:
        status, headers, _ = gateway.request("GET", link)
        assert (status, headers["Location"]) == (302, "/"), link
        assert headers["X-Content-Type-Options"] == "nosniff"
    for link in OPENS:
        assert gateway.request("GET", link)[0] == 200, link


@pytest.mark.parametrize(
    "path", ["/api/parental-consent/verify", "/reset-password", "/verify-email"]
)
def test_the_log_does_not_keep_what_an_emailed_link_can_be_used_with(gateway, path):
    page = f"https://snflwr.example.com{path}?token=s3cret"
    browser = f"browser for {path}"
    headers = {"Referer": page, "User-Agent": browser}
    gateway.request("GET", f"{path}?token=s3cret&profile_id=1", headers)
    (line,) = gateway.logged(browser)
    assert "s3cret" not in line and "profile_id" not in line
    assert f'"GET {path} HTTP/1.1"' in line


@pytest.mark.parametrize("path", ["/api/auth/account", "/api/config", "/dashboard"])
def test_security_headers_survive_on_every_location(gateway, path):
    """An add_header inside a location discards all the inherited ones."""
    _, headers, _ = gateway.request("GET", path)
    assert "max-age=" in headers["Strict-Transport-Security"]
    assert headers["X-Content-Type-Options"] == "nosniff"


# ---------------------------------------------------------------------------
# Chat cannot go around the safety service
# ---------------------------------------------------------------------------


def _open_webui_environment(source):
    if source == "compose":
        compose = yaml.safe_load(COMPOSE.read_text())
        entries = compose["services"]["open-webui"]["environment"]
        return dict(entry.split("=", 1) for entry in entries)
    documents = yaml.safe_load_all((K8S / "open-webui-deployment.yaml").read_text())
    deployment = next(d for d in documents if d["kind"] == "Deployment")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    return {e["name"]: e["value"] for e in container["env"] if "value" in e}


@pytest.mark.parametrize(
    "source,safety_service",
    [
        ("compose", "http://snflwr-api:8000"),
        ("kubernetes", "http://snflwr-api-service:8000"),
    ],
)
def test_open_webui_can_only_generate_through_the_safety_service(
    source, safety_service
):
    """The gateway hands /api/chat/completions to Open WebUI, so Open WebUI's
    only model provider has to be the safety service."""
    environment = _open_webui_environment(source)
    assert environment["OLLAMA_BASE_URL"] == safety_service
    assert environment["ENABLE_OPENAI_API"] == "false"
    assert environment["ENABLE_TETHER"] == "false"


def test_gateway_has_no_path_to_a_model_server():
    config = re.sub(r"#.*", "", NGINX_CONF.read_text())
    upstreams = set(re.findall(r"^\s*server\s+([^\s;{]+)[^;{]*;", config, re.M))
    assert upstreams == {"snflwr-api:8000", "open-webui:8080"}
    targets = set(re.findall(r"proxy_pass\s+([^;]+);", config))
    assert targets == {"http://snflwr_api", "http://open_webui"}


# ---------------------------------------------------------------------------
# Kubernetes ingress: the same two faults
# ---------------------------------------------------------------------------


def _ingresses():
    found = {}
    for path in sorted(K8S.glob("*.yaml")):
        for document in yaml.safe_load_all(path.read_text()):
            if document and document["kind"] == "Ingress":
                found[document["metadata"]["name"]] = document
    return found


def test_kubernetes_ingress_gives_each_service_its_own_host():
    """With no shared host there is no shared /api/ namespace to misroute."""
    routes = {}
    for ingress in _ingresses().values():
        for rule in ingress["spec"]["rules"]:
            for path in rule["http"]["paths"]:
                service = path["backend"]["service"]
                routes.setdefault(rule["host"], []).append(
                    (path["path"], service["name"], service["port"]["number"])
                )
    assert routes == {
        "api.snflwr.ai": [("/", "snflwr-api-service", 8000)],
        "chat.snflwr.ai": [
            ("/", "open-webui-service", 8080),
            ("/_app/immutable", "open-webui-service", 8081),
        ],
    }


def test_kubernetes_ingress_does_not_cache():
    ingresses = _ingresses()
    assert ingresses
    for name, ingress in ingresses.items():
        annotations = ingress["metadata"].get("annotations", {})
        caching = [k for k, v in annotations.items() if "cache" in f"{k} {v}".lower()]
        assert not caching, f"{name} enables caching: {caching}"


def _program_files_config():
    documents = yaml.safe_load_all((K8S / "open-webui-deployment.yaml").read_text())
    (config,) = [
        d
        for d in documents
        if d["metadata"]["name"] == "open-webui-program-files"
        and d["kind"] == "ConfigMap"
    ]
    return config["data"]["nginx.conf"]


def test_kubernetes_hands_out_program_files_without_open_webui(tmp_path_factory):
    """Traefik keeps no copies, so an nginx beside Open WebUI does this there."""
    workdir = tmp_path_factory.mktemp("program-files")
    workdir.chmod(0o755)
    folder = workdir / "files" / "_app" / "immutable"
    folder.mkdir(parents=True)
    (folder / "a.js").write_text("plain")
    (folder / "a.js.gz").write_bytes(gzip.compress(b"compressed"))
    port = _free_port()
    config = _program_files_config()
    for old, new in (
        (" /tmp/", f" {workdir}/"),
        ("root /files;", f"root {workdir}/files;"),
        ("listen 8081;", f"listen 127.0.0.1:{port};"),
    ):
        assert old in config
        config = config.replace(old, new)
    if os.geteuid() == 0:
        config = "user root;\n" + config

    with _nginx(workdir, config, port):
        connection = HTTPConnection("127.0.0.1", port, timeout=10)

        def get(path, **headers):
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()

        status, headers, body = get("/_app/immutable/a.js")
        assert (status, body) == (200, b"plain")
        assert headers["Cache-Control"] == "max-age=31536000"
        _, headers, body = get("/_app/immutable/a.js", **{"Accept-Encoding": "gzip"})
        assert headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(body) == b"compressed"
        assert get("/healthz")[0] == 200
        assert get("/_app/immutable/missing.js")[0] == 404
        assert get("/api/config")[0] == 404


def test_kubernetes_limits_fit_a_school_behind_one_address():
    """A visit is 173 requests: with everything limited to 400, three students at
    once were refused."""
    key = "traefik.ingress.kubernetes.io/router.middlewares"
    limited = {
        name: "rate-limit" in ingress["metadata"]["annotations"][key]
        for name, ingress in _ingresses().items()
    }
    assert limited == {
        "snflwr-ingress": True,
        "open-webui-ingress": True,
        "open-webui-program-files-ingress": False,
    }
    (rate,) = [
        document["spec"]["rateLimit"]
        for document in yaml.safe_load_all((K8S / "ingress.yaml").read_text())
        if "rateLimit" in document["spec"]
    ]
    students = 300
    assert rate["burst"] >= students * len(OPENS_THE_PAGE)


def test_a_slow_answer_about_a_missing_container_is_not_waited_for():
    """nginx answered 502 for 26 s after the API was replaced.

    Docker passes a name it doesn't know on to the outside DNS. When that didn't
    answer, nginx waited out its default of 30 s, long after the new container was up.
    """
    before_servers = NGINX_CONF.read_text().split("server {", 1)[0]
    timeout = re.search(r"^\s*resolver_timeout (\d+)s;", before_servers, flags=re.M)
    assert timeout and int(timeout.group(1)) <= 2
