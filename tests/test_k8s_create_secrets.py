"""scripts/k8s_create_secrets.py, run against a stand-in `kubectl`.

The property that matters most: a key that already protects data is never
replaced, by a second run or by a run after the key was lost.
"""

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "k8s_create_secrets.py"

# Keeps Secrets as files. Like the real one, `create` refuses to overwrite.
KUBECTL = """#!{python}
import json, os, pathlib, sys
store = pathlib.Path(os.environ["FAKE_CLUSTER"])
args = sys.argv[1:]
if args[0] == "-n":
    args = args[2:]
with open(store / "argv.log", "a") as log:
    log.write(" ".join(sys.argv) + "\\n")
if args[0] == "get":
    kind, name = args[1], args[2]
    found = (store / f"{{kind}}-{{name}}").exists()
    print(name if found else "")
elif args[0] == "create":
    doc = json.load(sys.stdin)
    path = store / f"secret-{{doc['metadata']['name']}}"
    if path.exists():
        sys.exit("AlreadyExists")
    path.write_text(json.dumps(doc))
else:
    sys.exit(f"unexpected: {{args}}")
"""

ARGS = [
    *("--admin-email", "ops@school.example"),
    *("--smtp-username", "mailer"),
    *("--smtp-from", "noreply@school.example"),
]


@pytest.fixture
def cluster(tmp_path):
    binary = tmp_path / "bin" / "kubectl"
    binary.parent.mkdir()
    binary.write_text(KUBECTL.format(python=sys.executable))
    binary.chmod(0o755)
    store = tmp_path / "cluster"
    store.mkdir()
    (store / "namespace-snflwr-ai").touch()
    return store


def _run(cluster, *extra, smtp_password="smtp-secret-value"):
    env = {
        "PATH": f"{cluster.parent / 'bin'}:{os.environ['PATH']}",
        "FAKE_CLUSTER": str(cluster),
        "SMTP_PASSWORD": smtp_password,
    }
    return subprocess.run(
        [sys.executable, str(SCRIPT), *ARGS, *extra],
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )


def _add_database(cluster):
    (cluster / "crd-clusters.postgresql.cnpg.io").touch()
    (cluster / "clusters.postgresql.cnpg.io-snflwr-pg").touch()


def _secret(cluster, name):
    doc = json.loads((cluster / f"secret-{name}").read_text())
    return {k: base64.b64decode(v).decode() for k, v in doc["data"].items()}


def test_creates_every_secret_the_manifests_use(cluster):
    result = _run(cluster)
    assert result.returncode == 0, result.stderr
    app = _secret(cluster, "snflwr-secrets")
    for key in ("JWT_SECRET_KEY", "INTERNAL_API_KEY", "REDIS_PASSWORD"):
        assert len(app[key]) >= 32
    assert app["ADMIN_EMAIL"] == "ops@school.example"
    assert app["SMTP_PASSWORD"] == "smtp-secret-value"
    assert _secret(cluster, "snflwr-pg-app")["username"] == "snflwr"
    assert _secret(cluster, "openwebui-db-app")["username"] == "openwebui"
    assert _secret(cluster, "open-webui-admin")["email"] == "ops@school.example"


def test_generated_values_are_all_different(cluster):
    _run(cluster)
    app = _secret(cluster, "snflwr-secrets")
    values = [
        v
        for k, v in app.items()
        if k.endswith(("_KEY", "_PASSWORD")) and k != "SMTP_PASSWORD"
    ]
    values += [
        _secret(cluster, name)["password"]
        for name in (
            "snflwr-pg-app",
            "openwebui-db-app",
            "open-webui-admin",
            "chat-sessions",
        )
    ]
    assert len(set(values)) == len(values)


def test_master_key_opens_in_the_app(cluster, tmp_path, monkeypatch):
    from storage.encryption import EncryptionManager

    _run(cluster)
    key = tmp_path / "master-key"
    key.write_text(_secret(cluster, "snflwr-master-key")["master-key"])
    key.chmod(0o440)
    monkeypatch.setenv("MASTER_KEY_FILE", str(key))
    manager = EncryptionManager()
    assert manager.decrypt_string(manager.encrypt_string("Ada")) == "Ada"


def test_second_run_changes_nothing(cluster):
    _run(cluster)
    before = {p.name: p.read_text() for p in cluster.glob("secret-*")}
    result = _run(cluster)
    assert result.returncode == 0, result.stderr
    assert {p.name: p.read_text() for p in cluster.glob("secret-*")} == before


def test_a_lost_master_key_is_not_replaced_while_the_database_exists(cluster):
    _run(cluster)
    (cluster / "secret-snflwr-master-key").unlink()
    _add_database(cluster)

    result = _run(cluster)

    assert result.returncode == 1
    assert "--master-key-file" in result.stderr
    assert not (cluster / "secret-snflwr-master-key").exists()


def test_an_existing_master_key_can_be_brought_along(cluster, tmp_path):
    _add_database(cluster)
    key = tmp_path / "saved-key"
    original = base64.b64encode(b"k" * 32).decode()
    key.write_text(original + "\n")
    result = _run(cluster, "--master-key-file", str(key))
    assert result.returncode == 0, result.stderr
    assert _secret(cluster, "snflwr-master-key")["master-key"].strip() == original


def test_an_invalid_master_key_file_is_refused(cluster, tmp_path):
    key = tmp_path / "saved-key"
    key.write_text("not a key")
    result = _run(cluster, "--master-key-file", str(key))
    assert result.returncode == 1
    assert list(cluster.glob("secret-*")) == []


def test_secret_values_never_reach_output_or_command_lines(cluster):
    result = _run(cluster)
    seen = result.stdout + result.stderr + (cluster / "argv.log").read_text()
    for path in cluster.glob("secret-*"):
        for key, value in _secret(cluster, path.name.removeprefix("secret-")).items():
            if "PASSWORD" in key.upper() or "KEY" in key.upper():
                assert value not in seen


def test_missing_smtp_password_stops_before_creating_anything(cluster):
    result = _run(cluster, smtp_password="")
    assert result.returncode == 1
    assert "SMTP_PASSWORD" in result.stderr
    assert list(cluster.glob("secret-*")) == []


def test_missing_namespace_is_explained(cluster):
    (cluster / "namespace-snflwr-ai").unlink()
    result = _run(cluster)
    assert result.returncode == 1
    assert "namespace.yaml" in result.stderr
