"""The school stack must start from the steps in enterprise/README.md.

On 2026-12-23 it could not. Each part looked right on its own, and the parts did
not agree: the API demanded settings that Compose never passed, clients demanded
encryption that Postgres did not offer, the setup wizard left out settings that
Compose demanded, and the build script chose a tutor the app refuses to serve.

These tests compare the parts with each other. They need no Docker, so they run
in the ordinary suite. scripts/ci/school_stack_smoke.sh boots the real stack.
"""

import json
import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
from ipaddress import ip_address, ip_network
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from dotenv import dotenv_values

from api.routes.ollama_proxy.chat_title import TITLE_REQUEST
from core.serving_plan import CERTIFIED_BACKBONES, GPU_RESERVE_GB, baked_num_ctx_for

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = ROOT / "docker" / "compose" / "docker-compose.yml"
SERVICES = yaml.safe_load(COMPOSE_FILE.read_text())["services"]
APP_SERVICES = ("snflwr-api", "celery-worker", "celery-beat")
CERTIFIED = CERTIFIED_BACKBONES[0]


def environment(service: str) -> dict:
    """A service's environment as a dict, whichever way the file writes it."""
    env = SERVICES[service].get("environment", {})
    if isinstance(env, dict):
        return {name: str(value) for name, value in env.items()}
    return dict(item.split("=", 1) for item in env)


def required_settings() -> set:
    """Names the Compose file refuses to start without: ``${NAME:?message}``."""
    return set(re.findall(r"\$\{([A-Z0-9_]+):\?", COMPOSE_FILE.read_text()))


def load_wizard():
    spec = importlib.util.spec_from_file_location(
        "setup_production", ROOT / "scripts" / "setup_production.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Compose file
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("service", APP_SERVICES)
def test_app_services_get_the_secure_cookie_setting(service):
    """Production refuses to start without it, and it must not be optional."""
    assert environment(service)["CSRF_COOKIE_SECURE"] == "true"


def test_postgres_offers_the_encryption_its_clients_demand():
    command = SERVICES["postgres"]["command"]
    command = command if isinstance(command, str) else " ".join(command)
    assert "ssl=on" in command

    for service in APP_SERVICES:
        assert (
            environment(service)["POSTGRES_SSLMODE"] == "${POSTGRES_SSLMODE:-require}"
        )
    assert (
        "sslmode=${POSTGRES_SSLMODE:-require}"
        in environment("open-webui")["DATABASE_URL"]
    )


def test_postgres_waits_for_its_certificate():
    assert SERVICES["postgres"]["depends_on"]["postgres-tls"] == {
        "condition": "service_completed_successfully"
    }
    # It writes a private key and talks to nobody.
    assert SERVICES["postgres-tls"]["network_mode"] == "none"


def test_database_has_room_for_every_connection_the_stack_can_open():
    """On a machine with 16 threads the idle stack alone used to need 176 of 100."""

    def pool(service):
        value = environment(service)["POSTGRES_MAX_CONNECTIONS"]
        return int(re.sub(r"\$\{\w+:-(\d+)\}", r"\1", value))

    most_api_workers = int(
        re.search(
            r"PostgreSQL has room for (\d+)",
            (ROOT / ".env.production.example").read_text(),
        ).group(1)
    )
    celery = re.search(
        r"--concurrency=(\d+)", str(SERVICES["celery-worker"]["command"])
    )
    # A parent process counts as well: it imports the app before it forks.
    needed = (
        (most_api_workers + 1) * pool("snflwr-api")
        + (int(celery.group(1)) + 1) * pool("celery-worker")
        + pool("celery-beat")
        + 2 * int(environment("open-webui")["DATABASE_POOL_SIZE"])
    )

    settings = dict(
        item.split("=", 1) for item in SERVICES["postgres"]["command"] if "=" in item
    )
    kept_for_admins_and_backups = 10
    assert needed + kept_for_admins_and_backups <= int(settings["max_connections"])


def test_worker_reads_the_encryption_key_the_api_writes():
    """The key lives in /app/data. Without the shared volume the worker makes
    its own, and cannot decrypt the parent addresses it sends alerts to."""

    def data_volume(service):
        return [
            v for v in SERVICES[service]["volumes"] if v.split(":")[1] == "/app/data"
        ]

    assert data_volume("snflwr-api")
    assert data_volume("celery-worker") == data_volume("snflwr-api")


def test_worker_reads_every_queue_tasks_are_sent_to():
    """A task on any other queue is never run, and waits in Redis for good."""
    from utils.celery_config import celery_app

    command = SERVICES["celery-worker"]["command"]
    read = set(re.search(r"-Q (\S+)", command).group(1).split(","))
    declared = {queue.name for queue in celery_app.conf.task_queues}
    routed = {route["queue"] for route in celery_app.conf.task_routes.values()}
    assert read == declared
    assert routed | {celery_app.conf.task_default_queue} <= read


def test_every_long_running_service_reports_its_health():
    """``up --wait`` and the smoke test trust these. Only the one-shot
    certificate service may go without. The Open WebUI image brings its own check."""
    own_image_checks = {
        "snflwr-api": ROOT / "docker" / "Dockerfile",
        "ollama": ROOT / "docker" / "Dockerfile.ollama",
    }
    missing = []
    for name, service in SERVICES.items():
        if name in ("postgres-tls", "open-webui") or "healthcheck" in service:
            continue
        dockerfile = own_image_checks.get(name)
        if dockerfile is None or "\nHEALTHCHECK " not in dockerfile.read_text():
            missing.append(name)
    assert missing == []


def test_database_and_cache_ports_stay_private():
    for service in ("postgres", "redis", "snflwr-api", "ollama"):
        assert "ports" not in SERVICES[service]


# ---------------------------------------------------------------------------
# Tutor: registry, image, wizard and example file name the same model
# ---------------------------------------------------------------------------


def test_ollama_image_allows_the_certified_name_only_on_its_base():
    text = (ROOT / "docker" / "Dockerfile.ollama").read_text()
    allowed = dict(re.findall(r'(\S+)\) test "\$\{CHAT_MODEL\}" = "([^"]+)" ;;', text))
    assert allowed == {entry.model: entry.base for entry in CERTIFIED_BACKBONES}


def test_modelfile_context_window_is_the_validated_one():
    text = (ROOT / "models" / "Snflwr_AI_Kids.modelfile").read_text()
    baked = int(re.search(r"^PARAMETER num_ctx (\d+)$", text, re.M).group(1))
    assert baked == baked_num_ctx_for(CERTIFIED.model)


def test_wizard_and_example_file_name_the_certified_tutor():
    wizard = load_wizard()
    example = dotenv_values(ROOT / ".env.production.example", interpolate=False)
    expected = (CERTIFIED.model, CERTIFIED.base)
    assert (wizard.TUTOR_MODEL, wizard.TUTOR_BASE_MODEL) == expected
    assert (example["OLLAMA_DEFAULT_MODEL"], example["CHAT_MODEL"]) == expected
    assert example["SAFETY_MODEL"] == wizard.SAFETY_MODEL
    assert example["DISCLOSURE_MODEL"] == wizard.DISCLOSURE_MODEL


def test_every_model_the_api_asks_for_is_built_into_the_image():
    """A missing model gives a 404, which the disclosure check only logs."""
    image_args = SERVICES["ollama"]["build"]["args"]
    api = environment("snflwr-api")
    assert image_args["SAFETY_MODEL"] == api["SAFETY_MODEL"]
    assert image_args["DISCLOSURE_MODEL"] == api["DISCLOSURE_MODEL"]
    # Read from the source: importing it would pick up a developer's own setting.
    source = (ROOT / "safety" / "disclosure_semantic.py").read_text()
    default = re.search(r'os\.getenv\("DISCLOSURE_MODEL", "([^"]+)"\)', source).group(1)
    assert api["DISCLOSURE_MODEL"] == f"${{DISCLOSURE_MODEL:-{default}}}"
    assert load_wizard().DISCLOSURE_MODEL == default

    dockerfile = (ROOT / "docker" / "Dockerfile.ollama").read_text()
    for name in ("SAFETY_MODEL", "DISCLOSURE_MODEL"):
        assert f'RUN test -n "${{{name}}}"' in dockerfile
        assert f'ollama pull "${{{name}}}"' in dockerfile


def test_open_webui_connects_itself_to_the_safety_api():
    """Without the key the API answers 401 and students see no tutor."""
    service = SERVICES["open-webui"]
    mounted = {
        inside: outside
        for outside, inside in (v.split(":")[:2] for v in service["volumes"])
    }
    script = service["command"][-1].split()[-1]
    for path in (script, "/snflwr/owui_connect.py"):
        assert (COMPOSE_FILE.parent / mounted[path]).resolve().is_file()

    env = environment("open-webui")
    assert env["SNFLWR_PROXY_URL"] == env["OLLAMA_BASE_URL"]
    assert "${INTERNAL_API_KEY:" in env["INTERNAL_API_KEY"]


@pytest.mark.parametrize("connect_exit, starts", [(0, True), (2, True), (1, False)])
def test_open_webui_starts_only_when_connected(tmp_path, connect_exit, starts):
    """0 is 'written', 2 is 'already right'. Anything else must not serve chats."""
    app = tmp_path / "app"
    app.mkdir()
    (app / "start.sh").write_text("echo started\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    python = bin_dir / "python"
    python.write_text(
        f'#!/bin/sh\ncase "$1" in *owui_connect.py) exit {connect_exit} ;; esac\n'
    )
    python.chmod(0o755)
    script = (ROOT / "enterprise" / "open-webui-start.sh").read_text()
    assert "cd /app/backend\n" in script

    result = subprocess.run(
        ["bash", "-c", script.replace("cd /app/backend\n", f"cd '{app}'\n")],
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert (result.returncode == 0) is starts
    assert ("started" in result.stdout) is starts


def test_the_networks_share_the_range_the_build_script_checks():
    """Docker creates them together. A network without a fixed range can take the
    range of another one, and then the stack does not start."""
    networks = yaml.safe_load(COMPOSE_FILE.read_text())["networks"]
    prefix = "${SNFLWR_NETWORK_PREFIX:-172.20}"
    subnets = []
    for network in networks.values():
        (config,) = network["ipam"]["config"]
        assert config["subnet"].startswith(prefix)
        subnets.append(ip_network(config["subnet"].replace(prefix, "172.20")))
    for one, other in combinations(subnets, 2):
        assert not one.overlaps(other)
    assert all(net.subnet_of(ip_network("172.20.0.0/16")) for net in subnets)

    # nginx's own address moves with them, and the API trusts that one.
    address = SERVICES["nginx"]["networks"]["snflwr-net"]["ipv4_address"]
    assert address.startswith(prefix)
    assert ip_address(address.replace(prefix, "172.20")) in subnets[0]
    assert environment("snflwr-api")["FORWARDED_ALLOW_IPS"] == address


def test_open_webui_sends_no_hidden_tutor_turns():
    open_webui = environment("open-webui")
    for task in ("TAGS", "FOLLOW_UP", "AUTOCOMPLETE"):
        assert open_webui[f"ENABLE_{task}_GENERATION"] == "false"
    # Titles are on, but the proxy answers this prompt itself (chat_title.py).
    assert open_webui["TITLE_GENERATION_PROMPT_TEMPLATE"].startswith(TITLE_REQUEST)


def test_ollama_keeps_the_tutor_and_both_safety_models_loaded():
    ollama = environment("ollama")
    assert ollama["OLLAMA_MAX_LOADED_MODELS"] == "${OLLAMA_MAX_LOADED_MODELS:-3}"
    assert ollama["OLLAMA_KEEP_ALIVE"] == "${OLLAMA_KEEP_ALIVE:-30m}"
    assert ollama["LLAMA_ARG_MMPROJ_OFFLOAD"] == "${LLAMA_ARG_MMPROJ_OFFLOAD:-false}"
    assert (
        environment("snflwr-api")["SAFETY_MODEL_NUM_GPU"]
        == "${SAFETY_MODEL_NUM_GPU:-0}"
    )


def test_example_file_holds_every_required_setting():
    example = dotenv_values(ROOT / ".env.production.example", interpolate=False)
    empty = {name for name in required_settings() if not example.get(name)}
    # Left empty on purpose: a made-up address would let a school start without an
    # adult who hears about reports from home.
    assert empty == {"SAFETY_CONTACT_EMAIL"}


@pytest.mark.parametrize("service", ["snflwr-api", "celery-worker"])
def test_the_stack_does_not_start_before_the_school_names_an_adult(service):
    setting = environment(service)["SAFETY_CONTACT_EMAIL"]
    assert setting.startswith("${SAFETY_CONTACT_EMAIL:?") and "counselor" in setting
    # Without email that adult could not be told.
    assert environment(service)["SMTP_ENABLED"].startswith("${SMTP_ENABLED:?")


def test_nobody_can_sign_up_at_a_school_by_themselves():
    setting = environment("snflwr-api")["PARENT_REGISTRATION_ENABLED"]
    assert setting == "${PARENT_REGISTRATION_ENABLED:-false}"


def test_the_first_visitor_to_a_school_does_not_become_its_administrator():
    """That one comes from scripts/bootstrap_admin.py. nginx refuses the chat page's
    own way (tests/test_nginx_gateway.py)."""
    setting = environment("snflwr-api")["WEB_SETUP_ENABLED"]
    assert setting == "${WEB_SETUP_ENABLED:-false}"


# ---------------------------------------------------------------------------
# Setup wizard
# ---------------------------------------------------------------------------

SMTP_PASSWORD = 'p$HOME a #b"$x&'


@pytest.fixture(scope="module")
def wizard_output(tmp_path_factory):
    """Answer the wizard the way the smoke test does, on a copy of the script."""
    root = tmp_path_factory.mktemp("wizard")
    (root / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "setup_production.py", root / "scripts")
    answers = [
        "2", "y", "school.example.org", "admin@example.org", "1", "y",
        "y", "3", "smtp.example.org", "587", "mailer", SMTP_PASSWORD,
        # Refused: empty, the administrator's own, and one with a typing mistake.
        "alerts@example.org", "", "Admin@example.org",
        "counsellor@example.org", "counselor@example.org",
        "counselor@example.org", "Counselor@example.org", "y",
    ]  # fmt: skip
    result = subprocess.run(
        [sys.executable, "scripts/setup_production.py"],
        cwd=root,
        input="\n".join(answers) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return root / ".env.production"


def test_wizard_writes_every_setting_the_stack_requires(wizard_output):
    values = dotenv_values(wizard_output, interpolate=False)
    assert values["SAFETY_CONTACT_EMAIL"] == "counselor@example.org"
    assert required_settings(), "no required settings found: the pattern is stale"
    assert {name for name in required_settings() if not values.get(name)} == set()
    assert values["POSTGRES_SSLMODE"] == "require"
    assert values["CSRF_COOKIE_SECURE"] == "true"
    assert values["POSTGRES_PASSWORD"] != values["OWUI_DB_PASSWORD"]


def test_a_school_without_email_is_stopped_by_compose_and_told_why(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "setup_production.py", tmp_path / "scripts")
    answers = ["2", "y", "school.example.org", "admin@example.org", "1", "y", "n"]
    result = subprocess.run(
        [sys.executable, "scripts/setup_production.py"],
        cwd=tmp_path,
        input="\n".join([*answers, "y"]) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    values = dotenv_values(tmp_path / ".env.production", interpolate=False)
    empty = {name for name in required_settings() if not values.get(name)}
    assert empty == {"SMTP_ENABLED", "SAFETY_CONTACT_EMAIL"}


def test_wizard_points_at_the_services_in_the_stack(wizard_output):
    values = dotenv_values(wizard_output, interpolate=False)
    assert values["POSTGRES_HOST"] in SERVICES
    assert values["REDIS_HOST"] in SERVICES
    database = SERVICES["postgres"]["environment"]
    database = database if isinstance(database, dict) else environment("postgres")
    assert values["POSTGRES_USER"] == database["POSTGRES_USER"]
    assert values["POSTGRES_DATABASE"] == database["POSTGRES_DB"]


def test_wizard_output_is_private_and_unaltered(wizard_output):
    assert stat.S_IMODE(wizard_output.stat().st_mode) == 0o600
    # With interpolation on, as config.py reads it.
    assert dotenv_values(wizard_output)["SMTP_PASSWORD"] == SMTP_PASSWORD


@pytest.mark.parametrize("value", ["a'b", "a\\b", "a\nb", "a${b}"])
def test_wizard_rejects_text_no_env_file_can_carry(value):
    assert load_wizard().validate_env_text(value)


def test_generated_admin_password_meets_the_bootstrap_rules():
    wizard = load_wizard()
    for _ in range(50):
        password = wizard.generate_password(16)
        assert wizard.env_value(password) == password
        for pattern in (r"[A-Z]", r"[a-z]", r"[0-9]", r"[!@%^*]"):
            assert re.search(pattern, password)


def test_first_admin_insert_uses_real_booleans(monkeypatch):
    """SQLite takes 1 for a boolean column. PostgreSQL rejects the statement."""
    from scripts import bootstrap_admin

    written = []
    database = SimpleNamespace(
        execute_write=lambda sql, params: written.append((sql, params)),
        execute_query=lambda *_: [],
    )
    crypto = SimpleNamespace(
        prepare_email_for_storage=lambda email: ("hash", "encrypted")
    )
    monkeypatch.setattr(bootstrap_admin, "db_manager", database)
    monkeypatch.setattr(bootstrap_admin, "get_email_crypto", lambda: crypto)
    monkeypatch.setattr(bootstrap_admin, "check_email_exists", lambda _: False)

    bootstrap_admin.create_admin_account("admin@example.org", "hashed", "Admin")

    sql, params = written[0]
    columns = re.findall(r"\w+", sql[sql.index("(") : sql.index(")")])
    row = dict(zip(columns, params))
    assert row["is_active"] is True
    assert row["email_notifications_enabled"] is True


# ---------------------------------------------------------------------------
# Build script, with a stand-in for Docker
# ---------------------------------------------------------------------------

FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "$DOCKER_LOG"
case "$*" in
    "image inspect "*) exit 1 ;;
    "network inspect "*) [ -n "$STACK_EXISTS" ] || exit 1 ;;
    "network create "*)
        for prefix in $TAKEN_PREFIXES; do
            case "$*" in *" $prefix.0.0/16 "*) exit 1 ;; esac
        done
        echo probe-id
        ;;
    "pull --quiet "*)
        [ "$GPU_CHECK" != no-image ] || { echo "no such manifest" >&2; exit 1; }
        ;;
    "run --rm --gpus all "*)
        [ "$GPU_CHECK" != no-toolkit ] || { echo "unknown device driver" >&2; exit 125; }
        ;;
    *certified_tutor.py*)
        vram=$(sed -E 's/.*--vram-gb ([0-9]+).*/\1/' <<<"$*")
        if [ "$vram" -lt "$CERTIFIED_VRAM_GB" ]; then
            echo "no certified tutor fits"
            exit 3
        fi
        printf '%s\t%s\t16384\n' "$CERTIFIED_MODEL" "$CERTIFIED_BASE"
        ;;
    *recommend_num_gpu*)
        case "$*" in *" 0") echo 0 ;; *) echo 99 ;; esac
        ;;
    *"config --format json")
        printf '{"services": {"snflwr-api": {"environment": %s}}}' "$API_SETTINGS"
        ;;
    images*)
        echo "snflwr-ollama:latest"
        ;;
esac
"""

FAKE_NVIDIA_SMI = """#!/usr/bin/env bash
case "$*" in
    *memory.total*) echo 24564 ;;
    *) echo "Test GPU" ;;
esac
"""

# build.sh reads the server's memory with awk. Answer that one question, so that
# the result does not depend on the machine the tests run on.
FAKE_AWK = """#!/bin/sh
case "$*" in *MemTotal*) echo "$SERVER_RAM_KB"; exit 0 ;; esac
exec {awk} "$@"
"""

EMAIL_IS_ON = {
    "SMTP_ENABLED": "true",
    "SMTP_HOST": "smtp.example.org",
    "SMTP_USERNAME": "mailer",
    "SMTP_PASSWORD": "x",
    "SMTP_FROM_EMAIL": "alerts@example.org",
    "ADMIN_EMAIL": "admin@example.org",
}

# The server's routes. Like the real one, "root" lists routes inside a range and
# "match" lists the wider ones that contain it, the default route among them.
FAKE_IP = """#!/bin/sh
case "$*" in
    *"root $ROUTED_PREFIX.0.0/16") echo "$ROUTED_PREFIX.7.0/24 dev vpn0" ;;
    *match*) echo "default via 192.0.2.1 dev eth0" ;;
esac
"""


@pytest.fixture
def build(tmp_path):
    """Run enterprise/build.sh in a copy, with a fake Docker and maybe a GPU."""
    root = tmp_path / "repo"
    (root / "enterprise").mkdir(parents=True)
    (root / "scripts" / "lib").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "lib" / "gpu_check.sh", root / "scripts" / "lib")
    shutil.copy(ROOT / "enterprise" / "build.sh", root / "enterprise")
    (root / "docker" / "compose").mkdir(parents=True)
    shutil.copy(COMPOSE_FILE, root / "docker" / "compose")
    env_file = root / ".env.production"
    env_file.write_text("JWT_SECRET_KEY=keep-me\nCHAT_MODEL=gemma4:e4b\n")
    env_file.chmod(0o600)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    log.touch()

    def add(name, text):
        path = bin_dir / name
        path.write_text(text)
        path.chmod(0o755)

    def run(*args, gpu, ram_gb=32, gpu_check="works", email=None, **network):
        add("docker", FAKE_DOCKER)
        add("ip", FAKE_IP)
        add("awk", FAKE_AWK.format(awk=shutil.which("awk")))
        # Shadow a real nvidia-smi on the developer's machine either way.
        add("nvidia-smi", FAKE_NVIDIA_SMI if gpu else "#!/bin/sh\nexit 1\n")
        result = subprocess.run(
            ["bash", "enterprise/build.sh", "--safety", "granite3-guardian:2b", *args],
            cwd=root,
            env={
                **os.environ,
                "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                "DOCKER_LOG": str(log),
                "API_SETTINGS": json.dumps({**EMAIL_IS_ON, **(email or {})}),
                "GPU_CHECK": gpu_check,
                "TAKEN_PREFIXES": network.get("taken", ""),
                "ROUTED_PREFIX": network.get("routed", "none"),
                "STACK_EXISTS": network.get("stack_exists", ""),
                "SERVER_RAM_KB": str(ram_gb * 1024 * 1024),
                "CERTIFIED_MODEL": CERTIFIED.model,
                "CERTIFIED_BASE": CERTIFIED.base,
                "CERTIFIED_VRAM_GB": str(int(CERTIFIED.vram_gb + GPU_RESERVE_GB)),
            },
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        image = [
            line for line in log.read_text().splitlines() if "Dockerfile.ollama" in line
        ]
        return result, dotenv_values(env_file, interpolate=False), image

    run.env_file = env_file
    run.log = log
    return run


def test_build_picks_the_certified_tutor(build):
    result, settings, image = build(gpu=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert settings["OLLAMA_DEFAULT_MODEL"] == CERTIFIED.model
    assert settings["CHAT_MODEL"] == CERTIFIED.base
    assert f"TUTOR_MODEL={CERTIFIED.model} " in image[0]
    assert f"CHAT_MODEL={CERTIFIED.base} " in image[0]
    assert settings["DISCLOSURE_MODEL"] == "gemma4:e4b"
    assert "DISCLOSURE_MODEL=gemma4:e4b " in image[0]
    assert "TUTOR_NUM_GPU=99" in image[0]
    # The rest of the file, and who may read it, stay as they were.
    assert settings["JWT_SECRET_KEY"] == "keep-me"
    assert stat.S_IMODE(build.env_file.stat().st_mode) == 0o600


def test_build_stops_when_no_certified_tutor_fits(build):
    result, settings, image = build(gpu=False)
    assert result.returncode == 1
    assert "no certified tutor fits" in result.stdout
    assert image == []
    assert "OLLAMA_DEFAULT_MODEL" not in settings


def test_a_server_with_a_rented_card_leaves_the_tutor_to_it(build):
    """It has no card of its own, and only needs memory for the two safety models."""
    result, settings, image = build("--rented-card", gpu=False, ram_gb=24)
    assert result.returncode == 0, result.stdout + result.stderr
    assert settings["OLLAMA_DEFAULT_MODEL"] == CERTIFIED.model
    assert "TUTOR_ELSEWHERE=true" in image[0]
    assert "SAFETY_MODEL=granite3-guardian:2b " in image[0]
    # Starting it now would start it without the card.
    assert "docs/deployment/RENTED_CARD.md" in result.stdout
    assert " up -d" not in result.stdout


def test_every_other_server_builds_the_tutor(build):
    _result, _settings, image = build(gpu=True)
    assert "TUTOR_ELSEWHERE= " in image[0]


@pytest.mark.parametrize(
    "email, reason",
    [
        ({"SMTP_ENABLED": "false"}, "SMTP_ENABLED is not true"),
        ({"SMTP_USERNAME": "", "ADMIN_EMAIL": None}, "for SMTP_USERNAME, ADMIN_EMAIL"),
    ],
)
def test_build_says_that_a_school_needs_email(build, email, reason):
    """The API refuses to start without it, and only its log said why."""
    result, _, image = build(gpu=True, email=email)
    assert result.returncode == 1
    assert "doesn't start without email" in result.stdout and reason in result.stdout
    assert image == []


def test_what_the_build_asks_of_email_is_what_the_api_asks():
    """Otherwise a build passes and the API still stops after its start."""
    asked = re.search(r'needed = "([^"]+)"', (ROOT / "enterprise/build.sh").read_text())
    source = (ROOT / "config.py").read_text()
    required = source[source.index('SMTP "on" is not enough') :]
    names = re.findall(r'\("([A-Z_]+)", self\.', required.split("missing:", 1)[0])
    assert len(names) == 4
    assert set(names) <= set(asked.group(1).split())


def test_build_does_not_mistake_a_failed_download_for_a_missing_card(build):
    result, settings, image = build(gpu=True, gpu_check="no-image")
    assert result.returncode == 1
    assert "could not download the image" in result.stdout
    assert "no such manifest" in result.stdout
    assert "toolkit" not in result.stdout
    assert image == []
    assert "OLLAMA_DEFAULT_MODEL" not in settings


def test_build_names_the_toolkit_when_docker_cannot_use_the_card(build):
    result, _, image = build(gpu=True, gpu_check="no-toolkit")
    assert result.returncode == 1
    assert "nvidia-container-toolkit not configured" in result.stdout
    assert "unknown device driver" in result.stdout
    assert image == []


def test_both_installers_share_one_graphics_card_check():
    for script in ("deploy.sh", "enterprise/build.sh"):
        text = (ROOT / script).read_text()
        assert "source scripts/lib/gpu_check.sh" in text
        assert "nvidia/cuda" not in text


def test_build_counts_the_disclosure_model_in_the_memory_it_needs(build):
    # The tutor is on the GPU, so this is 3 + 10 for the safety models and 4 for
    # the services.
    result, _, image = build(gpu=True, ram_gb=16)
    assert result.returncode == 1
    assert "require ~17 GB but server has 16 GB RAM" in result.stdout
    assert image == []


@pytest.mark.parametrize(
    "network, prefix",
    [
        ({}, "172.20"),
        ({"taken": "172.20 172.21"}, "172.22"),
        ({"routed": "172.20"}, "172.21"),
        # Its own networks hold the range. Moving it would cut a running stack off.
        ({"taken": "172.20", "stack_exists": "yes"}, "172.20"),
    ],
    ids=["free", "other-docker-networks", "vpn-route", "stack-already-running"],
)
def test_build_picks_a_free_network_range(build, network, prefix):
    result, settings, _ = build(gpu=True, **network)
    assert result.returncode == 0, result.stdout + result.stderr
    assert settings["SNFLWR_NETWORK_PREFIX"] == prefix
    # It leaves no test network behind.
    removed = build.log.read_text().count("network rm probe-id")
    assert removed == (0 if "stack_exists" in network else 1)


def test_build_stops_when_no_network_range_is_free(build):
    every = [f"172.{n}" for n in range(20, 32)] + [f"10.{n}" for n in range(200, 210)]
    result, settings, _ = build(gpu=True, taken=" ".join(every))
    assert result.returncode == 1
    assert "SNFLWR_NETWORK_PREFIX" in result.stdout + result.stderr
    assert "SNFLWR_NETWORK_PREFIX" not in settings


def test_a_changed_file_reaches_the_container_that_reads_it(build):
    """nginx kept the file from before the upgrade, and no student could speak."""
    root = build.env_file.parent
    conf = root / "enterprise" / "nginx" / "nginx.conf"
    conf.parent.mkdir()

    def number():
        result, settings, _ = build(gpu=True)
        assert result.returncode == 0, result.stdout + result.stderr
        return settings["SNFLWR_MOUNTED_FILES"]

    conf.write_text("one")
    first = number()
    assert first and number() == first, "nothing changed, so nothing is made anew"
    conf.write_text("two")
    assert number() != first


@pytest.mark.parametrize("name", ["", ".monitoring"])
def test_every_container_with_a_file_of_ours_notices_a_new_one(name):
    path = COMPOSE_FILE.with_name(f"docker-compose{name}.yml")
    services = yaml.safe_load(path.read_text())["services"]
    # Read once, before there is any data, or a folder.
    others = {"postgres", "postgres-tls", "celery-worker"}
    with_files = {
        service: settings.get("labels", {}).get("ai.snflwr.mounted-files")
        for service, settings in services.items()
        if any(str(v).startswith("../../") for v in settings.get("volumes", []))
        and service not in others
    }
    assert with_files and set(with_files.values()) == {"${SNFLWR_MOUNTED_FILES:-}"}


def test_build_never_gives_another_model_the_certified_name(build):
    result, settings, image = build("--model", "smollm:135m", gpu=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert settings["OLLAMA_DEFAULT_MODEL"] == "snflwr.ai"
    assert "TUTOR_MODEL=snflwr.ai " in image[0]
    assert "tutoring OFF" in result.stdout


# ---------------------------------------------------------------------------
# Documentation
# ---------------------------------------------------------------------------


def test_docs_pass_the_env_file_to_every_school_stack_command():
    """Compose does not read .env.production by itself, so a command without
    the flag stops on the first required setting."""
    wrong = []
    documents = [ROOT / "README.md", *ROOT.glob("docs/**/*.md")]
    documents += [*ROOT.glob("enterprise/**/*.md"), *ROOT.glob("docker/**/*.md")]
    for path in documents:
        text = path.read_text(encoding="utf-8").replace("\\\n", " ")
        for command in re.findall(r"docker[ -]compose\s[^\n`]*", text):
            if (
                "docker/compose/docker-compose.yml" in command
                and "--env-file" not in command
            ):
                wrong.append(f"{path.relative_to(ROOT)}: {command.strip()}")
    assert wrong == []
