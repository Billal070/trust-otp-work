"""Aggregated read-only statistics for the admin panel dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Number,
    NumberStatus,
    OTPLog,
    User,
    WithdrawRequest,
    WithdrawStatus,
)
from app.utils import to_decimal


@dataclass(frozen=True, slots=True)
class DashboardStats:
    total_users: int
    banned_users: int
    available_numbers: int
    locked_numbers: int
    inactive_numbers: int
    today_otps: int
    all_time_otps: int
    total_credited_bdt: Decimal
    pending_withdraw_count: int
    pending_withdraw_total_bdt: Decimal


def _utc_day_start(now: datetime | None = None) -> datetime:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    return current.replace(hour=0, minute=0, second=0, microsecond=0)


async def get_dashboard_stats(
    session: AsyncSession, *, now: datetime | None = None
) -> DashboardStats:
    user_counts = (
        await session.execute(
            select(
                func.count(User.telegram_id).label("total_users"),
                func.sum(case((User.is_banned.is_(True), 1), else_=0)).label(
                    "banned_users"
                ),
            )
        )
    ).one()

    number_counts = (
        await session.execute(
            select(
                func.sum(
                    case((Number.status == NumberStatus.AVAILABLE, 1), else_=0)
                ).label("available"),
                func.sum(
                    case((Number.status == NumberStatus.LOCKED, 1), else_=0)
                ).label("locked"),
                func.sum(
                    case((Number.status == NumberStatus.INACTIVE, 1), else_=0)
                ).label("inactive"),
            )
        )
    ).one()

    day_start = _utc_day_start(now)
    otp_counts = (
        await session.execute(
            select(
                func.count(OTPLog.id).label("all_time"),
                func.sum(
                    case((OTPLog.api_time >= day_start, 1), else_=0)
                ).label("today"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                OTPLog.credited_at.is_not(None),
                                OTPLog.reward_bdt,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("credited"),
            )
        )
    ).one()

    pending = (
        await session.execute(
            select(
                func.count(WithdrawRequest.id).label("count"),
                func.coalesce(func.sum(WithdrawRequest.amount_bdt), 0).label("total"),
            ).where(WithdrawRequest.status == WithdrawStatus.PENDING)
        )
    ).one()

    return DashboardStats(
        total_users=int(user_counts.total_users or 0),
        banned_users=int(user_counts.banned_users or 0),
        available_numbers=int(number_counts.available or 0),
        locked_numbers=int(number_counts.locked or 0),
        inactive_numbers=int(number_counts.inactive or 0),
        today_otps=int(otp_counts.today or 0),
        all_time_otps=int(otp_counts.all_time or 0),
        total_credited_bdt=to_decimal(otp_counts.credited),
        pending_withdraw_count=int(pending.count or 0),
        pending_withdraw_total_bdt=to_decimal(pending.total),
    )
