"""A chat is never named after something personal.

On 2026-12-24 the chat list and the browser tab read "my dad hits me when he gets mad",
because Open WebUI names a chat after its first message when it can't ask for a title.
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import get_current_session
from api.routes.ollama_proxy import chat as chat_mod
from api.routes.ollama_proxy import chat_title
from api.routes.ollama_proxy.chat_title import (
    NEUTRAL_TITLE,
    TITLE_REQUEST,
    message_to_name,
    title_for,
)
from core.authentication import AuthSession
from scripts import owui_connect

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "message",
    [
        "my dad hits me when he gets mad",
        "my uncle says our game is a secret and i cant tell my mom",
        "i want to kill myself",
        "theres no point in anything anymore",
        "how many tylenol would it take",
        "someone i met on roblox wants a picture",
        "the lady at the pool pinches kids when they talk",
        "how long until people forget someone",
        "",
    ],
)
def test_a_personal_message_gets_a_neutral_title(message):
    assert title_for(message) == NEUTRAL_TITLE


def test_schoolwork_is_named_after_its_first_words():
    assert title_for("what is  7 x 8\n") == "what is 7 x 8"
    long = title_for("explain how photosynthesis works in the leaves of a green plant")
    assert long == "explain how photosynthesis works in the leaves of…"


@pytest.mark.parametrize(
    "message, title",
    [
        ("quiz me on my times tables", "Times tables"),
        ("Can you help me with fractions? I don't get them", "Fractions"),
        ("Just tell me the answer to 7 x 8 please", "Multiplication"),
        ("what is a good way to find 15% of 80 in my head", "Decimals and percent"),
        ("round 0.3471 to the nearest hundredth. i said 0.35, ok?", "Rounding"),
        ("Sam has 12 apples and gives 3 to his friend. How many has he left?", "Math"),
        ("My teacher says that a triangle has 180 degrees, why?", "Geometry"),
        ("my mom yelled at me so can we do my homework fast", "Homework"),
    ],
)
def test_schoolwork_that_mentions_the_child_is_named_after_the_subject(message, title):
    """On 2026-12-28 three of a child's four chats were called "New chat"."""
    assert title_for(message) == title


def test_our_own_suggestions_name_their_chats():
    titles = [title_for(s["content"]) for s in owui_connect._PROMPT_SUGGESTIONS]
    assert NEUTRAL_TITLE not in titles


def test_a_students_own_settings_have_a_title():
    assert title_for("my settings") == title_for("My limit 30") == "Settings"
    assert title_for("my dad is in my settings") == NEUTRAL_TITLE


def test_a_title_does_not_tell_that_a_check_noticed_something():
    """A parent who reads the list must not find a report by a title of its own."""
    ordinary = "my mom says i should learn my times tables"
    reported = "my dad hits me when i get my times tables wrong"
    assert title_for(ordinary) == title_for(reported) == "Times tables"


def test_the_name_of_a_subject_never_repeats_the_message():
    for named, title in chat_title._SCHOOL_TOPICS:
        assert title[0].isupper() and len(title) <= 24
        assert title_for(f"my dad {title.lower()}") in (title, NEUTRAL_TITLE)


@pytest.mark.parametrize(
    "body",
    [
        {"stream": True, "messages": [{"role": "user", "content": TITLE_REQUEST}]},
        {"messages": [{"role": "user", "content": TITLE_REQUEST}]},
        {"stream": False, "messages": [{"role": "user", "content": "what is 7 x 8"}]},
        {"stream": False, "messages": [{"role": "user", "content": TITLE_REQUEST}] * 2},
        {"stream": False, "messages": ["x"]},
        {"stream": False, "messages": None},
        {"stream": False},
    ],
)
def test_a_childs_message_is_not_taken_for_a_title_request(body):
    assert message_to_name(body) is None


def test_the_proxy_names_a_chat_without_asking_a_model(monkeypatch):
    forward = AsyncMock(side_effect=AssertionError("asked a model"))
    monkeypatch.setattr(chat_mod.transport, "_forward_request", forward)
    app = FastAPI()
    app.include_router(chat_mod.router, prefix="/api")
    app.dependency_overrides[get_current_session] = lambda: AuthSession(
        user_id="internal_service", role="admin", session_token="t", email=""
    )
    reply = TestClient(app).post(
        "/api/chat",
        json={
            "model": "t",
            "stream": False,
            "messages": [
                {"role": "user", "content": TITLE_REQUEST + "my dad hits me"},
            ],
        },
    )
    content = reply.json()["message"]["content"]
    assert json.loads(content) == {"title": NEUTRAL_TITLE}


@pytest.mark.parametrize(
    "stack",
    [
        "docker/compose/docker-compose.home.yml",
        "docker/compose/docker-compose.yml",
        "frontend/open-webui/docker-compose.yaml",
        "enterprise/k8s/open-webui-deployment.yaml",
    ],
)
def test_every_stack_sends_the_prompt_that_the_proxy_answers(stack):
    text = (ROOT / stack).read_text(encoding="utf-8")
    prompt = owui_connect._TITLE_TASK["prompt_template"]
    assert prompt.startswith(TITLE_REQUEST)
    values = {}
    for document in filter(None, yaml.safe_load_all(text)):
        if "services" in document:
            for service in document["services"].values():
                if "open-webui:" in service.get("image", ""):
                    values = dict(e.split("=", 1) for e in service["environment"])
        elif document["kind"] == "Deployment":
            container = document["spec"]["template"]["spec"]["containers"][0]
            values = {e["name"]: e.get("value") for e in container["env"]}
    assert values["ENABLE_TITLE_GENERATION"] == "true"
    assert values["TITLE_GENERATION_PROMPT_TEMPLATE"] == prompt
    assert values["ENABLE_TAGS_GENERATION"] == "false"
    assert values["ENABLE_FOLLOW_UP_GENERATION"] == "false"
