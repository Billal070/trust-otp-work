"""Persistent main-menu reply keyboard."""

from __future__ import annotations

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

from app.user_bot.constants import (
    BTN_BALANCE,
    BTN_GET_NUMBER,
    BTN_LEADERBOARD,
    BTN_LIVE_TRAFFIC,
    BTN_SUPPORT,
)


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_GET_NUMBER)],
            [
                KeyboardButton(text=BTN_LIVE_TRAFFIC),
                KeyboardButton(text=BTN_BALANCE),
            ],
            [
                KeyboardButton(text=BTN_LEADERBOARD),
                KeyboardButton(text=BTN_SUPPORT),
            ],
        ],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Choose an option from the menu…",
    )
