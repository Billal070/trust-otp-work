"""Inline keyboards for the admin panel.

Every button carries an explicit Bot API 9.4 ``style`` (primary/success/
danger) and every sub-menu has a Back button. Menus are grouped and paginated
so a single screen never dumps an unbounded wall of buttons.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from math import ceil

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from app.admin_bot.constants import (
    BTN_BACK,
    BTN_CANCEL,
    BTN_REFRESH,
    BTN_REPLY,
    CB_ADMIN_HOME,
    CB_AUDIT_BACK,
    CB_AUDIT_EDIT_COUNTRY,
    CB_AUDIT_EDIT_NUMBER,
    CB_AUDIT_EDIT_OTP,
    CB_AUDIT_EDIT_TARGET,
    CB_AUDIT_SEND_BOTH,
    CB_AUDIT_SEND_GROUP,
    CB_AUDIT_SEND_INBOX,
    CB_AUDIT_TOGGLE_CREDIT,
    CB_FJ_ADD,
    CB_FJ_BACK,
    CB_FJ_DELETE_CONFIRM_PREFIX,
    CB_FJ_DELETE_PREFIX,
    CB_FJ_EDIT_CHAT_PREFIX,
    CB_FJ_EDIT_TITLE_PREFIX,
    CB_FJ_EDIT_URL_PREFIX,
    CB_FJ_TOGGLE_PREFIX,
    CB_FILES,
    CB_FILES_CLEAR_CONFIRM,
    CB_FILES_CLEAR_LEGACY,
    CB_FILES_DELETE_CONFIRM_PREFIX,
    CB_FILES_DELETE_PREFIX,
    CB_FILES_EXPORT_PREFIX,
    CB_FILES_PANEL_PREFIX,
    CB_FILES_SERVICE_PREFIX,
    CB_FILES_SERVICE_SET_PREFIX,
    CB_FILES_UPLOAD,
    CB_FILES_UPLOAD_SVC_PREFIX,
    CB_FILES_VIEW_PREFIX,
    CB_FJ_VIEW_PREFIX,
    CB_FORCE_JOIN,
    CB_MA_ADD,
    CB_MA_ALERTS,
    CB_MA_ALERT_TOGGLE_PREFIX,
    CB_MA_REMOVE_CONFIRM_PREFIX,
    CB_MA_REMOVE_PREFIX,
    CB_MA_TOGGLE_PREFIX,
    CB_MA_VIEW_PREFIX,
    CB_MANAGE_ADMINS,
    CB_PANELS,
    CB_PANELS_AUTO,
    CB_PANELS_BD,
    CB_PANEL_CONTROL_PREFIX,
    CB_PANEL_FILTER_PREFIX,
    CB_PANEL_KEY_PREFIX,
    CB_PANEL_REMOVE_CONFIRM_PREFIX,
    CB_PANEL_REMOVE_PREFIX,
    CB_PANEL_SYNC_ALL,
    CB_PANEL_SYNC_PREFIX,
    CB_PANEL_TEST_PREFIX,
    CB_PANEL_TOGGLE_PREFIX,
    CB_BACKUP,
    CB_BACKUP_AUTO_TOGGLE,
    CB_BACKUP_CANCEL,
    CB_BACKUP_CONFIRM,
    CB_BACKUP_NOW,
    CB_BACKUP_RESTORE,
    CB_BONUS_EDIT_PREFIX,
    CB_BONUS_SETTINGS,
    CB_BONUS_TOGGLE_PREFIX,
    CB_BROADCAST_ADD_BUTTON,
    CB_BROADCAST_AUDIENCE_ACTIVE,
    CB_BROADCAST_AUDIENCE_ALL,
    CB_BROADCAST_CANCEL,
    CB_BROADCAST_SEND,
    CB_BROADCAST_SKIP_BUTTON,
    CB_BROADCAST_START,
    CB_BROADCAST_STOP,
    CB_CANCEL,
    CB_DASH_REFRESH,
    CB_DASHBOARD,
    CB_NUMBERS,
    CB_RANGES,
    CB_RANGES_FILTER_PREFIX,
    CB_RANGES_PAGE_PREFIX,
    CB_RANGE_CONFIRM_PREFIX,
    CB_RANGE_DELETE_PREFIX,
    CB_RANGE_DETAIL_PREFIX,
    CB_RANGE_LABEL_PREFIX,
    CB_RANGE_RATE_PREFIX,
    CB_RANGE_RATE_RESET_PREFIX,
    CB_RANGE_SERVICE_PREFIX,
    CB_RANGE_SERVICE_SET_PREFIX,
    CB_RAW_SETTINGS,
    CB_SET_GROUP,
    CB_SET_MIN_WITHDRAW,
    CB_SET_NUMBER_COOLDOWN,
    CB_SET_NUMBERS_PER_ALLOC,
    CB_SET_OTP_GROUP_URL,
    CB_SET_REWARD,
    CB_SET_SERVICES,
    CB_SET_SERVICE_ADD,
    CB_SET_SERVICE_DELETE_PREFIX,
    CB_SET_WELCOME,
    CB_SETTINGS,
    CB_SETTINGS_ALLOCATION,
    CB_SETTINGS_ECONOMY,
    CB_SETTINGS_GENERAL,
    CB_SOURCE_TOGGLE,
    CB_SUPPORT_CLOSE_PREFIX,
    CB_SUPPORT_LIST,
    CB_SUPPORT_PAGE_PREFIX,
    CB_SUPPORT_REPLY_CANCEL,
    CB_SUPPORT_REPLY_PREFIX,
    CB_SYNC_NOW,
    CB_TOGGLE_CREDIT,
    CB_TOGGLE_MAINTENANCE,
    CB_UPLOAD,
    CB_UPLOAD_ALL,
    CB_UPLOAD_SERVICE_PREFIX,
    CB_USERS_DIR,
    CB_USERS_EXPORT,
    CB_USERS_OPEN_PREFIX,
    CB_USERS_PAGE_NOOP,
    CB_USERS_PAGE_PREFIX,
    CB_USERS_MESSAGE_PREFIX,
    CB_USERS_SEARCH,
    CB_USERS_WITHDRAW_HISTORY_PREFIX,
    CB_USER_ADD_PREFIX,
    CB_USER_BAN_PREFIX,
    CB_USER_CUT_PREFIX,
    CB_USER_VIEW_PREFIX,
    CB_WD_ADMIN_APPROVE_PREFIX,
    CB_WD_ADMIN_APPROVE_TRX_PREFIX,
    CB_WD_ADMIN_REJECT_PREFIX,
    CB_WD_APPROVE_PREFIX,
    CB_WD_METHOD_ADD,
    CB_WD_METHOD_DELETE_PREFIX,
    CB_WD_METHOD_TOGGLE_PREFIX,
    CB_WD_METHODS,
    CB_WD_PAUSE,
    CB_WD_REASON_PREFIX,
    CB_WD_REJECT_PREFIX,
    CB_WD_SEARCH,
    CB_WD_TAB_PREFIX,
    CB_WD_VIEW_PREFIX,
    CB_WITHDRAW_LIST,
    CB_WITHDRAW_PAGE_PREFIX,
    MAX_BUTTON_TEXT,
)
from app.button_styles import styled_inline_btn
from app.db.models import ForceJoinChannel, SupportTicket, WithdrawRequest
from app.emojis import (
    get_payment_method_custom_emoji_id,
    get_service_custom_emoji_id,
)
from app.db.repositories.number_repo import RangeStock
from app.premium_emoji_data import BACK_BTN_EMOJI_ID
from app.services.settings_service import BotSettings
from app.utils import format_bdt, service_label, truncate

RANGES_PER_PAGE = 8
WITHDRAWS_PER_PAGE = 5
SUPPORT_PER_PAGE = 5


def _button(
    text: str, callback_data: str, style: str
) -> InlineKeyboardButton:
    return styled_inline_btn(text, style, callback_data=callback_data)


def back_button(callback_data: str = CB_ADMIN_HOME) -> InlineKeyboardButton:
    return _button(BTN_BACK, callback_data, "danger")


def _pagination_rows(
    prefix: str, page: int, total_pages: int
) -> list[list[InlineKeyboardButton]]:
    row: list[InlineKeyboardButton] = []
    if page > 0:
        row.append(_button("⬅️ Prev", f"{prefix}{page - 1}", "primary"))
    if page < total_pages - 1:
        row.append(_button("➡️ Next", f"{prefix}{page + 1}", "primary"))
    return [row] if row else []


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


# ─────────────────────────────────────────────────────────────────────────────
# Numbers & sync
# ─────────────────────────────────────────────────────────────────────────────
def numbers_keyboard(settings: BotSettings) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("🔄 Sync All Panels", CB_SYNC_NOW, "success"),
                _button("📋 Ranges & Stock", CB_RANGES, "primary"),
            ],
            [
                _button("🗂️ Manage Files", CB_FILES, "success"),
                styled_inline_btn(
                    "Manage Panels",
                    "primary",
                    callback_data=CB_PANELS,
                    icon_custom_emoji_id="5231200819986047254",
                ),
            ],
            [back_button(CB_ADMIN_HOME)],
        ]
    )


def upload_services_keyboard(services: Sequence[str]) -> InlineKeyboardMarkup:
    buttons = [
        styled_inline_btn(
            truncate(service_label(name), MAX_BUTTON_TEXT),
            "primary",
            callback_data=f"{CB_UPLOAD_SERVICE_PREFIX}{index}",
            icon_custom_emoji_id=get_service_custom_emoji_id(name),
        )
        for index, name in enumerate(services)
    ]
    rows: list[list[InlineKeyboardButton]] = [
        buttons[index : index + 2] for index in range(0, len(buttons), 2)
    ]
    rows.append([_button("🚫 Unassigned (Hidden)", CB_UPLOAD_ALL, "primary")])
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
    stocks: Sequence[RangeStock],
    labels: Mapping[str, str] | None = None,
    page: int = 0,
    per_page: int = RANGES_PER_PAGE,
) -> InlineKeyboardMarkup:
    """Paginated 2-column grid of ranges (display label + available count)."""
    custom = labels or {}
    total_pages = max(1, ceil(len(stocks) / per_page))
    page = min(max(page, 0), total_pages - 1)
    window = stocks[page * per_page : (page + 1) * per_page]

    buttons = [
        _button(
            truncate(
                f"{custom.get(stock.range_name, stock.range_name)} "
                f"({stock.available_count} avail / {stock.locked_count} used)",
                MAX_BUTTON_TEXT,
            ),
            f"{CB_RANGE_DETAIL_PREFIX}{stock.key}",
            "primary",
        )
        for stock in window
    ]
    rows: list[list[InlineKeyboardButton]] = [
        buttons[index : index + 2] for index in range(0, len(buttons), 2)
    ]
    rows.extend(_pagination_rows(CB_RANGES_PAGE_PREFIX, page, total_pages))
    rows.append([back_button(CB_NUMBERS)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def range_detail_keyboard(
    stock: RangeStock, rate_bdt: Decimal | None = None
) -> InlineKeyboardMarkup:
    rate = rate_bdt or Decimal("0.00")
    rate_row = [
        _button(
            "💵 Set BDT Rate",
            f"{CB_RANGE_RATE_PREFIX}{stock.key}",
            "success",
        )
    ]
    if rate > 0:
        rate_row.append(
            _button(
                "❌ Reset Rate (0.00৳)",
                f"{CB_RANGE_RATE_RESET_PREFIX}{stock.key}",
                "danger",
            )
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "✏️ Edit Label",
                    f"{CB_RANGE_LABEL_PREFIX}{stock.key}",
                    "primary",
                ),
                _button(
                    "🧩 Assign Service",
                    f"{CB_RANGE_SERVICE_PREFIX}{stock.key}",
                    "primary",
                ),
            ],
            rate_row,
            [
                _button(
                    "🗑️ Delete Range",
                    f"{CB_RANGE_DELETE_PREFIX}{stock.key}",
                    "danger",
                )
            ],
            [back_button(CB_RANGES)],
        ]
    )


def range_service_keyboard(
    range_key: str,
    services: Sequence[str],
    current_service: str | None = None,
) -> InlineKeyboardMarkup:
    """2-column service picker for one range plus Unassign / Back."""
    buttons = [
        styled_inline_btn(
            f"{name} ✅" if name == current_service else name,
            "success" if name == current_service else "primary",
            callback_data=f"{CB_RANGE_SERVICE_SET_PREFIX}{range_key}:{index}",
            icon_custom_emoji_id=get_service_custom_emoji_id(name),
        )
        for index, name in enumerate(services)
    ]
    rows: list[list[InlineKeyboardButton]] = [
        buttons[index : index + 2] for index in range(0, len(buttons), 2)
    ]
    rows.append(
        [
            _button(
                "🚫 Unassign (Hide)",
                f"{CB_RANGE_SERVICE_SET_PREFIX}{range_key}:none",
                "danger",
            )
        ]
    )
    rows.append(
        [
            _button(
                BTN_BACK,
                f"{CB_RANGE_DETAIL_PREFIX}{range_key}",
                "danger",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def ranges_filter_keyboard(
    panels: Sequence, current_panel_id: int | None = None
) -> InlineKeyboardMarkup:
    buttons = [
        styled_inline_btn(
            "All Panels",
            "success" if current_panel_id is None else "primary",
            callback_data=f"{CB_RANGES_FILTER_PREFIX}all",
        )
    ]
    buttons.extend(
        styled_inline_btn(
            truncate(panel.name, 24),
            "success" if current_panel_id == panel.id else "primary",
            callback_data=f"{CB_RANGES_FILTER_PREFIX}{panel.id}",
        )
        for panel in panels
    )
    rows = [buttons[index : index + 2] for index in range(0, len(buttons), 2)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def range_delete_confirm_keyboard(range_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "🗑️ Confirm Delete",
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


# ─────────────────────────────────────────────────────────────────────────────
# Withdraws / support (paginated combined views)
# ─────────────────────────────────────────────────────────────────────────────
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


def withdraw_page_keyboard(
    page: int,
    total_pages: int,
    requests: Sequence[WithdrawRequest] = (),
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            _button(
                f"✅ Approve #{request.id}",
                f"{CB_WD_APPROVE_PREFIX}{request.id}",
                "success",
            ),
            _button(
                f"❌ Reject #{request.id}",
                f"{CB_WD_REJECT_PREFIX}{request.id}",
                "danger",
            ),
        ]
        for request in requests
    ]
    rows.extend(_pagination_rows(CB_WITHDRAW_PAGE_PREFIX, page, total_pages))
    rows.append([_button(BTN_REFRESH, CB_WITHDRAW_LIST, "success")])
    rows.append([back_button(CB_ADMIN_HOME)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def withdraw_hub_keyboard(
    summary, paused: bool = False
) -> InlineKeyboardMarkup:
    pause_button = (
        _button("▶️ Resume Withdraws", CB_WD_PAUSE, "success")
        if paused
        else _button("⏸️ Pause Withdraws", CB_WD_PAUSE, "danger")
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    f"⏳ Pending ({summary.pending_count})",
                    f"{CB_WD_TAB_PREFIX}pending",
                    "primary",
                ),
                _button(
                    "✅ Paid / Approved",
                    f"{CB_WD_TAB_PREFIX}approved",
                    "success",
                ),
            ],
            [
                _button(
                    "❌ Rejected", f"{CB_WD_TAB_PREFIX}rejected", "danger"
                ),
                _button("🔍 Search User / ID", CB_WD_SEARCH, "primary"),
            ],
            [
                pause_button,
                _button("💳 Payment Methods", CB_WD_METHODS, "primary"),
            ],
            [
                _button(BTN_REFRESH, CB_WITHDRAW_LIST, "success"),
                back_button(CB_ADMIN_HOME),
            ],
        ]
    )


def withdraw_tab_keyboard(
    status: str,
    page: int,
    total_pages: int,
    requests: Sequence[WithdrawRequest] = (),
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            _button(
                truncate(
                    f"#{request.id} • {format_bdt(request.amount_bdt)} BDT • "
                    f"{request.method}",
                    MAX_BUTTON_TEXT,
                ),
                f"{CB_WD_VIEW_PREFIX}{request.id}",
                "primary",
            )
        ]
        for request in requests
    ]
    pagination: list[InlineKeyboardButton] = []
    if page > 0:
        pagination.append(
            _button(
                "⬅️ Prev",
                f"{CB_WITHDRAW_PAGE_PREFIX}{status}:{page - 1}",
                "primary",
            )
        )
    if page < total_pages - 1:
        pagination.append(
            _button(
                "➡️ Next",
                f"{CB_WITHDRAW_PAGE_PREFIX}{status}:{page + 1}",
                "primary",
            )
        )
    if pagination:
        rows.append(pagination)
    rows.append(
        [_button(BTN_REFRESH, f"{CB_WD_TAB_PREFIX}{status}", "success")]
    )
    rows.append([back_button(CB_WITHDRAW_LIST)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def withdraw_history_keyboard(
    requests: Sequence[WithdrawRequest] = (),
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            _button(
                truncate(
                    f"#{request.id} • {request.status.title()} • "
                    f"{format_bdt(request.amount_bdt)} BDT",
                    MAX_BUTTON_TEXT,
                ),
                f"{CB_WD_VIEW_PREFIX}{request.id}",
                "primary",
            )
        ]
        for request in requests
    ]
    rows.append([back_button(CB_WITHDRAW_LIST)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def withdraw_detail_keyboard(request: WithdrawRequest) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if request.status == "pending":
        rows.append(
            [
                styled_inline_btn(
                    "📋 Copy Number",
                    "primary",
                    copy_text=CopyTextButton(text=str(request.account_info)),
                ),
                styled_inline_btn(
                    "💰 Copy Amount",
                    "primary",
                    copy_text=CopyTextButton(
                        text=str(request.amount_bdt)
                    ),
                ),
            ]
        )
        rows.append(
            [
                _button(
                    "✅ Quick Approve",
                    f"{CB_WD_ADMIN_APPROVE_PREFIX}{request.id}",
                    "success",
                ),
                _button(
                    "🧾 Approve + TrxID",
                    f"{CB_WD_ADMIN_APPROVE_TRX_PREFIX}{request.id}",
                    "success",
                ),
            ]
        )
        rows.append(
            [
                _button(
                    "❌ Reject & Refund",
                    f"{CB_WD_ADMIN_REJECT_PREFIX}{request.id}",
                    "danger",
                )
            ]
        )
    else:
        rows.append(
            [
                styled_inline_btn(
                    "📋 Copy Number",
                    "primary",
                    copy_text=CopyTextButton(text=str(request.account_info)),
                )
            ]
        )
    rows.append(
        [
            _button(
                "👤 View User",
                f"{CB_USER_VIEW_PREFIX}{request.user_id}",
                "primary",
            ),
            _button(
                "🔙 Back to List",
                f"{CB_WD_TAB_PREFIX}pending",
                "danger",
            ),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reject_reason_keyboard(request_id: int) -> InlineKeyboardMarkup:
    def reason(label: str, key: str, style: str) -> InlineKeyboardButton:
        return _button(
            label, f"{CB_WD_REASON_PREFIX}{request_id}:{key}", style
        )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                reason("Wrong Number", "wrong", "danger"),
                reason("Not Personal Account", "notpersonal", "danger"),
            ],
            [
                reason("Suspicious Activity", "suspicious", "danger"),
                reason("✏️ Custom Reason", "custom", "primary"),
            ],
            [
                reason("❌ Reject (No Reason)", "none", "danger"),
                _button(
                    "🔙 Cancel",
                    f"{CB_WD_VIEW_PREFIX}{request_id}",
                    "primary",
                ),
            ],
        ]
    )


def payment_methods_keyboard(
    methods: Mapping[str, bool],
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for index, (name, enabled) in enumerate(methods.items()):
        rows.append(
            [
                styled_inline_btn(
                    f"{name} {'✅' if enabled else '🚫'}",
                    "success" if enabled else "primary",
                    callback_data=f"{CB_WD_METHOD_TOGGLE_PREFIX}{index}",
                    icon_custom_emoji_id=get_payment_method_custom_emoji_id(
                        name
                    ),
                ),
                _button(
                    "🗑️ Delete",
                    f"{CB_WD_METHOD_DELETE_PREFIX}{index}",
                    "danger",
                ),
            ]
        )
    rows.append([_button("➕ Add Method", CB_WD_METHOD_ADD, "success")])
    rows.append([back_button(CB_WITHDRAW_LIST)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
                ),
                _button(
                    "✅ Close",
                    f"{CB_SUPPORT_CLOSE_PREFIX}{ticket_id}",
                    "danger",
                ),
            ]
        ]
    )


def support_page_keyboard(
    page: int,
    total_pages: int,
    tickets: Sequence[SupportTicket] = (),
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            _button(
                f"💬 Reply #{ticket.id}",
                f"{CB_SUPPORT_REPLY_PREFIX}{ticket.id}:{ticket.user_id}",
                "primary",
            )
        ]
        for ticket in tickets
    ]
    rows.extend(_pagination_rows(CB_SUPPORT_PAGE_PREFIX, page, total_pages))
    rows.append([_button(BTN_REFRESH, CB_SUPPORT_LIST, "success")])
    rows.append([back_button(CB_ADMIN_HOME)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def support_list_back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[back_button(CB_ADMIN_HOME)]])


def support_reply_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_CANCEL, CB_SUPPORT_REPLY_CANCEL, "danger")]
        ]
    )


# ─────────────────────────────────────────────────────────────────────────────
# Users
# ─────────────────────────────────────────────────────────────────────────────
def users_directory_keyboard(
    users: Sequence,
    *,
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    from app.premium_emoji_data import ADMIN_USERS_EMOJI_IDS

    rows: list[list[InlineKeyboardButton]] = [
        [
            styled_inline_btn(
                "Search User",
                "primary",
                callback_data=CB_USERS_SEARCH,
                icon_custom_emoji_id=ADMIN_USERS_EMOJI_IDS["search"],
            ),
            styled_inline_btn(
                "Export .xlsx",
                "success",
                callback_data=CB_USERS_EXPORT,
                icon_custom_emoji_id=ADMIN_USERS_EMOJI_IDS["export_txt"],
            ),
        ]
    ]
    for user in users:
        name = (
            user.full_name.strip()
            or (f"@{user.username}" if user.username else f"ID:{user.telegram_id}")
        )
        rows.append(
            [
                styled_inline_btn(
                    truncate(name, 36),
                    "danger" if user.is_banned else "primary",
                    callback_data=(
                        f"{CB_USERS_OPEN_PREFIX}{page}:{user.telegram_id}"
                    ),
                    icon_custom_emoji_id=(
                        ADMIN_USERS_EMOJI_IDS["banned"]
                        if user.is_banned
                        else ADMIN_USERS_EMOJI_IDS["active"]
                    ),
                )
            ]
        )
    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 1:
            nav.append(
                styled_inline_btn(
                    "◀️ Prev",
                    "primary",
                    callback_data=f"{CB_USERS_PAGE_PREFIX}{page - 1}",
                    preserve_text_emoji=True,
                )
            )
        nav.append(
            styled_inline_btn(
                f"Page {page}/{total_pages}",
                "primary",
                callback_data=CB_USERS_PAGE_NOOP,
            )
        )
        if page < total_pages:
            nav.append(
                styled_inline_btn(
                    "Next ▶️",
                    "primary",
                    callback_data=f"{CB_USERS_PAGE_PREFIX}{page + 1}",
                    preserve_text_emoji=True,
                )
            )
        rows.append(nav)
    rows.append([back_button(CB_ADMIN_HOME)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def user_search_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(BTN_CANCEL, CB_CANCEL, "danger"), back_button(CB_USERS_DIR)]
        ]
    )


def search_results_keyboard(users: Sequence) -> InlineKeyboardMarkup:
    from app.premium_emoji_data import ADMIN_USERS_EMOJI_IDS

    rows = [
        [
            _button(
                truncate(
                    user.full_name
                    or (f"@{user.username}" if user.username else str(user.telegram_id)),
                    40,
                ),
                f"{CB_USER_VIEW_PREFIX}{user.telegram_id}",
                "primary",
            )
        ]
        for user in users
    ]
    rows.append(
        [
            styled_inline_btn(
                "New Search",
                "primary",
                callback_data=CB_USERS_SEARCH,
                icon_custom_emoji_id=ADMIN_USERS_EMOJI_IDS["search"],
            ),
            back_button(CB_USERS_DIR),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def user_card_keyboard(
    user_id: int, *, is_banned: bool, has_locked: bool
) -> InlineKeyboardMarkup:
    from app.premium_emoji_data import ADMIN_USERS_EMOJI_IDS

    ban_label = "Unban" if is_banned else "Ban"
    ban_style = "success" if is_banned else "danger"
    ban_icon = (
        ADMIN_USERS_EMOJI_IDS["unban"]
        if is_banned
        else ADMIN_USERS_EMOJI_IDS["ban"]
    )
    rows: list[list[InlineKeyboardButton]] = [
        [
            _button("➕ Add Balance", f"{CB_USER_ADD_PREFIX}{user_id}", "success"),
            _button("➖ Cut Balance", f"{CB_USER_CUT_PREFIX}{user_id}", "danger"),
        ],
        [
            styled_inline_btn(
                "Withdraw History",
                "primary",
                callback_data=f"{CB_USERS_WITHDRAW_HISTORY_PREFIX}{user_id}:1",
                icon_custom_emoji_id=ADMIN_USERS_EMOJI_IDS[
                    "withdraw_history"
                ],
            ),
            styled_inline_btn(
                "Message User",
                "primary",
                callback_data=f"{CB_USERS_MESSAGE_PREFIX}{user_id}",
                icon_custom_emoji_id=ADMIN_USERS_EMOJI_IDS["envelope"],
            ),
        ],
        [
            styled_inline_btn(
                ban_label,
                ban_style,
                callback_data=f"{CB_USER_BAN_PREFIX}{user_id}",
                icon_custom_emoji_id=ban_icon,
            ),
            back_button(CB_USERS_DIR),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def user_withdraw_history_keyboard(
    user_id: int, page: int, total_pages: int
) -> InlineKeyboardMarkup:
    nav: list[InlineKeyboardButton] = []
    if page > 1:
        nav.append(
            styled_inline_btn(
                "◀ Prev",
                "primary",
                callback_data=(
                    f"{CB_USERS_WITHDRAW_HISTORY_PREFIX}{user_id}:{page - 1}"
                ),
            )
        )
    nav.append(
        styled_inline_btn(
            f"Page {page}/{total_pages}",
            "primary",
            callback_data=CB_USERS_PAGE_NOOP,
        )
    )
    if page < total_pages:
        nav.append(
            styled_inline_btn(
                "Next ▶",
                "primary",
                callback_data=(
                    f"{CB_USERS_WITHDRAW_HISTORY_PREFIX}{user_id}:{page + 1}"
                ),
            )
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            nav,
            [
                styled_inline_btn(
                    "Back",
                    "danger",
                    callback_data=f"{CB_USER_VIEW_PREFIX}{user_id}",
                    icon_custom_emoji_id=BACK_BTN_EMOJI_ID,
                )
            ],
        ]
    )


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


# ─────────────────────────────────────────────────────────────────────────────
# Settings (overview + three grouped sub-menus)
# ─────────────────────────────────────────────────────────────────────────────
def settings_keyboard(settings: BotSettings) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "💰 Economy & Rewards", CB_SETTINGS_ECONOMY, "primary"
                ),
                _button(
                    "📱 Allocation & Services",
                    CB_SETTINGS_ALLOCATION,
                    "primary",
                ),
            ],
            [
                _button("🛠️ Bot & General", CB_SETTINGS_GENERAL, "primary"),
                _button("🗂️ Raw / Debug", CB_RAW_SETTINGS, "primary"),
            ],
            [back_button(CB_ADMIN_HOME)],
        ]
    )


def raw_settings_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[back_button(CB_SETTINGS)]]
    )


def settings_economy_keyboard(settings: BotSettings) -> InlineKeyboardMarkup:
    credit_style = "success" if settings.credit_on_pending else "danger"
    credit_state = "ON" if settings.credit_on_pending else "OFF"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("💰 OTP Reward (BDT)", CB_SET_REWARD, "primary"),
                _button("💸 Min Withdraw (BDT)", CB_SET_MIN_WITHDRAW, "primary"),
            ],
            [_button("🎁 Bonus Settings", CB_BONUS_SETTINGS, "primary")],
            [
                _button(
                    f"⏳ Credit on Pending: {credit_state}",
                    CB_TOGGLE_CREDIT,
                    credit_style,
                )
            ],
            [back_button(CB_SETTINGS)],
        ]
    )


def settings_allocation_keyboard(settings: BotSettings) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "🔢 Numbers Per Allocation",
                    CB_SET_NUMBERS_PER_ALLOC,
                    "primary",
                ),
                _button("🧩 Manage Services", CB_SET_SERVICES, "primary"),
            ],
            [
                _button("📢 OTP Group ID", CB_SET_GROUP, "primary"),
                _button("🔗 OTP Group Link", CB_SET_OTP_GROUP_URL, "primary"),
            ],
            [back_button(CB_SETTINGS)],
        ]
    )


def settings_general_keyboard(
    settings: BotSettings, is_owner: bool = False
) -> InlineKeyboardMarkup:
    maintenance_style = "danger" if settings.maintenance_mode else "success"
    maintenance_state = "ON" if settings.maintenance_mode else "OFF"
    second_row = [
        _button(
            f"⏱️ Number Cooldown ({settings.number_cooldown_seconds}s)",
            CB_SET_NUMBER_COOLDOWN,
            "primary",
        )
    ]
    if is_owner:
        second_row.append(
            _button("👑 Manage Admins", CB_MANAGE_ADMINS, "primary")
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("📝 Welcome Message", CB_SET_WELCOME, "primary"),
                _button("🔔 Force Join", CB_FORCE_JOIN, "primary"),
            ],
            second_row,
            *(
                [[_button("💾 Backup & Restore", CB_BACKUP, "primary")]]
                if is_owner
                else []
            ),
            [
                _button(
                    f"🛠️ Maintenance Mode: {maintenance_state}",
                    CB_TOGGLE_MAINTENANCE,
                    maintenance_style,
                )
            ],
            [back_button(CB_SETTINGS)],
        ]
    )


def bonus_settings_keyboard(settings: BotSettings) -> InlineKeyboardMarkup:
    daily_toggle = (
        _button(
            "🎚️ Disable Daily",
            f"{CB_BONUS_TOGGLE_PREFIX}daily",
            "danger",
        )
        if settings.daily_bonus_enabled
        else _button(
            "🎚️ Enable Daily",
            f"{CB_BONUS_TOGGLE_PREFIX}daily",
            "success",
        )
    )
    weekly_toggle = (
        _button(
            "🎚️ Disable Weekly",
            f"{CB_BONUS_TOGGLE_PREFIX}weekly",
            "danger",
        )
        if settings.weekly_bonus_enabled
        else _button(
            "🎚️ Enable Weekly",
            f"{CB_BONUS_TOGGLE_PREFIX}weekly",
            "success",
        )
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "🎯 Edit Daily Target",
                    f"{CB_BONUS_EDIT_PREFIX}daily_target",
                    "primary",
                ),
                _button(
                    "💸 Edit Daily Reward",
                    f"{CB_BONUS_EDIT_PREFIX}daily_reward",
                    "primary",
                ),
            ],
            [daily_toggle],
            [
                _button(
                    "🎯 Edit Weekly Target",
                    f"{CB_BONUS_EDIT_PREFIX}weekly_target",
                    "primary",
                ),
                _button(
                    "💸 Edit Weekly Reward",
                    f"{CB_BONUS_EDIT_PREFIX}weekly_reward",
                    "primary",
                ),
            ],
            [weekly_toggle],
            [_button("⬅️ Back", CB_SETTINGS_ECONOMY, "danger")],
        ]
    )


def services_manage_keyboard(services: Sequence[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for index, name in enumerate(services):
        rows.append(
            [
                styled_inline_btn(
                    truncate(f"➖ Remove Service: {name}", MAX_BUTTON_TEXT),
                    "danger",
                    callback_data=f"{CB_SET_SERVICE_DELETE_PREFIX}{index}",
                    icon_custom_emoji_id=get_service_custom_emoji_id(name),
                )
            ]
        )
    rows.append([_button("➕ Add Service", CB_SET_SERVICE_ADD, "success")])
    rows.append([back_button(CB_SETTINGS)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ─────────────────────────────────────────────────────────────────────────────
# Broadcast
# ─────────────────────────────────────────────────────────────────────────────
def broadcast_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button(BTN_CANCEL, CB_BROADCAST_CANCEL, "danger")]]
    )


def broadcast_button_choice_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("➕ Add URL Button", CB_BROADCAST_ADD_BUTTON, "primary"),
                _button("⏭️ Skip (No Button)", CB_BROADCAST_SKIP_BUTTON, "success"),
            ],
            [_button(BTN_CANCEL, CB_BROADCAST_CANCEL, "danger")],
        ]
    )


def broadcast_preview_keyboard(audience: str = "all") -> InlineKeyboardMarkup:
    all_label = "✅ All Users" if audience == "all" else "🌐 All Users"
    active_label = (
        "✅ Active (7d)" if audience == "active" else "🔥 Active (7d)"
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(all_label, CB_BROADCAST_AUDIENCE_ALL, "primary"),
                _button(active_label, CB_BROADCAST_AUDIENCE_ACTIVE, "primary"),
            ],
            [_button("✅ Confirm & Send", CB_BROADCAST_SEND, "success")],
            [_button(BTN_CANCEL, CB_BROADCAST_CANCEL, "danger")],
        ]
    )


def broadcast_status_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("❌ Stop Broadcast", CB_BROADCAST_STOP, "danger")]
        ]
    )


def broadcast_done_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("📢 New Broadcast", CB_BROADCAST_START, "primary")],
            [back_button(CB_ADMIN_HOME)],
        ]
    )


def force_join_hub_keyboard(
    channels: Sequence[ForceJoinChannel],
) -> InlineKeyboardMarkup:
    rows = [
        [
            _button(
                f"{'✅' if channel.is_active else '❌'} {channel.title}",
                f"{CB_FJ_VIEW_PREFIX}{channel.id}",
                "success" if channel.is_active else "primary",
            )
        ]
        for channel in channels
    ]
    rows.append([_button("➕ Add Channel / Group", CB_FJ_ADD, "success")])
    rows.append([_button("❌ Back to Settings", CB_SETTINGS, "danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def force_join_detail_keyboard(channel: ForceJoinChannel) -> InlineKeyboardMarkup:
    toggle_label = "🎚️ Disable" if channel.is_active else "✅ Enable"
    toggle_style = "danger" if channel.is_active else "success"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "⚙️ Edit Title",
                    f"{CB_FJ_EDIT_TITLE_PREFIX}{channel.id}",
                    "primary",
                ),
                _button(
                    "📌 Edit Chat ID",
                    f"{CB_FJ_EDIT_CHAT_PREFIX}{channel.id}",
                    "primary",
                ),
            ],
            [
                _button(
                    "🌐 Edit Invite Link",
                    f"{CB_FJ_EDIT_URL_PREFIX}{channel.id}",
                    "primary",
                )
            ],
            [
                _button(
                    toggle_label,
                    f"{CB_FJ_TOGGLE_PREFIX}{channel.id}",
                    toggle_style,
                ),
                _button(
                    "❌ Delete",
                    f"{CB_FJ_DELETE_PREFIX}{channel.id}",
                    "danger",
                ),
            ],
            [_button("❌ Back", CB_FORCE_JOIN, "primary")],
        ]
    )


def force_join_delete_confirm_keyboard(channel_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "❌ Confirm Delete",
                    f"{CB_FJ_DELETE_CONFIRM_PREFIX}{channel_id}",
                    "danger",
                ),
                _button("🔙 Cancel", f"{CB_FJ_VIEW_PREFIX}{channel_id}", "primary"),
            ]
        ]
    )


def force_join_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button("❌ Cancel", CB_FJ_BACK, "danger")]]
    )


def manage_panels_keyboard() -> InlineKeyboardMarkup:
    from app.premium_emoji_data import PANEL_UI_EMOJI_IDS

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                styled_inline_btn(
                    "Bangladesh Panels",
                    "success",
                    callback_data=CB_PANELS_BD,
                    icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["world"],
                ),
                styled_inline_btn(
                    "Auto Captcha Panels",
                    "primary",
                    callback_data=CB_PANELS_AUTO,
                    icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["auto_captcha"],
                ),
            ],
            [
                styled_inline_btn(
                    "Sync All",
                    "primary",
                    callback_data=CB_PANEL_SYNC_ALL,
                    icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["sync"],
                )
            ],
            [back_button(CB_NUMBERS)],
        ]
    )


def _provider_category_keyboard(entries: Sequence) -> InlineKeyboardMarkup:
    from app.premium_emoji_data import PANEL_UI_EMOJI_IDS

    buttons = []
    for provider_type, display_name, _default_url, panel in entries:
        configured = panel is not None and bool(
            (panel.api_key_encrypted or "").strip()
        )
        active = configured and panel.is_active
        buttons.append(
            styled_inline_btn(
                f"{display_name} Control",
                "primary" if active else "danger",
                callback_data=f"{CB_PANEL_CONTROL_PREFIX}{provider_type}",
                icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["world"],
            )
        )
    rows = [buttons[index : index + 2] for index in range(0, len(buttons), 2)]
    rows.append([back_button(CB_PANELS)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def bangladesh_panels_keyboard(entries: Sequence) -> InlineKeyboardMarkup:
    return _provider_category_keyboard(entries)


def auto_captcha_panels_keyboard(entries: Sequence) -> InlineKeyboardMarkup:
    return _provider_category_keyboard(entries)


def provider_control_keyboard(
    panel,
    provider_type: str,
    allocation_filter: str = "available",
    lamix_source: str = "cdrs",
) -> InlineKeyboardMarkup:
    from app.premium_emoji_data import PANEL_UI_EMOJI_IDS

    has_key = panel is not None and bool((panel.api_key_encrypted or "").strip())
    if not has_key:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    styled_inline_btn(
                        "Set Credentials"
                        if provider_type == "hadisms"
                        else "Set API Key",
                        "success",
                        callback_data=f"{CB_PANEL_KEY_PREFIX}{provider_type}",
                        icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["key"],
                    )
                ],
                [
                    back_button(
                        CB_PANELS_AUTO
                        if provider_type == "hadisms"
                        else CB_PANELS_BD
                    )
                ],
            ]
        )
    toggle = (
        styled_inline_btn(
            "Turn OFF",
            "danger",
            callback_data=f"{CB_PANEL_TOGGLE_PREFIX}{panel.id}",
            icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["off"],
        )
        if panel.is_active
        else styled_inline_btn(
            "Turn ON",
            "success",
            callback_data=f"{CB_PANEL_TOGGLE_PREFIX}{panel.id}",
            icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["active"],
        )
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                styled_inline_btn(
                    "Edit Credentials"
                    if provider_type == "hadisms"
                    else "Edit API Key",
                    "success",
                    callback_data=f"{CB_PANEL_KEY_PREFIX}{provider_type}",
                    icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["key"],
                ),
                styled_inline_btn(
                    "Remove Key",
                    "danger",
                    callback_data=f"{CB_PANEL_REMOVE_PREFIX}{provider_type}",
                    icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["remove"],
                ),
            ],
            [
                toggle,
                styled_inline_btn(
                    "Test Connection",
                    "primary",
                    callback_data=f"{CB_PANEL_TEST_PREFIX}{panel.id}",
                    icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["test"],
                ),
            ],
            [
                styled_inline_btn(
                    "Sync Numbers",
                    "primary",
                    callback_data=f"{CB_PANEL_SYNC_PREFIX}{panel.id}",
                    icon_custom_emoji_id=PANEL_UI_EMOJI_IDS["sync"],
                ),
                *(
                    [
                        styled_inline_btn(
                            f"Filter: {'Available' if allocation_filter == 'available' else 'All'}",
                            "primary",
                            callback_data=f"{CB_PANEL_FILTER_PREFIX}{provider_type}",
                            icon_custom_emoji_id=PANEL_UI_EMOJI_IDS[
                                "auto_captcha"
                            ],
                        )
                    ]
                    if provider_type == "unixsms"
                    else []
                ),
                *(
                    [
                        _button(
                            f"Source: {lamix_source}",
                            CB_SOURCE_TOGGLE,
                            "primary",
                        )
                    ]
                    if provider_type == "lamix"
                    else []
                ),
            ],
            [
                back_button(
                    CB_PANELS_AUTO
                    if provider_type == "hadisms"
                    else CB_PANELS_BD
                )
            ],
        ]
    )


def panel_remove_confirm_keyboard(provider_type: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "Confirm Remove",
                    f"{CB_PANEL_REMOVE_CONFIRM_PREFIX}{provider_type}",
                    "danger",
                ),
                _button(
                    "Cancel",
                    f"{CB_PANEL_CONTROL_PREFIX}{provider_type}",
                    "primary",
                ),
            ]
        ]
    )


def panel_key_cancel_keyboard(provider_type: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "Cancel",
                    f"{CB_PANEL_CONTROL_PREFIX}{provider_type}",
                    "danger",
                )
            ]
        ]
    )


def manage_admins_keyboard(admins: Mapping[str, dict]) -> InlineKeyboardMarkup:
    from app.premium_emoji_data import ADMIN_USERS_EMOJI_IDS

    rows: list[list[InlineKeyboardButton]] = [
        [
            styled_inline_btn(
                "Add Admin",
                "success",
                callback_data=CB_MA_ADD,
                icon_custom_emoji_id=ADMIN_USERS_EMOJI_IDS["balance_add"],
            ),
            _button("🔔 My Alert Settings", CB_MA_ALERTS, "primary"),
        ]
    ]
    buttons = [
        _button(
            truncate(f"👤 {entry.get('label') or f'ID {admin_id}'}", 28),
            f"{CB_MA_VIEW_PREFIX}{admin_id}",
            "primary",
        )
        for admin_id, entry in admins.items()
    ]
    rows.extend(
        buttons[index : index + 2] for index in range(0, len(buttons), 2)
    )
    rows.append([back_button(CB_SETTINGS_GENERAL)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_control_keyboard(
    admin_id: int, entry: Mapping[str, object]
) -> InlineKeyboardMarkup:
    from app.premium_emoji_data import ADMIN_USERS_EMOJI_IDS

    scopes = set(entry.get("scopes") or [])
    superadmin = bool(entry.get("is_superadmin"))

    def toggle(label: str, scope: str, enabled: bool):
        return styled_inline_btn(
            f"{label}: {'ON' if enabled else 'OFF'}",
            "success" if enabled else "danger",
            callback_data=f"{CB_MA_TOGGLE_PREFIX}{admin_id}:{scope}",
            icon_custom_emoji_id=(
                ADMIN_USERS_EMOJI_IDS["active"]
                if enabled
                else ADMIN_USERS_EMOJI_IDS["banned"]
            ),
        )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                toggle("Support", "support", "support" in scopes),
                toggle("Numbers & Sync", "numbers", "numbers" in scopes),
            ],
            [
                toggle("Withdrawals", "withdrawals", "withdrawals" in scopes),
                toggle("SuperAdmin", "super", superadmin),
            ],
            [
                _button(
                    "🗑️ Remove Admin",
                    f"{CB_MA_REMOVE_PREFIX}{admin_id}",
                    "danger",
                ),
                _button(
                    "Back",
                    CB_MANAGE_ADMINS,
                    "primary",
                ),
            ],
        ]
    )


def remove_admin_confirm_keyboard(admin_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "Confirm Remove",
                    f"{CB_MA_REMOVE_CONFIRM_PREFIX}{admin_id}",
                    "danger",
                ),
                _button(
                    "Cancel",
                    f"{CB_MA_VIEW_PREFIX}{admin_id}",
                    "primary",
                ),
            ]
        ]
    )


def alert_settings_keyboard(prefs: Mapping[str, bool]) -> InlineKeyboardMarkup:
    from app.premium_emoji_data import ADMIN_USERS_EMOJI_IDS

    def toggle(label: str, scope: str):
        enabled = bool(prefs.get(scope, True))
        return styled_inline_btn(
            f"{label} Alerts: {'ON' if enabled else 'OFF'}",
            "success" if enabled else "danger",
            callback_data=f"{CB_MA_ALERT_TOGGLE_PREFIX}{scope}",
            icon_custom_emoji_id=(
                ADMIN_USERS_EMOJI_IDS["active"]
                if enabled
                else ADMIN_USERS_EMOJI_IDS["banned"]
            ),
        )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                toggle("Support", "support"),
                toggle("Numbers", "numbers"),
            ],
            [toggle("Withdrawal", "withdrawals")],
            [back_button(CB_MANAGE_ADMINS)],
        ]
    )


def add_admin_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button("Cancel", CB_MANAGE_ADMINS, "danger")]]
    )


def files_hub_keyboard(file_buttons, has_legacy: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [_button("Upload New File", CB_FILES_UPLOAD, "success")]
    ]
    if has_legacy:
        rows[0].append(
            _button("Clear Legacy Stock", CB_FILES_CLEAR_LEGACY, "danger")
        )
    buttons = [
        _button(label, f"{CB_FILES_VIEW_PREFIX}{file_id}", "primary")
        for file_id, label in file_buttons
    ]
    rows.extend(
        buttons[index : index + 2] for index in range(0, len(buttons), 2)
    )
    rows.append([back_button(CB_NUMBERS)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def file_card_keyboard(file_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "Change Service / Hide",
                    f"{CB_FILES_SERVICE_PREFIX}{file_id}",
                    "primary",
                ),
                _button(
                    "Export Remaining (.txt)",
                    f"{CB_FILES_EXPORT_PREFIX}{file_id}",
                    "success",
                ),
            ],
            [
                _button(
                    "Delete File",
                    f"{CB_FILES_DELETE_PREFIX}{file_id}",
                    "danger",
                ),
                _button("Back", CB_FILES, "primary"),
            ],
        ]
    )


def file_service_keyboard(
    file_id: str, services: Sequence[str]
) -> InlineKeyboardMarkup:
    buttons = [
        _button(
            name,
            f"{CB_FILES_SERVICE_SET_PREFIX}{file_id}:{index}",
            "primary",
        )
        for index, name in enumerate(services)
    ]
    rows = [buttons[index : index + 2] for index in range(0, len(buttons), 2)]
    rows.append(
        [
            _button(
                "Unassigned (Hidden)",
                f"{CB_FILES_SERVICE_SET_PREFIX}{file_id}:none",
                "danger",
            )
        ]
    )
    rows.append(
        [_button("Cancel", f"{CB_FILES_VIEW_PREFIX}{file_id}", "danger")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def file_panel_keyboard(panels: Sequence) -> InlineKeyboardMarkup:
    buttons = [
        _button(
            panel.name,
            f"{CB_FILES_PANEL_PREFIX}{panel.id}",
            "primary",
        )
        for panel in panels
    ]
    rows = [buttons[index : index + 2] for index in range(0, len(buttons), 2)]
    rows.append(
        [
            _button(
                "Any Panel (Unbound)",
                f"{CB_FILES_PANEL_PREFIX}none",
                "primary",
            )
        ]
    )
    rows.append([_button("Cancel", CB_FILES, "danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def file_upload_service_keyboard(services: Sequence[str]) -> InlineKeyboardMarkup:
    buttons = [
        _button(
            name,
            f"{CB_FILES_UPLOAD_SVC_PREFIX}{index}",
            "primary",
        )
        for index, name in enumerate(services)
    ]
    rows = [buttons[index : index + 2] for index in range(0, len(buttons), 2)]
    rows.append(
        [
            _button(
                "Unassigned (Hidden)",
                f"{CB_FILES_UPLOAD_SVC_PREFIX}none",
                "danger",
            )
        ]
    )
    rows.append([_button("Cancel", CB_FILES, "danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def file_delete_confirm_keyboard(file_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "Confirm Delete",
                    f"{CB_FILES_DELETE_CONFIRM_PREFIX}{file_id}",
                    "danger",
                ),
                _button(
                    "Cancel", f"{CB_FILES_VIEW_PREFIX}{file_id}", "primary"
                ),
            ]
        ]
    )


def legacy_clear_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("Confirm Clear", CB_FILES_CLEAR_CONFIRM, "danger"),
                _button("Cancel", CB_FILES, "primary"),
            ]
        ]
    )


def backup_hub_keyboard(auto_enabled: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("Backup Now", CB_BACKUP_NOW, "success"),
                _button("Restore Backup", CB_BACKUP_RESTORE, "primary"),
            ],
            [
                _button(
                    f"Auto-Backup (24h): {'ON' if auto_enabled else 'OFF'}",
                    CB_BACKUP_AUTO_TOGGLE,
                    "success" if auto_enabled else "danger",
                )
            ],
            [back_button(CB_SETTINGS_GENERAL)],
        ]
    )


def restore_preview_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("Confirm Full Restore", CB_BACKUP_CONFIRM, "danger"),
                _button("Cancel", CB_BACKUP_CANCEL, "primary"),
            ]
        ]
    )


def backup_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button("Cancel", CB_BACKUP_CANCEL, "danger")]]
    )


def audit_keyboard(credit_bdt: bool = True) -> InlineKeyboardMarkup:
    credit_label = "ON" if credit_bdt else "OFF"
    credit_style = "success" if credit_bdt else "danger"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button("✏️ Edit Number", CB_AUDIT_EDIT_NUMBER, "primary"),
                _button("✏️ Edit OTP / SMS", CB_AUDIT_EDIT_OTP, "primary"),
            ],
            [
                _button("✏️ Edit Target User", CB_AUDIT_EDIT_TARGET, "primary"),
                _button(
                    "✏️ Edit Country & Service",
                    CB_AUDIT_EDIT_COUNTRY,
                    "primary",
                ),
            ],
            [
                _button(
                    f"💰 Credit BDT: {credit_label}",
                    CB_AUDIT_TOGGLE_CREDIT,
                    credit_style,
                )
            ],
            [
                _button(
                    "🚀 Send Inbox + Group", CB_AUDIT_SEND_BOTH, "success"
                )
            ],
            [
                _button("📩 Inbox Only", CB_AUDIT_SEND_INBOX, "primary"),
                _button("📢 Group Only", CB_AUDIT_SEND_GROUP, "primary"),
            ],
            [_button("🔙 Back", CB_AUDIT_BACK, "danger")],
        ]
    )
