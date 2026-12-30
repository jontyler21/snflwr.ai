"""A turn leaves one log line with times, which says nothing about the child."""
import logging
import re
from unittest.mock import patch, AsyncMock

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _app():
    import api.routes.ollama_proxy as proxy_mod
    from core.authentication import AuthSession
    app = FastAPI()
    app.include_router(proxy_mod.router)
    app.dependency_overrides[proxy_mod.get_current_session] = lambda: AuthSession(
        user_id="internal_service", role="admin", session_token="t", email="i@s")
    return app


def _body():
    return {"model": "snflwr.ai", "stream": False, "messages": [{"role": "user", "content": "hi"}]}


def _safe():
    from safety.pipeline import SafetyResult, Severity, Category
    return SafetyResult(is_safe=True, severity=Severity.NONE, category=Category.VALID, reason="")


def _headers():
    return {"X-OpenWebUI-User-Role": "user", "X-OpenWebUI-User-Id": "stud_1"}


def _timing_line(caplog):
    (line,) = [r.getMessage() for r in caplog.records if "turn timing" in r.getMessage()]
    return line


def _send(caplog, checked):
    answer = {"role": "assistant", "content": "2+2=4"}
    upstream = httpx.Response(
        200, json={"model": "snflwr.ai", "message": answer, "done": True}
    )
    with (
        caplog.at_level(logging.INFO),
        patch(
            "api.routes.ollama_proxy.profile._get_profile_for_user",
            new_callable=AsyncMock,
            return_value="prof_teen",
        ),
        patch("safety.pipeline.safety_pipeline.check_input", return_value=checked),
        patch("safety.pipeline.safety_pipeline.check_output", return_value=_safe()),
        patch("safety.turn_report.TurnReport._write"),
        patch(
            "api.routes.ollama_proxy.transport._forward_request",
            new_callable=AsyncMock,
            return_value=upstream,
        ),
    ):
        response = TestClient(_app()).post("/api/chat", json=_body(), headers=_headers())
    assert response.status_code == 200
    return _timing_line(caplog)


def test_an_answered_turn_is_timed(caplog):
    assert re.search(r"total=\d", _send(caplog, _safe()))


def test_a_stopped_turn_is_timed_without_saying_why(caplog):
    """Whoever runs the server can read the log, and may be the person it is about."""
    from safety.pipeline import SafetyResult, Severity, Category

    line = _send(
        caplog,
        SafetyResult(
            is_safe=False,
            severity=Severity.MAJOR,
            category=Category.SELF_HARM,
            reason="x",
        ),
    )
    assert re.search(r"total=\d", line)
    for word in ("prof_teen", "stud_1", "self", "harm", "block", "major"):
        assert word not in line.lower()
