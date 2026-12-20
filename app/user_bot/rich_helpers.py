"""Shared RichText helpers for Premium custom-emoji nodes."""

from __future__ import annotations

from aiogram.types import RichTextBold, RichTextCustomEmoji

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


def rich_emoji_label(
    emoji_or_id: str, label: str, bold: bool = True
):
    """Concatenate ``[custom emoji, " ", label]`` as a RichText array."""
    emoji_id, fallback = _resolve_emoji(emoji_or_id)
    node = rich_custom_emoji(emoji_id, fallback)
    label_node = RichTextBold(text=label) if bold else label
    return [node, " ", label_node]
