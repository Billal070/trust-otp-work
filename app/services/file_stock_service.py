"""Tracked upload files stored in bot_settings.uploaded_files."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Number, NumberStatus
from app.db.transaction import atomic
from app.services import settings_service
from app.services.settings_service import BotSettings


def new_file_id(existing: dict) -> str:
    while True:
        file_id = secrets.token_hex(4)
        if file_id not in existing:
            return file_id


def _panel_condition(panel_id: int | None):
    return (
        Number.panel_id.is_(None)
        if panel_id is None
        else Number.panel_id == panel_id
    )


def tracked_msisdns(settings: BotSettings, panel_id: int | None) -> set[str]:
    result: set[str] = set()
    for meta in settings.uploaded_files.values():
        if (meta.get("panel_id") if meta.get("panel_id") is not None else None) == panel_id:
            result.update(meta.get("msisdns") or [])
    return result


async def untracked_legacy_count(
    session: AsyncSession, settings: BotSettings
) -> int:
    tracked = tracked_msisdns(settings, None)
    stmt = select(func.count(Number.id)).where(
        Number.panel_id.is_(None),
        Number.status == NumberStatus.AVAILABLE,
    )
    if tracked:
        stmt = stmt.where(Number.msisdn.not_in(list(tracked)))
    return int(await session.scalar(stmt) or 0)


async def file_live_counts(
    session: AsyncSession, meta: dict
) -> tuple[int, int]:
    msisdns = list(meta.get("msisdns") or [])
    if not msisdns:
        return 0, 0
    row = (
        await session.execute(
            select(
                func.sum(
                    case((Number.status == NumberStatus.AVAILABLE, 1), else_=0)
                ),
                func.sum(
                    case((Number.status == NumberStatus.LOCKED, 1), else_=0)
                ),
            ).where(
                Number.msisdn.in_(msisdns),
                _panel_condition(meta.get("panel_id")),
            )
        )
    ).one()
    return int(row[0] or 0), int(row[1] or 0)


async def save_files(
    session: AsyncSession, files: dict[str, dict]
) -> None:
    await settings_service.update_setting(
        session, "uploaded_files", json.dumps(files, ensure_ascii=False)
    )


async def update_file(
    session: AsyncSession, files: dict[str, dict], file_id: str, **changes
) -> dict:
    updated = dict(files)
    entry = dict(updated.get(file_id) or {})
    entry.update(changes)
    updated[file_id] = entry
    await save_files(session, updated)
    return updated


async def change_file_service(
    session: AsyncSession, meta: dict, service_name: str | None
) -> int:
    msisdns = list(meta.get("msisdns") or [])
    if not msisdns:
        return 0
    async with atomic(session):
        result = await session.execute(
            update(Number)
            .where(
                Number.msisdn.in_(msisdns),
                _panel_condition(meta.get("panel_id")),
                Number.status == NumberStatus.AVAILABLE,
            )
            .values(service_name=service_name)
            .execution_options(synchronize_session=False)
        )
    return int(result.rowcount or 0)


async def export_remaining(session: AsyncSession, meta: dict) -> list[str]:
    msisdns = list(meta.get("msisdns") or [])
    if not msisdns:
        return []
    return list(
        (
            await session.scalars(
                select(Number.msisdn)
                .where(
                    Number.msisdn.in_(msisdns),
                    _panel_condition(meta.get("panel_id")),
                    Number.status == NumberStatus.AVAILABLE,
                )
                .order_by(Number.msisdn.asc())
            )
        ).all()
    )


async def delete_file_numbers(session: AsyncSession, meta: dict) -> int:
    msisdns = list(meta.get("msisdns") or [])
    if not msisdns:
        return 0
    async with atomic(session):
        result = await session.execute(
            delete(Number).where(
                Number.msisdn.in_(msisdns),
                _panel_condition(meta.get("panel_id")),
                Number.status == NumberStatus.AVAILABLE,
            )
        )
    return int(result.rowcount or 0)


async def clear_legacy_stock(
    session: AsyncSession, settings: BotSettings
) -> int:
    tracked = tracked_msisdns(settings, None)
    async with atomic(session):
        stmt = delete(Number).where(
            Number.panel_id.is_(None),
            Number.status == NumberStatus.AVAILABLE,
        )
        if tracked:
            stmt = stmt.where(Number.msisdn.not_in(list(tracked)))
        result = await session.execute(stmt)
    return int(result.rowcount or 0)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
