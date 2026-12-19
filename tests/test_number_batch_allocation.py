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


def _number(index: int, *, service: str | None = "Facebook") -> Number:
    return Number(
        id=index,
        msisdn=f"88017000000{index:02d}",
        range_name="BD Robi",
        range_id="range-1",
        service_name=service,
        status=NumberStatus.AVAILABLE,
    )


@pytest.mark.asyncio
async def test_batch_allocation_locks_count_numbers_and_keeps_previous_batch() -> None:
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
            # Allocation is permanent: the first batch stays assigned.
            assert held_second.isdisjoint(held_first)
            held = await number_repo.get_locked_numbers(session, 555)
            assert len(held) == 5
            assert held_first <= {number.msisdn for number in held}
            for msisdn in held_first:
                row = (
                    await session.scalars(
                        select(Number)
                        .where(Number.msisdn == msisdn)
                        .execution_options(populate_existing=True)
                    )
                ).one()
                assert row.status == NumberStatus.LOCKED
                assert row.locked_by_user_id == 555


@pytest.mark.asyncio
async def test_batch_allocation_partial_stock_and_empty_stock() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(), _number(1), _number(2))
        async with factory() as session:
            partial = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=5,
            )
            assert len(partial) == 2

            # All stock is permanently assigned, so nothing is available.
            empty = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=5,
            )
            assert empty == []
            assert len(await number_repo.get_locked_numbers(session, 555)) == 2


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
            held = {
                number.msisdn
                for number in await number_repo.get_locked_numbers(session, 555)
            }
            assert held == first_msisdns | changed_msisdns

            # The previous batch is never released.
            for msisdn in first_msisdns:
                row = (
                    await session.scalars(
                        select(Number)
                        .where(Number.msisdn == msisdn)
                        .execution_options(populate_existing=True)
                    )
                ).one()
                assert row.status == NumberStatus.LOCKED
                assert row.locked_by_user_id == 555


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
async def test_repeated_change_number_consumes_the_whole_pool_permanently() -> None:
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
            for _ in range(2):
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

            # Every batch is new and the pool is exhausted after 3 changes.
            for previous, current in zip(batches, batches[1:], strict=False):
                assert previous.isdisjoint(current)
            assert set().union(*batches[:3]) == {
                f"88017000000{i:02d}" for i in range(1, 10)
            }
            exhausted = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=3,
                exclude_current=True,
            )
            assert exhausted == []
            assert len(await number_repo.get_locked_numbers(session, 555)) == 9


@pytest.mark.asyncio
async def test_batch_allocation_strictly_filters_assigned_service() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            _number(1, service="Instagram"),
            _number(2, service="Facebook"),
        )
        async with factory() as session:
            allocated = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="range-1",
                range_name="BD Robi",
                count=5,
            )
            assert [number.msisdn for number in allocated] == ["8801700000002"]
            assert [number.service_name for number in allocated] == ["Facebook"]
