"""Optional 24-hour automatic Owner backup dispatch."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.types import BufferedInputFile
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.repositories import settings_repo
from app.emojis import bypass_premium_emojis
from app.services.backup_service import create_backup_bytes
from app.services.settings_service import load_settings

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 1800
AUTO_BACKUP_INTERVAL = timedelta(hours=24)


def _due(last: str | None, now: datetime) -> bool:
    if not last:
        return True
    try:
        parsed = datetime.fromisoformat(last)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    return now - parsed >= AUTO_BACKUP_INTERVAL


async def run_auto_backup_once(
    bot: Bot,
    session_factory: async_sessionmaker[AsyncSession],
    app_settings: Settings,
    *,
    now: datetime | None = None,
) -> bool:
    moment = now or datetime.now(timezone.utc)
    async with session_factory() as session:
        settings = await load_settings(session, app_settings)
        if not settings.auto_backup_enabled or not _due(
            settings.last_auto_backup_at, moment
        ):
            return False
        gz_bytes, summary = await create_backup_bytes(session)
        delivered = 0
        for owner_id in app_settings.admin_ids:
            try:
                with bypass_premium_emojis():
                    await bot.send_document(
                        chat_id=int(owner_id),
                        document=BufferedInputFile(
                            gz_bytes, filename=summary["filename"]
                        ),
                        caption=(
                            "💾 <b>Automatic Backup (24h)</b>\n"
                            f"📦 Rows: {summary['total_rows']}"
                        ),
                        parse_mode="HTML",
                    )
                delivered += 1
            except Exception:  # noqa: BLE001 - one owner must not break the rest
                logger.warning(
                    "Could not deliver auto-backup to owner %s",
                    owner_id,
                    exc_info=True,
                )
        if delivered:
            from app.db.transaction import atomic

            async with atomic(session):
                await settings_repo.upsert(
                    session,
                    "last_auto_backup_at",
                    moment.isoformat(),
                )
            return True
    return False


async def run_auto_backup_loop(
    bot: Bot,
    session_factory: async_sessionmaker[AsyncSession],
    app_settings: Settings,
) -> None:
    while True:
        try:
            await run_auto_backup_once(bot, session_factory, app_settings)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - keep the background task alive
            logger.exception("Auto-backup check failed")
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
