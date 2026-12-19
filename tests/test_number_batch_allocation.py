"""Real-SQLite tests for multi-number batch allocation in number_repo."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.db.models import Number, NumberStatus, User
from app.db.repositories import number_repo
from tests.admin_helpers import seed_rows, sqlite_factory


def _user(telegram_id: int = 555) -> User:
    return User(
        telegram_id=telegram_id,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal("10.00"),
    )


def _number(index: int, *, service: str | None = None) -> Number:
    return Number(
        id=index,
        msisdn=f"88017000000{index:02d}",
        range_name="BD Robi",
        range_id="range-1",
        service_name=service,
        status=NumberStatus.AVAILABLE,
    )


@pytest.mark.asyncio
async def test_batch_allocation_locks_count_numbers_and_releases_previous_batch() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(), *(_number(i) for i in range(1, 7)))
        async with factory() as session:
            first = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=3,
            )
            assert len(first) == 3
            assert {number.status for number in first} == {NumberStatus.LOCKED}
            assert {number.locked_by_user_id for number in first} == {555}
            held_first = {number.msisdn for number in first}
            assert len(await number_repo.get_locked_numbers(session, 555)) == 3

            second = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=2,
            )
            assert len(second) == 2
            held_second = {number.msisdn for number in second}
            # The first batch was released before the new one was locked, so
            # only the second batch remains locked (reused numbers are allowed).
            assert len(held_second) == 2
            assert len(await number_repo.get_locked_numbers(session, 555)) == 2
            for msisdn in held_first - held_second:
                row = (
                    await session.scalars(
                        select(Number)
                        .where(Number.msisdn == msisdn)
                        .execution_options(populate_existing=True)
                    )
                ).one()
                assert row.status == NumberStatus.AVAILABLE
                assert row.locked_by_user_id is None


@pytest.mark.asyncio
async def test_batch_allocation_partial_stock_and_empty_stock() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(), _number(1), _number(2))
        async with factory() as session:
            partial = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="WhatsApp",
                range_key="range-1",
                range_name="BD Robi",
                count=5,
            )
            assert len(partial) == 2

            # Another user now holds all stock, so nothing is available.
            for number in partial:
                number.locked_by_user_id = 777
            await session.flush()

            empty = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="WhatsApp",
                range_key="range-1",
                range_name="BD Robi",
                count=5,
            )
            assert empty == []
            # No stock left: the previous batch was released first.
            assert await number_repo.get_locked_numbers(session, 555) == []


@pytest.mark.asyncio
async def test_change_number_allocates_completely_different_batch() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(), *(_number(i) for i in range(1, 7)))
        async with factory() as session:
            first = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=3,
            )
            assert len(first) == 3
            first_msisdns = {number.msisdn for number in first}

            changed = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=3,
                exclude_current=True,
            )
            changed_msisdns = {number.msisdn for number in changed}
            assert len(changed) == 3
            assert changed_msisdns.isdisjoint(first_msisdns)
            assert {
                number.msisdn
                for number in await number_repo.get_locked_numbers(session, 555)
            } == changed_msisdns

            # The previous batch was released only after the new one was found.
            for msisdn in first_msisdns:
                row = (
                    await session.scalars(
                        select(Number)
                        .where(Number.msisdn == msisdn)
                        .execution_options(populate_existing=True)
                    )
                ).one()
                assert row.status == NumberStatus.AVAILABLE
                assert row.locked_by_user_id is None
                # locked_at is kept so released numbers rotate to the back.
                assert row.locked_at is not None


@pytest.mark.asyncio
async def test_change_number_preserves_current_batch_when_no_other_stock() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(), *(_number(i) for i in range(1, 4)))
        async with factory() as session:
            first = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=3,
            )
            assert len(first) == 3

            changed = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=3,
                exclude_current=True,
            )
            assert changed == []
            held = await number_repo.get_locked_numbers(session, 555)
            assert {number.msisdn for number in held} == {
                number.msisdn for number in first
            }
            assert all(number.status == NumberStatus.LOCKED for number in held)


@pytest.mark.asyncio
async def test_repeated_change_number_cycles_through_the_whole_pool() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(), *(_number(i) for i in range(1, 10)))
        async with factory() as session:
            batches: list[set[str]] = []
            first = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=3,
            )
            batches.append({number.msisdn for number in first})
            for _ in range(3):
                batch = await number_repo.request_numbers(
                    session,
                    user_id=555,
                    service_name="Facebook",
                    range_key="range-1",
                    range_name="BD Robi",
                    count=3,
                    exclude_current=True,
                )
                assert len(batch) == 3
                batches.append({number.msisdn for number in batch})

            # No immediate repeats and every pool entry is seen before cycling.
            for previous, current in zip(batches, batches[1:], strict=False):
                assert previous.isdisjoint(current)
            assert set().union(*batches[:3]) == {
                f"88017000000{i:02d}" for i in range(1, 10)
            }
            assert batches[3] == batches[0]


@pytest.mark.asyncio
async def test_batch_allocation_prefers_service_specific_numbers() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            _number(1),
            _number(2, service="Facebook"),
        )
        async with factory() as session:
            allocated = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=1,
            )
            assert [number.service_name for number in allocated] == ["Facebook"]
