"""Shared RichText helpers for Premium custom-emoji nodes."""

from __future__ import annotations

from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText
from aiogram.types import (
    InlineKeyboardMarkup,
    InputRichMessage,
    RichTextBold,
    RichTextCustomEmoji,
)

from app.config import get_settings
from app.emojis import PREMIUM_EMOJI_MAP

NEUTRAL_FALLBACK = "🔹"


def rich_custom_emoji(custom_emoji_id: str | None, fallback: str):
    """Return a validated RichText custom-emoji node, or plain fallback."""
    if get_settings().premium_emojis_enabled and custom_emoji_id:
        return RichTextCustomEmoji(
            custom_emoji_id=str(custom_emoji_id),
            alternative_text=fallback or NEUTRAL_FALLBACK,
        )
    return fallback


def _resolve_emoji(emoji_or_id: str) -> tuple[str | None, str]:
    raw = (emoji_or_id or "").strip()
    if raw.isdigit():
        return raw, NEUTRAL_FALLBACK
    return PREMIUM_EMOJI_MAP.get(raw), raw


@dataclass(frozen=True, slots=True)
class RichEditResult:
    updated: bool
    error: str | None = None


async def edit_rich_or_html(
    bot: Bot,
    *,
    chat_id: int,
    message_id: int,
    rich_message: InputRichMessage,
    fallback_html: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> RichEditResult:
    """Edit one RichMessage in place; never sends or deletes a message.

    ``EditMessageText`` replaces the whole message content, so the caller must
    pass a complete freshly built ``InputRichMessage``. ``text`` is omitted.
    """
    try:
        await bot(
            EditMessageText(
                chat_id=chat_id,
                message_id=message_id,
                rich_message=rich_message,
                reply_markup=reply_markup,
            )
        )
        return RichEditResult(updated=True)
    except TelegramBadRequest as exc:
        error = str(exc)
        lowered = error.lower()
        if "message is not modified" in lowered:
            return RichEditResult(updated=False)
        if "message can't be edited" in lowered or "message to edit not found" in lowered:
            return RichEditResult(updated=False, error=error)

        # Rich payload rejected: keep the SAME message id and send HTML.
        try:
            await bot(
                EditMessageText(
                    chat_id=chat_id,
                    message_id=message_id,
                    text=fallback_html,
                    parse_mode="HTML",
                    reply_markup=reply_markup,
                )
            )
            return RichEditResult(updated=True)
        except TelegramBadRequest as fallback_exc:
            fallback_error = str(fallback_exc)
            if "message is not modified" in fallback_error.lower():
                return RichEditResult(updated=False)
            return RichEditResult(updated=False, error=fallback_error)


def rich_emoji_label(
    emoji_or_id: str, label: str, bold: bool = True
):
    """Concatenate ``[custom emoji, " ", label]`` as a RichText array."""
    emoji_id, fallback = _resolve_emoji(emoji_or_id)
    node = rich_custom_emoji(emoji_id, fallback)
    label_node = RichTextBold(text=label) if bold else label
    return [node, " ", label_node]
