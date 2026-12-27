"""The chat page (Open WebUI): one version and one set of rules in every install, and the
way back to an older version for schools."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
_COMPOSE = {
    "home": "docker/compose/docker-compose.home.yml",
    "school": "docker/compose/docker-compose.yml",
    "simple start": "frontend/open-webui/docker-compose.yaml",
}
_K8S = "enterprise/k8s/open-webui-deployment.yaml"
_INSTALLS = [*_COMPOSE, "kubernetes"]
# How each chat page reaches the API of its install.
_API = {
    "home": "http://snflwr-api:39150",
    "school": "http://snflwr-api:8000",
    "simple start": "http://localhost:39150",
    "kubernetes": "http://snflwr-api-service:8000",
}


def _settings(install):
    if install == "kubernetes":
        deployment = next(
            d
            for d in yaml.safe_load_all((ROOT / _K8S).read_text())
            if d["kind"] == "Deployment"
        )
        chat = next(
            c
            for c in deployment["spec"]["template"]["spec"]["containers"]
            if c["name"] == "open-webui"
        )
        return {e["name"]: e.get("value") for e in chat["env"]}
    services = yaml.safe_load((ROOT / _COMPOSE[install]).read_text())["services"]
    return dict(line.split("=", 1) for line in services["open-webui"]["environment"])


# ---------------------------------------------------------------------------
# Version
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path, times",
    [
        ("deploy.sh", 1),
        (_COMPOSE["home"], 2),
        (_COMPOSE["school"], 1),
        (_COMPOSE["simple start"], 1),
        (_K8S, 3),
        ("docker/open-webui/Dockerfile", 1),
        ("start_snflwr.sh", 1),
        ("start_snflwr.ps1", 1),
        ("START_SNFLWR.bat", 1),
        ("scripts/guarded_upgrade.sh", 1),
        ("scripts/migrate_owui_to_postgres.sh", 1),
    ],
)
def test_every_install_uses_the_version_that_deploy_upgrades_to(path, times):
    """A second version would start on a database that the first one can't read."""
    release = re.search(
        r'^OWU_RELEASE="(v\d+\.\d+\.\d+)"$', (ROOT / "deploy.sh").read_text(), re.M
    ).group(1)
    code = "\n".join(
        line
        for line in (ROOT / path).read_text().splitlines()
        if not line.lstrip().startswith(("#", "REM", "::"))
    )
    versions = re.findall(
        r"(?:open-webui/open-webui:|open-webui:|OWU_\w+|WEBUI_\w+)[^\n]{0,30}?(v0\.\d+\.\d+)",
        code,
    )
    assert versions == [release] * times


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("install", _INSTALLS)
def test_snflwr_can_sign_in_to_the_chat_page_and_nobody_else_that_way(install):
    settings = _settings(install)
    assert settings["OPENID_PROVIDER_URL"] == (
        _API[install] + "/api/chat-page/.well-known/openid-configuration"
    )
    assert settings["ENABLE_OAUTH_TOKEN_EXCHANGE"] == "true"
    assert settings["OAUTH_MERGE_ACCOUNTS_BY_EMAIL"] == "true"
    # Without these two the exchange answers 404.
    assert settings["OAUTH_CLIENT_ID"] and settings["OAUTH_CLIENT_SECRET"]
    # No button on the sign-in page, and no new accounts.
    assert settings["ENABLE_OAUTH"] == settings["ENABLE_OAUTH_SIGNUP"] == "false"


@pytest.mark.parametrize("install", _INSTALLS)
def test_what_children_may_not_use_is_off_in_every_install(install):
    """A switch that one install lacks is on there: most of them are on by default."""
    off = {
        name
        for other in _INSTALLS
        for name, value in _settings(other).items()
        if value == "false" and name.startswith("USER_PERMISSIONS_")
    }
    off |= {
        f"ENABLE_{feature}"
        for feature in (
            "TETHER ARTIFACTS CANVAS APPS TASKS COMMENTS TEAMS NOTIFICATIONS RUNTIMES "
            "VIDEO_GENERATION ENCRYPTED_CHANNELS AUTOMATION_WEBHOOKS CALENDAR_CALDAV "
            "CALENDAR_PUBLISHING CALENDAR_SUBSCRIPTIONS MFA ADMIN_CHAT_ACCESS"
        ).split()
    }
    settings = _settings(install)
    assert {name: settings.get(name) for name in off} == dict.fromkeys(off, "false")


# ---------------------------------------------------------------------------
# The way back for schools
# ---------------------------------------------------------------------------

_FAKE = r"""#!/usr/bin/env bash
# Stands in for docker and kubectl. Writes down what it was asked.
said="$(basename "$0") $*"
printf '%s\n' "$said" >> "$FAKE_HOME/calls"
case "$said" in
    "docker run"*heads*) [ -n "${NO_ANSWER:-}" ] || echo "shape1 (head)" ;;
    *"downgrade shape1"*) exit "${DOWNGRADE:-0}" ;;
    *"get deployment open-webui -o json"*) cat "$FAKE_HOME/deployment.json" ;;
    *"apply -f -"*) cat > "$FAKE_HOME/$(grep -c "apply -f -" "$FAKE_HOME/calls").json" ;;
    *"get job open-webui-ask"*) [ -z "${NO_ANSWER:-}" ] && echo Complete || echo Failed ;;
    *"get job open-webui-change"*) [ "${DOWNGRADE:-0}" = 0 ] && echo Complete || echo Failed ;;
    *"logs job/open-webui-ask"*) [ -n "${NO_ANSWER:-}" ] || echo "shape1 (head)" ;;
esac
"""


@pytest.fixture
def go_back(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    script = repo / "scripts/chat_page_back.sh"
    script.write_text((ROOT / "scripts/chat_page_back.sh").read_text())
    (repo / ".env.production").write_text("")
    programs = tmp_path / "bin"
    programs.mkdir()
    for name in ("docker", "kubectl", "sleep"):
        (programs / name).write_text(_FAKE)
        (programs / name).chmod(0o755)
    deployment = next(
        d
        for d in yaml.safe_load_all((ROOT / _K8S).read_text())
        if d["kind"] == "Deployment"
    )
    (tmp_path / "deployment.json").write_text(json.dumps(deployment))

    def run(*args, **env):
        result = subprocess.run(
            ["bash", str(script), *args],
            env={
                "PATH": f"{programs}:{os.environ['PATH']}",
                "FAKE_HOME": str(tmp_path),
                **env,
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        calls = tmp_path / "calls"
        result.calls = calls.read_text() if calls.exists() else ""
        return result

    run.folder = tmp_path
    return run


def test_a_school_server_changes_the_database_while_the_chat_page_is_stopped(go_back):
    result = go_back("compose", "v0.11.3")
    assert result.returncode == 0, result.stderr
    calls = result.calls
    assert "open-webui:v0.11.3" in calls.splitlines()[0]
    assert calls.index(" stop open-webui") < calls.index("downgrade shape1")
    # Otherwise the newer version would change it forward again at once.
    assert "ENABLE_DB_MIGRATIONS=false open-webui" in calls
    assert " start open-webui" not in calls and " up " not in calls


def test_a_school_server_starts_again_when_the_change_fails(go_back):
    result = go_back("compose", "v0.11.3", DOWNGRADE="1")
    assert result.returncode == 1
    assert "No chat is lost" in result.stderr
    assert result.calls.index("downgrade") < result.calls.index(" start open-webui")


@pytest.mark.parametrize("install", ["compose", "k8s"])
def test_the_chat_page_keeps_running_when_the_older_version_does_not_answer(
    go_back, install
):
    """Its image may not exist, or the download may fail."""
    result = go_back(install, "v0.11.3", NO_ANSWER="1")
    assert result.returncode == 1
    assert "Nothing was changed" in result.stderr
    assert " stop " not in result.calls and "scale" not in result.calls


@pytest.mark.parametrize(
    "args", [(), ("compose",), ("home", "v0.11.3"), ("k8s", "0.11.3; reboot")]
)
def test_a_wrong_command_explains_itself_and_does_nothing(go_back, args):
    result = go_back(*args)
    assert result.returncode == 2
    assert "scripts/chat_page_back.sh compose v0.11.3" in result.stderr
    assert result.calls == ""


def _job(folder, number):
    job = json.loads((folder / f"{number}.json").read_text())
    template = job["spec"]["template"]
    (container,) = template["spec"]["containers"]
    return job, template["metadata"]["labels"], container


def test_kubernetes_changes_the_database_while_the_chat_page_is_stopped(go_back):
    result = go_back("k8s", "v0.11.3")
    assert result.returncode == 0, result.stderr
    calls = result.calls
    assert calls.index("logs job/open-webui-ask") < calls.index("--replicas=0")
    assert calls.index("--replicas=0") < calls.index("wait --for=delete")
    assert calls.index("wait --for=delete") < calls.rindex("apply -f -")
    assert "--replicas=1" not in result.calls


def test_kubernetes_uses_the_chat_pages_own_settings(go_back):
    go_back("k8s", "v0.11.3")
    deployment = json.loads((go_back.folder / "deployment.json").read_text())
    chat = deployment["spec"]["template"]["spec"]["containers"][0]
    ask, ask_labels, asking = _job(go_back.folder, 1)
    _, labels, changing = _job(go_back.folder, 2)

    assert asking["image"].endswith("open-webui:v0.11.3")
    assert ask["spec"]["activeDeadlineSeconds"] <= 1200
    # Visitors go to every pod with this label, and the chat page still runs.
    assert "app" not in ask_labels

    assert changing["image"] == chat["image"]
    assert changing["command"][-1].endswith("downgrade shape1")
    assert labels["app"] == "open-webui"  # may reach the database
    for container in (asking, changing):
        names = [e["name"] for e in container["env"]]
        assert container["env"][-1] == {
            "name": "ENABLE_DB_MIGRATIONS",
            "value": "false",
        }
        # The address of the database uses the password, so that has to come first.
        assert names.index("OWUI_DB_PASSWORD") < names.index("DATABASE_URL")
        assert container["securityContext"]["allowPrivilegeEscalation"] is False


def test_kubernetes_starts_again_when_the_change_fails(go_back):
    result = go_back("k8s", "v0.11.3", DOWNGRADE="1")
    assert result.returncode == 1
    assert "--replicas=1" in result.calls
    assert "No chat is lost" in result.stderr


# ---------------------------------------------------------------------------
# deploy.sh brings the chat page to the release's version
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "installed, upgraded",
    [
        ("v0.11.3", True),
        ("v0.9.12", True),
        ("v0.14.3", False),
        ("v0.15.0", False),  # a newer one that the family chose
        ("main", False),
    ],
)
def test_deploy_upgrades_an_older_chat_page_through_the_guard(
    tmp_path, installed, upgraded
):
    script = (ROOT / "deploy.sh").read_text()
    start = script.index("# --- Newer chat page ---")
    block = script[start : script.index("# --- Let other devices in ---", start)]
    (tmp_path / "scripts").mkdir()
    guard = tmp_path / "scripts/guarded_upgrade.sh"
    # The value of deploy.sh would win over the one that the guard writes.
    guard.write_text(
        '#!/usr/bin/env bash\necho "guard $* [${OWU_IMAGE_TAG:-unset}]"\n'
        'echo "OWU_IMAGE_TAG=$2" > env\n'
    )
    guard.chmod(0o755)
    (tmp_path / "env").write_text(f"OWU_IMAGE_TAG={installed}\n")
    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            'section() { :; }; info() { echo "$*"; }; warn() { echo "$*"; }\n'
            + block
            + '\necho "now $OWU_IMAGE_TAG"',
        ],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "SCRIPT_DIR": str(tmp_path),
            "ENV_FILE": "env",
            "CERT_MODEL": "x",
            "OWU_RELEASE": "v0.14.3",
            "OWU_IMAGE_TAG": installed,
        },
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert ("guard owui v0.14.3 [unset]" in result) is upgraded
    assert result.splitlines()[-1] == f"now {'v0.14.3' if upgraded else installed}"
