"""Shared Telegram Bot API 9.4 button-style helpers.

Standing project rule
---------------------
Every button added to the User Bot or the Admin Bot **must** declare an
explicit ``style`` of ``primary``, ``success`` or ``danger``.  Never create a
bare ``InlineKeyboardButton`` / ``KeyboardButton``: use
:func:`styled_inline_btn` / :func:`styled_reply_btn` instead.  The admin test
suite walks every keyboard builder and fails on any unstyled button.
"""

from __future__ import annotations

from typing import Any, Literal

from aiogram.types import InlineKeyboardButton, KeyboardButton

from app.emojis import button_icon

ButtonStyleValue = Literal["primary", "success", "danger"]

PRIMARY: ButtonStyleValue = "primary"
SUCCESS: ButtonStyleValue = "success"
DANGER: ButtonStyleValue = "danger"

ALL_BUTTON_STYLES: frozenset[str] = frozenset({PRIMARY, SUCCESS, DANGER})


def _validate_style(style: str) -> ButtonStyleValue:
    if style not in ALL_BUTTON_STYLES:
        raise ValueError(
            f"Unsupported button style {style!r}; use primary, success or danger"
        )
    return style  # type: ignore[return-value]


def styled_inline_btn(
    text: str,
    style: ButtonStyleValue | str,
    *,
    callback_data: str | None = None,
    url: str | None = None,
    copy_text: Any = None,
    icon_custom_emoji_id: str | None = None,
    preserve_text_emoji: bool = False,
    **kwargs: Any,
) -> InlineKeyboardButton:
    """Build an inline button with a mandatory semantic style.

    A leading mapped Unicode emoji is moved to ``icon_custom_emoji_id`` and
    stripped from the label (unless the label is emoji-only). An explicit
    ``icon_custom_emoji_id`` takes priority over that extraction while the
    label is still cleaned.
    """
    if preserve_text_emoji:
        clean_text, leading_icon = text, None
    else:
        clean_text, leading_icon = button_icon(text)
    return InlineKeyboardButton(
        text=clean_text,
        style=_validate_style(style),
        callback_data=callback_data,
        url=url,
        copy_text=copy_text,
        icon_custom_emoji_id=icon_custom_emoji_id or leading_icon,
        **kwargs,
    )


def styled_reply_btn(
    text: str,
    style: ButtonStyleValue | str,
    *,
    icon_custom_emoji_id: str | None = None,
) -> KeyboardButton:
    """Build a reply-keyboard button with a mandatory semantic style."""
    clean_text, leading_icon = button_icon(text)
    return KeyboardButton(
        text=clean_text,
        style=_validate_style(style),
        icon_custom_emoji_id=icon_custom_emoji_id or leading_icon,
    )
