"""A link may open the chat page but not write in it, however it is installed."""

import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "plain_links", ROOT / "docker/open-webui/plain_links.py"
)
plain_links = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(plain_links)

WRITES = [
    "/?q=hello",
    "/?submit=true&q=hello",
    "/?load-url=https://example.com",
    "/index.html?q=hello",
    "/watch?v=abc",
    "/notes/new?title=a&content=b",
    "/auth?redirect=%2F%3Fq%3Dhello",
    "/auth?redirect=/?q=hello",
    "/auth/?redirect=%2F%3fq%3Dhello",
    "/auth?%72edirect=%2F%3Fq%3Dhello",
    "/auth?form=1&redirect=%2F",
]
OPENS = [
    "/",
    "/auth",
    "/auth?redirect=%2Fc%2F0b0f7e",
    "/auth?state=logout",
    "/c/0b0f7e",
    "/api/v1/chats/search?text=what%3F&page=1",
    "/api/models?refresh=true",
    "/verify-email?token=abc&next=1",
]


def _home(link):
    path, _, query = link.partition("?")
    return re.search(plain_links.PATTERN, f"{path}?{query}") is not None


def _kubernetes(link):
    text = (ROOT / "enterprise/k8s/ingress.yaml").read_text()
    (rule,) = [
        d["spec"]["redirectRegex"]
        for d in yaml.safe_load_all(text)
        if d and d["metadata"]["name"] == "plain-links"
    ]
    assert rule["replacement"] == "${1}/"
    found = re.match(rule["regex"], "https://chat.example.org" + link)
    assert not found or found[1] == "https://chat.example.org"
    return found is not None


@pytest.mark.parametrize("stops", [_home, _kubernetes])
def test_only_links_that_write_are_stopped(stops):
    assert [link for link in WRITES if not stops(link)] == []
    assert [link for link in OPENS if stops(link)] == []


def test_kubernetes_uses_the_rule_for_the_chat_page():
    text = (ROOT / "enterprise/k8s/ingress.yaml").read_text()
    (chat,) = [
        d
        for d in yaml.safe_load_all(text)
        if d and d["metadata"]["name"] == "open-webui-ingress"
    ]
    used = chat["metadata"]["annotations"][
        "traefik.ingress.kubernetes.io/router.middlewares"
    ]
    assert "snflwr-ai-plain-links@kubernetescrd" in used.split(",")


def test_school_and_home_have_the_same_pattern():
    config = (ROOT / "enterprise/nginx/nginx.conf").read_text()
    assert f'"~{plain_links.PATTERN}" 1;' in config


def test_our_lines_run_before_any_script_of_the_page():
    page = "<!doctype html>\n<html>\n\t<head>\n\t\t<script>theirs()</script></head></html>"
    changed = plain_links.with_plain_links(page)
    assert changed.index("replaceState") < changed.index("theirs()")
    assert plain_links.PATTERN in changed
    assert "`" not in plain_links.PATTERN and "</" not in plain_links.PATTERN


@pytest.mark.parametrize(
    "page", ["<html></html>", "<head></head><head></head>", "<script></script><head>"]
)
def test_the_image_is_not_built_from_a_page_that_we_do_not_know(page):
    with pytest.raises(ValueError, match="has changed"):
        plain_links.with_plain_links(page)


def test_the_home_image_changes_the_page():
    dockerfile = (ROOT / "docker/open-webui/Dockerfile").read_text()
    assert "RUN python /tmp/plain_links.py" in dockerfile
