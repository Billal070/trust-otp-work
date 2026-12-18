"""Admin notification helpers (withdraw alerts, support cards)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardMarkup

from app.db.models import User, WithdrawRequest
from app.user_bot.views import build_withdraw_admin_card

logger = logging.getLogger(__name__)


async def send_admin_message(
    bot: Bot,
    admin_ids: Sequence[int],
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> list[tuple[int, int]]:
    """Send one HTML message to every admin; returns ``(admin_id, message_id)``.

    Never raises: a blocked admin or empty ADMIN_IDS must not break a user's
    withdrawal/support flow.
    """
    delivered: list[tuple[int, int]] = []
    unique_ids = list(dict.fromkeys(int(i) for i in admin_ids))
    if not unique_ids:
        logger.warning(
            "ADMIN_IDS is empty; an admin notification could not be delivered"
        )
        return delivered

    for admin_id in unique_ids:
        try:
            try:
                sent = await bot.send_message(
                    chat_id=admin_id,
                    text=text,
                    reply_markup=reply_markup,
                    parse_mode="HTML",
                )
            except TelegramRetryAfter as exc:
                wait_seconds = max(1.0, float(getattr(exc, "retry_after", 1.0)))
                logger.warning(
                    "Flood limit sending admin notification to %s; waiting %.1fs",
                    admin_id,
                    wait_seconds,
                )
                await asyncio.sleep(wait_seconds + 0.5)
                sent = await bot.send_message(
                    chat_id=admin_id,
                    text=text,
                    reply_markup=reply_markup,
                    parse_mode="HTML",
                )
            message_id = getattr(sent, "message_id", None)
            if isinstance(message_id, int):
                delivered.append((admin_id, message_id))
        except TelegramForbiddenError:
            logger.warning(
                "Admin %s has not started the user bot or has blocked it; "
                "notification skipped",
                admin_id,
            )
        except TelegramAPIError as exc:
            logger.warning("Could not notify admin %s: %s", admin_id, exc)
        except Exception:  # noqa: BLE001
            logger.exception("Unexpected error notifying admin %s", admin_id)
    return delivered


async def notify_admins_withdraw(
    bot: Bot,
    admin_ids: Sequence[int],
    request: WithdrawRequest,
    user: User | None,
) -> list[tuple[int, int]]:
    return await send_admin_message(
        bot, admin_ids, build_withdraw_admin_card(request, user)
    )
