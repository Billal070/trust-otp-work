"""Persistent main-menu reply keyboard."""

from __future__ import annotations

from aiogram.types import ReplyKeyboardMarkup

from app.button_styles import styled_reply_btn
from app.premium_emoji_data import BONUS_BTN_EMOJI_ID, REFER_BTN_EMOJI_ID
from app.user_bot.constants import (
    BTN_BALANCE,
    BTN_BONUS,
    BTN_GET_NUMBER,
    BTN_LEADERBOARD,
    BTN_LIVE_TRAFFIC,
    BTN_REFER,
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
                styled_reply_btn(BTN_LEADERBOARD, "primary"),
            ],
            [
                styled_reply_btn(BTN_BALANCE, "success"),
                styled_reply_btn(
                    BTN_REFER,
                    "primary",
                    icon_custom_emoji_id=REFER_BTN_EMOJI_ID,
                ),
            ],
            [
                styled_reply_btn(
                    BTN_BONUS,
                    "success",
                    icon_custom_emoji_id=BONUS_BTN_EMOJI_ID,
                ),
                styled_reply_btn(BTN_SUPPORT, "success"),
            ],
        ],
        resize_keyboard=True,
        is_persistent=False,
        one_time_keyboard=False,
        input_field_placeholder="Choose an option from the menu…",
    )
