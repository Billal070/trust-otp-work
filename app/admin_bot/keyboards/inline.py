"""Inline keyboards for the admin panel (every sub-menu has 🔙 Back)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.admin_bot.constants import (
    BTN_BACK,
    BTN_CANCEL,
    BTN_REFRESH,
    BTN_REPLY,
    CB_ADMIN_HOME,
    CB_BROADCAST_CANCEL,
    CB_BROADCAST_SEND,
    CB_BROADCAST_START,
    CB_CANCEL,
    CB_DASH_REFRESH,
    CB_DASHBOARD,
    CB_NUMBERS,
    CB_RANGES,
    CB_RANGE_CONFIRM_PREFIX,
    CB_RANGE_DELETE_PREFIX,
    CB_RANGE_LABEL_PREFIX,
    CB_SET_GROUP,
    CB_SET_MIN_WITHDRAW,
    CB_SET_NUMBERS_PER_ALLOC,
    CB_SET_OTP_GROUP_URL,
    CB_SET_REWARD,
    CB_SET_SERVICES,
    CB_SET_SERVICE_ADD,
    CB_SET_SERVICE_DELETE_PREFIX,
    CB_SET_WELCOME,
    CB_SETTINGS,
    CB_SOURCE_TOGGLE,
    CB_SUPPORT_REPLY_CANCEL,
    CB_SUPPORT_REPLY_PREFIX,
    CB_SYNC_NOW,
    CB_TOGGLE_CREDIT,
    CB_TOGGLE_MAINTENANCE,
    CB_UPLOAD,
    CB_UPLOAD_ALL,
    CB_UPLOAD_SERVICE_PREFIX,
    CB_USERS_SEARCH,
    CB_USER_ADD_PREFIX,
    CB_USER_BAN_PREFIX,
    CB_USER_CUT_PREFIX,
    CB_USER_RELEASE_PREFIX,
    CB_USER_VIEW_PREFIX,
    CB_WD_APPROVE_PREFIX,
    CB_WD_REJECT_PREFIX,
    MAX_BUTTON_TEXT,
)
from app.db.repositories.number_repo import RangeStock
from app.services.settings_service import BotSettings
from app.utils import service_label, truncate


def _button(
    text: str, callback_data: str, style: str | None = None
) -> InlineKeyboardButton:
    if style is None:
        return InlineKeyboardButton(text=text, callback_data=callback_data)
    return InlineKeyboardButton(
        text=text, callback_data=callback_data, style=style
    )


def back_button(callback_data: str = CB_ADMIN_HOME) -> InlineKeyboardButton:
    return _button(BTN_BACK, callback_data, "danger")


def home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button("📊 Dashboard", CB_DASHBOARD, "primary")]]
    )


def back_home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[back_button(CB_ADMIN_HOME)]])


def dashboard_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_REFRESH, CB_DASH_REFRESH, "success")],
            [back_button(CB_ADMIN_HOME)],
        ]
    )


def numbers_keyboard(settings: BotSettings) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("🔄 Sync Now", CB_SYNC_NOW, "success")],
            [_button("🔀 Source: cdrs / generated", CB_SOURCE_TOGGLE, "primary")],
            [_button("📤 Upload Numbers", CB_UPLOAD, "primary")],
            [_button("📋 Ranges & Stock", CB_RANGES, "primary")],
            [back_button(CB_ADMIN_HOME)],
        ]
    )


def upload_services_keyboard(services: Sequence[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for index, name in enumerate(services):
        rows.append(
            [
                _button(
                    truncate(service_label(name), MAX_BUTTON_TEXT),
                    f"{CB_UPLOAD_SERVICE_PREFIX}{index}",
                    "primary",
                )
            ]
        )
    rows.append([_button("🌐 All Services (Generic)", CB_UPLOAD_ALL, "primary")])
    rows.append([back_button(CB_NUMBERS)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def upload_cancel_keyboard(back_callback: str = CB_UPLOAD) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(BTN_BACK, back_callback, "danger"),
                _button(BTN_CANCEL, CB_CANCEL, "danger"),
            ]
        ]
    )


def numbers_result_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("📱 Numbers & Sync", CB_NUMBERS, "primary")],
            [back_button(CB_ADMIN_HOME)],
        ]
    )


def ranges_keyboard(
    stocks: Sequence[RangeStock], labels: Mapping[str, str] | None = None
) -> InlineKeyboardMarkup:
    custom = labels or {}
    rows: list[list[InlineKeyboardButton]] = []
    for stock in stocks:
        display = custom.get(stock.range_name, stock.range_name)
        rows.append(
            [
                _button(
                    truncate(f"✏️ Edit Label · {display}", MAX_BUTTON_TEXT),
                    f"{CB_RANGE_LABEL_PREFIX}{stock.key}",
                    "primary",
                ),
                _button(
                    truncate(f"🗑️ Delete · {stock.range_name}", MAX_BUTTON_TEXT),
                    f"{CB_RANGE_DELETE_PREFIX}{stock.key}",
                    "danger",
                ),
            ]
        )
    rows.append([back_button(CB_NUMBERS)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def range_delete_confirm_keyboard(range_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "✅ Confirm Delete",
                    f"{CB_RANGE_CONFIRM_PREFIX}{range_key}",
                    "danger",
                )
            ],
            [
                _button("❌ Cancel", CB_RANGES, "danger"),
                back_button(CB_ADMIN_HOME),
            ],
        ]
    )


def withdraw_action_keyboard(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "✅ Approve", f"{CB_WD_APPROVE_PREFIX}{request_id}", "success"
                ),
                _button(
                    "❌ Reject & Refund",
                    f"{CB_WD_REJECT_PREFIX}{request_id}",
                    "danger",
                ),
            ]
        ]
    )


def withdraw_list_back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[back_button(CB_ADMIN_HOME)]])


def admin_ticket_keyboard(ticket_id: int, user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    BTN_REPLY,
                    f"{CB_SUPPORT_REPLY_PREFIX}{ticket_id}:{user_id}",
                    "primary",
                )
            ]
        ]
    )


def support_list_back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[back_button(CB_ADMIN_HOME)]])


def support_reply_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_CANCEL, CB_SUPPORT_REPLY_CANCEL, "danger")]
        ]
    )


def user_search_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_CANCEL, CB_CANCEL, "danger"), back_button(CB_ADMIN_HOME)]
        ]
    )


def user_card_keyboard(
    user_id: int, *, is_banned: bool, has_locked: bool
) -> InlineKeyboardMarkup:
    ban_label = "✅ Unban" if is_banned else "🚫 Ban"
    rows: list[list[InlineKeyboardButton]] = [
        [
            _button("➕ Add Balance", f"{CB_USER_ADD_PREFIX}{user_id}", "success"),
            _button("➖ Cut Balance", f"{CB_USER_CUT_PREFIX}{user_id}", "danger"),
        ],
        [
            _button(
                ban_label,
                f"{CB_USER_BAN_PREFIX}{user_id}",
                "success" if is_banned else "danger",
            )
        ],
        [
            _button(
                "🔓 Release Number",
                f"{CB_USER_RELEASE_PREFIX}{user_id}",
                "primary",
            )
        ],
        [_button(BTN_REFRESH, f"{CB_USER_VIEW_PREFIX}{user_id}", "primary")],
        [
            _button("🔍 Search Again", CB_USERS_SEARCH, "primary"),
            back_button(CB_ADMIN_HOME),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def balance_input_keyboard(back_callback: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(BTN_BACK, back_callback, "danger"),
                _button(BTN_CANCEL, CB_CANCEL, "danger"),
            ]
        ]
    )


def fsm_cancel_keyboard(back_callback: str | None = None) -> InlineKeyboardMarkup:
    row: list[InlineKeyboardButton] = []
    if back_callback is not None:
        row.append(_button(BTN_BACK, back_callback, "danger"))
    row.append(_button(BTN_CANCEL, CB_CANCEL, "danger"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def settings_keyboard(settings: BotSettings) -> InlineKeyboardMarkup:
    credit_state = "ON" if settings.credit_on_pending else "OFF"
    maintenance_state = "ON" if settings.maintenance_mode else "OFF"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("💰 OTP Reward (BDT)", CB_SET_REWARD, "primary"),
                _button("💸 Min Withdraw (BDT)", CB_SET_MIN_WITHDRAW, "primary"),
            ],
            [_button("🧩 Manage Services", CB_SET_SERVICES, "primary")],
            [
                _button(
                    "🔢 Numbers Per Allocation",
                    CB_SET_NUMBERS_PER_ALLOC,
                    "primary",
                )
            ],
            [_button("📝 Welcome Message", CB_SET_WELCOME, "primary")],
            [_button("📢 OTP Group ID", CB_SET_GROUP, "primary")],
            [_button("🔗 OTP Group Link", CB_SET_OTP_GROUP_URL, "primary")],
            [
                _button(
                    f"⏳ Credit on Pending: {credit_state}",
                    CB_TOGGLE_CREDIT,
                    "success",
                )
            ],
            [
                _button(
                    f"🛠️ Maintenance Mode: {maintenance_state}",
                    CB_TOGGLE_MAINTENANCE,
                    "success",
                )
            ],
            [back_button(CB_ADMIN_HOME)],
        ]
    )


def services_manage_keyboard(services: Sequence[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for index, name in enumerate(services):
        rows.append(
            [
                _button(
                    truncate(f"➖ Remove Service: {name}", MAX_BUTTON_TEXT),
                    f"{CB_SET_SERVICE_DELETE_PREFIX}{index}",
                    "danger",
                )
            ]
        )
    rows.append([_button("➕ Add Service", CB_SET_SERVICE_ADD, "success")])
    rows.append([back_button(CB_SETTINGS)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def broadcast_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button(BTN_CANCEL, CB_BROADCAST_CANCEL, "danger")]]
    )


def broadcast_preview_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("✅ Send to All Users", CB_BROADCAST_SEND, "success")],
            [_button(BTN_CANCEL, CB_BROADCAST_CANCEL, "danger")],
        ]
    )


def broadcast_done_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("📢 New Broadcast", CB_BROADCAST_START, "primary")],
            [back_button(CB_ADMIN_HOME)],
        ]
    )
