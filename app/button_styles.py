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
    **kwargs: Any,
) -> InlineKeyboardButton:
    """Build an inline button with a mandatory semantic style."""
    return InlineKeyboardButton(
        text=text,
        style=_validate_style(style),
        callback_data=callback_data,
        url=url,
        copy_text=copy_text,
        **kwargs,
    )


def styled_reply_btn(
    text: str, style: ButtonStyleValue | str
) -> KeyboardButton:
    """Build a reply-keyboard button with a mandatory semantic style."""
    return KeyboardButton(text=text, style=_validate_style(style))
