"""User-bot helpers: safe callback answers, safe edits, small formatters."""

from __future__ import annotations

import logging
import re

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, User as TgUser, Message

from app.utils import esc, full_name_from_telegram, truncate

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")


def telegram_full_name(tg_user: TgUser) -> str:
    return full_name_from_telegram(
        tg_user.first_name, tg_user.last_name, tg_user.username, str(tg_user.id)
    )


def plain_text_for_alert(html_text: str, limit: int = 190) -> str:
    plain = _TAG_RE.sub("", html_text)
    plain = (
        plain.replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&#x27;", "'")
        .replace("&quot;", '"')
    )
    return truncate(" ".join(plain.split()), limit)


async def answer_callback(
    call: CallbackQuery, text: str | None = None, *, show_alert: bool = False
) -> None:
    """Answer a callback query without letting an expired query crash a handler."""
    try:
        if show_alert and text:
            text = plain_text_for_alert(text, 190)
        await call.answer(text=text, show_alert=show_alert)
    except TelegramAPIError:
        logger.debug("Callback query answer failed", exc_info=True)


async def safe_edit(
    call: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Edit the callback's message, falling back to a fresh message."""
    message: Message | None = call.message if isinstance(call.message, Message) else None
    if message is not None:
        try:
            await message.edit_text(
                text,
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return
            logger.debug("edit_text failed (%s); sending a new message", exc)
        except TelegramAPIError:
            logger.debug("edit_text failed; sending a new message", exc_info=True)

    try:
        if message is not None:
            await message.answer(text, reply_markup=reply_markup, parse_mode="HTML")
        else:
            await call.bot.send_message(
                chat_id=call.from_user.id,
                text=text,
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
    except TelegramAPIError:
        logger.warning("Could not render callback screen", exc_info=True)


def display_user(user_id: int, username: str | None, full_name: str | None) -> str:
    """Readable, escaped user label for admin notifications."""
    name = (full_name or "Unnamed user").strip() or "Unnamed user"
    handle = f" (@{username})" if username else ""
    return f"{esc(name)}{esc(handle)} · <code>{user_id}</code>"


def method_emoji(method: str) -> str:
    return {
        "bKash": "🩷",
        "Nagad": "🧡",
        "Binance": "💛",
    }.get(method, "💳")


def status_emoji(status: str) -> str:
    return {
        "pending": "⏳",
        "approved": "✅",
        "rejected": "❌",
    }.get(status, "ℹ️")


def format_signup_date(value) -> str:
    from app.utils import format_utc

    return format_utc(value)
