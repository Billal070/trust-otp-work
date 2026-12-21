"""Daily/weekly OTP milestone bonuses (Asia/Dhaka windows)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.bd_time import to_bd_time
from app.db.models import BonusClaim, OTPLog, User
from app.db.transaction import atomic
from app.services.settings_service import BotSettings
from app.utils import quantize_money

DAILY = "daily"
WEEKLY = "weekly"


@dataclass(frozen=True, slots=True)
class BonusWindow:
    start_utc: datetime
    end_utc: datetime
    period_key: str


@dataclass(frozen=True, slots=True)
class BonusState:
    bonus_type: str
    enabled: bool
    target: int
    reward_bdt: Decimal
    otp_count: int
    claimed: bool
    period_key: str
    remaining: int
    progress_pct: int
    progress_bar: str


@dataclass(frozen=True, slots=True)
class BonusStatus:
    daily: BonusState
    weekly: BonusState

    @property
    def any_enabled(self) -> bool:
        return self.daily.enabled or self.weekly.enabled


@dataclass(frozen=True, slots=True)
class ClaimResult:
    status: str
    bonus_type: str
    reward_bdt: Decimal = Decimal("0.00")
    new_balance: Decimal | None = None
    otp_count: int = 0
    target: int = 0
    remaining: int = 0


def _bd_midnight(now: datetime | None = None) -> datetime:
    bd_now = to_bd_time(now or datetime.now(timezone.utc))
    return bd_now.replace(hour=0, minute=0, second=0, microsecond=0)


def daily_window(now: datetime | None = None) -> BonusWindow:
    start_bd = _bd_midnight(now)
    end_bd = start_bd + timedelta(days=1)
    return BonusWindow(
        start_utc=start_bd.astimezone(timezone.utc),
        end_utc=end_bd.astimezone(timezone.utc),
        period_key=start_bd.strftime("%Y-%m-%d"),
    )


def weekly_window(now: datetime | None = None) -> BonusWindow:
    bd_midnight = _bd_midnight(now)
    start_bd = bd_midnight - timedelta(days=bd_midnight.weekday())
    end_bd = start_bd + timedelta(days=7)
    return BonusWindow(
        start_utc=start_bd.astimezone(timezone.utc),
        end_utc=end_bd.astimezone(timezone.utc),
        period_key=start_bd.strftime("%Y-%m-%d"),
    )


def daily_weekly_keys(now: datetime | None = None) -> dict[str, str]:
    return {
        DAILY: daily_window(now).period_key,
        WEEKLY: weekly_window(now).period_key,
    }


def progress_bar(count: int, target: int) -> tuple[str, int]:
    target = max(1, int(target))
    pct = 100 if count >= target else max(0, min(100, int(count * 100 / target)))
    filled = 10 if pct >= 100 else max(0, min(9, int(pct / 10)))
    return f"{'▓' * filled}{'░' * (10 - filled)}", pct


async def count_window_otps(
    session: AsyncSession, user_id: int, window: BonusWindow
) -> int:
    return int(
        await session.scalar(
            select(func.count(OTPLog.id)).where(
                OTPLog.user_id == user_id,
                OTPLog.credited_at.is_not(None),
                OTPLog.credited_at >= window.start_utc,
                OTPLog.credited_at < window.end_utc,
            )
        )
        or 0
    )


async def _claimed(
    session: AsyncSession, user_id: int, bonus_type: str, period_key: str
) -> bool:
    return (
        await session.scalar(
            select(BonusClaim.id).where(
                BonusClaim.user_id == user_id,
                BonusClaim.bonus_type == bonus_type,
                BonusClaim.period_key == period_key,
            )
        )
    ) is not None


async def _state(
    session: AsyncSession,
    user_id: int,
    settings: BotSettings,
    bonus_type: str,
    now: datetime | None,
) -> BonusState:
    if bonus_type == DAILY:
        window = daily_window(now)
        enabled = settings.daily_bonus_enabled
        target = settings.daily_bonus_target
        reward = settings.daily_bonus_reward_bdt
    else:
        window = weekly_window(now)
        enabled = settings.weekly_bonus_enabled
        target = settings.weekly_bonus_target
        reward = settings.weekly_bonus_reward_bdt
    count = await count_window_otps(session, user_id, window)
    claimed = await _claimed(session, user_id, bonus_type, window.period_key)
    bar, pct = progress_bar(count, target)
    return BonusState(
        bonus_type=bonus_type,
        enabled=enabled,
        target=target,
        reward_bdt=reward,
        otp_count=count,
        claimed=claimed,
        period_key=window.period_key,
        remaining=max(0, target - count),
        progress_pct=pct,
        progress_bar=bar,
    )


async def get_bonus_status(
    session: AsyncSession,
    user_id: int,
    settings: BotSettings,
    now: datetime | None = None,
) -> BonusStatus:
    return BonusStatus(
        daily=await _state(session, user_id, settings, DAILY, now),
        weekly=await _state(session, user_id, settings, WEEKLY, now),
    )


async def claim_bonus(
    session: AsyncSession,
    user_id: int,
    bonus_type: str,
    settings: BotSettings,
    now: datetime | None = None,
) -> ClaimResult:
    if bonus_type == DAILY:
        enabled = settings.daily_bonus_enabled
        target = settings.daily_bonus_target
        reward = settings.daily_bonus_reward_bdt
        window = daily_window(now)
    elif bonus_type == WEEKLY:
        enabled = settings.weekly_bonus_enabled
        target = settings.weekly_bonus_target
        reward = settings.weekly_bonus_reward_bdt
        window = weekly_window(now)
    else:
        return ClaimResult(status="invalid", bonus_type=bonus_type)

    if not enabled:
        return ClaimResult(status="disabled", bonus_type=bonus_type)
    try:
        async with atomic(session):
            user = (
                await session.scalars(
                    select(User)
                    .where(User.telegram_id == user_id)
                    .with_for_update()
                )
            ).one_or_none()
            if user is None:
                return ClaimResult(status="user_not_found", bonus_type=bonus_type)

            if await _claimed(session, user_id, bonus_type, window.period_key):
                return ClaimResult(
                    status="already_claimed",
                    bonus_type=bonus_type,
                    target=target,
                )

            count = await count_window_otps(session, user_id, window)
            if count < target:
                return ClaimResult(
                    status="ineligible",
                    bonus_type=bonus_type,
                    otp_count=count,
                    target=target,
                    remaining=target - count,
                )

            session.add(
                BonusClaim(
                    user_id=user_id,
                    bonus_type=bonus_type,
                    period_key=window.period_key,
                    otp_count_at_claim=count,
                    target_at_claim=target,
                    reward_bdt=reward,
                )
            )
            user.balance_bdt = quantize_money(user.balance_bdt + reward)
            await session.flush()
            return ClaimResult(
                status="claimed",
                bonus_type=bonus_type,
                reward_bdt=reward,
                new_balance=user.balance_bdt,
                otp_count=count,
                target=target,
            )
    except IntegrityError:
        # Concurrent double-tap: the unique constraint won the race.
        return ClaimResult(status="already_claimed", bonus_type=bonus_type)
