import pytest
from app import db, store, models
from sqlalchemy import select


@pytest.fixture
async def session(tmp_path):
    engine = db.make_engine(f"sqlite+aiosqlite:///{tmp_path / 'store.db'}")
    await db.init_models(engine)
    Session = db.make_session_factory(engine)
    async with Session() as s:
        yield s


@pytest.mark.asyncio
async def test_upsert_creates_then_updates(session):
    acct = await store.upsert_subscription(
        session, email="p@x.com", ls_subscription_id="sub_1", plan="family",
        status="active", current_period_end=100, now=1)
    await session.commit()
    assert acct.email == "p@x.com"
    # second upsert same email updates status
    await store.upsert_subscription(
        session, email="p@x.com", ls_subscription_id="sub_1", plan="family",
        status="canceled", current_period_end=200, now=2)
    await session.commit()
    sub = await store.get_subscription(session, acct.account_id)
    assert sub.status == "canceled"
    assert sub.current_period_end == 200
    # only one account row
    rows = (await session.execute(select(models.Account))).scalars().all()
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_webhook_ordering_and_idempotency(session):
    """event_ts guards against stale/out-of-order deliveries and re-deliveries."""
    acct = await store.upsert_subscription(
        session, email="p@x.com", ls_subscription_id="s1", plan="family",
        status="active", current_period_end=200, now=1, event_ts=100)
    await session.commit()

    # Stale/out-of-order event (older ts, e.g. a late-retried past_due) must NOT win.
    await store.upsert_subscription(
        session, email="p@x.com", ls_subscription_id="s1", plan="family",
        status="past_due", current_period_end=0, now=2, event_ts=50)
    await session.commit()
    sub = await store.get_subscription(session, acct.account_id)
    assert sub.status == "active"
    assert sub.current_period_end == 200

    # Re-delivery of the SAME event (same ts) is idempotent (same end state).
    await store.upsert_subscription(
        session, email="p@x.com", ls_subscription_id="s1", plan="family",
        status="active", current_period_end=200, now=3, event_ts=100)
    await session.commit()
    sub = await store.get_subscription(session, acct.account_id)
    assert sub.status == "active"

    # A genuinely newer event applies.
    await store.upsert_subscription(
        session, email="p@x.com", ls_subscription_id="s1", plan="family",
        status="canceled", current_period_end=300, now=4, event_ts=150)
    await session.commit()
    sub = await store.get_subscription(session, acct.account_id)
    assert sub.status == "canceled"
    assert sub.current_period_end == 300


async def _with_code(session, now=1000):
    await store.set_auth_code(session, "P@x.com ", "right", now + 600)
    await session.commit()


@pytest.mark.asyncio
async def test_a_code_works_once(session):
    await _with_code(session)
    assert await store.use_auth_code(session, "p@x.com", "right", 1000)
    assert not await store.use_auth_code(session, "p@x.com", "right", 1000)


@pytest.mark.asyncio
async def test_a_typing_mistake_costs_a_try_and_not_the_code(session):
    await _with_code(session)
    for _ in range(store.TRIES_PER_CODE - 1):
        assert not await store.use_auth_code(session, "p@x.com", "wrong", 1000)
    assert await store.use_auth_code(session, "p@x.com", "right", 1000)


@pytest.mark.asyncio
async def test_after_the_last_try_the_right_code_is_no_use(session):
    await _with_code(session)
    for _ in range(store.TRIES_PER_CODE):
        assert not await store.use_auth_code(session, "p@x.com", "wrong", 1000)
    assert not await store.use_auth_code(session, "p@x.com", "right", 1000)


@pytest.mark.asyncio
async def test_a_code_runs_out(session):
    await _with_code(session)
    assert not await store.use_auth_code(session, "p@x.com", "right", 1601)
