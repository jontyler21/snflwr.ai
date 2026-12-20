"""Regression tests for Vertical Audit Slice 2: Tutoring, Sessions, Analytics & WebSockets."""

import secrets
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from api.websocket_server import ConnectionManager, handle_websocket_message
from core.session_manager import SessionManager
from storage.conversation_store import ConversationStore
from storage.database import DatabaseManager


@pytest.fixture()
def real_db(tmp_path):
    db_file = tmp_path / "slice2.db"
    db = object.__new__(DatabaseManager)
    db.__init__(db_path=db_file, db_type="sqlite")
    db.initialize_database()
    yield db
    db.close()


def _seed_parent_and_child(db, daily_limit=30):
    now = datetime.now(timezone.utc).isoformat()
    parent_id = secrets.token_hex(16)
    profile_id = secrets.token_hex(16)
    db.execute_write(
        """
        INSERT INTO accounts (parent_id, username, password_hash, device_id, created_at, role)
        VALUES (?, ?, ?, ?, ?, 'parent')
        """,
        (parent_id, f"p_{parent_id[:8]}@example.com", "hash", secrets.token_hex(8), now),
    )
    db.execute_write(
        """
        INSERT INTO child_profiles
        (profile_id, parent_id, name, age, grade, created_at, daily_time_limit_minutes, coppa_verified)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        """,
        (profile_id, parent_id, "Sam", 14, "9", now, daily_limit),
    )
    return parent_id, profile_id


def test_session_manager_get_messages_decrypts_encrypted_conversation_store_rows(real_db):
    parent_id, profile_id = _seed_parent_and_child(real_db)
    sm = SessionManager(real_db)
    cs = ConversationStore()
    cs.db = real_db

    sess = sm.create_session(profile_id=profile_id, parent_id=parent_id)
    conv = cs.create_conversation(session_id=sess.session_id, profile_id=profile_id)
    cs.add_message(
        conversation_id=conv.conversation_id,
        role="user",
        content="Explain photosynthesis simply",
    )
    cs.add_message(
        conversation_id=conv.conversation_id,
        role="assistant",
        content="Plants use sunlight, water, and CO2 to make glucose and oxygen.",
    )

    # Raw DB row should be encrypted (not plaintext)
    raw_rows = real_db.execute_query(
        "SELECT content FROM messages WHERE conversation_id = ?", (conv.conversation_id,)
    )
    assert len(raw_rows) == 2
    assert raw_rows[0]["content"] != "Explain photosynthesis simply"

    # SessionManager.get_messages() MUST decrypt for Parent Dashboard Activity view
    msgs = sm.get_messages(sess.session_id)
    assert len(msgs) == 2
    assert msgs[0]["content"] == "Explain photosynthesis simply"
    assert "sunlight" in msgs[1]["content"]


def test_check_daily_time_limit_counts_elapsed_minutes_of_active_open_session(real_db):
    parent_id, profile_id = _seed_parent_and_child(real_db, daily_limit=30)
    sm = SessionManager(real_db)

    sess = sm.create_session(profile_id=profile_id, parent_id=parent_id)
    # Backdate active open session by 45 minutes (same UTC day if possible, else skip midnight edge)
    now_utc = datetime.now(timezone.utc)
    if now_utc.hour == 0 and now_utc.minute < 46:
        # Use a 5-minute limit and 2-minute backdate near midnight
        real_db.execute_write(
            "UPDATE child_profiles SET daily_time_limit_minutes = 1 WHERE profile_id = ?",
            (profile_id,),
        )
        started = (now_utc - timedelta(minutes=2)).isoformat()
    else:
        started = (now_utc - timedelta(minutes=45)).isoformat()
    sm._update_session_start(sess.session_id, started)

    can_chat, remaining = sm.check_daily_time_limit(profile_id)
    assert can_chat is False
    assert remaining <= 0


@pytest.mark.asyncio
async def test_websocket_subscribe_profile_blocks_other_parents_child(real_db):
    parent_a, child_a = _seed_parent_and_child(real_db)
    parent_b, _ = _seed_parent_and_child(real_db)

    mgr = ConnectionManager()
    ws = MagicMock()
    ws.client_state = MagicMock()
    from fastapi.websockets import WebSocketState

    ws.client_state = WebSocketState.CONNECTED
    ws.send_json = AsyncMock()

    await mgr.connect(ws, parent_b, role="parent")
    ws.send_json.reset_mock()

    with (
        patch("api.websocket_server.websocket_manager", mgr),
        patch("api.websocket_server.auth_manager") as mock_auth,
    ):
        mock_auth.db = real_db
        # Parent B tries to subscribe to Parent A's child -> MUST be rejected
        await handle_websocket_message(
            ws, {"type": "subscribe_profile", "profile_id": child_a}
        )

    ws.send_json.assert_called_once()
    sent = ws.send_json.call_args[0][0]
    assert sent["type"] == "error"
    assert "Access denied" in sent["message"]

    # Parent A subscribing to their own child -> allowed
    ws_a = MagicMock()
    ws_a.client_state = WebSocketState.CONNECTED
    ws_a.send_json = AsyncMock()
    await mgr.connect(ws_a, parent_a, role="parent")
    ws_a.send_json.reset_mock()

    with (
        patch("api.websocket_server.websocket_manager", mgr),
        patch("api.websocket_server.auth_manager") as mock_auth,
    ):
        mock_auth.db = real_db
        await handle_websocket_message(
            ws_a, {"type": "subscribe_profile", "profile_id": child_a}
        )

    sent_a = ws_a.send_json.call_args[0][0]
    assert sent_a["type"] == "subscribed"
    assert sent_a["profile_id"] == child_a
