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
from app.emojis import (
    get_payment_method_custom_emoji_id,
    get_service_custom_emoji_id,
)
from app.premium_emoji_data import BONUS_EMOJI_IDS, CHANGE_BTN_EMOJI_ID
from app.db.repositories.number_repo import RangeOption
from app.services.otp_formatting import (
    CALLING_CODE_TO_ISO,
    flag_from_iso,
    format_number_with_cc,
    split_country_code,
)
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
    CB_CC_TOGGLE,
    CB_CHANGE_PREFIX,
    CB_COUNTRY_PREFIX,
    CB_BONUS_CLAIM_PREFIX,
    CB_HOME,
    CB_NAV_BALANCE,
    CB_SET_WALLET,
    CB_WALLET_CANCEL,
    CB_WALLET_HISTORY,
    CB_WALLET_SET_METHOD_PREFIX,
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
from app.utils import service_label, split_leading_flag, truncate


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
    include_cc: bool = False,
) -> InlineKeyboardMarkup:
    """One full-width copy button per number plus OTP / CC / Change / Back."""
    calling_code, _ = (
        split_country_code(numbers[0].msisdn) if numbers else ("", "")
    )
    flag, _ = split_leading_flag(display_label)
    if not flag and calling_code:
        iso = CALLING_CODE_TO_ISO.get(calling_code)
        flag = flag_from_iso(iso) if iso else ""

    rows: list[list[InlineKeyboardButton]] = []
    for number in numbers:
        formatted = format_number_with_cc(
            number.msisdn, include_cc=include_cc
        )
        label = f"{flag} {formatted}".strip() if flag else formatted
        rows.append(
            [
                styled_inline_btn(
                    truncate(label, 64),
                    "success",
                    copy_text=CopyTextButton(text=formatted),
                )
            ]
        )

    otp_button = (
        styled_inline_btn(BTN_VIEW_OTP, "danger", url=settings.otp_group_url)
        if settings.otp_group_url
        else _button(BTN_VIEW_OTP, CB_VIEW_OTP, "danger")
    )
    action_row = [otp_button]
    if calling_code:
        if include_cc:
            action_row.append(
                _button(
                    f"➖ Remove CC | +{calling_code}",
                    CB_CC_TOGGLE,
                    "danger",
                )
            )
        else:
            action_row.append(
                _button(
                    f"➕ Add CC | +{calling_code}",
                    CB_CC_TOGGLE,
                    "success",
                )
            )
    rows.append(action_row)
    rows.append(
        [
            styled_inline_btn(
                "Change",
                "primary",
                callback_data=f"{CB_CHANGE_PREFIX}{service_index}:{range_key}",
                icon_custom_emoji_id=CHANGE_BTN_EMOJI_ID,
            ),
            _button(
                BTN_COUNTRY,
                f"{CB_COUNTRY_PREFIX}{service_index}",
                "primary",
            ),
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
            [_button("⏱️ Refresh", CB_REFRESH_TRAFFIC, "success")],
        ]
    )


def balance_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_WITHDRAW, CB_WITHDRAW_START, "success")],
            [_button(BTN_WITHDRAW_HISTORY, CB_WITHDRAW_HISTORY, "primary")],
            [back_button(CB_HOME)],
        ]
    )


def bonus_keyboard(status) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for state, title in (
        (status.daily, "Daily"),
        (status.weekly, "Weekly"),
    ):
        if not state.enabled:
            continue
        if state.claimed:
            label = f"{title} Bonus • Claimed"
            style = "primary"
            icon_id = BONUS_EMOJI_IDS["claimed"]
        elif state.otp_count >= state.target:
            label = f"Claim {title} Bonus (+৳{state.reward_bdt:.2f})"
            style = "success"
            icon_id = BONUS_EMOJI_IDS["header"]
        else:
            label = f"{title} Bonus • Ineligible"
            style = "danger"
            icon_id = BONUS_EMOJI_IDS["locked"]
        rows.append(
            [
                styled_inline_btn(
                    label,
                    style,
                    callback_data=f"{CB_BONUS_CLAIM_PREFIX}{state.bonus_type}",
                    icon_custom_emoji_id=icon_id,
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def referral_keyboard(invite_link: str) -> InlineKeyboardMarkup:
    from urllib.parse import quote

    copy_button = styled_inline_btn(
        "🔗 Copy Invite Link",
        "success",
        copy_text=CopyTextButton(text=invite_link),
    )
    first_row = [copy_button]
    if invite_link:
        first_row.append(
            styled_inline_btn(
                "🔗 Share Link",
                "primary",
                url=f"https://t.me/share/url?url={quote(invite_link, safe='')}",
            )
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            first_row,
            [back_button(CB_NAV_BALANCE)],
        ]
    )


def wallet_dashboard_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("⚙️ SET WALLET", CB_SET_WALLET, "success")],
            [
                _button("💵 WITHDRAW", CB_WITHDRAW_START, "danger"),
                _button("📊 HISTORY", CB_WALLET_HISTORY, "primary"),
            ],
        ]
    )


def set_wallet_methods_keyboard(
    methods: Sequence[tuple[str, str | None]],
) -> InlineKeyboardMarkup:
    """2-column method picker with Set / Not Set hints and brand icons."""
    buttons = [
        styled_inline_btn(
            f"{name} • {'Set' if saved else 'Not Set'}",
            "success" if saved else "primary",
            callback_data=f"{CB_WALLET_SET_METHOD_PREFIX}{name}",
            icon_custom_emoji_id=get_payment_method_custom_emoji_id(name),
        )
        for name, saved in methods
    ]
    rows: list[list[InlineKeyboardButton]] = [
        buttons[index : index + 2] for index in range(0, len(buttons), 2)
    ]
    rows.append([_button("❌ Back", CB_NAV_BALANCE, "danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def set_wallet_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button("❌ Cancel", CB_WALLET_CANCEL, "danger")]]
    )


def withdraw_missing_wallet_keyboard(method_name: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    f"⚙️ Set {method_name} Wallet",
                    f"{CB_WALLET_SET_METHOD_PREFIX}{method_name}",
                    "success",
                )
            ],
            [_button("🔙 Back", CB_NAV_BALANCE, "danger")],
        ]
    )


def wallet_history_back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button("🔙 Back", CB_NAV_BALANCE, "danger")]]
    )


def withdraw_methods_keyboard(
    methods: Sequence[str] | None = None,
) -> InlineKeyboardMarkup:
    # Custom/admin-configured method names stay exactly as stored (no forced
    # emoji prefix).
    names = list(methods) if methods is not None else list(WithdrawMethod.ALL)
    buttons = [
        styled_inline_btn(
            name,
            "primary",
            callback_data=f"{CB_WITHDRAW_METHOD_PREFIX}{name}",
            icon_custom_emoji_id=get_payment_method_custom_emoji_id(name),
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
            [_button("⏱️ Refresh", CB_REFRESH_LEADERBOARD, "success")],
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
