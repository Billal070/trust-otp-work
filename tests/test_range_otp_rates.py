"""Per-range BDT OTP rates: Decimal math, zero fallback, live rate, UI."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.admin_bot.constants import (
    CB_RANGE_RATE_PREFIX,
    CB_RANGE_RATE_RESET_PREFIX,
)
from app.admin_bot.handlers import numbers_sync as numbers_handler
from app.admin_bot.states import NumberUploadStates
from app.db.models import Number, NumberStatus, OTPLog, User
from app.db.repositories import otp_repo, settings_repo, user_repo
from app.db.repositories.number_repo import RangeOption
from app.emojis import PREMIUM_EMOJI_MAP
from app.services import settings_service
from app.services.settings_service import get_effective_range_rate
from app.user_bot.keyboards.inline import ranges_keyboard
from app.user_bot.views import build_numbers_text
from tests.admin_helpers import seed_rows, seed_settings, sqlite_factory
from tests.helpers import FakeState, make_callback, make_editable_message, make_message

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _user(telegram_id: int = 555, balance: str = "5.00") -> User:
    return User(
        telegram_id=telegram_id,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal(balance),
    )


def _number(msisdn: str = "393123455318") -> Number:
    return Number(
        id=1,
        msisdn=msisdn,
        range_name="Italy v1",
        range_id="it1",
        status=NumberStatus.LOCKED,
        locked_by_user_id=555,
    )


def test_effective_rate_quantizes_and_strictly_defaults_to_zero() -> None:
    assert get_effective_range_rate({"otp_rate_bdt": "0.30"}) == Decimal("0.30")
    assert get_effective_range_rate({"otp_rate_bdt": "1.5"}) == Decimal("1.50")
    assert get_effective_range_rate({"otp_rate_bdt": "3"}) == Decimal("3.00")
    assert get_effective_range_rate({"otp_rate_bdt": None}) == Decimal("0.00")
    assert get_effective_range_rate({"otp_rate_bdt": "0.00"}) == Decimal("0.00")
    assert get_effective_range_rate({"otp_rate_bdt": "-1"}) == Decimal("0.00")
    assert get_effective_range_rate({"otp_rate_bdt": "abc"}) == Decimal("0.00")
    assert get_effective_range_rate(None) == Decimal("0.00")


@pytest.mark.asyncio
async def test_decimal_credit_is_exact_without_float_drift() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(balance="0.00"))
        async with factory() as session:
            for _ in range(3):
                user = await user_repo.credit_otp_reward(
                    session, 555, reward_bdt=Decimal("0.30")
                )
                assert user is not None
            final = await session.get(User, 555)
            assert final.balance_bdt == Decimal("0.90")
            assert final.total_earned_bdt == Decimal("0.90")
            assert final.total_otps == 3


@pytest.mark.asyncio
async def test_zero_rate_logs_otp_without_crediting_balance() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(balance="5.00"), _number())
        async with factory() as session:
            result = await otp_repo.process_otp(
                session,
                msisdn="+393123455318",
                cli="Facebook",
                content="123456 is your code",
                otp_code="123456",
                range_name="Italy v1",
                api_time=NOW,
                api_status="cleared",
                reward_bdt=Decimal("0.00"),
                credit_on_pending=True,
            )
            assert result.is_new is True
            assert result.credited_now is False
            assert result.user_id == 555
            assert result.reward_bdt == Decimal("0.0000")

        async with factory() as session:
            user = await session.get(User, 555)
            assert user.balance_bdt == Decimal("5.0000")
            assert user.total_otps == 0
            log = (await session.scalars(select(OTPLog))).one()
            assert log.reward_bdt == Decimal("0.0000")
            assert log.earned_bdt == Decimal("0.0000")
            assert log.credited_at is not None


@pytest.mark.asyncio
async def test_live_range_rate_applies_to_existing_number_and_keeps_ledger(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(balance="0.00"), _number())
        await seed_settings(
            factory, {"range_otp_rates": '{"Italy v1": "1.50"}'}
        )
        async with factory() as session:
            settings = await settings_service.load_settings(session, app_settings)
            assert settings.range_otp_rate("Italy v1") == Decimal("1.50")
            first = await otp_repo.process_otp(
                session,
                msisdn="393123455318",
                cli="Facebook",
                content="111111 is your code",
                otp_code="111111",
                range_name="Italy v1",
                api_time=NOW,
                api_status="cleared",
                reward_bdt=settings.range_otp_rate("Italy v1"),
                credit_on_pending=True,
            )
            assert first.credited_now is True

            await settings_service.update_setting(
                session, "range_otp_rates", '{"Italy v1": "0.30"}'
            )
            settings = await settings_service.load_settings(session, app_settings)
            assert settings.range_otp_rate("Italy v1") == Decimal("0.30")
            second = await otp_repo.process_otp(
                session,
                msisdn="393123455318",
                cli="Facebook",
                content="222222 is your code",
                otp_code="222222",
                range_name="Italy v1",
                api_time=NOW + timedelta(minutes=1),
                api_status="cleared",
                reward_bdt=settings.range_otp_rate("Italy v1"),
                credit_on_pending=True,
            )
            assert second.credited_now is True

        async with factory() as session:
            user = await session.get(User, 555)
            assert user.balance_bdt == Decimal("1.8000")
            logs = (
                await session.scalars(select(OTPLog).order_by(OTPLog.id))
            ).all()
            assert [log.reward_bdt for log in logs] == [
                Decimal("1.5000"),
                Decimal("0.3000"),
            ]
            # Historical ledger is immutable after the rate change.
            assert logs[0].reward_bdt == Decimal("1.5000")


def test_range_buttons_show_two_decimal_rates_with_premium_flags() -> None:
    markup = ranges_keyboard(
        1,
        [
            RangeOption(
                key="it1",
                range_name="Italy v1",
                range_id="it1",
                available_count=5,
            ),
            RangeOption(
                key="my4",
                range_name="Malaysia v4",
                range_id="my4",
                available_count=8,
            ),
        ],
        {"Italy v1": "🇮🇹 Italy v1", "Malaysia v4": "🇲🇾 Malaysia v4"},
        {"Italy v1": Decimal("1.50"), "Malaysia v4": Decimal("0.30")},
    )
    buttons = [
        button for row in markup.inline_keyboard[:-1] for button in row
    ]
    assert [button.text for button in buttons] == [
        "Italy v1 • 1.50৳",
        "Malaysia v4 • 0.30৳",
    ]
    assert [button.icon_custom_emoji_id for button in buttons] == [
        PREMIUM_EMOJI_MAP["🇮🇹"],
        PREMIUM_EMOJI_MAP["🇲🇾"],
    ]
    assert all(button.style == "primary" for button in buttons)


def test_parse_range_rate_accepts_two_decimals_and_rejects_invalid() -> None:
    for raw, expected in [
        ("0.3", Decimal("0.30")),
        ("0.30", Decimal("0.30")),
        ("1.50", Decimal("1.50")),
        ("3", Decimal("3.00")),
        ("0", Decimal("0.00")),
    ]:
        assert numbers_handler.parse_range_rate(raw) == expected
    for raw in ["-1", "abc", "1.234", "", "NaN", "Infinity"]:
        assert numbers_handler.parse_range_rate(raw) is None


def test_allocation_card_uses_range_override_then_global(bot_settings) -> None:
    settings = replace(
        bot_settings,
        otp_reward_bdt=Decimal("1.50"),
        range_otp_rates={"Italy v1": Decimal("2.25")},
    )
    italy = [
        SimpleNamespace(msisdn="393471234567", range_name="Italy v1")
    ]
    text = build_numbers_text(
        italy,
        "Facebook",
        settings,
        display_label="🇮🇹 Italy v1",
        rate_bdt=settings.range_otp_rate("Italy v1"),
    )
    assert "৳2.25" in text
    assert "৳1.50" not in text

    other = [
        SimpleNamespace(msisdn="255778455182", range_name="Tanzania v1")
    ]
    text = build_numbers_text(
        other,
        "Facebook",
        settings,
        display_label="🇹🇿 Tanzania v1",
        rate_bdt=settings.range_otp_rate("Tanzania v1"),
    )
    assert "৳1.50" in text


@pytest.mark.asyncio
async def test_admin_set_and_reset_range_rate_fsm(app_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            Number(
                id=1,
                msisdn="393123455318",
                range_name="Italy v1",
                range_id="it1",
                status=NumberStatus.AVAILABLE,
            ),
        )
        await seed_settings(factory, {"range_otp_rates": "{}"})
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, _ = make_callback(
                f"{CB_RANGE_RATE_PREFIX}it1", user_id=111, message=msg
            )
            state = FakeState()
            await numbers_handler.cb_range_rate(
                cb, state=state, session=session
            )
            assert state.state == NumberUploadStates.waiting_rate
            assert "Set BDT Rate" in edits[-1]["text"]

            bad, bad_sent = make_message("abc", user_id=111)
            await numbers_handler.range_rate_input(
                bad, state=state, session=session
            )
            assert state.state == NumberUploadStates.waiting_rate
            assert "Invalid rate" in bad_sent[-1]["text"]

            good, good_sent = make_message("0.3", user_id=111)
            await numbers_handler.range_rate_input(
                good, state=state, session=session
            )
            assert state.state is None
            rates = json.loads(
                (await settings_repo.get_all(session))["range_otp_rates"]
            )
            assert rates == {"Italy v1": "0.30"}
            assert "0.30৳" in good_sent[-1]["text"]

            reset_msg, _ = make_editable_message(chat_id=111)
            reset_cb, _ = make_callback(
                f"{CB_RANGE_RATE_RESET_PREFIX}it1",
                user_id=111,
                message=reset_msg,
            )
            await numbers_handler.cb_range_rate_reset(
                reset_cb, state=FakeState(), session=session
            )
            rates = json.loads(
                (await settings_repo.get_all(session))["range_otp_rates"]
            )
            assert rates == {}
