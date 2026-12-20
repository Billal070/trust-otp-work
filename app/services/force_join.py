"""Membership verification for the Force Join gate."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ForceJoinChannel
from app.db.repositories import force_join_repo

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 45.0
_JOINED_STATUSES = {"member", "administrator", "creator"}
_CACHE: dict[int, tuple[float, bool]] = {}


@dataclass(frozen=True, slots=True)
class ForceJoinStatus:
    results: tuple[tuple[ForceJoinChannel, bool], ...]
    all_joined: bool

    @property
    def missing_titles(self) -> list[str]:
        return [channel.title for channel, joined in self.results if not joined]


def invalidate_force_join_cache(telegram_id: int | None = None) -> None:
    if telegram_id is None:
        _CACHE.clear()
    else:
        _CACHE.pop(telegram_id, None)


def _status_value(member) -> str:
    status = getattr(member, "status", "")
    return str(getattr(status, "value", status)).lower()


async def _is_joined(bot: Bot, chat_id: str, telegram_id: int) -> bool:
    try:
        member = await bot.get_chat_member(
            chat_id=chat_id, user_id=telegram_id
        )
    except Exception as exc:  # noqa: BLE001 - never break the user bot
        logger.warning(
            "Force-join check failed for chat %s / user %s: %s",
            chat_id,
            telegram_id,
            exc,
        )
        return False
    status = _status_value(member)
    if status in _JOINED_STATUSES:
        return True
    if status == "restricted":
        return bool(getattr(member, "is_member", False))
    return False


async def check_user_force_join(
    bot: Bot,
    session: AsyncSession,
    telegram_id: int,
    *,
    bypass_cache: bool = False,
) -> ForceJoinStatus:
    now = time.monotonic()
    if not bypass_cache:
        cached = _CACHE.get(telegram_id)
        if cached is not None and cached[0] > now:
            channels = await force_join_repo.list_active(session)
            return ForceJoinStatus(
                results=tuple((channel, True) for channel in channels),
                all_joined=True,
            )

    channels = await force_join_repo.list_active(session)
    if not channels:
        invalidate_force_join_cache(telegram_id)
        return ForceJoinStatus(results=(), all_joined=True)

    results = tuple(
        [
            (channel, await _is_joined(bot, channel.chat_id, telegram_id))
            for channel in channels
        ]
    )
    all_joined = all(joined for _, joined in results)
    if all_joined:
        _CACHE[telegram_id] = (now + CACHE_TTL_SECONDS, True)
    else:
        invalidate_force_join_cache(telegram_id)
    return ForceJoinStatus(results=results, all_joined=all_joined)
