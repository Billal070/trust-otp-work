"""Last-resort handlers for unmatched text/callbacks and unexpected errors."""

from __future__ import annotations

from aiogram import Router
from aiogram.types import CallbackQuery, ErrorEvent, Message

from app.user_bot.keyboards.reply import main_menu_keyboard
from app.user_bot.utils import answer_callback

router = Router(name="fallback")

FALLBACK_TEXT = (
    "🤔 <b>I didn't understand that.</b>\n\n"
    "Please use the menu buttons below to continue."
)


@router.message()
async def fallback_message(message: Message) -> None:
    await message.answer(
        FALLBACK_TEXT,
        reply_markup=main_menu_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query()
async def fallback_callback(call: CallbackQuery) -> None:
    await answer_callback(
        call, "⚠️ This button is no longer active. Please use the menu.", show_alert=False
    )


async def error_handler(event: ErrorEvent) -> bool:
    """Log unhandled exceptions with tracebacks and notify the user politely.

    Registered on the root user-bot router so errors from every child router
    propagate here.
    """
    import logging

    logger = logging.getLogger(__name__)
    exc = event.exception
    if exc is not None:
        logger.error(
            "Unhandled update error: %s",
            exc,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
    else:  # pragma: no cover
        logger.error("Unhandled update error without exception object")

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
        logger.debug("Could not notify user about error", exc_info=True)
    return True
