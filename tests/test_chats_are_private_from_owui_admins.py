"""Nobody can read a child's chats through an Open WebUI administrator account.

2026-12-24: at home the parent owns that account, and Open WebUI lets administrators
open every chat unless it is told not to. A report about a parent was held back from
the parent dashboard and could still be read there, by three routes: opening or
exporting the child's chats, the analytics page, and answers the child had rated.

That Open WebUI obeys these settings is checked on the real program by
scripts/ci/owui_privacy_check.py, which the school stack's CI job runs.
"""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
_STACKS = (
    "docker/compose/docker-compose.home.yml",
    "docker/compose/docker-compose.yml",
    "frontend/open-webui/docker-compose.yaml",
    "enterprise/k8s/open-webui-deployment.yaml",
)
_OFF = (
    "ENABLE_ADMIN_CHAT_ACCESS",
    "ENABLE_ADMIN_EXPORT",
    "ENABLE_ADMIN_ANALYTICS",
    "ENABLE_MESSAGE_RATING",
    "USER_PERMISSIONS_CHAT_RATE_RESPONSE",
)


def _environment(stack: str) -> dict:
    """The environment of the container that runs Open WebUI in ``stack``."""
    documents = list(yaml.safe_load_all((ROOT / stack).read_text(encoding="utf-8")))
    if "services" in documents[0]:
        service = next(
            s
            for s in documents[0]["services"].values()
            if "open-webui/open-webui" in s.get("image", "")
        )
        return dict(line.split("=", 1) for line in service["environment"])
    deployment = next(d for d in documents if d and d["kind"] == "Deployment")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    return {e["name"]: e.get("value") for e in container["env"]}


@pytest.mark.parametrize("stack", _STACKS)
@pytest.mark.parametrize("name", _OFF)
def test_administrators_cannot_read_chats(stack, name):
    assert _environment(stack).get(name) == "false"
