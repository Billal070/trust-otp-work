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
    Panel,
    User,
    WithdrawRequest,
    WithdrawStatus,
)
from app.utils import to_decimal


@dataclass(frozen=True, slots=True)
class PanelBreakdown:
    panel_id: int | None
    name: str
    provider_type: str
    is_active: bool
    available: int
    allocated: int
    today_otps: int
    total_otps: int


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
    panel_breakdown: tuple[PanelBreakdown, ...] = ()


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

    stock_rows = (
        await session.execute(
            select(
                Panel.id,
                Panel.name,
                Panel.provider_type,
                Panel.is_active,
                func.sum(
                    case((Number.status == NumberStatus.AVAILABLE, 1), else_=0)
                ),
                func.sum(
                    case((Number.status == NumberStatus.LOCKED, 1), else_=0)
                ),
            )
            .outerjoin(Number, Number.panel_id == Panel.id)
            .group_by(Panel.id, Panel.name, Panel.provider_type, Panel.is_active)
            .order_by(Panel.id.asc())
        )
    ).all()
    manual_stock = (
        await session.execute(
            select(
                func.sum(
                    case((Number.status == NumberStatus.AVAILABLE, 1), else_=0)
                ),
                func.sum(
                    case((Number.status == NumberStatus.LOCKED, 1), else_=0)
                ),
            ).where(Number.panel_id.is_(None))
        )
    ).one()

    otp_rows = (
        await session.execute(
            select(
                OTPLog.panel_id,
                func.count(OTPLog.id),
                func.sum(case((OTPLog.api_time >= day_start, 1), else_=0)),
            ).group_by(OTPLog.panel_id)
        )
    ).all()
    otp_map = {
        row[0]: (int(row[2] or 0), int(row[1] or 0)) for row in otp_rows
    }

    breakdown = [
        PanelBreakdown(
            panel_id=row[0],
            name=row[1],
            provider_type=row[2],
            is_active=bool(row[3]),
            available=int(row[4] or 0),
            allocated=int(row[5] or 0),
            today_otps=otp_map.get(row[0], (0, 0))[0],
            total_otps=otp_map.get(row[0], (0, 0))[1],
        )
        for row in stock_rows
    ]
    manual_today, manual_total = otp_map.get(None, (0, 0))
    if (
        int(manual_stock[0] or 0)
        or int(manual_stock[1] or 0)
        or manual_total
    ):
        breakdown.append(
            PanelBreakdown(
                panel_id=None,
                name="Manual/Legacy",
                provider_type="manual",
                is_active=True,
                available=int(manual_stock[0] or 0),
                allocated=int(manual_stock[1] or 0),
                today_otps=manual_today,
                total_otps=manual_total,
            )
        )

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
        panel_breakdown=tuple(breakdown),
    )
