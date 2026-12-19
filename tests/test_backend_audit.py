"""Backend audit regressions: sync stock, normalization, stale rows, cursor."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.db.models import Number, NumberStatus, User
from app.db.repositories import number_repo
from app.services.number_sync import NumberSyncService
from app.services.otp_poller import OTPPoller
from app.utils import normalize_msisdn
from tests.admin_helpers import seed_rows, sqlite_factory


def _user(telegram_id: int = 555) -> User:
    return User(
        telegram_id=telegram_id,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal("0.00"),
    )


class StubLamix:
    """Minimal Lamix client for NumberSyncService tests."""

    def __init__(self, numbers: list[dict]) -> None:
        self.numbers = numbers

    async def get_ranges(self):
        return [{"id": "dz", "name": "Algeria", "active": True}]

    async def get_all_numbers(self, limit: int = 500, *, source: str = "cdrs"):
        return list(self.numbers)


@pytest.mark.asyncio
async def test_algeria_sync_keeps_locked_stock_after_resync() -> None:
    """200 synced -> 4 allocated -> resync must stay 196 available / 4 locked."""
    records = [
        {"number": f"2136000{index:05d}", "rangeId": "dz", "status": "active"}
        for index in range(200)
    ]
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        client = StubLamix(records)
        service = NumberSyncService(
            client=client, session_factory=factory, interval_seconds=900
        )

        assert await service.sync_once(force=True) is True

        async with factory() as session:
            allocated = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="dz",
                range_name="Algeria",
                count=4,
            )
            assert len(allocated) == 4
            held = {number.msisdn for number in allocated}
            # A held number keeps its service assignment through sync too.
            allocated[0].service_name = "Facebook"
            await session.commit()

        # Lamix now returns the same numbers with a "+" prefix (normalization
        # regression): they must update the same rows, never create duplicates.
        client.numbers = [
            {**record, "number": f"+{record['number']}"} for record in records
        ]
        assert await service.sync_once(force=True) is True

        async with factory() as session:
            stocks = await number_repo.get_range_stock(session)
            assert len(stocks) == 1
            stock = stocks[0]
            assert stock.range_name == "Algeria"
            assert stock.available_count == 196
            assert stock.locked_count == 4
            assert stock.total_count == 200

            locked = await number_repo.get_locked_numbers(session, 555)
            assert {number.msisdn for number in locked} == held
            assert all(number.status == NumberStatus.LOCKED for number in locked)
            assert any(number.service_name == "Facebook" for number in locked)


@pytest.mark.asyncio
async def test_sync_deactivates_stale_numbers_but_keeps_locked_and_manual() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            Number(
                id=1,
                msisdn="213100000001",
                range_name="Algeria",
                range_id="dz",
                status=NumberStatus.AVAILABLE,
            ),
            Number(
                id=2,
                msisdn="213100000002",
                range_name="Algeria",
                range_id="dz",
                status=NumberStatus.AVAILABLE,
            ),
            Number(
                id=3,
                msisdn="213100000003",
                range_name="Algeria",
                range_id="dz",
                status=NumberStatus.LOCKED,
                locked_by_user_id=555,
            ),
            Number(
                id=4,
                msisdn="213100000004",
                range_name="Manual",
                range_id=None,
                status=NumberStatus.AVAILABLE,
            ),
        )
        async with factory() as session:
            async with session.begin():
                await number_repo.upsert_synced_numbers(
                    session,
                    [
                        {
                            "msisdn": "213100000001",
                            "range_name": "Algeria",
                            "range_id": "dz",
                            "active": True,
                        }
                    ],
                )

        async with factory() as session:
            assert (await session.get(Number, 1)).status == NumberStatus.AVAILABLE
            assert (await session.get(Number, 2)).status == NumberStatus.INACTIVE
            stale_locked = await session.get(Number, 3)
            assert stale_locked.status == NumberStatus.LOCKED
            assert stale_locked.locked_by_user_id == 555
            assert (await session.get(Number, 4)).status == NumberStatus.AVAILABLE


@pytest.mark.asyncio
async def test_upload_and_holder_lookup_normalize_msisdn() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            Number(
                id=1,
                msisdn="2135550101",
                range_name="Algeria",
                range_id="dz",
                status=NumberStatus.LOCKED,
                locked_by_user_id=555,
            ),
        )
        async with factory() as session:
            added, skipped = await number_repo.upload_numbers(
                session,
                numbers=[
                    "+213 555 0101",
                    "2135550101",
                    "213-555-0102",
                    "+213 (555) 0103",
                ],
                range_name="Uploaded",
                service_name=None,
            )
            assert (added, skipped) == (2, 2)
            assert await number_repo.get_number_holder(
                session, "+213 555 0101"
            ) == 555
            assert await number_repo.get_number_holder(
                session, "213 555 0101"
            ) == 555

            rows = (
                await session.execute(
                    Number.__table__.select().where(
                        Number.range_name == "Uploaded"
                    )
                )
            ).all()
            assert {row.msisdn for row in rows} == {
                "2135550102",
                "2135550103",
            }


def test_normalize_msisdn_strips_everything_but_digits() -> None:
    assert normalize_msisdn("+213 (555) 01-01") == "2135550101"
    assert normalize_msisdn(None) == ""
    assert normalize_msisdn("  ") == ""


class CursorClient:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def get_messages(self, **kwargs):
        self.calls.append(kwargs)
        return []


@pytest.mark.asyncio
async def test_poll_cursor_is_persisted_and_resumed(app_settings) -> None:
    async with sqlite_factory() as factory:
        first_end = datetime(2026, 8, 27, 10, 0, tzinfo=timezone.utc)
        client = CursorClient()
        first = OTPPoller(
            client=client,
            bot=None,
            session_factory=factory,
            app_settings=app_settings,
            interval_seconds=4,
            initial_lookback_seconds=60,
            overlap_seconds=15,
        )
        await first.poll_once(now=first_end)
        assert client.calls[0]["from_time"] == first_end - timedelta(seconds=60)

        # A brand-new poller (process restart) resumes from the saved cursor.
        later = first_end + timedelta(minutes=5)
        second_client = CursorClient()
        second = OTPPoller(
            client=second_client,
            bot=None,
            session_factory=factory,
            app_settings=app_settings,
            interval_seconds=4,
            initial_lookback_seconds=60,
            overlap_seconds=15,
        )
        await second.poll_once(now=later)
        assert second_client.calls[0]["from_time"] == first_end - timedelta(
            seconds=15
        )
