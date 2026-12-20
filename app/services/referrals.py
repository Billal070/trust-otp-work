"""Referral constants, bonus/commission crediting and notifications."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    OTPLog,
    ReferralEarning,
    User,
    WithdrawRequest,
    utcnow,
)
from app.db.transaction import atomic
from app.utils import esc, quantize_money

REFERRAL_VERIFY_OTP_COUNT = 10
REFERRAL_VERIFY_BONUS_BDT = Decimal("2.00")
REFERRAL_WITHDRAW_COMMISSION_RATE = Decimal("0.05")

EVENT_VERIFY_BONUS = "verify_bonus"
EVENT_WITHDRAW_COMMISSION = "withdraw_commission"


@dataclass(frozen=True, slots=True)
class ReferralDashboard:
    total_referred: int
    verified_referrals: int
    total_earnings_bdt: Decimal


@dataclass(frozen=True, slots=True)
class VerifyBonusResult:
    referrer: User
    referred_user: User
    amount_bdt: Decimal
    new_balance: Decimal


@dataclass(frozen=True, slots=True)
class WithdrawCommissionResult:
    referrer: User
    referred_user: User
    withdraw: WithdrawRequest
    commission_bdt: Decimal
    new_balance: Decimal


def referral_display_name(user: User | None) -> str:
    if user is None:
        return "User"
    if user.full_name and user.full_name.strip():
        return user.full_name.strip()
    if user.username:
        return f"@{user.username.lstrip('@')}"
    return f"User {user.telegram_id}"


def build_invite_link(bot_username: str | None, telegram_id: int) -> str:
    username = (bot_username or "").strip().lstrip("@")
    if not username:
        return ""
    return f"https://t.me/{username}?start=ref_{telegram_id}"


async def get_referral_dashboard(
    session: AsyncSession, referrer_id: int
) -> ReferralDashboard:
    total = int(
        await session.scalar(
            select(func.count(User.telegram_id)).where(
                User.referred_by_id == referrer_id
            )
        )
        or 0
    )
    verified = int(
        await session.scalar(
            select(func.count(User.telegram_id)).where(
                User.referred_by_id == referrer_id,
                User.referral_verified_at.is_not(None),
            )
        )
        or 0
    )
    earnings = await session.scalar(
        select(func.coalesce(func.sum(ReferralEarning.amount_bdt), 0)).where(
            ReferralEarning.referrer_id == referrer_id
        )
    )
    return ReferralDashboard(
        total_referred=total,
        verified_referrals=verified,
        total_earnings_bdt=Decimal(str(earnings or 0)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        ),
    )


async def count_user_otps(session: AsyncSession, user_id: int) -> int:
    return int(
        await session.scalar(
            select(func.count(OTPLog.id)).where(OTPLog.user_id == user_id)
        )
        or 0
    )


async def maybe_pay_verify_bonus(
    session: AsyncSession, referred_user_id: int
) -> VerifyBonusResult | None:
    """Pay the one-time 10-OTP verification bonus (row-locked, idempotent)."""
    async with atomic(session):
        referred = (
            await session.scalars(
                select(User)
                .where(User.telegram_id == referred_user_id)
                .with_for_update()
            )
        ).one_or_none()
        if (
            referred is None
            or referred.referred_by_id is None
            or referred.referral_bonus_paid
        ):
            return None

        otp_count = await count_user_otps(session, referred_user_id)
        if otp_count < REFERRAL_VERIFY_OTP_COUNT:
            return None

        existing = await session.scalar(
            select(ReferralEarning.id).where(
                ReferralEarning.referred_user_id == referred_user_id,
                ReferralEarning.event_type == EVENT_VERIFY_BONUS,
            )
        )
        if existing is not None:
            referred.referral_bonus_paid = True
            return None

        referrer = (
            await session.scalars(
                select(User)
                .where(User.telegram_id == referred.referred_by_id)
                .with_for_update()
            )
        ).one_or_none()
        if referrer is None:
            referred.referral_bonus_paid = True
            referred.referral_verified_at = utcnow()
            return None

        now = utcnow()
        referred.referral_bonus_paid = True
        referred.referral_verified_at = now
        referrer.balance_bdt = quantize_money(
            referrer.balance_bdt + REFERRAL_VERIFY_BONUS_BDT
        )
        session.add(
            ReferralEarning(
                referrer_id=referrer.telegram_id,
                referred_user_id=referred_user_id,
                event_type=EVENT_VERIFY_BONUS,
                amount_bdt=REFERRAL_VERIFY_BONUS_BDT,
                created_at=now,
            )
        )
        await session.flush()
        return VerifyBonusResult(
            referrer=referrer,
            referred_user=referred,
            amount_bdt=REFERRAL_VERIFY_BONUS_BDT,
            new_balance=referrer.balance_bdt,
        )


async def credit_withdraw_commission(
    session: AsyncSession,
    *,
    withdraw: WithdrawRequest,
    withdrawing_user: User | None,
) -> WithdrawCommissionResult | None:
    """Credit 5% to the referrer inside the approval transaction.

    Must be called while ``withdraw`` is already locked and approved; it never
    opens its own transaction. The unique ``withdraw_request_id`` constraint
    guarantees one commission per approved withdrawal.
    """
    if withdrawing_user is None or withdrawing_user.referred_by_id is None:
        return None

    existing = await session.scalar(
        select(ReferralEarning.id).where(
            ReferralEarning.withdraw_request_id == withdraw.id
        )
    )
    if existing is not None:
        return None

    commission = (
        withdraw.amount_bdt * REFERRAL_WITHDRAW_COMMISSION_RATE
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if commission <= 0:
        return None

    referrer = (
        await session.scalars(
            select(User)
            .where(User.telegram_id == withdrawing_user.referred_by_id)
            .with_for_update()
        )
    ).one_or_none()
    if referrer is None:
        return None

    referrer.balance_bdt = quantize_money(referrer.balance_bdt + commission)
    session.add(
        ReferralEarning(
            referrer_id=referrer.telegram_id,
            referred_user_id=withdrawing_user.telegram_id,
            event_type=EVENT_WITHDRAW_COMMISSION,
            amount_bdt=commission,
            withdraw_request_id=withdraw.id,
        )
    )
    await session.flush()
    return WithdrawCommissionResult(
        referrer=referrer,
        referred_user=withdrawing_user,
        withdraw=withdraw,
        commission_bdt=commission,
        new_balance=referrer.balance_bdt,
    )


def build_verify_bonus_notification(
    result: VerifyBonusResult,
) -> str:
    referred = result.referred_user
    handle = f"@{esc(referred.username)}" if referred.username else "—"
    return (
        "⭐ <b>Referral Verified!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>Referred user:</b> {esc(referral_display_name(referred))}\n"
        f"🔗 <b>Username:</b> {handle}\n"
        f"🆔 <b>User ID:</b> <code>{referred.telegram_id}</code>\n"
        "📌 <b>Status:</b> Verified (10 OTPs completed)\n"
        f"💰 <b>Bonus credited:</b> +{result.amount_bdt:.2f}৳\n"
        f"👛 <b>Updated balance:</b> {result.new_balance:.2f}৳"
    )


def build_withdraw_commission_notification(
    result: WithdrawCommissionResult,
) -> str:
    referred = result.referred_user
    handle = f"@{esc(referred.username)}" if referred.username else "—"
    return (
        "⭐ <b>Referral Commission!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>Referred user:</b> {esc(referral_display_name(referred))}\n"
        f"🔗 <b>Username:</b> {handle}\n"
        f"🆔 <b>User ID:</b> <code>{referred.telegram_id}</code>\n"
        f"✅ <b>Approved withdrawal:</b> {result.withdraw.amount_bdt:.2f}৳\n"
        f"💎 <b>5% commission:</b> +{result.commission_bdt:.2f}৳\n"
        f"👛 <b>Updated balance:</b> {result.new_balance:.2f}৳"
    )
