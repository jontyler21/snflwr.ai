#!/usr/bin/env python3
"""Create the Kubernetes Secrets that enterprise/k8s needs, with random values.

    SMTP_PASSWORD=... python3 scripts/k8s_create_secrets.py \\
        --admin-email ops@school.example \\
        --smtp-username apikey \\
        --smtp-from noreply@school.example

Safe to run again: a Secret that already exists is left exactly as it is. The
script never prints a secret value and never passes one on a command line.

The master key encrypts children's data. If it is missing while the database
exists, the script stops instead of creating a new one, because a new key cannot
read what is already stored. Restore the saved key with --master-key-file.

Needs only Python 3 and a configured kubectl.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import secrets
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Callable, Dict, List

WRAPPED_KEY_PREFIX = b"snflwr-wrapped-v1:"  # storage/encryption.py

BASIC_AUTH = "kubernetes.io/basic-auth"  # the type CloudNativePG reads


class SetupError(RuntimeError):
    """Something the operator has to fix. The message says what."""


def _kubectl(*args: str, stdin: str = "") -> str:
    try:
        result = subprocess.run(
            ["kubectl", *args], input=stdin, capture_output=True, text=True
        )
    except FileNotFoundError as exc:
        raise SetupError("kubectl is not installed or not on PATH") from exc
    if result.returncode != 0:
        # kubectl does not echo Secret data from stdin in its error messages.
        raise SetupError(f"kubectl {args[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _exists(kind: str, name: str, namespace: str = "") -> bool:
    scope = ["-n", namespace] if namespace else []
    return bool(_kubectl(*scope, "get", kind, name, "--ignore-not-found", "-o", "name"))


def _database_exists(namespace: str) -> bool:
    if not _exists("crd", "clusters.postgresql.cnpg.io"):
        return False
    return _exists("clusters.postgresql.cnpg.io", "snflwr-pg", namespace)


def _create(namespace: str, name: str, secret_type: str, data: Dict[str, str]) -> None:
    labels = {"cnpg.io/reload": "true"} if secret_type == BASIC_AUTH else {}
    manifest = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "namespace": namespace, "labels": labels},
        "type": secret_type,
        "data": {k: base64.b64encode(v.encode()).decode() for k, v in data.items()},
    }
    # `create`, not `apply`: the server refuses it if the Secret already exists,
    # and `apply` would also store a copy of the values in an annotation.
    _kubectl("-n", namespace, "create", "-f", "-", stdin=json.dumps(manifest))


def _read_master_key(path: str) -> str:
    try:
        key = Path(path).read_bytes().strip()
    except OSError as exc:
        raise SetupError(f"cannot read --master-key-file: {exc}") from exc
    if key.startswith(WRAPPED_KEY_PREFIX):
        raise SetupError(
            f"{path} is locked with a passphrase. Unlock it first (see "
            "docs/guides/DR_RUNBOOK.md): in the cluster, access to the Secret is "
            "what protects the key."
        )
    try:
        raw = base64.b64decode(
            key.replace(b"-", b"+").replace(b"_", b"/"), validate=True
        )
    except ValueError as exc:
        raise SetupError(f"{path} does not hold a master key") from exc
    if len(raw) != 32:
        raise SetupError(f"{path} does not hold a master key")
    return key.decode()


def _smtp_password() -> str:
    value = os.environ.get("SMTP_PASSWORD", "")
    if not value and sys.stdin.isatty():
        value = getpass.getpass("SMTP password: ")
    if not value:
        raise SetupError(
            "SMTP_PASSWORD is not set. Email is required: parents' safety alerts "
            "and consent requests are sent with it."
        )
    return value


def _app_secrets(args: argparse.Namespace) -> Dict[str, str]:
    return {
        "JWT_SECRET_KEY": secrets.token_hex(32),
        "INTERNAL_API_KEY": secrets.token_hex(32),
        "INTERNAL_API_KEY_CREATED_AT": date.today().isoformat(),
        "WEBUI_SECRET_KEY": secrets.token_hex(32),
        "DB_ENCRYPTION_KEY": secrets.token_urlsafe(32),
        "REDIS_PASSWORD": secrets.token_hex(32),
        "ADMIN_EMAIL": args.admin_email,
        "SMTP_USERNAME": args.smtp_username,
        "SMTP_PASSWORD": args.smtp_password,
        "SMTP_FROM_EMAIL": args.smtp_from,
        "SENTRY_DSN": "",
    }


def _master_key(args: argparse.Namespace) -> Dict[str, str]:
    return {
        "master-key": args.master_key
        or base64.b64encode(secrets.token_bytes(32)).decode()
    }


def _role(username: str) -> Callable[[argparse.Namespace], Dict[str, str]]:
    # Hex is safe inside a connection URL, where these passwords are used.
    return lambda _: {"username": username, "password": secrets.token_hex(32)}


def _webui_admin(args: argparse.Namespace) -> Dict[str, str]:
    return {"email": args.admin_email, "password": secrets.token_urlsafe(24)}


def _password(_: argparse.Namespace) -> Dict[str, str]:
    # Hex is safe inside a connection URL, where this password is used.
    return {"password": secrets.token_hex(32)}


SECRETS = (
    ("snflwr-master-key", "Opaque", _master_key),
    ("snflwr-secrets", "Opaque", _app_secrets),
    ("snflwr-pg-app", BASIC_AUTH, _role("snflwr")),
    ("openwebui-db-app", BASIC_AUTH, _role("openwebui")),
    ("open-webui-admin", "Opaque", _webui_admin),
    ("chat-sessions", "Opaque", _password),
)


def create_all(args: argparse.Namespace) -> None:
    ns = args.namespace
    if not _exists("namespace", ns):
        raise SetupError(
            f"namespace {ns} does not exist. Run: "
            "kubectl apply -f enterprise/k8s/namespace.yaml"
        )
    missing = {name for name, _, _ in SECRETS if not _exists("secret", name, ns)}

    # Check everything before creating anything.
    args.master_key = (
        _read_master_key(args.master_key_file) if args.master_key_file else ""
    )
    if "snflwr-master-key" in missing:
        if not args.master_key and _database_exists(ns):
            raise SetupError(
                "the database exists but its master key (Secret snflwr-master-key) "
                "is gone. A new key cannot read the stored data. Restore the saved "
                "key with --master-key-file FILE."
            )
    elif args.master_key:
        raise SetupError(
            "Secret snflwr-master-key already exists, so --master-key-file was not "
            "used. Nothing was changed."
        )
    args.smtp_password = _smtp_password() if "snflwr-secrets" in missing else ""

    for name, secret_type, build in SECRETS:
        if name in missing:
            _create(ns, name, secret_type, build(args))
            print(f"created  {name}")
        else:
            print(f"kept     {name} (already exists)")

    if "snflwr-master-key" in missing:
        print(
            "\nSave the master key somewhere outside this cluster now. Without it, a "
            "database backup cannot be read:\n"
            f"  kubectl -n {ns} get secret snflwr-master-key "
            "-o jsonpath='{.data.master-key}' | base64 -d"
        )


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--namespace", default="snflwr-ai")
    parser.add_argument(
        "--admin-email",
        required=True,
        help="receives operator alerts, and signs in as the student chat administrator",
    )
    parser.add_argument("--smtp-username", required=True)
    parser.add_argument("--smtp-from", required=True, help="sender of all email")
    parser.add_argument(
        "--master-key-file", help="use this saved master key instead of a new one"
    )
    try:
        create_all(parser.parse_args(argv))
    except SetupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
