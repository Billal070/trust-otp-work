"""P0 multi-panel stock integrity and worker wiring regressions."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.admin_bot.views import build_dashboard_text
from app.db.models import Number, NumberStatus, OTPLog, Panel, User
from app.db.repositories import number_repo, panel_repo, stats_repo
from app.services.panel_worker import MultiPanelWorker
from app.user_bot.views import build_traffic_text
from tests.admin_helpers import seed_rows, sqlite_factory

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def _panel(panel_id: int, name: str, *, active=True, key="encrypted-key") -> Panel:
    return Panel(
        id=panel_id,
        name=name,
        provider_type="lamix" if panel_id == 1 else "hadisms",
        base_url="https://panel.test",
        api_key_encrypted=key,
        is_active=active,
        updated_at=NOW,
    )


def _number(
    number_id: int,
    range_id: str,
    *,
    panel_id: int | None,
    status: str = NumberStatus.AVAILABLE,
    service: str = "Facebook",
    user_id: int | None = None,
) -> Number:
    return Number(
        id=number_id,
        panel_id=panel_id,
        msisdn=f"880170000{number_id:04d}",
        range_name=f"Range {range_id}",
        range_id=range_id,
        service_name=service,
        status=status,
        locked_by_user_id=user_id,
    )


@pytest.mark.asyncio
async def test_inactive_or_keyless_panel_stock_is_hidden_everywhere() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _panel(1, "Active"),
            _panel(2, "Off", active=False),
            _panel(3, "NoKey", key=""),
            User(
                telegram_id=555,
                username="u",
                full_name="U",
                balance_bdt=Decimal("0"),
            ),
            _number(1, "r1", panel_id=1),
            _number(2, "r2", panel_id=2),
            _number(3, "r3", panel_id=3),
            _number(4, "r4", panel_id=None),
        )
        async with factory() as session:
            ranges = await number_repo.get_available_ranges(session, "Facebook")
            assert {item.range_id for item in ranges} == {"r1", "r4"}

            allocated = await number_repo.request_numbers(
                session,
                user_id=555,
                service_name="Facebook",
                range_key="r2",
                range_name="Range r2",
                count=1,
            )
            assert allocated == []

            stock = await number_repo.get_range_stock(session)
            assert {item.range_id for item in stock} == {"r1", "r4"}
            all_stock = await number_repo.get_range_stock(
                session, include_inactive_panels=True
            )
            assert {item.range_id for item in all_stock} == {"r1", "r2", "r3", "r4"}

            overview = await number_repo.get_available_ranges_overview(session)
            assert {name for name, _ in overview} == {"Range r1", "Range r4"}

            traffic = await build_traffic_text(session)
            assert "Range r2" not in traffic
            assert "Range r3" not in traffic

            await panel_repo.toggle_active(session, 2)
            restored = await number_repo.get_available_ranges(session, "Facebook")
            assert "r2" in {item.range_id for item in restored}

            panel = await panel_repo.get(session, 2)
            await panel_repo.clear_api_key(session, panel)
            hidden = await number_repo.get_available_ranges(session, "Facebook")
            assert "r2" not in {item.range_id for item in hidden}


@pytest.mark.asyncio
async def test_stale_reconciliation_is_scoped_to_the_synced_panel() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _panel(1, "A"),
            _panel(2, "B"),
            _number(1, "a1", panel_id=1),
            _number(2, "b1", panel_id=2),
            _number(
                3,
                "b2",
                panel_id=2,
                status=NumberStatus.LOCKED,
                user_id=555,
            ),
            _number(4, "b3", panel_id=2),
        )
        async with factory() as session:
            await number_repo.upsert_synced_numbers(
                session,
                [
                    {
                        "msisdn": "8801700000001",
                        "range_name": "Range a1",
                        "range_id": "a1",
                        "panel_id": 1,
                        "active": True,
                    }
                ],
                panel_id=1,
            )
            await session.commit()
            for number_id in (2, 4):
                assert (await session.get(Number, number_id)).status == (
                    NumberStatus.AVAILABLE
                )
            assert (await session.get(Number, 3)).status == NumberStatus.LOCKED

            # Panel B drops b3 (range_id None must still reconcile), keeps b1.
            await number_repo.upsert_synced_numbers(
                session,
                [
                    {
                        "msisdn": "8801700000002",
                        "range_name": "Range b1",
                        "range_id": None,
                        "panel_id": 2,
                        "active": True,
                    }
                ],
                panel_id=2,
            )
            await session.commit()
            assert (await session.get(Number, 1)).status == NumberStatus.AVAILABLE
            assert (await session.get(Number, 2)).status == NumberStatus.AVAILABLE
            assert (await session.get(Number, 3)).status == NumberStatus.LOCKED
            assert (await session.get(Number, 4)).status == NumberStatus.INACTIVE

            # Empty transient response must not deactivate anything.
            await number_repo.upsert_synced_numbers(session, [], panel_id=2)
            await session.commit()
            assert (await session.get(Number, 2)).status == NumberStatus.AVAILABLE


@pytest.mark.asyncio
async def test_deleting_panel_deactivates_stock_and_blocks_locked(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _panel(1, "Deletable"),
            _number(1, "d1", panel_id=1),
        )
        async with factory() as session:
            assert await panel_repo.delete(session, 1) is True
            detached = await session.get(Number, 1)
            assert detached.panel_id is None
            assert detached.status == NumberStatus.INACTIVE

        await seed_rows(
            factory,
            _panel(2, "HasLocked"),
            _number(
                2,
                "l1",
                panel_id=2,
                status=NumberStatus.LOCKED,
                user_id=555,
            ),
        )
        async with factory() as session:
            with pytest.raises(ValueError, match="locked user allocation"):
                await panel_repo.delete(session, 2)
            assert await panel_repo.get(session, 2) is not None
            assert (await session.get(Number, 2)).status == NumberStatus.LOCKED


@pytest.mark.asyncio
async def test_range_stock_groups_by_panel_and_filters() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _panel(1, "Lamix"),
            _panel(2, "Hadi"),
            Number(
                id=1,
                panel_id=1,
                msisdn="8801700000001",
                range_name="Shared Range",
                range_id="r1",
                status=NumberStatus.AVAILABLE,
            ),
            Number(
                id=2,
                panel_id=2,
                msisdn="8801700000002",
                range_name="Shared Range",
                range_id="r1",
                status=NumberStatus.AVAILABLE,
            ),
        )
        async with factory() as session:
            stocks = await number_repo.get_range_stock(session)
            assert {(s.panel_id, s.panel_name) for s in stocks} == {
                (1, "Lamix"),
                (2, "Hadi"),
            }
            only_hadi = await number_repo.get_range_stock(
                session, panel_id=2
            )
            assert len(only_hadi) == 1
            assert only_hadi[0].panel_name == "Hadi"
            assert only_hadi[0].available_count == 1


@pytest.mark.asyncio
async def test_panel_scoped_range_settings_and_delete_are_isolated(
    app_settings,
) -> None:
    from app.db.repositories import settings_repo
    from app.services import settings_service
    from app.services.range_assignment import (
        assign_range_service,
        delete_range_completely,
    )

    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _panel(1, "Lamix"),
            _panel(2, "Hadi"),
            _number(1, "shared", panel_id=1),
            _number(2, "shared", panel_id=2),
        )
        async with factory() as session:
            await assign_range_service(
                session,
                range_name="Range shared",
                service_name="Facebook",
                panel_id=1,
            )
            await assign_range_service(
                session,
                range_name="Range shared",
                service_name="Instagram",
                panel_id=2,
            )
            mapping = await settings_repo.get_all(session)
            assert '"panel:1:Range shared"' in mapping["range_service_map"]
            assert '"panel:2:Range shared"' in mapping["range_service_map"]
            assert (await session.get(Number, 1)).service_name == "Facebook"
            assert (await session.get(Number, 2)).service_name == "Instagram"

            await settings_service.update_setting(
                session,
                "range_display_labels",
                '{"panel:1:Range shared": "A", "panel:2:Range shared": "B"}',
            )
            await settings_service.update_setting(
                session,
                "range_otp_rates",
                '{"panel:1:Range shared": "1.50", "panel:2:Range shared": "2.25"}',
            )
            current = await settings_service.load_settings(session, app_settings)
            assert current.range_label("Range shared", 1) == "A"
            assert current.range_label("Range shared", 2) == "B"
            assert current.range_otp_rate("Range shared", 1) == Decimal("1.50")
            assert current.range_otp_rate("Range shared", 2) == Decimal("2.25")

            await delete_range_completely(
                session,
                range_id="shared",
                range_name="Range shared",
                panel_id=1,
            )
            assert await session.get(Number, 1) is None
            assert await session.get(Number, 2) is not None


@pytest.mark.asyncio
async def test_dashboard_panel_breakdown_matches_stock_and_otps() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _panel(1, "Lamix"),
            _panel(2, "Hadi", active=False),
            User(
                telegram_id=555,
                username="u",
                full_name="U",
                balance_bdt=Decimal("0"),
            ),
            _number(1, "r1", panel_id=1),
            _number(2, "r1", panel_id=1),
            _number(
                3,
                "r2",
                panel_id=2,
                status=NumberStatus.LOCKED,
                user_id=555,
            ),
            _number(4, "r4", panel_id=None),
            OTPLog(
                msisdn="8801711111111",
                cli="Facebook",
                content="a",
                api_time=NOW,
                api_status="cleared",
                panel_id=1,
                user_id=555,
            ),
            OTPLog(
                msisdn="8801722222222",
                cli="Facebook",
                content="b",
                api_time=NOW,
                api_status="cleared",
                panel_id=2,
                user_id=555,
            ),
            OTPLog(
                msisdn="8801733333333",
                cli="Facebook",
                content="c",
                api_time=NOW,
                api_status="cleared",
                panel_id=None,
                user_id=555,
            ),
        )
        async with factory() as session:
            stats = await stats_repo.get_dashboard_stats(session, now=NOW)
            assert stats.available_numbers == 3
            assert stats.locked_numbers == 1
            assert stats.all_time_otps == 3
            assert stats.today_otps == 3
            by_name = {item.name: item for item in stats.panel_breakdown}
            assert by_name["Lamix"].available == 2
            assert by_name["Lamix"].today_otps == 1
            assert by_name["Hadi"].allocated == 1
            assert by_name["Hadi"].is_active is False
            assert by_name["Manual/Legacy"].available == 1
            text = build_dashboard_text(stats)
            assert "Panel Breakdown" in text
            assert "Lamix" in text and "Hadi" in text


@pytest.mark.asyncio
async def test_multi_panel_worker_routes_otps_from_all_panels(
    app_settings, monkeypatch
) -> None:
    from app.services import panel_worker as worker_module

    delivered: list[tuple] = []
    async with sqlite_factory() as factory:
        await seed_rows(factory, _panel(1, "A"), _panel(2, "B"))

        async def fake_poll(session, on_otp, **kwargs):
            for panel_id, phone in ((1, "8801711111111"), (2, "8801722222222")):
                panel = SimpleNamespace(id=panel_id, name=f"Panel {panel_id}")
                otp = SimpleNamespace(
                    phone_number=phone,
                    sender="Facebook",
                    sms_text="Your code is 123456",
                    otp_code="123456",
                    received_at=NOW,
                    external_id=str(panel_id),
                )
                await on_otp(panel, otp)
            return {1: "c1", 2: "c2"}

        class FakeOtpPoller:
            async def _handle_record(self, record, current, panel_id=None):
                delivered.append(
                    (record["number"], record["content"], panel_id)
                )

        monkeypatch.setattr(worker_module, "poll_all_active_panels", fake_poll)
        worker = MultiPanelWorker(
            session_factory=factory,
            bot=object(),
            app_settings=app_settings,
            otp_poller=FakeOtpPoller(),
            otp_interval_seconds=4,
            sync_interval_seconds=900,
        )
        assert await worker.poll_once() is True
    assert delivered == [
        ("8801711111111", "Your code is 123456", 1),
        ("8801722222222", "Your code is 123456", 2),
    ]
