"""Admin main-menu reply keyboard (every button is explicitly styled)."""

from __future__ import annotations

from aiogram.types import ReplyKeyboardMarkup

from app.admin_bot.constants import (
    ADMIN_MENU_ROWS,
    BTN_AUDIT,
    BTN_BROADCAST,
    BTN_DASHBOARD,
    BTN_NUMBERS,
    BTN_SETTINGS,
    BTN_SUPPORT_TICKETS,
    BTN_USERS,
    BTN_WITHDRAWS,
)
from app.button_styles import styled_reply_btn

ADMIN_MENU_STYLES: dict[str, str] = {
    BTN_DASHBOARD: "primary",
    BTN_NUMBERS: "primary",
    BTN_WITHDRAWS: "success",
    BTN_USERS: "primary",
    BTN_SETTINGS: "primary",
    BTN_BROADCAST: "success",
    BTN_SUPPORT_TICKETS: "danger",
    BTN_AUDIT: "primary",
}


def admin_main_menu_keyboard(
    allowed_labels: set[str] | None = None,
) -> ReplyKeyboardMarkup:
    # is_persistent=False enables the client's hide/show keyboard toggle.
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                styled_reply_btn(label, ADMIN_MENU_STYLES.get(label, "primary"))
                for label in row
                if allowed_labels is None or label in allowed_labels
            ]
            for row in ADMIN_MENU_ROWS
            if any(
                allowed_labels is None or label in allowed_labels
                for label in row
            )
        ],
        resize_keyboard=True,
        is_persistent=False,
        one_time_keyboard=False,
        input_field_placeholder="Choose an admin option…",
    )
