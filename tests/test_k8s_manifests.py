# tests/test_k8s_manifests.py
"""Checks that the pieces of enterprise/k8s fit together (no live cluster).

Schema validation (kubeconform) accepts every fault tested here: they are all
valid Kubernetes objects that do not work with each other or with the app.
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from core.inference.model_install import write_plan
from scripts import k8s_create_secrets

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[1]
K8S = ROOT / "enterprise/k8s"
API_IMAGE = "ghcr.io/jontyler21/snflwr.ai-api"

# Alternatives to a file that the kustomization lists, and the template for
# Secrets, which must never be applied as it is.
NOT_APPLIED = {"redis-sentinel.yaml"}

POD_KINDS = {"Deployment", "StatefulSet", "Job", "CronJob"}


def _load(path):
    return [doc for doc in yaml.safe_load_all(path.read_text()) if doc]


def _applied_files():
    files = []
    for folder in (K8S, K8S / "jobs"):
        kustomization = _load(folder / "kustomization.yaml")[0]
        files += [folder / name for name in kustomization["resources"]]
    return files


def _applied():
    return [doc for path in _applied_files() for doc in _load(path)]


def _one(kind, name):
    found = [
        doc
        for doc in _applied()
        if doc["kind"] == kind and doc["metadata"]["name"] == name
    ]
    assert len(found) == 1, f"{kind}/{name} is defined {len(found)} times"
    return found[0]


def _template(doc):
    spec = doc["spec"]
    if doc["kind"] == "CronJob":
        spec = spec["jobTemplate"]["spec"]
    return spec["template"]


def _pods():
    return {
        doc["metadata"]["name"]: _template(doc)
        for doc in _applied()
        if doc["kind"] in POD_KINDS
    }


def _containers(template):
    spec = template["spec"]
    return spec.get("initContainers", []) + spec["containers"]


def _env(container):
    return {item["name"]: item for item in container.get("env", [])}


def _config():
    return _one("ConfigMap", "snflwr-config")["data"]


def _app_pods():
    """Pods that run the app with its full settings, so that open the database."""
    return {
        name: template
        for name, template in _pods().items()
        for container in template["spec"]["containers"]
        if container["image"] == API_IMAGE and "envFrom" in container
    }


APP_PODS = ["snflwr-api", "celery-worker", "celery-beat", "snflwr-db-backup"]


# --- Layout ------------------------------------------------------------------


def test_every_manifest_is_applied_or_deliberately_left_out():
    listed = {path for path in _applied_files()}
    present = {
        path
        for folder in (K8S, K8S / "jobs")
        for path in folder.glob("*.yaml")
        if path.name != "kustomization.yaml" and path.name not in NOT_APPLIED
    }
    assert listed == present


def test_no_secret_is_part_of_what_gets_applied():
    # A Secret in a manifest puts back its template value on every deploy.
    assert [
        doc["metadata"]["name"] for doc in _applied() if doc["kind"] == "Secret"
    ] == []


def test_app_image_has_one_version_set_in_one_place():
    image = _load(K8S / "image/kustomization.yaml")[0]["images"]
    assert [entry["name"] for entry in image] == [API_IMAGE]
    assert re.fullmatch(r"\d+\.\d+\.\d+", image[0]["newTag"])
    for folder in (K8S, K8S / "jobs"):
        components = _load(folder / "kustomization.yaml")[0]["components"]
        assert [(folder / c).resolve() for c in components] == [K8S / "image"]


def test_every_other_image_is_pinned():
    for name, template in _pods().items():
        for container in _containers(template):
            image = container["image"]
            if image.startswith(API_IMAGE):
                assert image == API_IMAGE, f"{name} sets its own app version"
                continue
            tag = image.rpartition(":")[2]
            assert re.search(r"\d+\.\d+", tag), f"{name} uses unpinned {image}"


# --- Secrets -----------------------------------------------------------------


def _template_secrets():
    return {
        doc["metadata"]["name"]: set(doc["stringData"])
        for doc in _load(K8S / "secrets.yaml.example")
    }


def test_every_secret_that_a_pod_uses_is_in_the_template():
    template_secrets = _template_secrets()
    for name, template in _pods().items():
        for container in _containers(template):
            for source in container.get("envFrom", []):
                if "secretRef" in source:
                    assert source["secretRef"]["name"] in template_secrets, name
            for item in container.get("env", []):
                ref = item.get("valueFrom", {}).get("secretKeyRef")
                if ref:
                    assert ref["key"] in template_secrets[ref["name"]], name
        for volume in template["spec"].get("volumes", []):
            if "secret" in volume:
                assert volume["secret"]["secretName"] in template_secrets, name


def test_the_script_creates_exactly_the_secrets_in_the_template():
    args = argparse.Namespace(
        admin_email="admin@example.org",
        smtp_username="mailer",
        smtp_password="app-password",
        smtp_from="tutor@example.org",
        master_key="",
    )
    created = {name: set(build(args)) for name, _, build in k8s_create_secrets.SECRETS}
    assert created == _template_secrets()


# --- The app's pods ----------------------------------------------------------


def test_the_app_pods_are_the_expected_ones():
    assert sorted(_app_pods()) == sorted(APP_PODS)


@pytest.mark.parametrize("name", APP_PODS)
def test_every_app_pod_reads_the_same_encryption_key(name):
    # With a key of its own, a pod cannot read what the others stored.
    spec = _app_pods()[name]["spec"]
    folder, _, key = _config()["MASTER_KEY_FILE"].rpartition("/")
    mount = next(
        m for m in spec["containers"][0]["volumeMounts"] if m["mountPath"] == folder
    )
    secret = next(v for v in spec["volumes"] if v["name"] == mount["name"])["secret"]
    assert secret["secretName"] == "snflwr-master-key"
    assert key in _template_secrets()["snflwr-master-key"]
    # Readable by the app's group and by nobody else, or the app refuses it.
    assert secret["defaultMode"] == 0o440
    assert spec["securityContext"]["fsGroup"] == spec["securityContext"]["runAsGroup"]


@pytest.mark.parametrize("name", APP_PODS)
def test_app_and_database_take_the_password_from_the_same_secret(name):
    env = _env(_app_pods()[name]["spec"]["containers"][0])
    source = env["POSTGRES_PASSWORD"]["valueFrom"]["secretKeyRef"]
    bootstrap = _one("Cluster", "snflwr-pg")["spec"]["bootstrap"]["initdb"]
    assert source == {"name": bootstrap["secret"]["name"], "key": "password"}


@pytest.mark.parametrize("name", APP_PODS)
def test_app_pods_can_write_where_the_app_writes(name):
    container = _app_pods()[name]["spec"]["containers"][0]
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    writable = {
        m["mountPath"] for m in container["volumeMounts"] if not m.get("readOnly")
    }
    assert {"/app/data", "/tmp", _config()["LOG_PATH"]} <= writable


@pytest.mark.parametrize("name", APP_PODS)
def test_app_pods_wait_for_the_database_and_redis(name):
    # Started before Redis, the app keeps sessions to itself until it restarts. The
    # network rules also need a few seconds to let a new pod in.
    (wait,) = _app_pods()[name]["spec"]["initContainers"]
    assert wait["command"] == ["python", "-m", "utils.wait_for_services"]


def test_no_pod_gets_credentials_for_the_cluster():
    for name, template in _pods().items():
        assert template["spec"].get("automountServiceAccountToken") is False, name


# --- Settings ----------------------------------------------------------------


def test_the_app_talks_to_the_database_it_is_given():
    config = _config()
    cluster = _one("Cluster", "snflwr-pg")
    initdb = cluster["spec"]["bootstrap"]["initdb"]
    assert config["POSTGRES_HOST"] == cluster["metadata"]["name"] + "-rw"
    assert config["POSTGRES_DB"] == initdb["database"]
    assert config["POSTGRES_USER"] == initdb["owner"]


def test_settings_that_production_startup_insists_on():
    config = _config()
    assert config["POSTGRES_SSLMODE"] in {"require", "verify-ca", "verify-full"}
    assert config["CSRF_COOKIE_SECURE"] == "true"
    assert config["BASE_URL"].startswith("https://")
    for origin in config["CORS_ORIGINS"].split(","):
        assert origin.startswith("https://")


def test_a_visitor_cannot_claim_the_new_installation():
    assert _config()["WEB_SETUP_ENABLED"] == "false"


def test_a_visitor_cannot_register_as_a_parent():
    assert _config()["PARENT_REGISTRATION_ENABLED"] == "false"


def test_visitor_addresses_cannot_be_forged():
    assert "*" not in _config()["FORWARDED_ALLOW_IPS"]


def test_gpu_slots_are_counted_across_pods():
    assert _config()["INFERENCE_SLOT_BACKEND"] == "redis"


def test_connection_pools_fit_the_database():
    config = _config()
    pool = int(config["POSTGRES_MAX_CONNECTIONS"])
    api = _one("HorizontalPodAutoscaler", "snflwr-api-hpa")["spec"]["maxReplicas"]
    worker = _one("Deployment", "celery-worker")
    command = _template(worker)["spec"]["containers"][0]["command"]
    concurrency = int(
        next(a for a in command if a.startswith("--concurrency=")).partition("=")[2]
    )
    connections = pool * (
        api * int(config["API_WORKERS"])
        + worker["spec"]["replicas"] * (concurrency + 1)  # and the parent process
    )
    parameters = _one("Cluster", "snflwr-pg")["spec"]["postgresql"]["parameters"]
    # A rolling update runs up to a third more pods for a while.
    assert connections * 4 / 3 < int(parameters["max_connections"])


def test_backups_come_from_the_cronjob_only():
    # The workers schedule the same task but have no backup volume.
    assert _config()["BACKUP_ENABLED"] == "false"
    env = _env(_app_pods()["snflwr-db-backup"]["spec"]["containers"][0])
    assert env["BACKUP_ENABLED"]["value"] == "true"


# --- Workers and probes ------------------------------------------------------


def test_the_worker_listens_to_every_queue_that_tasks_are_sent_to():
    # In a process of its own: importing the Celery app needs settings that other
    # tests change.
    pytest.importorskip("celery")
    code = (
        "from utils.celery_config import celery_app as app\n"
        "routes = {r['queue'] for r in app.conf.task_routes.values()}\n"
        "beat = {e['options']['queue'] for e in app.conf.beat_schedule.values()\n"
        "        if 'queue' in e.get('options', {})}\n"
        "print('QUEUES', *routes | beat)\n"
    )
    output = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    used = next(line for line in output.splitlines() if line.startswith("QUEUES"))
    command = _pods()["celery-worker"]["spec"]["containers"][0]["command"]
    listening = command[command.index("-Q") + 1].split(",")
    assert set(used.split()[1:]) <= set(listening)


def test_two_schedulers_never_run_at_once():
    beat = _one("Deployment", "celery-beat")["spec"]
    assert beat["replicas"] == 1
    assert beat["strategy"]["type"] == "Recreate"


@pytest.mark.parametrize("name", ["redis", "chat-sessions", "ollama", "open-webui"])
def test_pods_with_a_single_mount_volume_stop_before_they_are_replaced(name):
    assert _one("Deployment", name)["spec"]["strategy"]["type"] == "Recreate"


def test_a_database_outage_does_not_restart_the_api():
    api = _pods()["snflwr-api"]["spec"]["containers"][0]
    assert api["livenessProbe"]["httpGet"]["path"] == "/health/live"
    assert api["readinessProbe"]["httpGet"]["path"] == "/health/ready"


# --- Student chat ------------------------------------------------------------


def test_the_first_visitor_cannot_become_administrator():
    env = _env(_pods()["open-webui"]["spec"]["containers"][0])
    assert env["ENABLE_INITIAL_ADMIN_SIGNUP"]["value"] == "false"
    assert env["ENABLE_SIGNUP"]["value"] == "false"
    for name in ("WEBUI_ADMIN_EMAIL", "WEBUI_ADMIN_PASSWORD"):
        assert env[name]["valueFrom"]["secretKeyRef"]["name"] == "open-webui-admin"


def test_a_new_password_can_sign_a_student_out_everywhere():
    """Open WebUI only ends old sign-ins if it has Redis to remember them in."""
    env = _env(_pods()["open-webui"]["spec"]["containers"][0])
    names = list(env)
    source = env["CHAT_SESSIONS_PASSWORD"]["valueFrom"]["secretKeyRef"]
    # Kubernetes fills in $(NAME) only for variables that are declared earlier.
    assert names.index("CHAT_SESSIONS_PASSWORD") < names.index("REDIS_URL")
    assert env["REDIS_URL"]["value"] == (
        "redis://:$(CHAT_SESSIONS_PASSWORD)@chat-sessions:6379/0"
    )
    service = _one("Service", "chat-sessions")["spec"]
    assert _selects({"matchLabels": service["selector"]}, _labels("chat-sessions"))
    server = _pods()["chat-sessions"]["spec"]["containers"][0]
    assert _env(server)["REDIS_PASSWORD"]["valueFrom"]["secretKeyRef"] == source


def test_ended_sign_ins_are_not_forgotten():
    """A lost entry would let an old sign-in work again."""
    spec = _pods()["chat-sessions"]["spec"]
    server = spec["containers"][0]
    command = " ".join(server["command"])
    assert "--maxmemory-policy noeviction" in command
    assert "--save 15 1" in command
    assert "exec redis-server" in command  # or it is killed without a last save
    data = next(m["name"] for m in server["volumeMounts"] if m["mountPath"] == "/data")
    volume = next(v for v in spec["volumes"] if v["name"] == data)
    _one("PersistentVolumeClaim", volume["persistentVolumeClaim"]["claimName"])


def test_the_deploy_script_asks_for_every_secret():
    script = (ROOT / "scripts/k8s_deploy.sh").read_text()
    asked = re.search(r"^for secret in (.*); do$", script, re.MULTILINE).group(1)
    assert set(asked.split()) == set(_template_secrets())


@pytest.mark.parametrize(
    "address, email, missing",
    [
        ('""   # EDIT', '"true"', "SAFETY_CONTACT_EMAIL"),
        ('"the counselor"', '"true"', "SAFETY_CONTACT_EMAIL"),
        ('"counselor@school.org"   # EDIT', '"false"', "SMTP_ENABLED"),
        ('"counselor@school.org"   # EDIT', '"true"', None),
        ("counselor@school.org", '"true"', None),
    ],
)
def test_the_deploy_script_stops_before_it_changes_anything(
    tmp_path, address, email, missing
):
    """A school has to name the adult who hears about reports from home, and needs
    email to tell that adult anything."""
    script = tmp_path / "scripts/k8s_deploy.sh"
    settings = tmp_path / "enterprise/k8s/configmap.yaml"
    for path in (script, settings):
        path.parent.mkdir(parents=True)
        path.write_text((ROOT / path.relative_to(tmp_path)).read_text())
    settings.write_text(
        re.sub(
            r"(?m)^  SAFETY_CONTACT_EMAIL:.*$",
            f"  SAFETY_CONTACT_EMAIL: {address}",
            settings.read_text().replace(
                '  SMTP_ENABLED: "true"', f"  SMTP_ENABLED: {email}"
            ),
        )
    )
    kubectl = tmp_path / "bin/kubectl"
    kubectl.parent.mkdir()
    kubectl.write_text(f'#!/bin/sh\necho "$@" >> {tmp_path}/asked\nexit 1\n')
    kubectl.chmod(0o755)
    result = subprocess.run(
        ["bash", str(script)],
        env={**os.environ, "PATH": f"{kubectl.parent}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 1
    assert (tmp_path / "asked").exists() is (missing is None)
    assert (missing or "kubectl") in result.stderr


# --- Models ------------------------------------------------------------------


def test_the_configured_models_can_be_installed(tmp_path):
    config = _config()
    write_plan(
        tmp_path,
        tutor=config["OLLAMA_DEFAULT_MODEL"],
        safety=config["SAFETY_MODEL"],
        vram_gb=float(config["INFERENCE_VRAM_GB"]),
    )
    assert (tmp_path / "pull.txt").read_text().split()


def test_the_install_job_uses_the_server_version_of_ollama():
    # An older client cannot create a model that the server's version can run.
    server = _pods()["ollama"]["spec"]["containers"][0]["image"]
    assert _pods()["install-models"]["spec"]["containers"][0]["image"] == server


# --- Network -----------------------------------------------------------------


def _policies():
    return [doc for doc in _applied() if doc["kind"] == "NetworkPolicy"]


def _selects(selector, labels):
    for key, value in (selector.get("matchLabels") or {}).items():
        if labels.get(key) != value:
            return False
    for rule in selector.get("matchExpressions") or []:
        assert rule["operator"] == "In"
        if labels.get(rule["key"]) not in rule["values"]:
            return False
    return True


def _labels(name):
    if name == "postgres":
        return {"cnpg.io/cluster": "snflwr-pg"}
    return _pods()[name]["metadata"]["labels"]


def _allowed(source, target, port):
    """Whether pod ``source`` may open ``port`` on pod ``target``."""

    def one_way(direction, pod, peer):
        rules = [
            rule
            for policy in _policies()
            if direction in policy["spec"]["policyTypes"]
            and _selects(policy["spec"]["podSelector"], pod)
            for rule in [policy["spec"].get(direction.lower(), [])]
        ]
        if not rules:
            return True  # no policy selects the pod
        side = "from" if direction == "Ingress" else "to"
        return any(
            port in [p["port"] for p in rule["ports"]]
            and any(
                "namespaceSelector" not in other
                and _selects(other["podSelector"], peer)
                for other in rule[side]
            )
            for policy_rules in rules
            for rule in policy_rules
        )

    return one_way("Ingress", _labels(target), _labels(source)) and one_way(
        "Egress", _labels(source), _labels(target)
    )


def test_only_the_safety_checked_path_reaches_the_models():
    reaches = {name for name in _pods() if _allowed(name, "ollama", 11434)}
    assert reaches == {"snflwr-api", "celery-worker", "install-models"}


@pytest.mark.parametrize(
    "source, target, port",
    [
        ("open-webui", "snflwr-api", 8000),
        ("snflwr-api", "open-webui", 8080),
        ("celery-worker", "open-webui", 8080),
        ("open-webui", "postgres", 5432),
        ("open-webui", "chat-sessions", 6379),
        ("open-webui-config-seed", "postgres", 5432),
        ("snflwr-api", "postgres", 5432),
        ("celery-worker", "postgres", 5432),
        ("snflwr-db-backup", "postgres", 5432),
        ("postgres", "postgres", 5432),
        ("postgres", "postgres", 8000),
        ("snflwr-api", "redis", 6379),
        ("celery-worker", "redis", 6379),
        ("celery-beat", "redis", 6379),
    ],
)
def test_connections_that_the_stack_needs_are_allowed(source, target, port):
    assert _allowed(source, target, port)


@pytest.mark.parametrize(
    "source, target, port",
    [
        ("open-webui", "redis", 6379),
        ("snflwr-api", "chat-sessions", 6379),
        ("celery-worker", "chat-sessions", 6379),
        ("ollama", "chat-sessions", 6379),
        ("ollama", "postgres", 5432),
        ("ollama", "snflwr-api", 8000),
        ("install-models", "postgres", 5432),
    ],
)
def test_other_connections_are_not(source, target, port):
    assert not _allowed(source, target, port)


# --- Public addresses --------------------------------------------------------


def _hosts():
    """Public host -> {path: the service that gets its traffic}."""
    hosts = {}
    for ingress in (doc for doc in _applied() if doc["kind"] == "Ingress"):
        tls = {host for entry in ingress["spec"]["tls"] for host in entry["hosts"]}
        for rule in ingress["spec"]["rules"]:
            assert rule["host"] in tls
            for path in rule["http"]["paths"]:
                assert path["pathType"] == "Prefix"
                services = hosts.setdefault(rule["host"], {})
                services[path["path"]] = path["backend"]["service"]
    return hosts


def test_each_public_host_goes_to_one_service():
    services = {
        host: {path: service["name"] for path, service in paths.items()}
        for host, paths in _hosts().items()
    }
    config = _config()
    chat = "open-webui-service"
    assert services == {
        config["BASE_URL"].removeprefix("https://"): {"/": "snflwr-api-service"},
        config["OPEN_WEBUI_URL"].removeprefix("https://"): {
            "/": chat,
            "/_app/immutable": chat,
        },
    }


def test_public_hosts_use_ports_that_the_services_have():
    for paths in _hosts().values():
        for service in paths.values():
            ports = _one("Service", service["name"])["spec"]["ports"]
            assert service["port"]["number"] in [port["port"] for port in ports]


def test_ingress_middlewares_exist():
    # Traefik drops a route whose middleware is missing, and the site answers 404.
    defined = {
        f"{doc['metadata']['namespace']}-{doc['metadata']['name']}@kubernetescrd"
        for doc in _applied()
        if doc["kind"] == "Middleware"
    }
    key = "traefik.ingress.kubernetes.io/router.middlewares"
    for ingress in (doc for doc in _applied() if doc["kind"] == "Ingress"):
        assert set(ingress["metadata"]["annotations"][key].split(",")) <= defined


def test_ollama_keeps_every_model_loaded_that_a_turn_calls():
    """One more model than fits evicts the tutor, and the next child waits minutes."""
    from core.inference.model_install import _settings

    ollama = next(
        doc
        for doc in yaml.safe_load_all((K8S / "ollama-deployment.yaml").read_text())
        if doc["kind"] == "Deployment"
    )
    env = ollama["spec"]["template"]["spec"]["containers"][0]["env"]
    limit = next(e["value"] for e in env if e["name"] == "OLLAMA_MAX_LOADED_MODELS")
    tutor, safety, checkers = _settings()
    assert int(limit) >= len({tutor, safety, *filter(None, checkers)})


def test_the_install_job_sees_every_setting_that_names_a_model():
    """A checker chosen in the ConfigMap but unknown to the job is never downloaded,
    and the app then skips that check."""
    source = (ROOT / "config.py").read_text() + "".join(
        path.read_text() for path in (ROOT / "safety").glob("*.py")
    )
    named = {
        name
        for name in re.findall(r'os\.getenv\(\s*"([A-Z_]+_MODEL)"', source)
        if not name.startswith("VOICE_")  # speech models, which Ollama does not serve
    }
    job = next(yaml.safe_load_all((K8S / "jobs/install-models.yaml").read_text()))
    env = job["spec"]["template"]["spec"]["initContainers"][0]["env"]
    assert "DISCLOSURE_MODEL" in named
    assert named <= {entry["name"] for entry in env}


def test_ollama_starts_without_its_faulty_amx_library():
    """With it, every model on the CPU crashes on recent Intel Xeon machines, so the
    safety classifier never answers and all tutoring is refused."""
    ollama = next(
        doc
        for doc in yaml.safe_load_all((K8S / "ollama-deployment.yaml").read_text())
        if doc["kind"] == "Deployment"
    )
    container = ollama["spec"]["template"]["spec"]["containers"][0]
    script = container.get("command", [""])[-1]
    assert "rm -f /usr/lib/ollama/libggml-cpu-sapphirerapids.so" in script
    assert script.endswith("exec ollama serve")
