"""Regression tests for SQLAlchemy async session transaction handling.

These tests use a real SQLAlchemy ``AsyncSession`` backed by in-memory SQLite
(``aiosqlite``) so SQLAlchemy's own autobegin / ``session.begin()`` state
machine is exercised. They reproduce the handler sequence that used to raise
``InvalidRequestError: A transaction is already begun on this Session``:

    read query (autobegins a transaction) -> repo atomic write (session.begin)
"""

from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import BigInteger, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from app.db import models as db_models
from app.db.models import (
    Base,
    Number,
    NumberStatus,
    User,
    UserWallet,
    WithdrawRequest,
    WithdrawStatus,
)
from app.db.repositories import number_repo, withdraw_repo
from app.db.transaction import atomic
from app.user_bot.handlers import balance as balance_module
from app.user_bot.handlers import numbers as numbers_module
from tests.helpers import (
    FakeBot,
    FakeState,
    make_callback,
    make_editable_message,
    make_message,
)


@compiles(BigInteger, "sqlite")
def _bigint_as_integer_sqlite(type_, compiler, **kw):
    """Make BigInteger primary keys autoincrement on SQLite for tests.

    Production uses PostgreSQL where BIGSERIAL/BigInteger identity works
    natively. SQLite only autoincrements an exact ``INTEGER PRIMARY KEY``.
    """
    return "INTEGER"


@pytest_asyncio.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_inventory(factory) -> None:
    """Create user 555 and inventory rows used by the allocation tests."""
    async with factory() as session:
        async with session.begin():
            session.add(
                User(
                    telegram_id=555,
                    username="tester",
                    full_name="Test User",
                    balance_bdt=Decimal("100.0000"),
                )
            )
            session.add(
                UserWallet(
                    user_id=555,
                    method_name="bKash",
                    wallet_address="01712345678",
                )
            )
            # Generic (Lamix-synced style) available number, lower id first.
            session.add(
                Number(
                    id=1,
                    msisdn="447700900001",
                    range_name="UK Mobile",
                    range_id="r1",
                    service_name=None,
                    status=NumberStatus.AVAILABLE,
                )
            )
            # Service-specific available Facebook number (preferred by order).
            session.add(
                Number(
                    id=2,
                    msisdn="447700900002",
                    range_name="UK Mobile",
                    range_id="r1",
                    service_name="Facebook",
                    status=NumberStatus.AVAILABLE,
                )
            )
            # Another Facebook number in the same range for multi-allocation.
            session.add(
                Number(
                    id=4,
                    msisdn="447700900004",
                    range_name="UK Mobile",
                    range_id="r1",
                    service_name="Facebook",
                    status=NumberStatus.AVAILABLE,
                )
            )
            # Another service's number in a different range: must stay untouched.
            session.add(
                Number(
                    id=3,
                    msisdn="447700900003",
                    range_name="PK Mobile",
                    range_id="r2",
                    service_name="WhatsApp",
                    status=NumberStatus.AVAILABLE,
                )
            )


# ─────────────────────────────────────────────────────────────────────────────
# Repository-level real-session regressions
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_request_number_after_read_query_on_real_async_session(session_factory) -> None:
    await _seed_inventory(session_factory)

    async with session_factory() as session:
        assert session.in_transaction() is False

        # Exact handler sequence: read ranges first (SQLAlchemy autobegins).
        ranges = await number_repo.get_available_ranges(session, "Facebook")
        assert [option.key for option in ranges] == ["r1"]
        assert session.in_transaction() is True

        # Used to raise InvalidRequestError inside session.begin().
        number = await number_repo.request_number(
            session,
            user_id=555,
            service_name="Facebook",
            range_key="r1",
            range_name="UK Mobile",
        )
        assert number is not None
        assert number.msisdn == "447700900002"

        # The write transaction was committed and the session is idle again.
        assert session.in_transaction() is False
        locked = await number_repo.get_locked_number(session, 555)
        assert locked is not None
        assert locked.msisdn == "447700900002"
        assert locked.status == NumberStatus.LOCKED

    async with session_factory() as verify:
        row = await verify.get(Number, 2)
        assert row is not None
        assert row.status == NumberStatus.LOCKED
        assert row.locked_by_user_id == 555
        other = await verify.get(Number, 3)
        assert other is not None
        assert other.status == NumberStatus.AVAILABLE
        assert other.locked_by_user_id is None


@pytest.mark.asyncio
async def test_create_withdraw_request_after_read_query_on_real_async_session(
    session_factory,
) -> None:
    await _seed_inventory(session_factory)

    async with session_factory() as session:
        # Handler reads the user row first (autobegins a transaction).
        fresh = await session.scalar(select(User).where(User.telegram_id == 555))
        assert fresh is not None
        assert session.in_transaction() is True

        request, error = await withdraw_repo.create_withdraw_request(
            session,
            user_id=555,
            method="bKash",
            account_info="01712345678",
            amount_bdt=Decimal("60.00"),
            min_withdraw_bdt=Decimal("50.00"),
        )
        assert error is None
        assert request is not None
        assert request.id is not None
        assert request.amount_bdt == Decimal("60.0000")
        assert session.in_transaction() is False

    async with session_factory() as verify:
        user = await verify.get(User, 555)
        assert user is not None
        assert user.balance_bdt == Decimal("40.0000")
        saved = (await verify.scalars(select(WithdrawRequest))).all()
        assert len(saved) == 1
        assert saved[0].status == WithdrawStatus.PENDING
        assert saved[0].amount_bdt == Decimal("60.0000")


# ─────────────────────────────────────────────────────────────────────────────
# Exact handler sequences (cb_select_range / cb_change_number / withdraw)
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_cb_select_range_read_then_request_number_on_real_session(
    session_factory, bot_settings
) -> None:
    await _seed_inventory(session_factory)
    # Give the user an existing assignment that allocation must keep.
    async with session_factory() as seed:
        async with seed.begin():
            seed.add(
                Number(
                    id=9,
                    msisdn="447700900009",
                    range_name="UK Mobile",
                    range_id="r1",
                    service_name=None,
                    status=NumberStatus.LOCKED,
                    locked_by_user_id=555,
                    locked_at=db_models.utcnow(),
                )
            )

    async with session_factory() as session:
        user = await session.get(User, 555)
        assert user is not None
        # Mirror AccessMiddleware: setup transaction is committed before the
        # handler runs.
        await session.commit()
        assert session.in_transaction() is False

        editable, edits = make_editable_message()
        callback, answered = make_callback("rng:0:r1", message=editable)
        state = FakeState()

        await numbers_module.cb_select_range(
            call=callback,
            state=state,
            session=session,
            user=user,
            settings=bot_settings,
        )

        assert len(edits) == 1
        card = edits[0]["text"]
        assert "<b>Facebook</b>" in card and "<b>UK Mobile</b>" in card
        copy_texts = [
            button.copy_text.text
            for row in edits[0]["reply_markup"].inline_keyboard
            for button in row
            if button.copy_text is not None
        ]
        # id=9 stays assigned, so only the two still-available r1 numbers are
        # allocated in this batch.
        assert set(copy_texts) == {
            "7700900002",
            "7700900004",
        }
        assert "2 number(s) assigned" in (answered[0]["text"] or "")
        assert answered[0]["show_alert"] is False
        assert session.in_transaction() is False

    async with session_factory() as verify:
        locked = await number_repo.get_locked_numbers(verify, 555)
        assert {number.id for number in locked} == {2, 4, 9}
        assert {number.status for number in locked} == {NumberStatus.LOCKED}
        assert all(number.locked_at is not None for number in locked)

        other = await verify.get(Number, 3)
        assert other is not None
        assert other.status == NumberStatus.AVAILABLE
        assert other.locked_by_user_id is None


@pytest.mark.asyncio
async def test_cb_change_number_read_then_request_number_on_real_session(
    session_factory, bot_settings
) -> None:
    await _seed_inventory(session_factory)
    async with session_factory() as seed:
        async with seed.begin():
            # User currently holds the Facebook-specific number (id=2).
            held = await seed.get(Number, 2)
            assert held is not None
            held.status = NumberStatus.LOCKED
            held.locked_by_user_id = 555
            held.locked_at = db_models.utcnow()

    async with session_factory() as session:
        user = await session.get(User, 555)
        assert user is not None
        await session.commit()
        assert session.in_transaction() is False

        editable, edits = make_editable_message()
        callback, answered = make_callback("chg:0:r1", message=editable)
        state = FakeState()

        await numbers_module.cb_change_number(
            call=callback,
            state=state,
            session=session,
            user=user,
            settings=bot_settings,
        )

        assert len(edits) == 1
        card = edits[0]["text"]
        assert "<b>Facebook</b>" in card and "<b>UK Mobile</b>" in card
        # The held id=2 is kept locked during the search and excluded, so only
        # the generic id=1 is allocated as the fresh batch.
        copy_texts = {
            button.copy_text.text
            for row in edits[0]["reply_markup"].inline_keyboard
            for button in row
            if button.copy_text is not None
        }
        assert copy_texts == {"7700900004"}
        assert "Changed to 1 new number(s)" in (answered[0]["text"] or "")
        assert answered[0]["show_alert"] is False
        assert session.in_transaction() is False

    async with session_factory() as verify:
        locked = await number_repo.get_locked_numbers(verify, 555)
        assert {number.id for number in locked} == {2, 4}
        assert all(number.status == NumberStatus.LOCKED for number in locked)
        previous = await verify.get(Number, 2)
        assert previous is not None
        assert previous.status == NumberStatus.LOCKED
        assert previous.locked_by_user_id == 555


@pytest.mark.asyncio
async def test_withdraw_amount_handler_read_then_atomic_write_on_real_session(
    session_factory, bot_settings, monkeypatch
) -> None:
    await _seed_inventory(session_factory)

    notified: list[dict] = []

    async def fake_notify(bot, admin_ids, req, fresh_user, settings=None):
        notified.append({"admin_ids": admin_ids, "request_id": req.id})
        return [(111, 1)]

    monkeypatch.setattr(balance_module, "notify_admins_withdraw", fake_notify)

    async with session_factory() as session:
        user = await session.get(User, 555)
        assert user is not None
        await session.commit()
        assert session.in_transaction() is False

        message, sent = make_message("60")
        state = FakeState(
            {"method": "bKash", "account_info": "01712345678"},
            state="WithdrawStates:entering_amount",
        )

        await balance_module.withdraw_amount_input(
            message=message,
            state=state,
            session=session,
            user=user,
            settings=bot_settings,
            bot=FakeBot(),
        )

        assert len(sent) == 1
        assert "Withdrawal Request Submitted" in sent[0]["text"]
        assert "60.00 BDT" in sent[0]["text"]
        assert state.cleared == 1
        assert len(notified) == 1
        assert notified[0]["admin_ids"] == (111, 222)
        assert notified[0]["request_id"] is not None
        # The handler reads the fresh user again after the write for the admin
        # card; that read may leave an idle read transaction open, which the
        # middleware's session close rolls back. The write itself is committed.

    async with session_factory() as verify:
        user = await verify.get(User, 555)
        assert user is not None
        assert user.balance_bdt == Decimal("40.0000")
        requests = (await verify.scalars(select(WithdrawRequest))).all()
        assert len(requests) == 1
        assert requests[0].amount_bdt == Decimal("60.0000")
        assert requests[0].status == WithdrawStatus.PENDING


# ─────────────────────────────────────────────────────────────────────────────
# atomic() helper semantics
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_atomic_commits_after_read_and_rolls_back_on_error(session_factory) -> None:
    await _seed_inventory(session_factory)

    async with session_factory() as session:
        # Read autobegins a transaction; atomic must close it and commit writes.
        loaded = await session.get(Number, 1)
        assert loaded is not None
        assert session.in_transaction() is True

        async with atomic(session):
            await session.execute(
                update(Number).where(Number.id == 1).values(range_name="Renamed")
            )
        assert session.in_transaction() is False

    async with session_factory() as verify:
        row = await verify.get(Number, 1)
        assert row is not None
        assert row.range_name == "Renamed"

    async with session_factory() as session:
        await session.get(Number, 1)  # autobegin read transaction
        with pytest.raises(RuntimeError):
            async with atomic(session):
                await session.execute(
                    update(Number).where(Number.id == 1).values(range_name="Rolled Back")
                )
                raise RuntimeError("boom")
        assert session.in_transaction() is False

    async with session_factory() as verify:
        row = await verify.get(Number, 1)
        assert row is not None
        assert row.range_name == "Renamed"
