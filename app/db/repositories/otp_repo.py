"""Deduplicated OTP persistence and atomic user crediting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import case, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Number,
    NumberStatus,
    OTPLog,
    OTPStatus,
    Panel,
    User,
    utcnow,
)
from app.db.transaction import atomic
from app.bd_time import to_bd_time
from app.utils import normalize_msisdn


@dataclass(frozen=True, slots=True)
class OTPProcessResult:
    log_id: int
    is_new: bool
    credited_now: bool
    user_id: int | None
    reward_bdt: Decimal


@dataclass(frozen=True, slots=True)
class RangeTraffic:
    range_name: str
    otp_count: int


async def resolve_holder_range_name(
    session: AsyncSession,
    msisdn: str,
    panel_id: int | None = None,
) -> str | None:
    """Range name of the locked holder row (panel-aware, legacy fallback)."""
    conditions = [
        Number.msisdn == normalize_msisdn(msisdn),
        Number.status == NumberStatus.LOCKED,
    ]
    if panel_id is not None:
        conditions.append(
            or_(Number.panel_id == panel_id, Number.panel_id.is_(None))
        )
    stmt = select(Number.range_name).where(*conditions)
    if panel_id is not None:
        stmt = stmt.order_by(
            case((Number.panel_id == panel_id, 0), else_=1),
            Number.id.asc(),
        )
    return await session.scalar(stmt)


@dataclass(frozen=True, slots=True)
class WorkerStats:
    user_name: str
    rate_bdt: Decimal
    today_income_bdt: Decimal
    total_balance_bdt: Decimal


async def get_worker_stats(
    session: AsyncSession,
    user_id: int,
    *,
    rate_bdt: Decimal,
    now: datetime | None = None,
) -> WorkerStats | None:
    """Full name, live rate, BD-today credited income and wallet balance."""
    user = await session.get(User, user_id)
    if user is None:
        return None
    moment = now or utcnow()
    bd_moment = to_bd_time(moment)
    start_bd = bd_moment.replace(hour=0, minute=0, second=0, microsecond=0)
    end_bd = start_bd + timedelta(days=1)
    start_utc = start_bd.astimezone(timezone.utc)
    end_utc = end_bd.astimezone(timezone.utc)
    today_income = await session.scalar(
        select(func.coalesce(func.sum(OTPLog.reward_bdt), 0)).where(
            OTPLog.user_id == user_id,
            OTPLog.credited_at.is_not(None),
            OTPLog.credited_at >= start_utc,
            OTPLog.credited_at < end_utc,
        )
    )
    name = (user.full_name or "").strip()
    if not name and user.username:
        name = f"@{user.username.lstrip('@')}"
    return WorkerStats(
        user_name=name or "Worker",
        rate_bdt=rate_bdt.quantize(Decimal("0.01")),
        today_income_bdt=Decimal(str(today_income or 0)).quantize(
            Decimal("0.01")
        ),
        total_balance_bdt=user.balance_bdt.quantize(Decimal("0.01")),
    )


async def get_range_traffic(
    session: AsyncSession, *, since: datetime
) -> list[RangeTraffic]:
    """OTP counts per range since ``since`` (received/logged OTPs only)."""
    count_col = func.count(OTPLog.id).label("otp_count")
    stmt = (
        select(OTPLog.range_name, count_col)
        .where(OTPLog.api_time >= since)
        .group_by(OTPLog.range_name)
        .order_by(count_col.desc(), OTPLog.range_name.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        RangeTraffic(
            range_name=(row.range_name or "Unknown Range"),
            otp_count=int(row.otp_count),
        )
        for row in rows
    ]


async def _credit_log(
    session: AsyncSession,
    log: OTPLog,
    user_id: int,
    reward: Decimal,
    credited_at: datetime,
) -> bool:
    """Atomically add the reward and counters to a user, then mark the log."""
    result = await session.execute(
        update(User)
        .where(User.telegram_id == user_id)
        .values(
            balance_bdt=User.balance_bdt + reward,
            total_earned_bdt=User.total_earned_bdt + reward,
            total_otps=User.total_otps + 1,
        )
        .returning(User.telegram_id)
    )
    if result.scalar_one_or_none() is None:
        return False
    log.reward_bdt = reward
    log.credited_at = credited_at
    return True


async def process_otp(
    session: AsyncSession,
    *,
    msisdn: str,
    cli: str,
    content: str,
    otp_code: str | None,
    range_name: str,
    api_time: datetime,
    api_status: str,
    reward_bdt: Decimal,
    credit_on_pending: bool,
    panel_id: int | None = None,
) -> OTPProcessResult:
    """Store one Lamix message and credit it exactly once.

    The unique constraint ``uq_otp_logs_dedup`` on
    ``(msisdn, cli, api_time, content)`` makes overlapping polls idempotent.
    A ``pending`` record seen first can later transition to ``cleared`` in the
    same row; the reward is credited when it first qualifies under
    ``credit_on_pending`` (or on clearing if pending records do not qualify).
    All writes happen inside one database transaction.
    """
    zero = Decimal("0.0000")
    credited_at = utcnow()
    # Canonical form so "+213...", "213 ..." and "213..." match one row and
    # deduplicate against the same OTP log.
    msisdn = normalize_msisdn(msisdn)

    async with atomic(session):
        holder_conditions = [
            Number.msisdn == msisdn,
            Number.status == NumberStatus.LOCKED,
        ]
        if panel_id is not None:
            # Prefer the exact panel, while still matching legacy NULL rows.
            holder_conditions.append(
                or_(Number.panel_id == panel_id, Number.panel_id.is_(None))
            )
        holder_query = select(
            Number.locked_by_user_id, Number.range_name
        ).where(*holder_conditions)
        if panel_id is not None:
            holder_query = holder_query.order_by(
                case((Number.panel_id == panel_id, 0), else_=1),
                Number.id.asc(),
            )
        holder_row = (await session.execute(holder_query)).first()
        holder_id = holder_row[0] if holder_row else None
        if not (range_name or "").strip() and holder_row is not None:
            range_name = holder_row[1] or ""
        range_name = (range_name or "").strip() or "Unknown Range"

        insert_stmt = (
            pg_insert(OTPLog)
            .values(
                msisdn=msisdn,
                cli=cli,
                content=content,
                otp_code=otp_code,
                range_name=range_name,
                api_time=api_time,
                api_status=api_status,
                user_id=holder_id,
                panel_id=panel_id,
                reward_bdt=zero,
                forwarded_to_group=False,
                forwarded_to_user=False,
            )
            .on_conflict_do_nothing(constraint="uq_otp_logs_dedup")
            .returning(OTPLog.id)
        )
        inserted_id = (await session.execute(insert_stmt)).scalar_one_or_none()

        if inserted_id is not None:
            log = await session.get(OTPLog, inserted_id)
            if log is None:  # pragma: no cover - defensive
                raise RuntimeError("Inserted OTP log could not be reloaded")

            qualifies = api_status == OTPStatus.CLEARED or (
                api_status == OTPStatus.PENDING and credit_on_pending
            )
            credited = False
            if qualifies and log.user_id is not None:
                if reward_bdt > 0:
                    credited = await _credit_log(
                        session, log, log.user_id, reward_bdt, credited_at
                    )
                else:
                    # Strict zero-rate fallback: keep the ledger entry but do
                    # not touch balance/earned totals or the OTP counter.
                    log.reward_bdt = zero
                    log.credited_at = credited_at
            return OTPProcessResult(
                log_id=log.id,
                is_new=True,
                credited_now=credited,
                user_id=log.user_id,
                reward_bdt=reward_bdt if credited else zero,
            )

        existing = (
            await session.scalars(
                select(OTPLog)
                .where(
                    OTPLog.msisdn == msisdn,
                    OTPLog.cli == cli,
                    OTPLog.api_time == api_time,
                    OTPLog.content == content,
                )
                .with_for_update()
            )
        ).one_or_none()
        if existing is None:  # pragma: no cover - defensive
            raise RuntimeError("Conflicting OTP log could not be loaded")

        if existing.api_status != OTPStatus.CLEARED and api_status == OTPStatus.CLEARED:
            existing.api_status = OTPStatus.CLEARED

        credited = False
        if (
            existing.credited_at is None
            and existing.api_status == OTPStatus.CLEARED
            and existing.user_id is not None
        ):
            if reward_bdt > 0:
                credited = await _credit_log(
                    session, existing, existing.user_id, reward_bdt, credited_at
                )
            else:
                existing.reward_bdt = zero
                existing.credited_at = credited_at

        return OTPProcessResult(
            log_id=existing.id,
            is_new=False,
            credited_now=credited,
            user_id=existing.user_id,
            reward_bdt=reward_bdt if credited else zero,
        )


async def update_forward_flags(
    session: AsyncSession,
    log_id: int,
    *,
    forwarded_to_group: bool | None = None,
    forwarded_to_user: bool | None = None,
) -> None:
    values: dict[str, bool] = {}
    if forwarded_to_group is not None:
        values["forwarded_to_group"] = forwarded_to_group
    if forwarded_to_user is not None:
        values["forwarded_to_user"] = forwarded_to_user
    if not values:
        return
    async with atomic(session):
        await session.execute(
            update(OTPLog).where(OTPLog.id == log_id).values(**values)
        )


async def get_recent_logs(session: AsyncSession, limit: int = 10) -> list[OTPLog]:
    stmt = (
        select(OTPLog)
        .where(
            or_(
                OTPLog.panel_id.is_(None),
                exists(
                    select(1).where(
                        Panel.id == OTPLog.panel_id,
                        Panel.is_active.is_(True),
                        Panel.api_key_encrypted.is_not(None),
                        Panel.api_key_encrypted != "",
                    )
                ),
            )
        )
        .order_by(OTPLog.api_time.desc(), OTPLog.id.desc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())
