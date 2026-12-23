"""Number inventory, locking and range grouping."""

from __future__ import annotations

import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import (
    and_,
    case,
    delete,
    exists,
    func,
    literal_column,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Number, NumberStatus, Panel, User, utcnow
from app.db.transaction import atomic
from app.utils import normalize_msisdn


@dataclass(frozen=True, slots=True)
class RangeOption:
    key: str
    range_name: str
    range_id: str | None
    available_count: int


@dataclass(frozen=True, slots=True)
class RangeStock:
    key: str
    range_id: str | None
    range_name: str
    available_count: int
    locked_count: int
    inactive_count: int
    total_count: int
    panel_id: int | None = None
    panel_name: str | None = None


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
    """Strict per-range assignment: unassigned stock is hidden."""
    return Number.service_name == service_name


def active_panel_filter():
    """Live stock: legacy/manual rows OR an active, keyed panel.

    Uses a correlated EXISTS (not an outer join) so the predicate is safe in
    ``SELECT ... FOR UPDATE`` queries on PostgreSQL.
    """
    return or_(
        Number.panel_id.is_(None),
        exists(
            select(1)
            .where(
                Panel.id == Number.panel_id,
                Panel.is_active.is_(True),
                Panel.api_key_encrypted.is_not(None),
                Panel.api_key_encrypted != "",
            )
            .correlate(Number)
        ),
    )


async def get_available_ranges(
    session: AsyncSession, service_name: str
) -> list[RangeOption]:
    """Return ranges with at least one available number for the service."""
    count_col = func.count(Number.id).label("available_count")
    stmt = (
        select(Number.range_id, Number.range_name, count_col)
        .where(
            Number.status == NumberStatus.AVAILABLE,
            _service_filter(service_name),
            active_panel_filter(),
        )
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


async def get_number_holder(
    session: AsyncSession, msisdn: str
) -> int | None:
    """Telegram ID of the user holding a number (format-insensitive)."""
    return await session.scalar(
        select(Number.locked_by_user_id).where(
            Number.msisdn == normalize_msisdn(msisdn),
            Number.status == NumberStatus.LOCKED,
        )
    )


async def get_locked_numbers(session: AsyncSession, user_id: int) -> list[Number]:
    """All numbers currently locked by one user (one batch allocation)."""
    stmt = (
        select(Number)
        .where(
            Number.locked_by_user_id == user_id,
            Number.status == NumberStatus.LOCKED,
        )
        .order_by(Number.locked_at.desc().nullslast(), Number.id.desc())
        .execution_options(populate_existing=True)
    )
    return list((await session.scalars(stmt)).all())


async def get_locked_number(session: AsyncSession, user_id: int) -> Number | None:
    numbers = await get_locked_numbers(session, user_id)
    return numbers[0] if numbers else None


async def _select_available_numbers(
    session: AsyncSession,
    *,
    service_name: str,
    range_key: str,
    range_name: str | None,
    limit: int,
    exclude_msisdns: Sequence[str] = (),
) -> list[Number]:
    """Select and row-lock up to ``limit`` available numbers.

    Ordering is a non-repeating rotation: never-locked numbers (``locked_at``
    NULL) come first, then the least-recently locked/released ones, so
    repeated allocations cycle through the whole pool instead of
    ping-ponging between the same sets.
    """
    stmt = select(Number).where(
        Number.status == NumberStatus.AVAILABLE,
        _service_filter(service_name),
        active_panel_filter(),
    )
    if range_key.startswith("n:"):
        stmt = stmt.where(
            Number.range_id.is_(None),
            Number.range_name == (range_name or ""),
        )
    else:
        stmt = stmt.where(Number.range_id == range_key)
    if exclude_msisdns:
        stmt = stmt.where(Number.msisdn.not_in(exclude_msisdns))

    stmt = (
        stmt.order_by(
            case((Number.service_name == service_name, 0), else_=1),
            Number.locked_at.asc().nullsfirst(),
            Number.id.asc(),
        )
        .with_for_update(skip_locked=True, of=Number)
        .limit(limit)
        .execution_options(populate_existing=True)
    )
    return list((await session.scalars(stmt)).all())


async def request_numbers(
    session: AsyncSession,
    *,
    user_id: int,
    service_name: str,
    range_key: str,
    range_name: str | None = None,
    count: int = 1,
    exclude_current: bool = False,
) -> list[Number]:
    """Atomically allocate up to ``count`` numbers permanently to one user.

    Allocation is permanent: previously assigned numbers are **never**
    released when the user picks another country or presses 🔄 CHANGE NUMBER.
    Only rows still ``available`` can be selected (``FOR UPDATE SKIP LOCKED``),
    so one number can never be handed to two users.

    ``exclude_current`` is kept for callers that want the user's existing
    numbers explicitly excluded from the candidate query (they are already
    unavailable because they remain assigned).
    """
    wanted = max(1, int(count))
    async with atomic(session):
        await session.execute(
            select(User.telegram_id)
            .where(User.telegram_id == user_id)
            .with_for_update()
        )

        current_msisdns: list[str] = []
        if exclude_current:
            current_msisdns = [
                number.msisdn
                for number in (
                    await session.scalars(
                        select(Number)
                        .where(
                            Number.locked_by_user_id == user_id,
                            Number.status == NumberStatus.LOCKED,
                        )
                        .order_by(Number.id.asc())
                        .execution_options(populate_existing=True)
                    )
                ).all()
            ]

        candidates = await _select_available_numbers(
            session,
            service_name=service_name,
            range_key=range_key,
            range_name=range_name,
            limit=wanted,
            exclude_msisdns=current_msisdns,
        )
        if not candidates:
            return []

        locked_at = utcnow()
        for candidate in candidates:
            candidate.status = NumberStatus.LOCKED
            candidate.locked_by_user_id = user_id
            candidate.locked_at = locked_at
        await session.flush()
        return candidates


async def request_number(
    session: AsyncSession,
    *,
    user_id: int,
    service_name: str,
    range_key: str,
    range_name: str | None = None,
) -> Number | None:
    """Allocate a single number (thin wrapper around :func:`request_numbers`)."""
    numbers = await request_numbers(
        session,
        user_id=user_id,
        service_name=service_name,
        range_key=range_key,
        range_name=range_name,
        count=1,
    )
    return numbers[0] if numbers else None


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


async def get_range_stock(
    session: AsyncSession,
    *,
    include_inactive_panels: bool = False,
    panel_id: int | None = None,
) -> list[RangeStock]:
    """Available/locked/inactive counts grouped by range (admin panel)."""
    stmt = (
        select(
            Number.panel_id,
            Panel.name.label("panel_name"),
            Number.range_id,
            Number.range_name,
            func.count(Number.id).label("total_count"),
            func.sum(
                case((Number.status == NumberStatus.AVAILABLE, 1), else_=0)
            ).label("available_count"),
            func.sum(
                case((Number.status == NumberStatus.LOCKED, 1), else_=0)
            ).label("locked_count"),
            func.sum(
                case((Number.status == NumberStatus.INACTIVE, 1), else_=0)
            ).label("inactive_count"),
        )
        .outerjoin(Panel, Panel.id == Number.panel_id)
        .group_by(
            Number.panel_id,
            Panel.name,
            Number.range_id,
            Number.range_name,
        )
        .order_by(
            Panel.name.asc().nullsfirst(),
            Number.range_name.asc(),
            Number.range_id.asc(),
        )
    )
    if not include_inactive_panels:
        stmt = stmt.where(active_panel_filter())
    if panel_id is not None:
        stmt = stmt.where(Number.panel_id == panel_id)
    rows = (await session.execute(stmt)).all()
    return [
        RangeStock(
            key=make_range_key(row.range_id, row.range_name),
            range_id=row.range_id,
            range_name=row.range_name,
            available_count=int(row.available_count or 0),
            locked_count=int(row.locked_count or 0),
            inactive_count=int(row.inactive_count or 0),
            total_count=int(row.total_count or 0),
            panel_id=row.panel_id,
            panel_name=row.panel_name or "Files",
        )
        for row in rows
    ]


async def set_service_for_range(
    session: AsyncSession,
    *,
    range_name: str,
    service_name: str | None,
    panel_id: int | None = None,
) -> int:
    """Assign one range to a service (used rows are never modified).

    The caller is responsible for the surrounding transaction so the
    ``range_service_map`` setting and the number rows commit together.
    """
    conditions = [
        Number.range_name == range_name,
        Number.status != NumberStatus.LOCKED,
    ]
    if panel_id is not None:
        conditions.append(Number.panel_id == panel_id)
    result = await session.execute(
        update(Number)
        .where(*conditions)
        .values(service_name=service_name)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


async def delete_all_numbers_in_range(
    session: AsyncSession,
    *,
    range_id: str | None,
    range_name: str,
    panel_id: int | None = None,
) -> int:
    """Delete every local row of one range (available, inactive and used).

    ``numbers`` has no inbound foreign keys other than its own ``user_id``
    reference (historical ``otp_logs`` keep the MSISDN as text), so deleting
    rows never violates an FK constraint. The caller owns the transaction.
    """
    stmt = delete(Number).where(Number.range_name == range_name)
    if range_id is None:
        stmt = stmt.where(Number.range_id.is_(None))
    else:
        stmt = stmt.where(Number.range_id == range_id)
    if panel_id is not None:
        stmt = stmt.where(Number.panel_id == panel_id)
    result = await session.execute(stmt)
    return int(result.rowcount or 0)


async def delete_unlocked_numbers_in_range(
    session: AsyncSession,
    *,
    range_id: str | None,
    range_name: str,
) -> int:
    """Delete available/inactive numbers in one range, keeping locked ones."""
    async with atomic(session):
        stmt = delete(Number).where(
            Number.status != NumberStatus.LOCKED,
            Number.range_name == range_name,
        )
        if range_id is None:
            stmt = stmt.where(Number.range_id.is_(None))
        else:
            stmt = stmt.where(Number.range_id == range_id)
        result = await session.execute(stmt)
        return int(result.rowcount or 0)


async def upload_numbers(
    session: AsyncSession,
    *,
    numbers: Sequence[str],
    range_name: str,
    service_name: str | None,
    panel_id: int | None = None,
) -> tuple[int, int]:
    """Bulk insert admin-uploaded numbers as ``available``.

    Returns ``(added, skipped_duplicates)``. Existing rows (including locked
    numbers) are never modified because conflicts are skipped.
    """
    cleaned = [
        normalized
        for value in numbers
        if (normalized := normalize_msisdn(value))
    ]
    unique = list(dict.fromkeys(cleaned))
    if not unique:
        return 0, len(cleaned)

    clean_range_name = (range_name or "").strip() or "Unknown Range"
    clean_service = (service_name or "").strip() or None
    added = 0
    batch_size = 500
    async with atomic(session):
        for start in range(0, len(unique), batch_size):
            batch = unique[start : start + batch_size]
            stmt = (
                pg_insert(Number)
                .values(
                    [
                        {
                            "msisdn": msisdn,
                            "range_name": clean_range_name,
                            "range_id": None,
                            "service_name": clean_service,
                            "panel_id": panel_id,
                            "status": NumberStatus.AVAILABLE,
                        }
                        for msisdn in batch
                    ]
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        literal_column("COALESCE(panel_id, 0)"),
                        Number.msisdn,
                    ]
                )
                .returning(Number.msisdn)
            )
            result = await session.execute(stmt)
            added += len(result.scalars().all())
    # ``cleaned`` includes duplicate entries in the admin's input, so skipped
    # counts both in-input duplicates and numbers that already existed locally
    # (including locked numbers, which are left untouched).
    return added, len(cleaned) - added


async def get_available_ranges_overview(
    session: AsyncSession,
) -> list[tuple[str, int]]:
    """Available counts per range name for the Live Traffic screen."""
    count_col = func.count(Number.id).label("available_count")
    stmt = (
        select(Number.range_name, count_col)
        .where(
            Number.status == NumberStatus.AVAILABLE,
            active_panel_filter(),
        )
        .group_by(Number.range_name)
        .order_by(count_col.desc(), Number.range_name.asc())
    )
    rows = (await session.execute(stmt)).all()
    return [(row.range_name, int(row.available_count)) for row in rows]


async def upsert_synced_numbers(
    session: AsyncSession,
    records: Sequence[Mapping[str, Any]],
    panel_id: int | None = None,
) -> int:
    """Upsert numbers fetched from Lamix without disturbing active locks.

    Existing locked rows keep ``status='locked'`` and their holder. Metadata
    (range name/id) is refreshed so range moves are reflected locally.
    """
    deduped: dict[tuple[int | None, str], dict[str, Any]] = {}
    for record in records:
        msisdn = normalize_msisdn(record.get("msisdn"))
        if not msisdn:
            continue
        range_id = record.get("range_id")
        record_panel_id = record.get("panel_id")
        deduped[(record_panel_id, msisdn)] = {
            "msisdn": msisdn,
            "range_name": str(record.get("range_name") or "Unknown Range").strip()
            or "Unknown Range",
            "range_id": str(range_id).strip() if range_id else None,
            "service_name": record.get("service_name"),
            "panel_id": record.get("panel_id"),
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
            index_elements=[literal_column("COALESCE(panel_id, 0)"), Number.msisdn],
            set_={
                "range_name": stmt.excluded.range_name,
                "range_id": stmt.excluded.range_id,
                # Never reset a held number: locked rows keep their status and
                # service assignment. locked_by_user_id / locked_at are
                # deliberately absent from this SET clause.
                "status": case(
                    (Number.status == NumberStatus.LOCKED, NumberStatus.LOCKED),
                    else_=stmt.excluded.status,
                ),
                "service_name": case(
                    (
                        Number.status == NumberStatus.LOCKED,
                        Number.service_name,
                    ),
                    else_=stmt.excluded.service_name,
                ),
                "panel_id": case(
                    (
                        stmt.excluded.panel_id.is_not(None),
                        stmt.excluded.panel_id,
                    ),
                    else_=Number.panel_id,
                ),
            },
        )
        await session.execute(stmt)
        processed += len(batch)

    # Reconcile stale numbers ONLY inside the synced panel's own inventory.
    # Locked (user-held) rows are never touched, and no other panel (or
    # legacy NULL stock) can be deactivated by this sync.
    stale_scope = (
        Number.panel_id == panel_id
        if panel_id is not None
        else and_(
            Number.panel_id.is_(None),
            # Legacy Lamix fallback: keep manually uploaded stock (no range_id).
            Number.range_id.is_not(None),
        )
    )
    await session.execute(
        update(Number)
        .where(
            stale_scope,
            Number.status != NumberStatus.LOCKED,
            Number.msisdn.not_in(
                [value["msisdn"] for value in deduped.values()]
            ),
        )
        .values(status=NumberStatus.INACTIVE)
        .execution_options(synchronize_session=False)
    )
    return processed
