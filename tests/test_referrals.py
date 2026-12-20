"""Referral linking, 10-OTP verification bonus, commission and dashboard."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.admin_bot.actions import apply_withdraw_decision
from app.db.models import (
    OTPLog,
    ReferralEarning,
    User,
    WithdrawRequest,
    WithdrawStatus,
)
from app.services.otp_formatting import set_user_bot_username
from app.services.referrals import (
    EVENT_VERIFY_BONUS,
    maybe_pay_verify_bonus,
)
from app.user_bot.handlers import menu as menu_handler
from app.user_bot.handlers import referrals as referrals_handler
from tests.admin_helpers import seed_rows, sqlite_factory
from tests.helpers import (
    FakeBot,
    FakeState,
    make_callback,
    make_editable_message,
    make_message,
)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _user(
    telegram_id: int,
    name: str,
    *,
    username: str | None = None,
    balance: str = "0.00",
    referred_by_id: int | None = None,
    verified: bool = False,
    bonus_paid: bool = False,
) -> User:
    return User(
        telegram_id=telegram_id,
        full_name=name,
        username=username,
        balance_bdt=Decimal(balance),
        referred_by_id=referred_by_id,
        referral_verified_at=NOW if verified else None,
        referral_bonus_paid=bonus_paid,
    )


def _otp(user_id: int, index: int) -> OTPLog:
    return OTPLog(
        msisdn=f"8801700{user_id}{index:04d}",
        cli="Facebook",
        content=f"code {index}",
        otp_code=str(100000 + index),
        range_name="BD Robi",
        api_time=NOW + timedelta(minutes=index),
        api_status="cleared",
        user_id=user_id,
        reward_bdt=Decimal("2.00"),
        credited_at=NOW + timedelta(minutes=index),
    )


@pytest.mark.asyncio
async def test_start_referral_links_new_user_and_sends_first_message(
    bot_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(111, "Alice Smith", username="alice"),
            _user(222, "Bob New"),
        )
        async with factory() as session:
            new_user = await session.get(User, 222)
            message, sent = make_message("/start ref_111", user_id=222)
            await menu_handler.cmd_start(
                message,
                FakeState(),
                session,
                new_user,
                bot_settings,
                is_new_user=True,
                command=SimpleNamespace(args="ref_111"),
            )
            await session.refresh(new_user)
            assert new_user.referred_by_id == 111
            assert len(sent) == 3  # referral notice + welcome + quick start
            assert "You were referred by" in sent[0]["text"]
            assert "<b>Alice Smith</b>" in sent[0]["text"]
            assert sent[0]["parse_mode"] == "HTML"


@pytest.mark.asyncio
async def test_referral_anti_abuse_existing_self_and_invalid(bot_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(111, "Alice"),
            _user(222, "Bob", referred_by_id=111),
            _user(333, "Carol"),
        )
        async with factory() as session:
            # Existing user: is_new_user=False blocks any (re)assignment.
            existing = await session.get(User, 222)
            message, sent = make_message("/start ref_333", user_id=222)
            await menu_handler.cmd_start(
                message,
                FakeState(),
                session,
                existing,
                bot_settings,
                is_new_user=False,
                command=SimpleNamespace(args="ref_333"),
            )
            await session.refresh(existing)
            assert existing.referred_by_id == 111
            assert all("referred by" not in item["text"] for item in sent)

            # Self-referral is ignored.
            self_user = await session.get(User, 333)
            message, sent = make_message("/start ref_333", user_id=333)
            await menu_handler.cmd_start(
                message,
                FakeState(),
                session,
                self_user,
                bot_settings,
                is_new_user=True,
                command=SimpleNamespace(args="ref_333"),
            )
            await session.refresh(self_user)
            assert self_user.referred_by_id is None
            assert all("referred by" not in item["text"] for item in sent)

            # Unknown referrer is ignored safely.
            message, sent = make_message("/start ref_999", user_id=333)
            await menu_handler.cmd_start(
                message,
                FakeState(),
                session,
                self_user,
                bot_settings,
                is_new_user=True,
                command=SimpleNamespace(args="ref_999"),
            )
            await session.refresh(self_user)
            assert self_user.referred_by_id is None
            assert all("referred by" not in item["text"] for item in sent)


@pytest.mark.asyncio
async def test_ten_otps_pay_bonus_once_and_notify() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(111, "Alice", balance="0.00"),
            _user(222, "Bob", referred_by_id=111),
        )
        async with factory() as session:
            for index in range(9):
                session.add(_otp(222, index))
            await session.commit()
            assert await maybe_pay_verify_bonus(session, 222) is None
            referrer = await session.get(User, 111)
            referred = await session.get(User, 222)
            assert referrer.balance_bdt == Decimal("0.0000")
            assert referred.referral_bonus_paid is False

            session.add(_otp(222, 9))
            await session.commit()
            result = await maybe_pay_verify_bonus(session, 222)
            assert result is not None
            assert result.amount_bdt == Decimal("2.00")
            assert result.new_balance == Decimal("2.0000")
            referrer = await session.get(User, 111)
            referred = await session.get(User, 222)
            assert referrer.balance_bdt == Decimal("2.0000")
            assert referred.referral_bonus_paid is True
            assert referred.referral_verified_at is not None

            # 11th OTP / second call: no duplicate bonus.
            session.add(_otp(222, 10))
            await session.commit()
            assert await maybe_pay_verify_bonus(session, 222) is None
            referrer = await session.get(User, 111)
            assert referrer.balance_bdt == Decimal("2.0000")
            earnings = (
                await session.scalars(
                    select(ReferralEarning).where(
                        ReferralEarning.event_type == EVENT_VERIFY_BONUS
                    )
                )
            ).all()
            assert len(earnings) == 1


@pytest.mark.asyncio
async def test_withdraw_commission_only_on_approval_and_once() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(111, "Alice", balance="0.00"),
            _user(222, "Bob", referred_by_id=111, balance="500.00"),
            WithdrawRequest(
                id=1,
                user_id=222,
                method="bKash",
                account_info="01712345678",
                amount_bdt=Decimal("100.00"),
                status=WithdrawStatus.PENDING,
                created_at=NOW,
            ),
            WithdrawRequest(
                id=2,
                user_id=222,
                method="bKash",
                account_info="01712345678",
                amount_bdt=Decimal("50.00"),
                status=WithdrawStatus.PENDING,
                created_at=NOW,
            ),
            WithdrawRequest(
                id=3,
                user_id=222,
                method="bKash",
                account_info="01712345678",
                amount_bdt=Decimal("35.00"),
                status=WithdrawStatus.PENDING,
                created_at=NOW,
            ),
        )
        async with factory() as session:
            user_bot = FakeBot()
            # Rejection never pays commission.
            rejected = await apply_withdraw_decision(
                session, request_id=2, approve=False, notify_bot=user_bot
            )
            assert rejected.outcome == "rejected"
            assert (await session.get(User, 111)).balance_bdt == Decimal("0.0000")

            approved = await apply_withdraw_decision(
                session, request_id=1, approve=True, notify_bot=user_bot
            )
            assert approved.outcome == "approved"
            referrer = await session.get(User, 111)
            assert referrer.balance_bdt == Decimal("5.0000")
            # Withdrawing user's amount is untouched by the commission.
            assert (await session.get(WithdrawRequest, 1)).amount_bdt == Decimal(
                "100.0000"
            )
            assert any(
                item["chat_id"] == 111 and "5% commission" in item["text"]
                for item in user_bot.sent
            )

            # Duplicate approval: already processed, no extra commission.
            duplicate = await apply_withdraw_decision(
                session, request_id=1, approve=True, notify_bot=user_bot
            )
            assert duplicate.outcome == "already_processed"
            assert (await session.get(User, 111)).balance_bdt == Decimal("5.0000")

            second = await apply_withdraw_decision(
                session, request_id=3, approve=True, notify_bot=user_bot
            )
            assert second.outcome == "approved"
            assert (await session.get(User, 111)).balance_bdt == Decimal("6.7500")
            commissions = (
                await session.scalars(
                    select(ReferralEarning).where(
                        ReferralEarning.event_type == "withdraw_commission"
                    )
                )
            ).all()
            assert {row.withdraw_request_id for row in commissions} == {1, 3}


@pytest.mark.asyncio
async def test_referral_dashboard_shows_live_stats_and_styled_buttons() -> None:
    set_user_bot_username("TrustTestBot")
    try:
        async with sqlite_factory() as factory:
            await seed_rows(
                factory,
                _user(111, "Alice", username="alice"),
                _user(222, "Bob", referred_by_id=111, verified=True),
                _user(333, "Carol", referred_by_id=111),
                ReferralEarning(
                    referrer_id=111,
                    referred_user_id=222,
                    event_type="verify_bonus",
                    amount_bdt=Decimal("2.00"),
                    created_at=NOW,
                ),
                ReferralEarning(
                    referrer_id=111,
                    referred_user_id=222,
                    event_type="withdraw_commission",
                    amount_bdt=Decimal("5.00"),
                    withdraw_request_id=1,
                    created_at=NOW,
                ),
            )
            async with factory() as session:
                user = await session.get(User, 111)
                msg, edits = make_editable_message(chat_id=111)
                callback, answered = make_callback(
                    "ref:dashboard", user_id=111, message=msg
                )
                await referrals_handler.cb_refer(
                    callback, state=FakeState(), session=session, user=user
                )
                text = edits[-1]["text"]
                assert "https://t.me/TrustTestBot?start=ref_111" in text
                assert "Total Referred Users:</b> 2" in text
                assert "Verified Referrals (10+ OTPs):</b> 1" in text
                assert "Total Referral Earnings:</b> 7.00৳" in text
                assert "+2.00৳" in text
                assert "5%" in text

                keyboard = edits[-1]["reply_markup"]
                buttons = [button for row in keyboard.inline_keyboard for button in row]
                assert all(button.style is not None for button in buttons)
                copy_btn = buttons[0]
                assert copy_btn.copy_text.text == (
                    "https://t.me/TrustTestBot?start=ref_111"
                )
                assert copy_btn.style == "success"
                assert copy_btn.icon_custom_emoji_id == "5859270552153231910"
                share = buttons[1]
                assert share.url.startswith("https://t.me/share/url?url=")
                assert "TrustTestBot" in share.url
                assert share.style == "primary"
                assert buttons[-1].style == "danger"
                assert answered[-1]["show_alert"] is False
    finally:
        set_user_bot_username(None)
