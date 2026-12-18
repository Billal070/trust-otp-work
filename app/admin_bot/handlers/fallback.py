"""Last-resort admin-bot handlers for unmatched updates and errors."""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.types import CallbackQuery, ErrorEvent, Message

from app.admin_bot.keyboards.reply import admin_main_menu_keyboard
from app.user_bot.utils import answer_callback

logger = logging.getLogger(__name__)
router = Router(name="admin_fallback")

FALLBACK_TEXT = (
    "🤔 <b>I didn't understand that.</b>\n\n"
    "Please use the admin menu buttons below to continue."
)


@router.message()
async def fallback_message(message: Message) -> None:
    await message.answer(
        FALLBACK_TEXT,
        reply_markup=admin_main_menu_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query()
async def fallback_callback(call: CallbackQuery) -> None:
    await answer_callback(
        call,
        "⚠️ This button is no longer active. Please use the admin menu.",
        show_alert=False,
    )


async def error_handler(event: ErrorEvent) -> bool:
    """Log unhandled admin-bot errors and notify the admin politely."""
    exc = event.exception
    if exc is not None:
        logger.error(
            "Unhandled admin update error: %s",
            exc,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
    else:  # pragma: no cover
        logger.error("Unhandled admin update error without exception object")

    update = getattr(event, "update", None)
    try:
        if update is not None:
            if update.callback_query is not None:
                await answer_callback(
                    update.callback_query,
                    "⚠️ Something went wrong. Please try again.",
                    show_alert=True,
                )
            elif update.message is not None and update.message.from_user is not None:
                await update.message.answer(
                    "⚠️ <b>Something went wrong.</b>\n\nPlease try again in a moment.",
                    parse_mode="HTML",
                )
    except Exception:  # noqa: BLE001 - error handler must never raise
        logger.debug("Could not notify admin about error", exc_info=True)
    return True
