"""Key-value access to the ``bot_settings`` table."""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import BotSetting, utcnow


async def get_all(session: AsyncSession) -> dict[str, str]:
    rows = (await session.scalars(select(BotSetting))).all()
    return {row.key: row.value for row in rows}


async def ensure_defaults(
    session: AsyncSession, defaults: Mapping[str, str]
) -> None:
    """Insert missing keys without overwriting values edited by an admin."""
    if not defaults:
        return
    values = [{"key": key, "value": value} for key, value in defaults.items()]
    stmt = (
        pg_insert(BotSetting)
        .values(values)
        .on_conflict_do_nothing(index_elements=[BotSetting.key])
    )
    await session.execute(stmt)


async def upsert(session: AsyncSession, key: str, value: str) -> None:
    """Create or update a setting (used by the Phase 2 admin bot and tests)."""
    stmt = (
        pg_insert(BotSetting)
        .values(key=key, value=value)
        .on_conflict_do_update(
            index_elements=[BotSetting.key],
            set_={"value": value, "updated_at": utcnow()},
        )
    )
    await session.execute(stmt)
