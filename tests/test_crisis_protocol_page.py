"""The published crisis protocol: on the website and in the app, and true.

Washington HB 2225 asks for the protocol and last year's number of crisis referrals on
the operator's website and in the application; Connecticut PA 26-15, Oregon SB 1546 and
California SB 243 ask for the protocol on the website.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from safety import crisis_referral_counter as crc

ROOT = Path(__file__).resolve().parents[1]
WEBSITE_COPY = ROOT / "website" / "content" / "crisis-protocol.json"
APP_COPY = ROOT / "api" / "static" / "dashboard" / "crisis-protocol.json"


@pytest.fixture
def page():
    from api.routes import dashboard

    app = FastAPI()
    app.include_router(dashboard.router)
    client = TestClient(app)

    def _get(*, school=False, counts=None, broken=False):
        db = MagicMock()
        db.execute_query.return_value = [
            {"kind": kind, "count": n} for kind, n in (counts or {}).items()
        ]
        if broken:
            db.execute_query.side_effect = RuntimeError("db down")
        with (
            patch("storage.database.db_manager", db),
            patch.object(type(dashboard.system_config), "is_school", lambda s: school),
        ):
            response = client.get("/dashboard/crisis-protocol")
        assert response.status_code == 200
        return response.text

    return _get


def test_website_and_app_publish_the_same_text():
    """Vercel builds only website/, so the text exists twice."""
    assert WEBSITE_COPY.read_bytes() == APP_COPY.read_bytes()


def test_the_app_shows_all_of_it(page):
    from html import escape

    html = page()
    protocol = json.loads(APP_COPY.read_text(encoding="utf-8"))
    for section in protocol["sections"]:
        assert escape(section["heading"]) in html
        for line in section.get("paragraphs", []) + section.get("items", []):
            assert escape(line) in html


def test_every_number_on_the_page_is_one_the_child_is_given():
    from safety.disclosure_response import all_replies

    text = WEBSITE_COPY.read_text(encoding="utf-8")
    replies = " ".join(all_replies().values())
    for number in ("988", "741741", "1-800-422-4453", "911"):
        assert number in text and number in replies


def test_a_school_sees_last_years_number(page):
    html = page(school=True, counts={"self_harm": 30, "support_reply": 12})
    assert "42 times" in html


def test_a_small_number_is_not_printed(page):
    """In a small school, "1" can point at a child."""
    for n in (0, 1, 9):
        assert "fewer than 10 times" in page(school=True, counts={"self_harm": n})
    assert "10 times" in page(school=True, counts={"self_harm": 10})


def test_a_home_never_shows_a_number(page):
    """It would tell a parent that a child was sent to a crisis line, which a
    held-back report must not do."""
    html = page(counts={"self_harm": 7777})
    assert "7777" not in html and "7,777" not in html
    assert "not shown on a home install" in html


def test_a_database_failure_does_not_hide_the_protocol(page):
    html = page(school=True, broken=True)
    assert "be read right now" in html
    assert "call or text 988" in html


def test_the_yearly_report_lists_every_kind_it_adds_up(capsys):
    """The total counted supportive replies and the list below it left them out."""
    from scripts import crisis_referral_report

    db = MagicMock()
    db.execute_query.return_value = [
        {"kind": "self_harm", "count": 2},
        {"kind": crc.SUPPORT_REPLY, "count": 5},
    ]
    with patch("storage.database.db_manager", db):
        crisis_referral_report.main(["--year", "2026"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].endswith(": 7")
    assert "  support_reply: 5" in lines
    assert "  self_harm: 2" in lines


def test_the_dashboard_and_the_website_link_to_it():
    assert "/dashboard/crisis-protocol" in (
        ROOT / "api/static/dashboard/components/disclosures.js"
    ).read_text(encoding="utf-8")
    for name in ("components/Footer.tsx", "sitemap.ts"):
        text = (ROOT / "website/app" / name).read_text(encoding="utf-8")
        assert "/crisis-protocol/" in text, name
