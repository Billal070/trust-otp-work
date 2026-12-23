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
    *,
    action_keyboard: InlineKeyboardMarkup | None = None,
    fallback_bot: Bot | None = None,
    settings=None,
) -> list[tuple[int, int]]:
    """Send a new withdraw request to every admin.

    ``bot`` is the preferred delivery bot (the admin bot when configured,
    otherwise the user bot). When ``action_keyboard`` is provided the admin
    panel's Approve / Reject & Refund buttons are attached. If the primary
    bot cannot deliver to any admin and ``fallback_bot`` is given, delivery is
    retried through the fallback bot.
    """
    if settings is not None:
        from app.config import get_settings
        from app.services.admin_rbac import resolve_alert_recipients

        admin_ids = resolve_alert_recipients(
            get_settings(), settings, "withdrawals"
        )
    text = build_withdraw_admin_card(request, user)
    delivered = await send_admin_message(bot, admin_ids, text, action_keyboard)
    if not delivered and fallback_bot is not None and fallback_bot is not bot:
        # The admin-panel buttons are only handled by the admin bot, so the
        # fallback notification uses the plain Phase 1 card without them.
        logger.warning(
            "Withdraw notification could not be delivered via the admin bot; "
            "retrying through the user bot"
        )
        delivered = await send_admin_message(fallback_bot, admin_ids, text, None)
    return delivered
