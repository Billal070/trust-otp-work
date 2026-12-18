"""Paced broadcast sender used by the admin bot."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
)

logger = logging.getLogger(__name__)

# ~20 messages per second.
BROADCAST_DELAY_SECONDS = 0.05


@dataclass(frozen=True, slots=True)
class BroadcastResult:
    total: int
    sent: int
    blocked: int
    failed: int


async def broadcast_message(
    bot: Bot,
    user_ids: Sequence[int],
    *,
    kind: str,
    text: str = "",
    photo_file_id: str | None = None,
    delay_seconds: float | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> BroadcastResult:
    """Send a text/photo message to every user ID at ~20 messages/second.

    ``TelegramForbiddenError`` counts as blocked, ``TelegramBadRequest`` and
    other API errors count as failed; the loop always continues to the next
    recipient. Never raises for per-recipient errors.
    """
    ids = [int(user_id) for user_id in user_ids]
    delay = BROADCAST_DELAY_SECONDS if delay_seconds is None else delay_seconds
    sent = 0
    blocked = 0
    failed = 0

    for index, user_id in enumerate(ids):
        try:
            if kind == "photo":
                await bot.send_photo(
                    chat_id=user_id,
                    photo=photo_file_id or "",
                    caption=text or None,
                    parse_mode="HTML",
                )
            else:
                await bot.send_message(
                    chat_id=user_id,
                    text=text,
                    parse_mode="HTML",
                )
            sent += 1
        except TelegramForbiddenError:
            blocked += 1
            logger.info("Broadcast skipped blocked user %s", user_id)
        except TelegramBadRequest as exc:
            failed += 1
            logger.warning("Broadcast bad request for user %s: %s", user_id, exc)
        except TelegramAPIError as exc:
            failed += 1
            logger.warning("Broadcast API error for user %s: %s", user_id, exc)
        except Exception:  # noqa: BLE001 - broadcast must continue
            failed += 1
            logger.exception("Unexpected broadcast error for user %s", user_id)

        if delay > 0 and index < len(ids) - 1:
            await sleep(delay)

    return BroadcastResult(
        total=len(ids), sent=sent, blocked=blocked, failed=failed
    )
