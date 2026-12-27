import asyncio
import os
import sys

import pytest

# Make `app` importable when running pytest from license-server/
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_key_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from app.config import settings as _settings  # noqa: E402

# Use a dedicated, fresh test database file. Set BEFORE any app module builds
# its engine (router modules read settings.DATABASE_URL at import time).
_test_db = os.path.join(_key_dir, "test_license.db")
if os.path.exists(_test_db):
    os.remove(_test_db)
# LS_TEST_DATABASE_URL runs the same tests on an empty PostgreSQL database.
_settings.DATABASE_URL = (
    os.getenv("LS_TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{_test_db}")

from app.keygen import main as keygen_main  # noqa: E402

# Ensure a signing key exists for tests that sign/verify sessions + tokens.
if not os.path.exists(_settings.SIGNING_KEY_PATH):
    keygen_main(_key_dir)
    _settings.SIGNING_KEY_PATH = os.path.join(_key_dir, "signing_key.pem")

# Create the schema on the test database up front.
from sqlalchemy import delete  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app import db  # noqa: E402

# Each request of a TestClient has an event loop of its own, and a PostgreSQL connection
# belongs to the one it was made in.
db.make_engine = lambda url: create_async_engine(url, poolclass=NullPool)


async def _init():
    engine = db.make_engine(_settings.DATABASE_URL)
    await db.init_models(engine)
    await engine.dispose()


asyncio.run(_init())


@pytest.fixture(autouse=True)
def nobody_has_tried_yet():
    """Every test comes from the same address, and there is a limit for one."""
    from app import models

    async def forget():
        engine = db.make_engine(_settings.DATABASE_URL)
        async with engine.begin() as connection:
            for table in (models.Attempts, models.SignInCode):
                await connection.execute(delete(table))
        await engine.dispose()

    asyncio.run(forget())
