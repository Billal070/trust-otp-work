"""Backend audit regressions: sync stock, normalization, stale rows, cursor."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.db.models import Number, NumberStatus, OTPLog, Panel, User
from app.db.repositories import number_repo, otp_repo, settings_repo
from app.services.number_sync import NumberSyncService
from app.services.otp_poller import OTPPoller
from app.services.range_assignment import (
    assign_range_service,
    delete_range_completely,
)
from app.utils import normalize_msisdn
from tests.admin_helpers import seed_rows, seed_settings, sqlite_factory


def _user(telegram_id: int = 555) -> User:
    return User(
        telegram_id=telegram_id,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal("0.00"),
    )


class StubLamix:
    """Minimal Lamix client for NumberSyncService tests."""

    def __init__(self, numbers: list[dict], ranges: list[dict] | None = None) -> None:
        self.numbers = numbers
        self.ranges = ranges or [{"id": "dz", "name": "Algeria", "active": True}]
        self.calls = 0

    async def get_ranges(self):
        self.calls += 1
        return list(self.ranges)

    async def get_all_numbers(self, limit: int = 500, *, source: str = "cdrs"):
        self.calls += 1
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
        await seed_settings(
            factory, {"range_service_map": '{"Algeria": "Facebook"}'}
        )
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
async def test_permanent_allocation_across_countries_and_otp_matching(app_settings) -> None:
    """Exact lifecycle scenario: A takes DZ then VN, B takes DZ, resync, OTP."""
    records = [
        {"number": f"2136000{index:05d}", "rangeId": "dz", "status": "active"}
        for index in range(200)
    ] + [
        {"number": f"8491000{index:05d}", "rangeId": "vn", "status": "active"}
        for index in range(50)
    ]
    ranges = [
        {"id": "dz", "name": "Algeria", "active": True},
        {"id": "vn", "name": "Vietnam", "active": True},
    ]
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(555), _user(666))
        await seed_settings(
            factory,
            {
                "range_service_map": (
                    '{"Algeria": "Facebook", "Vietnam": "Facebook"}'
                )
            },
        )
        client = StubLamix(records, ranges)
        service = NumberSyncService(
            client=client, session_factory=factory, interval_seconds=900
        )
        assert await service.sync_once(force=True) is True

        async def allocate(user_id: int, range_key: str, range_name: str):
            async with factory() as session:
                return await number_repo.request_numbers(
                    session,
                    user_id=user_id,
                    service_name="Facebook",
                    range_key=range_key,
                    range_name=range_name,
                    count=2,
                )

        async def stock(range_name: str):
            async with factory() as session:
                stocks = await number_repo.get_range_stock(session)
                match = [item for item in stocks if item.range_name == range_name]
                assert len(match) == 1
                return match[0]

        a_dz = await allocate(555, "dz", "Algeria")
        assert len(a_dz) == 2
        algeria = await stock("Algeria")
        assert (algeria.available_count, algeria.locked_count) == (198, 2)

        a_vn = await allocate(555, "vn", "Vietnam")
        assert len(a_vn) == 2
        # Taking Vietnam must not release the earlier Algeria numbers.
        algeria = await stock("Algeria")
        vietnam = await stock("Vietnam")
        assert (algeria.available_count, algeria.locked_count) == (198, 2)
        assert (vietnam.available_count, vietnam.locked_count) == (48, 2)

        b_dz = await allocate(666, "dz", "Algeria")
        assert len(b_dz) == 2
        assert {number.msisdn for number in b_dz}.isdisjoint(
            number.msisdn for number in a_dz
        )
        algeria = await stock("Algeria")
        assert (algeria.available_count, algeria.locked_count) == (196, 4)

        # Resync never resurrects assigned stock as available.
        assert await service.sync_once(force=True) is True
        algeria = await stock("Algeria")
        vietnam = await stock("Vietnam")
        assert (algeria.available_count, algeria.locked_count) == (196, 4)
        assert (vietnam.available_count, vietnam.locked_count) == (48, 2)

        # An OTP on A's earlier Algeria number still reaches and credits A.
        async with factory() as session:
            result = await otp_repo.process_otp(
                session,
                msisdn=f"+{a_dz[0].msisdn}",
                cli="Facebook",
                content="123456 is your Facebook code",
                otp_code="123456",
                range_name="Algeria",
                api_time=datetime(2026, 8, 27, 12, 0, tzinfo=timezone.utc),
                api_status="cleared",
                reward_bdt=Decimal("2.0000"),
                credit_on_pending=True,
            )
            assert result.is_new is True
            assert result.credited_now is True
            assert result.user_id == 555

        async with factory() as session:
            owner = await session.get(User, 555)
            assert owner.balance_bdt == Decimal("2.0000")
            assert owner.total_otps == 1
            assert owner.total_earned_bdt == Decimal("2.0000")
            still_held = await number_repo.get_locked_numbers(session, 555)
            assert {number.msisdn for number in a_dz + a_vn} <= {
                number.msisdn for number in still_held
            }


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


def _range_numbers() -> tuple[list[dict], list[dict]]:
    ranges = [
        {"id": "dz1", "name": "Algeria 1", "active": True},
        {"id": "dz2", "name": "Algeria 2", "active": True},
        {"id": "dz3", "name": "Algeria 3", "active": True},
    ]
    numbers = [
        *(
            {
                "number": f"2131000{index:05d}",
                "rangeId": "dz1",
                "status": "active",
            }
            for index in range(1, 11)
        ),
        *(
            {
                "number": f"2132000{index:05d}",
                "rangeId": "dz2",
                "status": "active",
            }
            for index in range(1, 11)
        ),
        *(
            {
                "number": f"2133000{index:05d}",
                "rangeId": "dz3",
                "status": "active",
            }
            for index in range(1, 4)
        ),
    ]
    return numbers, ranges


async def _sync(factory, numbers, ranges) -> NumberSyncService:
    service = NumberSyncService(
        client=StubLamix(numbers, ranges),
        session_factory=factory,
        interval_seconds=900,
    )
    assert await service.sync_once(force=True) is True
    return service


@pytest.mark.asyncio
async def test_synced_ranges_are_unassigned_and_hidden_until_admin_maps_them() -> None:
    numbers, ranges = _range_numbers()
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        await _sync(factory, numbers, ranges)
        async with factory() as session:
            assert await number_repo.get_available_ranges(session, "Facebook") == []
            assert await number_repo.get_available_ranges(session, "Instagram") == []
            allocated = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="dz1",
                range_name="Algeria 1",
                count=2,
            )
            assert allocated == []
            rows = (await session.scalars(select(Number))).all()
            assert {row.service_name for row in rows} == {None}


@pytest.mark.asyncio
async def test_admin_mapping_shows_each_range_only_under_its_service() -> None:
    numbers, ranges = _range_numbers()
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        await _sync(factory, numbers, ranges)
        async with factory() as session:
            await assign_range_service(
                session, range_name="Algeria 1", service_name="Facebook"
            )
            await assign_range_service(
                session, range_name="Algeria 2", service_name="Instagram"
            )

        async with factory() as session:
            facebook = await number_repo.get_available_ranges(session, "Facebook")
            instagram = await number_repo.get_available_ranges(session, "Instagram")
            assert [item.range_name for item in facebook] == ["Algeria 1"]
            assert [item.range_name for item in instagram] == ["Algeria 2"]

            allocated = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Instagram",
                range_key="dz2",
                range_name="Algeria 2",
                count=2,
            )
            assert len(allocated) == 2
            assert all(number.range_name == "Algeria 2" for number in allocated)
            assert all(
                number.service_name == "Instagram" for number in allocated
            )


@pytest.mark.asyncio
async def test_resync_preserves_assignments_and_new_range_stays_hidden() -> None:
    numbers, ranges = _range_numbers()
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        service = await _sync(factory, numbers, ranges)
        async with factory() as session:
            await assign_range_service(
                session, range_name="Algeria 1", service_name="Facebook"
            )
            await assign_range_service(
                session, range_name="Algeria 2", service_name="Instagram"
            )
            used = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="dz1",
                range_name="Algeria 1",
                count=1,
            )
            assert len(used) == 1
            used_number = used[0]
            used_number.service_name = "Legacy"
            await session.commit()
            used_msisdn = used_number.msisdn

        assert await service.sync_once(force=True) is True

        async with factory() as session:
            rows = (await session.scalars(select(Number))).all()
            by_range: dict[str, set[str | None]] = {}
            for row in rows:
                by_range.setdefault(row.range_name, set()).add(row.service_name)
            assert by_range["Algeria 1"] == {"Facebook", "Legacy"}
            assert by_range["Algeria 2"] == {"Instagram"}
            assert by_range["Algeria 3"] == {None}

            preserved = (
                await session.scalars(
                    select(Number).where(Number.msisdn == used_msisdn)
                )
            ).one()
            assert preserved.status == NumberStatus.LOCKED
            assert preserved.service_name == "Legacy"
            facebook = await number_repo.get_available_ranges(session, "Facebook")
            assert [item.range_name for item in facebook] == ["Algeria 1"]


@pytest.mark.asyncio
async def test_delete_range_removes_entire_range_locally_and_resync_restores() -> None:
    numbers, ranges = _range_numbers()
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        await seed_settings(
            factory,
            {"range_display_labels": '{"Algeria 1": "🇩🇿 Algeria"}'},
        )
        client = StubLamix(numbers, ranges)
        service = NumberSyncService(
            client=client, session_factory=factory, interval_seconds=900
        )
        assert await service.sync_once(force=True) is True
        async with factory() as session:
            await assign_range_service(
                session, range_name="Algeria 1", service_name="Facebook"
            )

        calls_before = client.calls
        async with factory() as session:
            deleted = await delete_range_completely(
                session, range_id="dz1", range_name="Algeria 1"
            )
        assert deleted == 10
        # Purely local deletion: the Lamix client was never called.
        assert client.calls == calls_before

        async with factory() as session:
            stocks = await number_repo.get_range_stock(session)
            assert "Algeria 1" not in {stock.range_name for stock in stocks}
            remaining = (
                await session.scalars(
                    select(Number).where(Number.range_name == "Algeria 1")
                )
            ).all()
            assert remaining == []
            raw = await settings_repo.get_all(session)
            assert "Algeria 1" not in json.loads(raw["range_display_labels"])
            assert "Algeria 1" not in json.loads(raw["range_service_map"])

        # Sync Now re-fetches the range from Lamix, unassigned/hidden again.
        assert await service.sync_once(force=True) is True
        async with factory() as session:
            stocks = await number_repo.get_range_stock(session)
            algeria = next(
                stock for stock in stocks if stock.range_name == "Algeria 1"
            )
            assert algeria.available_count == 10
            assert algeria.locked_count == 0
            assert await number_repo.get_available_ranges(session, "Facebook") == []


@pytest.mark.asyncio
async def test_unassign_hides_range_without_touching_used_numbers() -> None:
    numbers, ranges = _range_numbers()
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        await _sync(factory, numbers, ranges)
        async with factory() as session:
            await assign_range_service(
                session, range_name="Algeria 1", service_name="Facebook"
            )
            used = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="dz1",
                range_name="Algeria 1",
                count=1,
            )
            used_number = used[0]
            used_number.service_name = "Legacy"
            await session.commit()
            used_msisdn = used_number.msisdn

            await assign_range_service(
                session, range_name="Algeria 1", service_name=None
            )

        async with factory() as session:
            assert await number_repo.get_available_ranges(session, "Facebook") == []
            available_rows = (
                await session.scalars(
                    select(Number).where(
                        Number.range_name == "Algeria 1",
                        Number.status != NumberStatus.LOCKED,
                    )
                )
            ).all()
            assert {row.service_name for row in available_rows} == {None}
            preserved = (
                await session.scalars(
                    select(Number).where(Number.msisdn == used_msisdn)
                )
            ).one()
            assert preserved.status == NumberStatus.LOCKED
            assert preserved.service_name == "Legacy"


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


@pytest.mark.asyncio
async def test_process_otp_persists_panel_and_scopes_holder() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            User(
                telegram_id=555,
                username="t",
                full_name="Test",
                balance_bdt=Decimal("0.00"),
            ),
            Panel(
                id=1,
                name="Lamix",
                provider_type="lamix",
                base_url="https://a.test",
                api_key_encrypted="enc",
                is_active=True,
            ),
            Panel(
                id=2,
                name="Hadi",
                provider_type="hadisms",
                base_url="https://b.test",
                api_key_encrypted="enc",
                is_active=True,
            ),
            Number(
                id=1,
                panel_id=2,
                msisdn="93786750488",
                range_name="Afghanistan",
                range_id="af",
                status=NumberStatus.LOCKED,
                locked_by_user_id=555,
            ),
        )
        async with factory() as session:
            wrong_panel = await otp_repo.process_otp(
                session,
                msisdn="+93786750488",
                cli="Facebook",
                content="Your code is 111111",
                otp_code="111111",
                range_name="Afghanistan",
                api_time=datetime.now(timezone.utc),
                api_status="cleared",
                reward_bdt=Decimal("2.00"),
                credit_on_pending=True,
                panel_id=1,
            )
            assert wrong_panel.user_id is None
            assert wrong_panel.credited_now is False

            right_panel = await otp_repo.process_otp(
                session,
                msisdn="+93786750488",
                cli="Facebook",
                content="Your code is 222222",
                otp_code="222222",
                range_name="Afghanistan",
                api_time=datetime.now(timezone.utc) + timedelta(minutes=1),
                api_status="cleared",
                reward_bdt=Decimal("2.00"),
                credit_on_pending=True,
                panel_id=2,
            )
            assert right_panel.user_id == 555
            assert right_panel.credited_now is True

        async with factory() as session:
            logs = (
                await session.scalars(select(OTPLog).order_by(OTPLog.id))
            ).all()
            assert [log.panel_id for log in logs] == [1, 2]
            assert logs[0].user_id is None
            assert logs[1].user_id == 555
            assert (await session.get(User, 555)).balance_bdt == Decimal("2.0000")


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
