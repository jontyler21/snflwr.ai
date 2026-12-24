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
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socket import AF_INET, SOCK_STREAM, socket

import pytest
import yaml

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

# Open WebUI v0.11.3 (the pinned image): one path per /api/ route family declared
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
    ("POST", "/api/tasks/stop/task-1"),
    ("GET", "/api/tasks/chat/chat-1"),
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
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _reply(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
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
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _reply

            def log_message(self, format, *args):  # noqa: A002 - stdlib signature
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()


class _Gateway:
    def __init__(self, port):
        self._port = port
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
        substitute(r"rate=\d+r/m", "rate=10000r/s")
    temp_paths = "".join(
        f"    {kind}_temp_path {workdir}/{kind}_temp;\n"
        for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi")
    )
    # nginx opens its built-in default access log even though each server sets its
    # own, and only root may write there.
    access_log = f"    access_log {workdir}/default_access.log;\n"
    substitute(r"^http \{$", "http {\n" + temp_paths + access_log)
    if os.geteuid() == 0:
        # Started as root, workers would drop to an account that cannot enter
        # pytest's private temporary directory.
        config = "user root;\n" + config
    # Present only if someone reintroduces a cache; keep it runnable so the
    # behavioral tests below are what fail.
    return config.replace("/var/cache/nginx", str(workdir / "cache"))


@contextmanager
def _running_gateway(tmp_path_factory, throttled):
    nginx = shutil.which("nginx") or shutil.which("nginx", path="/usr/sbin")
    if nginx is None:
        message = "nginx is not installed; the gateway tests need the real binary"
        if os.getenv("CI"):
            pytest.fail(message)
        pytest.skip(message)

    workdir = tmp_path_factory.mktemp("nginx")
    workdir.chmod(0o755)
    (workdir / "cache").mkdir()
    _write_self_signed_certificate(workdir)
    api, owui = _StubService(API), _StubService(OWUI)
    port = _free_port()
    config = workdir / "nginx.conf"
    config.write_text(_render_config(workdir, port, api.port, owui.port, throttled))

    startup_log = workdir / "startup.log"
    with startup_log.open("wb") as output:
        process = subprocess.Popen(
            [
                nginx,
                *("-e", str(workdir / "error.log")),
                *("-c", str(config)),
                *("-g", f"daemon off; pid {workdir}/nginx.pid;"),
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
        yield _Gateway(port)
    finally:
        process.terminate()
        process.wait(timeout=10)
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


def test_no_nginx_config_enables_a_response_cache():
    """Also covers the configs the running gateway does not load."""
    configs = [p for p in NGINX_DIR.rglob("*.conf*") if p.is_file()]
    assert NGINX_CONF in configs
    directive = re.compile(r"^\s*((?:proxy|fastcgi|uwsgi|scgi)_(?:cache\w*|store)\b.*)")
    found = [
        f"{path.relative_to(ROOT)}: {match.group(1)}"
        for path in configs
        for line in path.read_text().splitlines()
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


@pytest.mark.parametrize("path", ["/", "/dashboard/static/app.js"])
def test_page_load_burst_from_one_address_is_not_refused(gateway, path):
    """One page load opens dozens of requests; a school shares one address."""
    with ThreadPoolExecutor(max_workers=40) as pool:
        replies = list(
            pool.map(lambda _: gateway.request("GET", f"{path}?hold"), range(40))
        )
    assert {status for status, _, _ in replies} == {200}


def _burst(gateway, method, paths):
    with ThreadPoolExecutor(max_workers=40) as pool:
        return list(pool.map(lambda path: gateway.request(method, path)[0], paths))


def test_a_whole_school_can_sign_in_at_once(throttled_gateway):
    """Students, then staff, from one address; and one source is still capped."""
    assert (
        _burst(throttled_gateway, "POST", ["/api/v1/auths/signin"] * 200) == [200] * 200
    )
    assert _burst(throttled_gateway, "POST", ["/api/auth/login"] * 60) == [200] * 60

    statuses = _burst(throttled_gateway, "POST", ["/api/v1/auths/signin"] * 200)
    assert set(statuses) == {200, 429}
    assert statuses.count(429) > 100
    # A used-up sign-in allowance does not affect people who are already in.
    assert throttled_gateway.json("GET", "/api/config")["service"] == OWUI


def test_dashboards_load_for_many_staff_behind_one_address(throttled_gateway):
    paths = [
        "/api/auth/account",
        "/api/profiles/parent/id-1",
        "/api/safety/alerts/id-1",
        "/api/safety/incidents/id-1",
        "/api/vault/status",
    ] * 30
    assert _burst(throttled_gateway, "GET", paths) == [200] * len(paths)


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
    assert environment["ENABLE_DIRECT_CONNECTIONS"] == "false"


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
    routes = {
        rule["host"]: [
            (p["path"], p["pathType"], p["backend"]["service"]["name"])
            for p in rule["http"]["paths"]
        ]
        for ingress in _ingresses().values()
        for rule in ingress["spec"]["rules"]
    }
    assert routes == {
        "api.snflwr.ai": [("/", "Prefix", "snflwr-api-service")],
        "chat.snflwr.ai": [("/", "Prefix", "open-webui-service")],
    }


def test_kubernetes_ingress_does_not_cache():
    ingresses = _ingresses()
    assert ingresses
    for name, ingress in ingresses.items():
        annotations = ingress["metadata"].get("annotations", {})
        caching = [k for k, v in annotations.items() if "cache" in f"{k} {v}".lower()]
        assert not caching, f"{name} enables caching: {caching}"


def test_a_slow_answer_about_a_missing_container_is_not_waited_for():
    """nginx answered 502 for 26 s after the API was replaced.

    Docker passes a name it doesn't know on to the outside DNS. When that didn't
    answer, nginx waited out its default of 30 s, long after the new container was up.
    """
    before_servers = NGINX_CONF.read_text().split("server {", 1)[0]
    timeout = re.search(r"^\s*resolver_timeout (\d+)s;", before_servers, flags=re.M)
    assert timeout and int(timeout.group(1)) <= 2
