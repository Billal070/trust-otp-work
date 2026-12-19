"""Persistent main-menu reply keyboard."""

from __future__ import annotations

from aiogram.types import ReplyKeyboardMarkup

from app.button_styles import styled_reply_btn
from app.user_bot.constants import (
    BTN_BALANCE,
    BTN_GET_NUMBER,
    BTN_LEADERBOARD,
    BTN_LIVE_TRAFFIC,
    BTN_SUPPORT,
)


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    # is_persistent=False lets Telegram clients show the hide/show toggle so
    # users can collapse the keyboard and slide it back up.
    return ReplyKeyboardMarkup(
        keyboard=[
            [styled_reply_btn(BTN_GET_NUMBER, "primary")],
            [
                styled_reply_btn(BTN_LIVE_TRAFFIC, "primary"),
                styled_reply_btn(BTN_BALANCE, "success"),
            ],
            [
                styled_reply_btn(BTN_LEADERBOARD, "primary"),
                styled_reply_btn(BTN_SUPPORT, "success"),
            ],
        ],
        resize_keyboard=True,
        is_persistent=False,
        one_time_keyboard=False,
        input_field_placeholder="Choose an option from the menu…",
    )
