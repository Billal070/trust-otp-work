"""Number inventory, locking and range grouping."""

from __future__ import annotations

import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Number, NumberStatus, User, utcnow
from app.db.transaction import atomic


@dataclass(frozen=True, slots=True)
class RangeOption:
    key: str
    range_name: str
    range_id: str | None
    available_count: int


def make_range_key(range_id: str | None, range_name: str) -> str:
    """Stable, callback-data-safe key for a range.

    Synced rows carry the Lamix range UUID; local/fallback rows without a
    ``range_id`` use a short CRC32 key derived from the range name.
    """
    rid = (range_id or "").strip()
    if rid:
        return rid
    checksum = zlib.crc32((range_name or "").encode("utf-8")) & 0xFFFFFFFF
    return f"n:{checksum:08x}"


def _service_filter(service_name: str):
    return or_(Number.service_name == service_name, Number.service_name.is_(None))


async def get_available_ranges(
    session: AsyncSession, service_name: str
) -> list[RangeOption]:
    """Return ranges with at least one available number for the service."""
    count_col = func.count(Number.id).label("available_count")
    stmt = (
        select(Number.range_id, Number.range_name, count_col)
        .where(Number.status == NumberStatus.AVAILABLE, _service_filter(service_name))
        .group_by(Number.range_id, Number.range_name)
        .order_by(count_col.desc(), Number.range_name.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [
        RangeOption(
            key=make_range_key(row.range_id, row.range_name),
            range_name=row.range_name,
            range_id=row.range_id,
            available_count=int(row.available_count),
        )
        for row in rows
    ]


async def get_locked_number(session: AsyncSession, user_id: int) -> Number | None:
    stmt = (
        select(Number)
        .where(
            Number.locked_by_user_id == user_id,
            Number.status == NumberStatus.LOCKED,
        )
        .order_by(Number.locked_at.desc().nullslast(), Number.id.desc())
        .limit(1)
    )
    return (await session.scalars(stmt)).first()


async def request_number(
    session: AsyncSession,
    *,
    user_id: int,
    service_name: str,
    range_key: str,
    range_name: str | None = None,
) -> Number | None:
    """Atomically allocate one number, releasing any number held by the user.

    The user row is locked to serialize concurrent requests from the same
    user; the candidate row is locked with ``SKIP LOCKED`` so two users can
    never receive the same number. If no candidate exists, the user's current
    lock (if any) is left untouched.
    """
    async with atomic(session):
        await session.execute(
            select(User.telegram_id)
            .where(User.telegram_id == user_id)
            .with_for_update()
        )

        service_cond = _service_filter(service_name)
        stmt = select(Number).where(
            Number.status == NumberStatus.AVAILABLE,
            service_cond,
        )
        if range_key.startswith("n:"):
            stmt = stmt.where(
                Number.range_id.is_(None),
                Number.range_name == (range_name or ""),
            )
        else:
            stmt = stmt.where(Number.range_id == range_key)

        stmt = (
            stmt.order_by(
                case((Number.service_name == service_name, 0), else_=1),
                Number.id.asc(),
            )
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        candidate = (await session.scalars(stmt)).first()
        if candidate is None:
            return None

        # Release every previously held number before locking the new one.
        await session.execute(
            update(Number)
            .where(Number.locked_by_user_id == user_id)
            .values(
                status=NumberStatus.AVAILABLE,
                locked_by_user_id=None,
                locked_at=None,
            )
            .execution_options(synchronize_session=False)
        )

        candidate.status = NumberStatus.LOCKED
        candidate.locked_by_user_id = user_id
        candidate.locked_at = utcnow()
        await session.flush()
        return candidate


async def release_user_numbers(session: AsyncSession, user_id: int) -> int:
    """Release all numbers locked by a user. Returns how many were released."""
    async with atomic(session):
        await session.execute(
            select(User.telegram_id)
            .where(User.telegram_id == user_id)
            .with_for_update()
        )
        result = await session.execute(
            update(Number)
            .where(Number.locked_by_user_id == user_id)
            .values(
                status=NumberStatus.AVAILABLE,
                locked_by_user_id=None,
                locked_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount or 0)


async def get_available_ranges_overview(
    session: AsyncSession,
) -> list[tuple[str, int]]:
    """Available counts per range name for the Live Traffic screen."""
    count_col = func.count(Number.id).label("available_count")
    stmt = (
        select(Number.range_name, count_col)
        .where(Number.status == NumberStatus.AVAILABLE)
        .group_by(Number.range_name)
        .order_by(count_col.desc(), Number.range_name.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [(row.range_name, int(row.available_count)) for row in rows]


async def upsert_synced_numbers(
    session: AsyncSession, records: Sequence[Mapping[str, Any]]
) -> int:
    """Upsert numbers fetched from Lamix without disturbing active locks.

    Existing locked rows keep ``status='locked'`` and their holder. Metadata
    (range name/id) is refreshed so range moves are reflected locally.
    """
    deduped: dict[str, dict[str, Any]] = {}
    for record in records:
        msisdn = str(record.get("msisdn") or "").strip()
        if not msisdn:
            continue
        range_id = record.get("range_id")
        deduped[msisdn] = {
            "msisdn": msisdn,
            "range_name": str(record.get("range_name") or "Unknown Range").strip()
            or "Unknown Range",
            "range_id": str(range_id).strip() if range_id else None,
            "service_name": record.get("service_name"),
            "status": (
                NumberStatus.AVAILABLE
                if record.get("active", True)
                else NumberStatus.INACTIVE
            ),
        }

    values = list(deduped.values())
    if not values:
        return 0

    processed = 0
    batch_size = 500
    for start in range(0, len(values), batch_size):
        batch = values[start : start + batch_size]
        stmt = pg_insert(Number).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=[Number.msisdn],
            set_={
                "range_name": stmt.excluded.range_name,
                "range_id": stmt.excluded.range_id,
                "status": case(
                    (Number.status == NumberStatus.LOCKED, NumberStatus.LOCKED),
                    else_=stmt.excluded.status,
                ),
            },
        )
        await session.execute(stmt)
        processed += len(batch)
    return processed
