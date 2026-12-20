"""Inline keyboards — every sub-menu carries a 🔙 Back button."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from app.button_styles import styled_inline_btn
from app.db.models import Number, WithdrawMethod
from app.emojis import get_service_custom_emoji_id
from app.db.repositories.number_repo import RangeOption
from app.services.settings_service import BotSettings
from app.user_bot.constants import (
    BTN_BACK,
    BTN_BACK_COUNTRY,
    BTN_CANCEL,
    BTN_CHANGE_NUMBER,
    BTN_COUNTRY,
    BTN_REFRESH,
    BTN_RELEASE_NUMBER,
    BTN_REPLY,
    BTN_SELECT_SERVICE,
    BTN_VIEW_OTP,
    BTN_WITHDRAW,
    BTN_WITHDRAW_HISTORY,
    CB_CHANGE_PREFIX,
    CB_COUNTRY_PREFIX,
    CB_HOME,
    CB_NAV_BALANCE,
    CB_REFER,
    CB_RANGE_PREFIX,
    CB_REFRESH_LEADERBOARD,
    CB_REFRESH_TRAFFIC,
    CB_RELEASE,
    CB_SERVICES,
    CB_SERVICE_PREFIX,
    CB_SUPPORT_CANCEL,
    CB_SUPPORT_REPLY_CANCEL,
    CB_SUPPORT_REPLY_PREFIX,
    CB_VIEW_OTP,
    CB_WITHDRAW_BACK_ACCOUNT,
    CB_WITHDRAW_BACK_METHOD,
    CB_WITHDRAW_CANCEL,
    CB_WITHDRAW_HISTORY,
    CB_WITHDRAW_HISTORY_REFRESH,
    CB_WITHDRAW_METHOD_PREFIX,
    CB_WITHDRAW_START,
    MAX_BUTTON_TEXT,
)
from app.utils import format_msisdn, service_label, split_leading_flag, truncate


def _button(
    text: str, callback_data: str, style: str
) -> InlineKeyboardButton:
    return styled_inline_btn(text, style, callback_data=callback_data)


def back_button(callback_data: str = CB_HOME) -> InlineKeyboardButton:
    return _button(BTN_BACK, callback_data, "danger")


def home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button(BTN_SELECT_SERVICE, CB_SERVICES, "primary")]]
    )


def services_keyboard(services: Sequence[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for index, service_name in enumerate(services):
        rows.append(
            [
                styled_inline_btn(
                    truncate(service_label(service_name), MAX_BUTTON_TEXT),
                    "primary",
                    callback_data=f"{CB_SERVICE_PREFIX}{index}",
                    icon_custom_emoji_id=get_service_custom_emoji_id(
                        service_name
                    ),
                )
            ]
        )
    rows.append([back_button(CB_HOME)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def ranges_keyboard(
    service_index: int,
    ranges: Sequence[RangeOption],
    labels: Mapping[str, str] | None = None,
    rates: Mapping[str, Decimal] | None = None,
) -> InlineKeyboardMarkup:
    """Country grid: two custom-labelled range buttons per row."""
    custom = labels or {}
    custom_rates = rates or {}
    buttons = [
        _button(
            truncate(
                f"{custom.get(option.range_name, option.range_name)} • "
                f"{custom_rates.get(option.range_name, Decimal('0.00')):.2f}৳",
                MAX_BUTTON_TEXT,
            ),
            f"{CB_RANGE_PREFIX}{service_index}:{option.key}",
            "primary",
        )
        for option in ranges
    ]
    rows: list[list[InlineKeyboardButton]] = [
        buttons[index : index + 2] for index in range(0, len(buttons), 2)
    ]
    rows.append([_button(BTN_BACK_COUNTRY, CB_SERVICES, "danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def number_keyboard(service_index: int, range_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    BTN_CHANGE_NUMBER,
                    f"{CB_CHANGE_PREFIX}{service_index}:{range_key}",
                    "danger",
                )
            ],
            [_button(BTN_RELEASE_NUMBER, CB_RELEASE, "primary")],
            [back_button(CB_SERVICES)],
        ]
    )


def numbers_keyboard(
    service_index: int,
    range_key: str,
    numbers: Sequence[Number],
    settings: BotSettings,
    *,
    display_label: str = "",
) -> InlineKeyboardMarkup:
    """Allocated numbers with tap-to-copy buttons plus country/OTP nav.

    Each number is a full-width ``copy_text`` button (one tap copies it to the
    clipboard). The navigation row returns to the same service's country grid
    and opens the OTP group (or alerts when no URL is configured).
    """
    flag, _ = split_leading_flag(display_label)
    rows: list[list[InlineKeyboardButton]] = []
    for number in numbers:
        text = format_msisdn(number.msisdn)
        label = f"{flag} {text}".strip() if flag else text
        rows.append(
            [
                styled_inline_btn(
                    truncate(label, 64),
                    "success",
                    copy_text=CopyTextButton(text=text),
                )
            ]
        )

    otp_button = (
        styled_inline_btn(BTN_VIEW_OTP, "primary", url=settings.otp_group_url)
        if settings.otp_group_url
        else _button(BTN_VIEW_OTP, CB_VIEW_OTP, "primary")
    )
    rows.append(
        [
            _button(BTN_COUNTRY, f"{CB_COUNTRY_PREFIX}{service_index}", "primary"),
            otp_button,
        ]
    )
    rows.append(
        [
            _button(
                BTN_CHANGE_NUMBER,
                f"{CB_CHANGE_PREFIX}{service_index}:{range_key}",
                "danger",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def released_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_SELECT_SERVICE, CB_SERVICES, "primary")],
            [back_button(CB_HOME)],
        ]
    )


def traffic_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_REFRESH, CB_REFRESH_TRAFFIC, "success")],
            [back_button(CB_HOME)],
        ]
    )


def balance_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_WITHDRAW, CB_WITHDRAW_START, "success")],
            [_button(BTN_WITHDRAW_HISTORY, CB_WITHDRAW_HISTORY, "primary")],
            [_button("⭐ Refer", CB_REFER, "success")],
            [back_button(CB_HOME)],
        ]
    )


def referral_keyboard(invite_link: str) -> InlineKeyboardMarkup:
    from urllib.parse import quote

    rows: list[list[InlineKeyboardButton]] = [
        [
            styled_inline_btn(
                "✅ Copy Invite Link",
                "success",
                copy_text=CopyTextButton(text=invite_link),
            )
        ]
    ]
    if invite_link:
        rows.append(
            [
                styled_inline_btn(
                    "📤 Share Link",
                    "primary",
                    url=f"https://t.me/share/url?url={quote(invite_link, safe='')}",
                )
            ]
        )
    rows.append([back_button(CB_NAV_BALANCE)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def withdraw_methods_keyboard(
    methods: Sequence[str] | None = None,
) -> InlineKeyboardMarkup:
    # Custom/admin-configured method names stay exactly as stored (no forced
    # emoji prefix).
    names = list(methods) if methods is not None else list(WithdrawMethod.ALL)
    buttons = [
        _button(
            name,
            f"{CB_WITHDRAW_METHOD_PREFIX}{name}",
            "primary",
        )
        for name in names
    ]
    rows: list[list[InlineKeyboardButton]] = [
        buttons[index : index + 2] for index in range(0, len(buttons), 2)
    ]
    rows.append([back_button(CB_NAV_BALANCE)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def withdraw_input_keyboard(back_callback: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(BTN_BACK, back_callback, "danger"),
                _button(BTN_CANCEL, CB_WITHDRAW_CANCEL, "danger"),
            ]
        ]
    )


def withdraw_history_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_REFRESH, CB_WITHDRAW_HISTORY_REFRESH, "success")],
            [back_button(CB_NAV_BALANCE)],
        ]
    )


def withdraw_submitted_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_WITHDRAW_HISTORY, CB_WITHDRAW_HISTORY, "primary")],
            [back_button(CB_NAV_BALANCE)],
        ]
    )


def leaderboard_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_REFRESH, CB_REFRESH_LEADERBOARD, "success")],
            [back_button(CB_HOME)],
        ]
    )


def support_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(BTN_BACK, CB_HOME, "danger"),
                _button(BTN_CANCEL, CB_SUPPORT_CANCEL, "danger"),
            ]
        ]
    )


def admin_reply_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_CANCEL, CB_SUPPORT_REPLY_CANCEL, "danger")]
        ]
    )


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


# Constants referenced by inline flows (kept here so handlers import one place).
__all__ = [
    "CB_WITHDRAW_BACK_ACCOUNT",
    "CB_WITHDRAW_BACK_METHOD",
    "admin_reply_prompt_keyboard",
    "admin_ticket_keyboard",
    "back_button",
    "balance_keyboard",
    "home_keyboard",
    "leaderboard_keyboard",
    "number_keyboard",
    "numbers_keyboard",
    "ranges_keyboard",
    "referral_keyboard",
    "released_keyboard",
    "services_keyboard",
    "support_prompt_keyboard",
    "traffic_keyboard",
    "withdraw_history_keyboard",
    "withdraw_input_keyboard",
    "withdraw_methods_keyboard",
    "withdraw_submitted_keyboard",
]
