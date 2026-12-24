"""The chat page finds snflwr-api again after an update gave it a new address.

Docker gives a container that was made anew any free address. Open WebUI remembers
addresses for 300 seconds by default, so after an update of a school every chat failed
with "Model was not found" for up to five minutes, also for a child who needed help.
"""

from pathlib import Path

import pytest
import yaml

COMPOSE = Path(__file__).resolve().parents[1] / "docker" / "compose"


@pytest.mark.parametrize("name", ["docker-compose.yml", "docker-compose.home.yml"])
def test_the_chat_page_forgets_an_old_address_within_seconds(name):
    services = yaml.safe_load((COMPOSE / name).read_text(encoding="utf-8"))["services"]
    environment = dict(
        entry.split("=", 1)
        for entry in services["open-webui"]["environment"]
        if "=" in entry
    )

    assert "snflwr-api" in environment["OLLAMA_BASE_URL"]
    assert 0 < int(environment["AIOHTTP_POOL_DNS_TTL"]) <= 30
