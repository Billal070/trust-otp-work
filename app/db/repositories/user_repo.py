"""User queries and atomic balance-related reads."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import OTPLog, User, WithdrawRequest, WithdrawStatus
from app.db.transaction import atomic
from app.utils import quantize_money, to_decimal

_DIGITS_RE = re.compile(r"^\d+$")


async def get_or_create(
    session: AsyncSession,
    *,
    telegram_id: int,
    username: str | None,
    full_name: str,
) -> User:
    """Return an existing user or register a new one atomically."""
    user = await session.get(User, telegram_id)
    if user is not None:
        return user

    stmt = (
        pg_insert(User)
        .values(
            telegram_id=telegram_id,
            username=username,
            full_name=full_name,
        )
        .on_conflict_do_nothing(index_elements=[User.telegram_id])
    )
    await session.execute(stmt)
    await session.commit()

    user = await session.get(User, telegram_id)
    if user is None:  # pragma: no cover - defensive; insert must have succeeded
        raise RuntimeError(f"Unable to register Telegram user {telegram_id}")
    return user


async def link_referrer(
    session: AsyncSession, *, user_id: int, referrer_id: int
) -> bool:
    """Attach a referrer once (never reassign an existing referral)."""
    async with atomic(session):
        result = await session.execute(
            update(User)
            .where(
                User.telegram_id == user_id,
                User.referred_by_id.is_(None),
            )
            .values(referred_by_id=referrer_id)
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount)


async def update_profile(
    session: AsyncSession,
    *,
    telegram_id: int,
    username: str | None,
    full_name: str,
) -> User | None:
    user = await session.get(User, telegram_id)
    if user is None:
        return None
    user.username = username
    user.full_name = full_name
    await session.commit()
    return user


async def get_leaderboard(session: AsyncSession, limit: int = 10) -> list[User]:
    stmt = (
        select(User)
        .order_by(
            User.total_otps.desc(),
            User.total_earned_bdt.desc(),
            User.telegram_id.asc(),
        )
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def get_user_rank(session: AsyncSession, telegram_id: int) -> int:
    """1-based rank using the same ordering as the leaderboard."""
    ranked = (
        select(
            User.telegram_id.label("telegram_id"),
            func.row_number()
            .over(
                order_by=(
                    User.total_otps.desc(),
                    User.total_earned_bdt.desc(),
                    User.telegram_id.asc(),
                )
            )
            .label("rank"),
        )
        .subquery()
    )
    rank = await session.scalar(
        select(ranked.c.rank).where(ranked.c.telegram_id == telegram_id)
    )
    return int(rank) if rank is not None else 0


@dataclass(frozen=True, slots=True)
class WeeklyTopUser:
    user_id: int
    full_name: str | None
    username: str | None
    otp_count: int


def format_leaderboard_name(
    full_name: str | None, username: str | None = None
) -> str:
    """First word of the name, else the username (no @), else ``User``."""
    name = " ".join((full_name or "").split())
    if name:
        return name.split(" ", 1)[0]
    handle = (username or "").strip().lstrip("@")
    return handle or "User"


async def get_weekly_top_otp_users(
    session: AsyncSession,
    *,
    days: int = 7,
    limit: int = 5,
    now: datetime | None = None,
) -> list[WeeklyTopUser]:
    """Top users by credited OTP count inside the rolling ``days`` window."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    cutoff = moment.astimezone(timezone.utc) - timedelta(days=max(1, int(days)))

    otp_count = func.count(OTPLog.id).label("otp_count")
    first_log = func.min(OTPLog.id).label("first_log")
    stmt = (
        select(
            User.telegram_id,
            User.full_name,
            User.username,
            otp_count,
            first_log,
        )
        .join(User, User.telegram_id == OTPLog.user_id)
        .where(
            OTPLog.user_id.is_not(None),
            OTPLog.credited_at.is_not(None),
            OTPLog.credited_at >= cutoff,
        )
        .group_by(User.telegram_id, User.full_name, User.username)
        .order_by(otp_count.desc(), first_log.asc())
        .limit(max(1, int(limit)))
    )
    rows = (await session.execute(stmt)).all()
    return [
        WeeklyTopUser(
            user_id=int(row.telegram_id),
            full_name=row.full_name,
            username=row.username,
            otp_count=int(row.otp_count),
        )
        for row in rows
    ]


async def get_daily_top_otp_users(
    session: AsyncSession,
    *,
    limit: int = 5,
    now: datetime | None = None,
) -> list[WeeklyTopUser]:
    """Top users by credited OTPs for the current BD day."""
    from app.services.bonus import daily_window

    window = daily_window(now)
    otp_count = func.count(OTPLog.id).label("otp_count")
    first_log = func.min(OTPLog.id).label("first_log")
    stmt = (
        select(
            User.telegram_id,
            User.full_name,
            User.username,
            otp_count,
            first_log,
        )
        .join(User, User.telegram_id == OTPLog.user_id)
        .where(
            OTPLog.user_id.is_not(None),
            OTPLog.credited_at.is_not(None),
            OTPLog.credited_at >= window.start_utc,
            OTPLog.credited_at < window.end_utc,
        )
        .group_by(User.telegram_id, User.full_name, User.username)
        .order_by(otp_count.desc(), first_log.asc())
        .limit(max(1, int(limit)))
    )
    rows = (await session.execute(stmt)).all()
    return [
        WeeklyTopUser(
            user_id=int(row.telegram_id),
            full_name=row.full_name,
            username=row.username,
            otp_count=int(row.otp_count),
        )
        for row in rows
    ]


async def get_total_withdrawn(session: AsyncSession, telegram_id: int) -> Decimal:
    """Sum of approved withdrawals (pending requests are shown separately)."""
    value = await session.scalar(
        select(func.coalesce(func.sum(WithdrawRequest.amount_bdt), 0)).where(
            WithdrawRequest.user_id == telegram_id,
            WithdrawRequest.status == WithdrawStatus.APPROVED,
        )
    )
    return to_decimal(value)


async def get_pending_withdrawn(session: AsyncSession, telegram_id: int) -> Decimal:
    value = await session.scalar(
        select(func.coalesce(func.sum(WithdrawRequest.amount_bdt), 0)).where(
            WithdrawRequest.user_id == telegram_id,
            WithdrawRequest.status == WithdrawStatus.PENDING,
        )
    )
    return to_decimal(value)


# ─────────────────────────────────────────────────────────────────────────────
# Admin panel helpers
# ─────────────────────────────────────────────────────────────────────────────
async def find_user(session: AsyncSession, query: str) -> User | None:
    """Find a user by numeric Telegram ID or ``@username``."""
    text = (query or "").strip()
    if not text:
        return None
    if text.startswith("@"):
        username = text[1:].strip()
        if not username:
            return None
        stmt = select(User).where(func.lower(User.username) == username.lower())
        return (await session.scalars(stmt)).first()
    if _DIGITS_RE.match(text):
        return await session.get(User, int(text))
    return None


@dataclass(frozen=True, slots=True)
class AdminUserRow:
    telegram_id: int
    full_name: str
    username: str | None
    is_banned: bool


async def get_users_overview(
    session: AsyncSession,
) -> tuple[int, int, int]:
    """(total, active, banned) using fast aggregates only."""
    row = (
        await session.execute(
            select(
                func.count(User.telegram_id),
                func.count(User.telegram_id).filter(User.is_banned.is_(False)),
                func.count(User.telegram_id).filter(User.is_banned.is_(True)),
            )
        )
    ).one()
    return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)


async def list_users_page(
    session: AsyncSession, *, offset: int = 0, limit: int = 10
) -> list[AdminUserRow]:
    rows = (
        await session.execute(
            select(
                User.telegram_id, User.full_name, User.username, User.is_banned
            )
            .order_by(User.telegram_id.desc())
            .offset(max(0, offset))
            .limit(max(1, limit))
        )
    ).all()
    return [
        AdminUserRow(
            telegram_id=int(row.telegram_id),
            full_name=row.full_name or "",
            username=row.username,
            is_banned=bool(row.is_banned),
        )
        for row in rows
    ]


async def search_admin_users(
    session: AsyncSession, query: str, *, limit: int = 10
) -> list[AdminUserRow]:
    text = (query or "").strip()
    if not text:
        return []
    stmt = select(
        User.telegram_id, User.full_name, User.username, User.is_banned
    )
    if text.isdigit():
        stmt = stmt.where(User.telegram_id == int(text))
    elif text.startswith("@"):
        handle = text[1:].strip().lower()
        stmt = stmt.where(func.lower(User.username) == handle)
    else:
        escaped = (
            text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        stmt = stmt.where(
            or_(
                User.full_name.ilike(pattern, escape="\\"),
                User.username.ilike(pattern, escape="\\"),
            )
        )
    rows = (
        await session.execute(stmt.order_by(User.telegram_id.desc()).limit(limit))
    ).all()
    return [
        AdminUserRow(
            telegram_id=int(row.telegram_id),
            full_name=row.full_name or "",
            username=row.username,
            is_banned=bool(row.is_banned),
        )
        for row in rows
    ]


async def adjust_balance(
    session: AsyncSession, telegram_id: int, *, delta: Decimal
) -> tuple[User | None, Decimal]:
    """Atomically adjust a user's balance without ever going below zero.

    Returns ``(user, actual_delta)`` where ``actual_delta`` is the change that
    was applied (clamped for deductions larger than the current balance).
    """
    async with atomic(session):
        user = (
            await session.scalars(
                select(User).where(User.telegram_id == telegram_id).with_for_update()
            )
        ).one_or_none()
        if user is None:
            return None, Decimal("0.0000")

        old_balance = quantize_money(user.balance_bdt)
        new_balance = quantize_money(old_balance + quantize_money(delta))
        if new_balance < 0:
            new_balance = quantize_money(Decimal("0"))
        actual = quantize_money(new_balance - old_balance)
        user.balance_bdt = new_balance
        await session.flush()
        return user, actual


async def set_banned(
    session: AsyncSession, telegram_id: int, *, banned: bool | None = None
) -> User | None:
    """Set or toggle ``is_banned`` for a user atomically."""
    async with atomic(session):
        user = (
            await session.scalars(
                select(User).where(User.telegram_id == telegram_id).with_for_update()
            )
        ).one_or_none()
        if user is None:
            return None
        user.is_banned = (not user.is_banned) if banned is None else bool(banned)
        await session.flush()
        return user


async def credit_otp_reward(
    session: AsyncSession, telegram_id: int, *, reward_bdt: Decimal
) -> User | None:
    """Atomically credit one OTP reward (balance, earned total and count)."""
    async with atomic(session):
        user = (
            await session.scalars(
                select(User).where(User.telegram_id == telegram_id).with_for_update()
            )
        ).one_or_none()
        if user is None:
            return None
        reward = quantize_money(reward_bdt)
        user.balance_bdt = quantize_money(user.balance_bdt + reward)
        user.total_earned_bdt = quantize_money(user.total_earned_bdt + reward)
        user.total_otps += 1
        await session.flush()
        return user


async def get_active_broadcast_user_ids(
    session: AsyncSession, *, days: int = 7
) -> list[int]:
    """Non-banned users with a credited OTP in the last ``days`` days."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
    stmt = (
        select(User.telegram_id)
        .join(OTPLog, OTPLog.user_id == User.telegram_id)
        .where(
            User.is_banned.is_(False),
            OTPLog.credited_at.is_not(None),
            OTPLog.credited_at >= cutoff,
        )
        .distinct()
        .order_by(User.telegram_id.asc())
    )
    return [int(value) for value in (await session.scalars(stmt)).all()]


async def get_broadcast_user_ids(session: AsyncSession) -> list[int]:
    """IDs of all non-banned users for admin broadcasts."""
    stmt = (
        select(User.telegram_id)
        .where(User.is_banned.is_(False))
        .order_by(User.telegram_id.asc())
    )
    return [int(value) for value in (await session.scalars(stmt)).all()]
