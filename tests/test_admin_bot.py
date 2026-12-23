"""Phase 2 admin panel bot tests (real in-memory SQLite + fake bots)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

import pytest

from app.admin_bot import actions, broadcast as broadcast_module
from app.admin_bot.broadcast import broadcast_message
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
    CB_ADMIN_HOME,
    CB_AUDIT_EDIT_COUNTRY,
    CB_AUDIT_EDIT_NUMBER,
    CB_AUDIT_EDIT_OTP,
    CB_AUDIT_EDIT_TARGET,
    CB_AUDIT_SEND_BOTH,
    CB_AUDIT_SEND_GROUP,
    CB_AUDIT_SEND_INBOX,
    CB_AUDIT_TOGGLE_CREDIT,
    CB_BROADCAST_CANCEL,
    CB_BROADCAST_SEND,
    CB_BROADCAST_SKIP_BUTTON,
    CB_BROADCAST_START,
    CB_DASH_REFRESH,
    CB_RAW_SETTINGS,
    CB_RANGES,
    CB_RANGE_CONFIRM_PREFIX,
    CB_RANGE_DELETE_PREFIX,
    CB_RANGE_DETAIL_PREFIX,
    CB_RANGE_LABEL_PREFIX,
    CB_RANGE_SERVICE_PREFIX,
    CB_RANGE_SERVICE_SET_PREFIX,
    CB_SET_MIN_WITHDRAW,
    CB_SET_NUMBERS_PER_ALLOC,
    CB_SET_OTP_GROUP_URL,
    CB_SET_REWARD,
    CB_SETTINGS_ALLOCATION,
    CB_SETTINGS_ECONOMY,
    CB_SETTINGS_GENERAL,
    CB_SET_SERVICE_DELETE_PREFIX,
    CB_SET_SERVICES,
    CB_SET_WELCOME,
    CB_SET_GROUP,
    CB_SOURCE_TOGGLE,
    CB_SUPPORT_REPLY_PREFIX,
    CB_SYNC_NOW,
    CB_TOGGLE_CREDIT,
    CB_TOGGLE_MAINTENANCE,
    CB_UPLOAD,
    CB_UPLOAD_ALL,
    CB_UPLOAD_SERVICE_PREFIX,
    CB_USER_ADD_PREFIX,
    CB_USER_BAN_PREFIX,
    CB_USER_CUT_PREFIX,
    CB_USER_RELEASE_PREFIX,
    CB_USER_VIEW_PREFIX,
    CB_USERS_SEARCH,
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
    CB_SUPPORT_PAGE_PREFIX,
)
from app.admin_bot.handlers import (
    audit as audit_handler,
    broadcast as broadcast_handler,
    dashboard as dashboard_handler,
    menu as menu_handler,
    numbers_sync as numbers_handler,
    panels as panels_handler,
    settings as settings_handler,
    support as support_handler,
    users as users_handler,
    withdraws as withdraws_handler,
)
from app.admin_bot.keyboards import inline as admin_kb
from app.admin_bot.keyboards import (
    admin_main_menu_keyboard,
    admin_ticket_keyboard,
    dashboard_keyboard,
    numbers_keyboard,
    settings_allocation_keyboard,
    settings_economy_keyboard,
    settings_general_keyboard,
    settings_keyboard,
    upload_services_keyboard,
    user_card_keyboard,
    withdraw_action_keyboard,
)
from app.admin_bot.main import build_admin_dispatcher
from app.admin_bot.middlewares import AdminOnlyMiddleware
from app.admin_bot.states import (
    AdminAuditStates,
    AdminBroadcastStates,
    AdminSettingsStates,
    AdminSupportReplyStates,
    AdminWithdrawStates,
    AdminUserStates,
    NumberUploadStates,
)
from app.admin_bot.views import (
    build_dashboard_text,
    build_processed_withdraw_card,
    build_settings_text,
    build_user_card,
)
from app.db.models import (
    Number,
    NumberStatus,
    OTPLog,
    SupportTicket,
    TicketStatus,
    User,
    UserWallet,
    WithdrawMethod,
    WithdrawRequest,
    WithdrawStatus,
)
from app.db.repositories import (
    number_repo,
    settings_repo,
    stats_repo,
    support_repo,
    withdraw_repo,
)
from app.db.repositories.number_repo import RangeStock
from app.emojis import plain_button_text
from app.services import settings_service
from app.services.lamix_client import LamixExtendedAPIDisabledError
from app.services.number_sync import NumberSyncService, SyncStatus
from app.user_bot.constants import CB_WITHDRAW_START
from app.user_bot.handlers import balance as user_balance
from app.user_bot.handlers import support as user_support
from app.user_bot.notifications import notify_admins_withdraw
from app.user_bot.states import SupportStates, WithdrawStates
from tests.admin_helpers import (
    BroadcastBot,
    DownloadBot,
    FakeNumberSync,
    make_document_message,
    make_formatted_message,
    make_photo_message,
    seed_rows,
    seed_settings,
    sqlite_factory,
)
from tests.helpers import (
    FakeBot,
    FakeSession,
    FakeState,
    make_callback,
    make_editable_message,
    make_message,
)

NOW = datetime(2026, 8, 27, 12, 0, tzinfo=timezone.utc)


def _user(
    telegram_id: int = 555,
    *,
    username: str | None = "tester",
    full_name: str = "Test User",
    balance: str = "100.00",
    total_otps: int = 0,
    total_earned: str = "0.00",
    is_banned: bool = False,
) -> User:
    return User(
        telegram_id=telegram_id,
        username=username,
        full_name=full_name,
        balance_bdt=Decimal(balance),
        total_otps=total_otps,
        total_earned_bdt=Decimal(total_earned),
        is_banned=is_banned,
        created_at=NOW,
    )


def _withdraw(
    request_id: int,
    *,
    user_id: int = 555,
    amount: str = "100.00",
    method: str = WithdrawMethod.BKASH,
    account: str = "01712345678",
    status: str = WithdrawStatus.PENDING,
) -> WithdrawRequest:
    return WithdrawRequest(
        id=request_id,
        user_id=user_id,
        method=method,
        account_info=account,
        amount_bdt=Decimal(amount),
        status=status,
        created_at=NOW,
    )


def _callback_data(markup) -> list[str]:
    if markup is None:
        return []
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data
    ]


def _labels(markup) -> list[str]:
    return [
        button.text
        for row in markup.inline_keyboard
        for button in row
    ]


def _reply_rows(markup) -> list[list[str]]:
    return [[button.text for button in row] for row in markup.keyboard]


# ─────────────────────────────────────────────────────────────────────────────
# Middleware & dispatcher security
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_admin_middleware_blocks_unauthorized_message_and_callback(
    app_settings, monkeypatch
) -> None:
    middleware = AdminOnlyMiddleware(app_settings)
    called = False

    async def handler(event, data):  # pragma: no cover - must not run
        nonlocal called
        called = True

    events = [
        (make_message("/start", user_id=999)[0], "text"),
        (make_callback("adm:dashboard", user_id=999)[0], "callback"),
    ]
    # Dynamic admins live in bot_settings, so a read-only session is opened
    # before denying an unknown user.
    class _SessionCtx:
        async def __aenter__(self):
            return FakeSession()

        async def __aexit__(self, *exc_info):
            return False

    monkeypatch.setattr(
        "app.admin_bot.middlewares.AsyncSessionLocal", _SessionCtx
    )

    message, sent = make_message("/start", user_id=999)
    await middleware(handler, message, {})
    assert called is False
    assert len(sent) == 1
    assert "Admins only" in sent[0]["text"]

    callback, answered = make_callback("adm:dashboard", user_id=999)
    await middleware(handler, callback, {})
    assert called is False
    assert len(answered) == 1
    assert "Admins only" in answered[0]["text"]
    assert answered[0]["show_alert"] is True

    # Ensure event list is still referenced (sanity on construction above).
    assert len(events) == 2


@pytest.mark.asyncio
async def test_admin_middleware_injects_session_and_settings_for_admin(
    app_settings, monkeypatch
) -> None:
    captured: dict = {}

    async def handler(event, data):
        captured.update(data)
        return "ok"

    async with sqlite_factory() as factory:
        await seed_settings(factory, {"otp_reward_bdt": "5.50", "credit_on_pending": "false"})
        monkeypatch.setattr("app.admin_bot.middlewares.AsyncSessionLocal", factory)
        middleware = AdminOnlyMiddleware(app_settings)
        message, _ = make_message("/start", user_id=111)
        result = await middleware(handler, message, {})

    assert result == "ok"
    assert captured["settings"].otp_reward_bdt == Decimal("5.5000")
    assert captured["settings"].credit_on_pending is False
    assert captured["app_settings"] is app_settings
    assert captured["session"].in_transaction() is False


def test_build_admin_dispatcher_attaches_admin_middleware(app_settings) -> None:
    dp = build_admin_dispatcher(app_settings)
    message_middlewares = list(dp.message.outer_middleware._middlewares)
    callback_middlewares = list(dp.callback_query.outer_middleware._middlewares)
    assert any(isinstance(m, AdminOnlyMiddleware) for m in message_middlewares)
    assert any(isinstance(m, AdminOnlyMiddleware) for m in callback_middlewares)
    assert len(dp.sub_routers) == 1


# ─────────────────────────────────────────────────────────────────────────────
# Menu, keyboards and static views
# ─────────────────────────────────────────────────────────────────────────────
def test_admin_main_menu_exact_rows() -> None:
    markup = admin_main_menu_keyboard()
    assert _reply_rows(markup) == [
        [plain_button_text(label) for label in row] for row in ADMIN_MENU_ROWS
    ]
    assert ADMIN_MENU_ROWS == (
        (BTN_DASHBOARD, BTN_NUMBERS),
        (BTN_WITHDRAWS, BTN_USERS),
        (BTN_SETTINGS, BTN_BROADCAST),
        (BTN_SUPPORT_TICKETS, "🧪 Audit"),
    )
    assert markup.resize_keyboard is True
    assert markup.is_persistent is False
    assert markup.one_time_keyboard is False


def test_service_buttons_render_exact_names_without_default_emoji() -> None:
    upload = _labels(admin_kb.upload_services_keyboard(("Instagram",)))
    assert "Instagram" in upload
    assert all("📱 Instagram" != label for label in upload)
    manage = _labels(admin_kb.services_manage_keyboard(("Instagram",)))
    assert "Remove Service: Instagram" in manage
    assert all("📱" not in label for label in manage)


@pytest.mark.asyncio
async def test_menu_start_and_persistent_buttons(bot_settings) -> None:
    message, sent = make_message("/start", user_id=111)
    state = FakeState(state="AdminUserStates:waiting_search")
    await menu_handler.cmd_start(message, state)
    assert state.cleared == 1
    assert _reply_rows(sent[0]["reply_markup"]) == [
        [plain_button_text(label) for label in row] for row in ADMIN_MENU_ROWS
    ]
    assert "Trust OTP Admin Panel" in sent[0]["text"]

    # Slash /cancel clears any FSM and restores the admin menu.
    message2, sent2 = make_message("/cancel", user_id=111)
    state2 = FakeState(state="AdminSettingsStates:entering_otp_reward")
    await menu_handler.cmd_cancel(message2, state2)
    assert state2.cleared == 1
    assert _reply_rows(sent2[0]["reply_markup"]) == _reply_rows(admin_main_menu_keyboard())

    # Persistent menu buttons open each section.
    message3, sent3 = make_message(BTN_USERS, user_id=111)
    state3 = FakeState()
    await menu_handler.menu_users(message3, state3)
    assert state3.state == AdminUserStates.waiting_search
    assert "Send the user's" in sent3[0]["text"]

    message4, sent4 = make_message(BTN_BROADCAST, user_id=111)
    state4 = FakeState()
    await menu_handler.menu_broadcast(message4, state4)
    assert state4.state == AdminBroadcastStates.waiting_message
    assert "Broadcast" in sent4[0]["text"]

    message5, sent5 = make_message(BTN_SETTINGS, user_id=111)
    state5 = FakeState()
    async with sqlite_factory() as factory:
        async with factory() as session:
            await menu_handler.menu_settings(
                message5, state5, session=session, app_settings=None
            )
    assert "Bot Settings" in sent5[0]["text"]
    assert state5.cleared == 1


def test_admin_inline_keyboards_have_back_buttons_and_safe_callbacks(
    bot_settings,
) -> None:
    keyboards = [
        dashboard_keyboard(),
        numbers_keyboard(bot_settings),
        upload_services_keyboard(bot_settings.enabled_services),
        settings_keyboard(bot_settings),
        withdraw_action_keyboard(42),
        admin_ticket_keyboard(7, 555),
    ]
    for keyboard in keyboards:
        callbacks = _callback_data(keyboard)
        assert all(len(data.encode("utf-8")) <= 64 for data in callbacks)

    dashboard = dashboard_keyboard()
    assert "Refresh" in _labels(dashboard)
    assert CB_DASH_REFRESH in _callback_data(dashboard)
    assert CB_ADMIN_HOME in _callback_data(dashboard)

    numbers = numbers_keyboard(bot_settings)
    labels = _labels(numbers)
    for expected in [
        "Sync All Panels",
        "Upload Numbers",
        "Ranges & Stock",
        "Manage Panels",
        "Back",
    ]:
        assert expected in labels
    assert CB_SYNC_NOW in _callback_data(numbers)
    assert CB_SOURCE_TOGGLE not in _callback_data(numbers)
    assert CB_UPLOAD in _callback_data(numbers)
    assert CB_RANGES in _callback_data(numbers)

    upload = upload_services_keyboard(bot_settings.enabled_services)
    assert "Unassigned (Hidden)" in _labels(upload)
    assert all(
        not label.startswith("📱") for label in _labels(upload)
    )
    assert CB_UPLOAD_ALL in _callback_data(upload)
    assert f"{CB_UPLOAD_SERVICE_PREFIX}0" in _callback_data(upload)

    settings_markup = settings_keyboard(bot_settings)
    setting_labels = [
        label
        for keyboard in [
            settings_markup,
            settings_economy_keyboard(bot_settings),
            settings_allocation_keyboard(bot_settings),
            settings_general_keyboard(bot_settings),
        ]
        for label in _labels(keyboard)
    ]
    for expected in [
        "OTP Reward (BDT)",
        "Min Withdraw (BDT)",
        "Manage Services",
        "Welcome Message",
        "OTP Group ID",
        "Credit on Pending: ON",
        "Maintenance Mode: OFF",
        "Back",
    ]:
        assert any(label == expected or expected in label for label in setting_labels), expected

    withdraw = withdraw_action_keyboard(42)
    rows = [[b.text for b in row] for row in withdraw.inline_keyboard]
    assert rows[0] == ["Approve", "Reject & Refund"]
    assert _callback_data(withdraw) == ["wd_approve:42", "wd_reject:42"]

    ticket = admin_ticket_keyboard(7, 555)
    assert _callback_data(ticket) == [
        "adm_support_reply:7:555",
        "support_close:7",
    ]
    assert "Reply" in _labels(ticket)

    card = user_card_keyboard(555, is_banned=False, has_locked=True)
    card_labels = _labels(card)
    for expected in [
        "Add Balance",
        "Cut Balance",
        "Withdraw History",
        "Message User",
        "Ban",
        "Back",
    ]:
        assert expected in card_labels
    card_callbacks = _callback_data(card)
    assert f"{CB_USER_ADD_PREFIX}555" in card_callbacks
    assert f"{CB_USER_CUT_PREFIX}555" in card_callbacks
    assert f"{CB_USER_BAN_PREFIX}555" in card_callbacks
    banned_card = user_card_keyboard(555, is_banned=True, has_locked=False)
    assert "Unban" in _labels(banned_card)

    # Semantic Bot API 9.4 styles across admin actions.
    assert dashboard.inline_keyboard[0][0].style == "success"
    assert dashboard.inline_keyboard[-1][0].style == "danger"
    assert numbers.inline_keyboard[0][0].style == "success"
    assert withdraw.inline_keyboard[0][0].style == "success"
    assert withdraw.inline_keyboard[0][1].style == "danger"
    assert ticket.inline_keyboard[0][0].style == "primary"
    card_styles = {
        button.text: button.style
        for row in card.inline_keyboard
        for button in row
    }
    assert card_styles["Add Balance"] == "success"
    assert card_styles["Cut Balance"] == "danger"
    assert card_styles["Ban"] == "danger"


def _markup_buttons(markup):
    if hasattr(markup, "inline_keyboard"):
        return [button for row in markup.inline_keyboard for button in row]
    return [button for row in markup.keyboard for button in row]


def test_every_admin_keyboard_button_is_styled(bot_settings) -> None:
    """Standing rule: no admin button may ever have style=None."""
    stock = RangeStock(
        key="r1",
        range_id="r1",
        range_name="BD Robi",
        available_count=4,
        locked_count=1,
        inactive_count=0,
        total_count=5,
    )
    request = _withdraw(1)
    ticket = SupportTicket(
        id=1,
        user_id=555,
        message_text="Help",
        status=TicketStatus.OPEN,
        created_at=NOW,
    )
    markups = {
        "reply_menu": admin_main_menu_keyboard(),
        "home": admin_kb.home_keyboard(),
        "back_home": admin_kb.back_home_keyboard(),
        "dashboard": admin_kb.dashboard_keyboard(),
        "numbers": admin_kb.numbers_keyboard(bot_settings),
        "upload_services": admin_kb.upload_services_keyboard(
            bot_settings.enabled_services
        ),
        "upload_cancel": admin_kb.upload_cancel_keyboard(),
        "numbers_result": admin_kb.numbers_result_keyboard(),
        "ranges": admin_kb.ranges_keyboard(
            [stock], {"BD Robi": "🇧🇩 Bangladesh"}
        ),
        "range_detail": admin_kb.range_detail_keyboard(stock),
        "range_detail_with_rate": admin_kb.range_detail_keyboard(
            stock, Decimal("1.50")
        ),
        "range_service": admin_kb.range_service_keyboard(
            "r1", bot_settings.enabled_services, "Facebook"
        ),
        "range_service_unassigned": admin_kb.range_service_keyboard(
            "r1", bot_settings.enabled_services, None
        ),
        "range_confirm": admin_kb.range_delete_confirm_keyboard("r1"),
        "withdraw_action": admin_kb.withdraw_action_keyboard(1),
        "withdraw_page": admin_kb.withdraw_page_keyboard(0, 2, [request]),
        "withdraw_back": admin_kb.withdraw_list_back_keyboard(),
        "ticket": admin_kb.admin_ticket_keyboard(1, 555),
        "support_page": admin_kb.support_page_keyboard(0, 2, [ticket]),
        "support_back": admin_kb.support_list_back_keyboard(),
        "support_cancel": admin_kb.support_reply_cancel_keyboard(),
        "user_search": admin_kb.user_search_keyboard(),
        "user_card": admin_kb.user_card_keyboard(
            555, is_banned=False, has_locked=True
        ),
        "user_card_banned": admin_kb.user_card_keyboard(
            555, is_banned=True, has_locked=False
        ),
        "balance_input": admin_kb.balance_input_keyboard("adm:home"),
        "fsm_cancel": admin_kb.fsm_cancel_keyboard("adm:settings"),
        "fsm_cancel_plain": admin_kb.fsm_cancel_keyboard(),
        "settings": admin_kb.settings_keyboard(bot_settings),
        "settings_economy": admin_kb.settings_economy_keyboard(bot_settings),
        "settings_allocation": admin_kb.settings_allocation_keyboard(
            bot_settings
        ),
        "settings_general": admin_kb.settings_general_keyboard(bot_settings),
        "services_manage": admin_kb.services_manage_keyboard(["Facebook"]),
        "broadcast_prompt": admin_kb.broadcast_prompt_keyboard(),
        "broadcast_preview": admin_kb.broadcast_preview_keyboard(),
        "broadcast_done": admin_kb.broadcast_done_keyboard(),
        "audit": admin_kb.audit_keyboard(True),
        "audit_off": admin_kb.audit_keyboard(False),
        "withdraw_hub": admin_kb.withdraw_hub_keyboard(
            SimpleNamespace(pending_count=2), False
        ),
        "withdraw_hub_paused": admin_kb.withdraw_hub_keyboard(
            SimpleNamespace(pending_count=0), True
        ),
        "withdraw_tab": admin_kb.withdraw_tab_keyboard(
            "pending", 0, 2, [request]
        ),
        "withdraw_detail": admin_kb.withdraw_detail_keyboard(request),
        "withdraw_detail_done": admin_kb.withdraw_detail_keyboard(
            _withdraw(2, status=WithdrawStatus.APPROVED)
        ),
        "reject_reason": admin_kb.reject_reason_keyboard(1),
        "payment_methods": admin_kb.payment_methods_keyboard(
            {"bKash": True, "Nagad": False}
        ),
        "withdraw_history": admin_kb.withdraw_history_keyboard([request]),
    }
    allowed = {"primary", "success", "danger"}
    for name, markup in markups.items():
        buttons = _markup_buttons(markup)
        assert buttons, f"{name} has no buttons"
        for button in buttons:
            assert button.style in allowed, (
                f"{name}: button {button.text!r} has style {button.style!r}"
            )


@pytest.mark.asyncio
async def test_settings_three_submenus_cover_every_setting(app_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(factory, {})
        async with factory() as session:
            seen: set[str] = set()
            screens = [
                (
                    CB_SETTINGS_ECONOMY,
                    settings_handler.cb_settings_economy,
                    "Economy &amp; Rewards",
                ),
                (
                    CB_SETTINGS_ALLOCATION,
                    settings_handler.cb_settings_allocation,
                    "Allocation &amp; Services",
                ),
                (
                    CB_SETTINGS_GENERAL,
                    settings_handler.cb_settings_general,
                    "Bot &amp; General",
                ),
            ]
            for data, handler, expected in screens:
                msg, edits = make_editable_message(chat_id=111)
                callback, _ = make_callback(
                    data, user_id=111, message=msg
                )
                await handler(
                    callback,
                    state=FakeState(),
                    session=session,
                    app_settings=app_settings,
                )
                assert expected in edits[-1]["text"]
                seen.update(_callback_data(edits[-1]["reply_markup"]))

    assert {
        CB_SET_REWARD,
        CB_SET_MIN_WITHDRAW,
        CB_TOGGLE_CREDIT,
        CB_SET_NUMBERS_PER_ALLOC,
        CB_SET_SERVICES,
        CB_SET_GROUP,
        CB_SET_OTP_GROUP_URL,
        CB_SET_WELCOME,
        CB_TOGGLE_MAINTENANCE,
    } <= seen


# ─────────────────────────────────────────────────────────────────────────────
# Dashboard
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_dashboard_stats_and_html_from_live_database(bot_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(101, username="alice", is_banned=False),
            _user(102, username="bob", is_banned=True),
            Number(
                id=1,
                msisdn="447700900001",
                range_name="UK",
                range_id="r1",
                status=NumberStatus.AVAILABLE,
            ),
            Number(
                id=2,
                msisdn="447700900002",
                range_name="UK",
                range_id="r1",
                status=NumberStatus.LOCKED,
                locked_by_user_id=101,
            ),
            Number(
                id=3,
                msisdn="447700900003",
                range_name="UK",
                range_id="r1",
                status=NumberStatus.INACTIVE,
            ),
            OTPLog(
                msisdn="447700900001",
                cli="",
                content="code",
                api_time=NOW - timedelta(hours=1),
                api_status="pending",
                reward_bdt=Decimal("2.50"),
                credited_at=NOW - timedelta(hours=1),
            ),
            OTPLog(
                msisdn="447700900001",
                cli="",
                content="old",
                api_time=NOW - timedelta(days=2),
                api_status="cleared",
                reward_bdt=Decimal("2.00"),
                credited_at=NOW - timedelta(days=2),
            ),
            _withdraw(1, amount="50.00", status=WithdrawStatus.PENDING),
            _withdraw(2, amount="25.00", status=WithdrawStatus.PENDING),
            _withdraw(3, amount="75.00", status=WithdrawStatus.APPROVED),
        )
        async with factory() as session:
            stats = await stats_repo.get_dashboard_stats(session, now=NOW)

        assert stats.total_users == 2
        assert stats.banned_users == 1
        assert stats.available_numbers == 1
        assert stats.locked_numbers == 1
        assert stats.inactive_numbers == 1
        assert stats.today_otps == 1
        assert stats.all_time_otps == 2
        assert stats.total_credited_bdt == Decimal("4.5000")
        assert stats.pending_withdraw_count == 2
        assert stats.pending_withdraw_total_bdt == Decimal("75.0000")

        sync = SyncStatus(
            last_attempt_at=NOW,
            last_success_at=NOW,
            last_result="Synced 5 numbers",
            last_source="cdrs",
            synced_count=5,
        )
        text = build_dashboard_text(stats, sync)
        assert "Total Users: <b>2</b>" in text
        assert "Banned Users: <b>1</b>" in text
        assert "Available: <b>1</b>" in text
        assert "Used: <b>1</b>" in text
        assert "Inactive: <b>1</b>" in text
        assert "Today's OTPs: <b>1</b>" in text
        assert "All-Time OTPs: <b>2</b>" in text
        assert "Total BDT Credited: <b>4.50 BDT</b>" in text
        assert "Count: <b>2</b>" in text
        assert "Total: <b>75.00 BDT</b>" in text
        assert "Synced 5 numbers" in text

        failed = SyncStatus(
            last_attempt_at=NOW,
            last_result="403 extended_api_disabled",
            last_error="403 extended_api_disabled — disabled",
            paused_seconds_remaining=600,
        )
        error_text = build_dashboard_text(stats, failed)
        assert "❌ Error" in error_text
        assert "403 extended_api_disabled" in error_text
        assert "10 min remaining" in error_text

        # Refresh callback edits the dashboard message via the live session.
        call_msg, edits = make_editable_message(chat_id=111)
        callback, answered = make_callback(
            CB_DASH_REFRESH, user_id=111, message=call_msg
        )
        state = FakeState()
        await dashboard_handler.cb_dashboard(
            callback,
            state=state,
            session=session,
            number_sync=SimpleNamespace(status=sync),
        )
        assert edits and "Admin Dashboard" in edits[-1]["text"]
        assert "Synced 5 numbers" in edits[-1]["text"]
        assert answered[-1]["text"] == "🔄 Updated!"
        assert CB_DASH_REFRESH in _callback_data(edits[-1]["reply_markup"])


# ─────────────────────────────────────────────────────────────────────────────
# Numbers & Sync
# ─────────────────────────────────────────────────────────────────────────────
def test_parse_numbers_text_handles_lines_commas_and_blank_input() -> None:
    assert numbers_handler.parse_numbers_text("") == []
    assert numbers_handler.parse_numbers_text(" \n , \r\n ") == []
    assert numbers_handler.parse_numbers_text("111\n222, 333\r\n444") == [
        "111",
        "222",
        "333",
        "444",
    ]


@pytest.mark.asyncio
async def test_sync_now_calls_force_and_reports_success(bot_settings) -> None:
    post = SyncStatus(
        last_attempt_at=NOW,
        last_success_at=NOW,
        last_result="Synced 5 numbers across 2 ranges",
        last_source="cdrs",
        synced_count=5,
    )
    sync = FakeNumberSync(status=SyncStatus(), post_status=post)
    msg, edits = make_editable_message(chat_id=111)
    callback, answered = make_callback(CB_SYNC_NOW, user_id=111, message=msg)
    state = FakeState()
    await numbers_handler.cb_sync_now(
        callback, state=state, settings=bot_settings, number_sync=sync
    )
    assert sync.calls == [True]
    assert "Synced 5 numbers across 2 ranges" in edits[-1]["text"]
    assert "Synced 5 numbers across 2 ranges" in answered[-1]["text"]
    assert any(data == CB_SYNC_NOW for data in _callback_data(edits[-1]["reply_markup"]))
    assert state.cleared == 1


@pytest.mark.asyncio
async def test_sync_now_reports_exact_disabled_api_error(bot_settings) -> None:
    post = SyncStatus(
        last_attempt_at=NOW,
        last_result="403 extended_api_disabled",
        last_error=(
            "403 extended_api_disabled — Lamix Extended API is disabled. "
            "Sync paused for 60 minutes; using local numbers."
        ),
        last_source="generated",
        paused_seconds_remaining=3600,
    )
    sync = FakeNumberSync(status=SyncStatus(), post_status=post)
    msg, edits = make_editable_message(chat_id=111)
    callback, answered = make_callback(CB_SYNC_NOW, user_id=111, message=msg)
    await numbers_handler.cb_sync_now(
        callback, state=FakeState(), settings=bot_settings, number_sync=sync
    )
    assert "403 extended_api_disabled" in edits[-1]["text"]
    assert "Sync paused for 60 minutes" in edits[-1]["text"]
    assert answered[-1]["show_alert"] is True
    assert "403 extended_api_disabled" in answered[-1]["text"]


@pytest.mark.asyncio
async def test_sync_now_handles_unexpected_exception_and_missing_service(
    bot_settings,
) -> None:
    sync = FakeNumberSync(error=RuntimeError("boom"))
    msg, edits = make_editable_message(chat_id=111)
    callback, answered = make_callback(CB_SYNC_NOW, user_id=111, message=msg)
    await numbers_handler.cb_sync_now(
        callback, state=FakeState(), settings=bot_settings, number_sync=sync
    )
    assert "boom" in edits[-1]["text"]
    assert answered[-1]["show_alert"] is True

    msg2, edits2 = make_editable_message(chat_id=111)
    callback2, answered2 = make_callback(CB_SYNC_NOW, user_id=111, message=msg2)
    await numbers_handler.cb_sync_now(
        callback2, state=FakeState(), settings=bot_settings, number_sync=None
    )
    assert edits2 == []
    assert answered2[-1]["show_alert"] is True
    assert "not available" in answered2[-1]["text"]


@pytest.mark.asyncio
async def test_real_number_sync_force_bypasses_cooldown_and_uses_new_source(
    bot_settings, app_settings
) -> None:
    class Client:
        def __init__(self) -> None:
            self.fail = True
            self.sources: list[str] = []

        async def get_ranges(self):
            if self.fail:
                raise LamixExtendedAPIDisabledError(
                    "disabled",
                    status_code=403,
                    error_code="extended_api_disabled",
                )
            return [{"id": "r1", "name": "UK Mobile", "active": True}]

        async def get_all_numbers(self, limit=500, *, source="cdrs"):
            self.sources.append(source)
            return [
                {"number": "447700900123", "rangeId": "r1", "status": "active"}
            ]

    async with sqlite_factory() as factory:
        await seed_settings(factory, {"lamix_number_source": "cdrs"})
        clock = SimpleNamespace(now=1000.0)
        client = Client()
        service = NumberSyncService(
            client=client,
            session_factory=factory,
            interval_seconds=60,
            extended_disabled_cooldown_seconds=3600,
            clock=lambda: clock.now,
        )

        assert await service.sync_once() is False
        assert service.status.last_result == "403 extended_api_disabled"
        assert service.status.paused is True

        # Cooldown skips ordinary runs without touching the API.
        client.fail = False
        assert await service.sync_once() is False
        assert client.sources == []

        # Admin toggle writes the new source; forced sync uses it immediately.
        async with factory() as session:
            await settings_service.update_setting(
                session, "lamix_number_source", "generated"
            )
        assert await service.sync_once(force=True) is True
        assert client.sources == ["generated"]
        status = service.status
        assert status.last_error is None
        assert status.last_source == "generated"
        assert status.synced_count == 1
        assert status.last_result == "Synced 1 Lamix numbers across 1 ranges"

        async with factory() as session:
            saved = await number_repo.get_range_stock(session)
        assert [(s.range_name, s.available_count) for s in saved] == [
            ("UK Mobile", 1)
        ]


@pytest.mark.asyncio
async def test_source_toggle_updates_db_inside_lamix_control(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(factory, {"lamix_number_source": "cdrs"})
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                CB_SOURCE_TOGGLE, user_id=111, message=msg
            )
            state = FakeState()
            await panels_handler.cb_lamix_source(
                callback, state=state, session=session
            )
            assert (await settings_repo.get_all(session))[
                "lamix_number_source"
            ] == "generated"
            assert "Lamix source set to" in edits[-1]["text"]
            assert "Source:</b> <code>generated</code>" in edits[-1]["text"]
            assert "Source: generated" in answered[-1]["text"]
            assert state.cleared == 1

            msg2, edits2 = make_editable_message(chat_id=111)
            callback2, answered2 = make_callback(
                CB_SOURCE_TOGGLE, user_id=111, message=msg2
            )
            await panels_handler.cb_lamix_source(
                callback2, state=FakeState(), session=session
            )
            assert (await settings_repo.get_all(session))[
                "lamix_number_source"
            ] == "cdrs"
            assert "Source:</b> <code>cdrs</code>" in edits2[-1]["text"]
            assert "Source: cdrs" in answered2[-1]["text"]


@pytest.mark.asyncio
async def test_sync_all_panels_records_multi_panel_summary(
    bot_settings, monkeypatch
) -> None:
    from app.services.panel_sync import PanelSyncEntry

    async def fake_sync_all(session):
        return [
            PanelSyncEntry(1, "Lamix", 200, 20, None),
            PanelSyncEntry(2, "PS Call", 30, 3, None),
        ]

    monkeypatch.setattr(
        numbers_handler, "sync_all_active_panels", fake_sync_all
    )
    async with sqlite_factory() as factory:
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                CB_SYNC_NOW, user_id=111, message=msg
            )
            await numbers_handler.cb_sync_now(
                callback,
                state=FakeState(),
                settings=bot_settings,
                number_sync=None,
                session=session,
            )
            text = edits[-1]["text"]
            assert "Status: <b>OK</b>" in text
            assert (
                "Synced 230 numbers across 2 active panels "
                "(Lamix: 200, PS Call: 30)" in text
            )
            assert "Lamix numbers" not in text
            assert "OK:" in answered[-1]["text"]


@pytest.mark.asyncio
async def test_upload_numbers_via_text_flow_preserves_locked_and_reports_skipped(
    bot_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            Number(
                id=1,
                msisdn="111",
                range_name="Legacy",
                range_id="legacy",
                service_name="Facebook",
                status=NumberStatus.LOCKED,
                locked_by_user_id=555,
            ),
        )
        async with factory() as session:
            state = FakeState()
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                f"{CB_UPLOAD_SERVICE_PREFIX}0",
                user_id=111,
                message=msg,
            )
            await numbers_handler.cb_upload_choose_service(
                callback, state=state, settings=bot_settings
            )
            assert state.state == NumberUploadStates.waiting_range
            assert state.data["upload_service"] == "Facebook"
            assert "Facebook" in edits[-1]["text"]
            assert "range name" in edits[-1]["text"]

            r_message, r_sent = make_message("UK Batch", user_id=111)
            await numbers_handler.upload_range_input(r_message, state=state)
            assert state.state == NumberUploadStates.waiting_numbers
            assert state.data["upload_range_name"] == "UK Batch"
            assert "UK Batch" in r_sent[0]["text"]

            n_message, n_sent = make_message(
                "111\n222, 333\n222\n\n", user_id=111
            )
            await numbers_handler.upload_numbers_input(
                n_message,
                state=state,
                session=session,
                bot=DownloadBot(),
            )
            assert state.state is None
            result_text = n_sent[0]["text"]
            assert "Added:</b> 2" in result_text
            assert "Skipped:</b> 2" in result_text
            assert "Facebook" in result_text
            assert "UK Batch" in result_text

            locked = await number_repo.get_locked_number(session, 555)
            assert locked is not None and locked.msisdn == "111"
            assert locked.range_name == "Legacy"

            rows = list(
                (
                    await session.scalars(
                        select(Number).order_by(Number.msisdn)
                    )
                ).all()
            )
            by_msisdn = {row.msisdn: row for row in rows}
            assert by_msisdn["111"].status == NumberStatus.LOCKED
            assert by_msisdn["111"].service_name == "Facebook"
            assert by_msisdn["222"].status == NumberStatus.AVAILABLE
            assert by_msisdn["222"].range_name == "UK Batch"
            assert by_msisdn["222"].service_name == "Facebook"
            assert by_msisdn["222"].range_id is None
            assert by_msisdn["333"].status == NumberStatus.AVAILABLE


@pytest.mark.asyncio
async def test_upload_numbers_via_txt_document_generic_and_validation() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            state = FakeState(
                {
                    "upload_service": None,
                    "upload_range_name": "TXT Range",
                },
                state=NumberUploadStates.waiting_numbers,
            )
            bot = DownloadBot(files={"file-1": b"9001,9002\n9003\n9001\n"})
            message, sent = make_document_message(file_name="numbers.txt")
            await numbers_handler.upload_numbers_input(
                message, state=state, session=session, bot=bot
            )
            assert state.state is None
            assert "Added:</b> 3" in sent[0]["text"]
            assert "Skipped:</b> 1" in sent[0]["text"]
            assert "Unassigned (Hidden)" in sent[0]["text"]

            stocks = await number_repo.get_range_stock(session)
            assert len(stocks) == 1
            assert stocks[0].range_name == "TXT Range"
            assert stocks[0].available_count == 3
            row = (
                await session.scalars(
                    select(Number).where(Number.msisdn == "9001")
                )
            ).one()
            assert row.service_name is None
            assert row.status == NumberStatus.AVAILABLE

            # Wrong file type keeps the FSM open and does not write.
            state2 = FakeState(
                {"upload_service": "Facebook", "upload_range_name": "X"},
                state=NumberUploadStates.waiting_numbers,
            )
            bad_message, bad_sent = make_document_message(file_name="numbers.csv")
            await numbers_handler.upload_numbers_input(
                bad_message, state=state2, session=session, bot=DownloadBot()
            )
            assert ".txt" in bad_sent[0]["text"]
            assert state2.state == NumberUploadStates.waiting_numbers

            # Empty content keeps the FSM open with a clear error.
            state3 = FakeState(
                {"upload_service": "Facebook", "upload_range_name": "X"},
                state=NumberUploadStates.waiting_numbers,
            )
            empty_message, empty_sent = make_message("  \n , ", user_id=111)
            await numbers_handler.upload_numbers_input(
                empty_message, state=state3, session=session, bot=DownloadBot()
            )
            assert "No numbers found" in empty_sent[0]["text"]
            assert state3.state == NumberUploadStates.waiting_numbers


@pytest.mark.asyncio
async def test_upload_choose_service_handles_all_and_invalid_indexes(
    bot_settings,
) -> None:
    msg, edits = make_editable_message(chat_id=111)
    callback, answered = make_callback(CB_UPLOAD_ALL, user_id=111, message=msg)
    state = FakeState()
    await numbers_handler.cb_upload_choose_service(
        callback, state=state, settings=bot_settings
    )
    assert state.state == NumberUploadStates.waiting_range
    assert state.data["upload_service"] is None
    assert "Unassigned (Hidden)" in edits[-1]["text"]
    assert "Manual/Legacy stock" in edits[-1]["text"]

    msg2, _ = make_editable_message(chat_id=111)
    callback2, answered2 = make_callback(
        f"{CB_UPLOAD_SERVICE_PREFIX}99", user_id=111, message=msg2
    )
    state2 = FakeState()
    await numbers_handler.cb_upload_choose_service(
        callback2, state=state2, settings=bot_settings
    )
    assert state2.state is None
    assert answered2[-1]["show_alert"] is True

    msg3, _ = make_editable_message(chat_id=111)
    callback3, answered3 = make_callback(
        f"{CB_UPLOAD_SERVICE_PREFIX}abc", user_id=111, message=msg3
    )
    await numbers_handler.cb_upload_choose_service(
        callback3, state=FakeState(), settings=bot_settings
    )
    assert answered3[-1]["show_alert"] is True

    # Range name is validated for blank and overly long input.
    state4 = FakeState(
        {"upload_service": "Facebook"}, state=NumberUploadStates.waiting_range
    )
    blank_message, blank_sent = make_message("   ", user_id=111)
    await numbers_handler.upload_range_input(blank_message, state=state4)
    assert state4.state == NumberUploadStates.waiting_range
    assert "range name" in blank_sent[0]["text"].lower()

    long_message, long_sent = make_message("x" * 129, user_id=111)
    await numbers_handler.upload_range_input(long_message, state=state4)
    assert state4.state == NumberUploadStates.waiting_range
    assert "too long" in long_sent[0]["text"]


@pytest.mark.asyncio
async def test_ranges_and_delete_preserve_locked_numbers() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            Number(
                id=1,
                msisdn="1001",
                range_name="UK",
                range_id="r1",
                status=NumberStatus.AVAILABLE,
            ),
            Number(
                id=2,
                msisdn="1002",
                range_name="UK",
                range_id="r1",
                status=NumberStatus.INACTIVE,
            ),
            Number(
                id=3,
                msisdn="1003",
                range_name="UK",
                range_id="r1",
                status=NumberStatus.LOCKED,
                locked_by_user_id=555,
            ),
            Number(
                id=4,
                msisdn="2001",
                range_name="PK",
                range_id="r2",
                status=NumberStatus.AVAILABLE,
            ),
        )
        await seed_settings(
            factory,
            {
                "range_display_labels": json.dumps({"UK": "🇬🇧 United Kingdom"}),
                "range_service_map": json.dumps({"UK": "Facebook"}),
            },
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(CB_RANGES, user_id=111, message=msg)
            await numbers_handler.cb_ranges(callback, state=FakeState(), session=session)
            text = edits[-1]["text"]
            assert "UK" in text and "PK" in text
            assert "1 avail" in text
            assert "1 used" in text
            assert "1 inactive" in text
            callbacks = _callback_data(edits[-1]["reply_markup"])
            assert f"{CB_RANGE_DETAIL_PREFIX}r1" in callbacks
            assert f"{CB_RANGE_DETAIL_PREFIX}r2" in callbacks
            labels = _labels(edits[-1]["reply_markup"])
            assert any(
                "United Kingdom (1 avail / 1 used)" in label
                for label in labels
            )
            assert any("PK (1 avail / 0 used)" in label for label in labels)

            # Range Detail Card: only Edit Label / Delete / Back.
            detail_msg, detail_edits = make_editable_message(chat_id=111)
            detail_cb, _ = make_callback(
                f"{CB_RANGE_DETAIL_PREFIX}r1",
                user_id=111,
                message=detail_msg,
            )
            await numbers_handler.cb_range_detail(
                detail_cb, state=FakeState(), session=session
            )
            detail_text = detail_edits[-1]["text"]
            assert "Range Detail" in detail_text
            assert "UK" in detail_text
            assert "Available:</b> 1" in detail_text
            assert "Used:</b> 1" in detail_text
            assert "Inactive:</b> 1" in detail_text
            assert "Service:</b>" in detail_text
            assert "Facebook" in detail_text
            assert "5323261730283863478" in detail_text
            detail_callbacks = _callback_data(detail_edits[-1]["reply_markup"])
            assert f"{CB_RANGE_LABEL_PREFIX}r1" in detail_callbacks
            assert f"{CB_RANGE_DELETE_PREFIX}r1" in detail_callbacks
            assert CB_RANGES in detail_callbacks

            confirm_msg, confirm_edits = make_editable_message(chat_id=111)
            confirm_cb, _ = make_callback(
                f"{CB_RANGE_DELETE_PREFIX}r1",
                user_id=111,
                message=confirm_msg,
            )
            await numbers_handler.cb_range_delete(
                confirm_cb, state=FakeState(), session=session
            )
            confirm_text = confirm_edits[-1]["text"]
            assert "Delete Entire Range?" in confirm_text
            assert "Total local numbers:</b> 3" in confirm_text
            assert "1 available" in confirm_text
            assert "1 used" in confirm_text
            assert "1 inactive" in confirm_text
            assert "Lamix is NOT touched" in confirm_text
            assert "Sync Now" in confirm_text
            assert f"{CB_RANGE_CONFIRM_PREFIX}r1" in _callback_data(
                confirm_edits[-1]["reply_markup"]
            )

            # Cancelling via ranges screen leaves everything intact.
            cancel_msg, _ = make_editable_message(chat_id=111)
            await numbers_handler.cb_ranges(
                make_callback(CB_RANGES, user_id=111, message=cancel_msg)[0],
                state=FakeState(),
                session=session,
            )
            assert len(await number_repo.get_range_stock(session)) == 2

            done_msg, done_edits = make_editable_message(chat_id=111)
            done_cb, done_answered = make_callback(
                f"{CB_RANGE_CONFIRM_PREFIX}r1", user_id=111, message=done_msg
            )
            await numbers_handler.cb_range_delete_confirm(
                done_cb, state=FakeState(), session=session
            )
            assert "Deleted the entire range locally" in done_edits[-1]["text"]
            assert "Lamix was not modified" in done_edits[-1]["text"]
            assert "Deleted the entire range locally (3 numbers)" in done_answered[-1]["text"]

            stocks = await number_repo.get_range_stock(session)
            by_name = {stock.range_name: stock for stock in stocks}
            assert "UK" not in by_name
            assert by_name["PK"].available_count == 1
            assert await number_repo.get_locked_number(session, 555) is None
            raw_settings = await settings_repo.get_all(session)
            assert json.loads(raw_settings["range_display_labels"]) == {}
            assert json.loads(raw_settings["range_service_map"]) == {}

            missing_msg, missing_edits = make_editable_message(chat_id=111)
            missing_cb, missing_answered = make_callback(
                f"{CB_RANGE_DELETE_PREFIX}missing",
                user_id=111,
                message=missing_msg,
            )
            await numbers_handler.cb_range_delete(
                missing_cb, state=FakeState(), session=session
            )
            assert missing_edits == []
            assert "not found" in missing_answered[-1]["text"].lower()


# ─────────────────────────────────────────────────────────────────────────────
# Withdraw requests
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_withdraw_approve_updates_status_and_notifies_user_via_user_bot() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(balance="400.00"), _withdraw(7))
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                f"{CB_WD_APPROVE_PREFIX}7", user_id=111, message=msg
            )
            user_bot = FakeBot()
            state = FakeState()
            await withdraws_handler.cb_withdraw_approve(
                callback,
                state=state,
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert state.cleared == 1
            request = await withdraw_repo.get_pending_requests(session)
            assert request == []
            stored = await session.get(WithdrawRequest, 7)
            assert stored.status == WithdrawStatus.APPROVED
            assert stored.processed_at is not None
            user = await session.get(User, 555)
            assert user.balance_bdt == Decimal("400.0000")
            assert len(user_bot.sent) == 1
            assert user_bot.sent[0]["chat_id"] == 555
            assert "Withdrawal Approved" in user_bot.sent[0]["text"]
            assert "#7" in user_bot.sent[0]["text"]
            assert edits[-1]["reply_markup"] is not None
            detail_callbacks = _callback_data(edits[-1]["reply_markup"])
            assert f"{CB_USER_VIEW_PREFIX}555" in detail_callbacks
            assert "Withdraw Request #7 Approved" in edits[-1]["text"]
            assert "approved" in answered[-1]["text"]
            assert answered[-1]["show_alert"] is False


@pytest.mark.asyncio
async def test_withdraw_reject_refunds_balance_and_notifies_user() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(balance="400.00"),
            _withdraw(8, amount="100.00", method=WithdrawMethod.NAGAD, account="01912345678"),
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                f"{CB_WD_REJECT_PREFIX}8", user_id=111, message=msg
            )
            user_bot = FakeBot()
            await withdraws_handler.cb_withdraw_reject(
                callback,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            stored = await session.get(WithdrawRequest, 8)
            assert stored.status == WithdrawStatus.REJECTED
            assert stored.processed_at is not None
            user = await session.get(User, 555)
            assert user.balance_bdt == Decimal("500.0000")
            assert "Rejected" in edits[-1]["text"]
            assert "Refunded" in edits[-1]["text"]
            assert "100.00 BDT" in edits[-1]["text"]
            assert answered[-1]["show_alert"] is False
            assert "refunded" in answered[-1]["text"]
            assert len(user_bot.sent) == 1
            text = user_bot.sent[0]["text"]
            assert "Withdrawal Rejected" in text
            assert "refunded to your balance" in text
            assert "500.00 BDT" in text


@pytest.mark.asyncio
async def test_withdraw_double_processing_is_atomic_and_idempotent() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(balance="400.00"), _withdraw(9))
        async with factory() as session:
            first_msg, first_edits = make_editable_message(chat_id=111)
            first_cb, first_answered = make_callback(
                f"{CB_WD_REJECT_PREFIX}9", user_id=111, message=first_msg
            )
            first_user_bot = FakeBot()
            await withdraws_handler.cb_withdraw_reject(
                first_cb,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=first_user_bot,
            )
            # Second click on an already rejected request must not refund twice.
            second_msg, second_edits = make_editable_message(chat_id=111)
            second_cb, second_answered = make_callback(
                f"{CB_WD_REJECT_PREFIX}9", user_id=111, message=second_msg
            )
            second_user_bot = FakeBot()
            await withdraws_handler.cb_withdraw_reject(
                second_cb,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=second_user_bot,
            )
            user = await session.get(User, 555)
            assert user.balance_bdt == Decimal("500.0000")
            assert second_user_bot.sent == []
            assert "already rejected" in second_answered[-1]["text"]
            assert second_answered[-1]["show_alert"] is True
            assert "Rejected" in second_edits[-1]["text"]
            assert first_edits and len(first_user_bot.sent) == 1

            # Approve after rejection also does nothing.
            third_msg, _ = make_editable_message(chat_id=111)
            third_cb, third_answered = make_callback(
                f"{CB_WD_APPROVE_PREFIX}9", user_id=111, message=third_msg
            )
            await withdraws_handler.cb_withdraw_approve(
                third_cb,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=FakeBot(),
            )
            stored = await session.get(WithdrawRequest, 9)
            assert stored.status == WithdrawStatus.REJECTED
            assert "already rejected" in third_answered[-1]["text"]

            # Unknown request IDs are rejected cleanly.
            missing_msg, missing_edits = make_editable_message(chat_id=111)
            missing_cb, missing_answered = make_callback(
                f"{CB_WD_APPROVE_PREFIX}999", user_id=111, message=missing_msg
            )
            await withdraws_handler.cb_withdraw_approve(
                missing_cb,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=FakeBot(),
            )
            assert missing_edits == []
            assert "not found" in missing_answered[-1]["text"].lower()

            bad_msg, _ = make_editable_message(chat_id=111)
            bad_cb, bad_answered = make_callback(
                f"{CB_WD_APPROVE_PREFIX}abc", user_id=111, message=bad_msg
            )
            await withdraws_handler.cb_withdraw_approve(
                bad_cb,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=FakeBot(),
            )
            assert "Invalid" in bad_answered[-1]["text"]


@pytest.mark.asyncio
async def test_withdraw_action_still_completes_when_user_blocked_bot() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(balance="400.00"),
            _withdraw(10, method=WithdrawMethod.BINANCE, account="pay@example.com"),
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                f"{CB_WD_APPROVE_PREFIX}10", user_id=111, message=msg
            )
            await withdraws_handler.cb_withdraw_approve(
                callback,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=FakeBot(forbidden_chats={555}),
            )
            stored = await session.get(WithdrawRequest, 10)
            assert stored.status == WithdrawStatus.APPROVED
            assert answered[-1]["show_alert"] is True
            assert "could not be notified" in answered[-1]["text"].lower()
            assert "Approved" in edits[-1]["text"]


@pytest.mark.asyncio
async def test_withdraw_menu_lists_pending_cards_with_action_buttons() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            _withdraw(11, amount="50.00"),
            _withdraw(12, amount="75.00", method=WithdrawMethod.NAGAD),
            _withdraw(13, amount="20.00", status=WithdrawStatus.APPROVED),
        )
        async with factory() as session:
            message, sent = make_message(BTN_WITHDRAWS, user_id=111)
            await withdraws_handler.show_withdraws_message(message, session=session)
            assert len(sent) == 1
            text = sent[0]["text"]
            assert "Withdraws Hub" in text
            assert "Currently Pending:</b> 2 reqs • 125.00 BDT" in text
            assert "Lifetime Total Paid:</b> 1 reqs • 20.00 BDT" in text
            callbacks = _callback_data(sent[0]["reply_markup"])
            assert f"{CB_WD_TAB_PREFIX}pending" in callbacks
            assert f"{CB_WD_TAB_PREFIX}approved" in callbacks
            assert f"{CB_WD_TAB_PREFIX}rejected" in callbacks
            assert CB_WD_SEARCH in callbacks
            assert CB_WD_PAUSE in callbacks
            assert CB_WD_METHODS in callbacks
            assert CB_WITHDRAW_LIST in callbacks
            assert CB_ADMIN_HOME in callbacks

    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(balance="0.00"))
        async with factory() as session:
            message, sent = make_message(BTN_WITHDRAWS, user_id=111)
            await withdraws_handler.show_withdraws_message(message, session=session)
            assert len(sent) == 1
            assert "Withdraws Hub" in sent[0]["text"]
            assert "Currently Pending:</b> 0 reqs • 0.00 BDT" in sent[0]["text"]
            assert CB_ADMIN_HOME in _callback_data(sent[0]["reply_markup"])


@pytest.mark.asyncio
async def test_withdraw_and_support_views_paginate() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            *(_withdraw(i, amount="10.00") for i in range(1, 7)),
            *(
                SupportTicket(
                    id=i,
                    user_id=555,
                    message_text=f"Ticket {i}",
                    status=TicketStatus.OPEN,
                    created_at=NOW,
                )
                for i in range(1, 7)
            ),
        )
        async with factory() as session:
            message, sent = make_message(BTN_WITHDRAWS, user_id=111)
            await withdraws_handler.show_withdraws_message(message, session=session)
            tab_msg, tab_edits = make_editable_message(chat_id=111)
            tab_cb, _ = make_callback(
                f"{CB_WD_TAB_PREFIX}pending",
                user_id=111,
                message=tab_msg,
            )
            await withdraws_handler.cb_withdraw_tab(
                tab_cb, state=FakeState(), session=session
            )
            text = tab_edits[-1]["text"]
            assert "Page:</b> 1/2" in text
            callbacks = _callback_data(tab_edits[-1]["reply_markup"])
            detail_callbacks = [
                data for data in callbacks if data.startswith(CB_WD_VIEW_PREFIX)
            ]
            assert len(detail_callbacks) == 5
            assert f"{CB_WITHDRAW_PAGE_PREFIX}pending:1" in callbacks
            assert f"{CB_WITHDRAW_PAGE_PREFIX}pending:0" not in callbacks

            page_msg, page_edits = make_editable_message(chat_id=111)
            page_cb, _ = make_callback(
                f"{CB_WITHDRAW_PAGE_PREFIX}pending:1",
                user_id=111,
                message=page_msg,
            )
            await withdraws_handler.cb_withdraw_page(
                page_cb, state=FakeState(), session=session
            )
            assert "Page:</b> 2/2" in page_edits[-1]["text"]
            page_callbacks = _callback_data(page_edits[-1]["reply_markup"])
            assert (
                len(
                    [
                        data
                        for data in page_callbacks
                        if data.startswith(CB_WD_VIEW_PREFIX)
                    ]
                )
                == 1
            )
            assert f"{CB_WITHDRAW_PAGE_PREFIX}pending:0" in page_callbacks

            support_msg, support_sent = make_message(
                BTN_SUPPORT_TICKETS, user_id=111
            )
            await support_handler.show_support_tickets_message(
                support_msg, session=session
            )
            assert "Page:</b> 1/2" in support_sent[0]["text"]
            support_callbacks = _callback_data(
                support_sent[0]["reply_markup"]
            )
            assert f"{CB_SUPPORT_REPLY_PREFIX}1:555" in support_callbacks
            assert f"{CB_SUPPORT_REPLY_PREFIX}6:555" not in support_callbacks
            assert f"{CB_SUPPORT_PAGE_PREFIX}1" in support_callbacks

            sup_msg, sup_edits = make_editable_message(chat_id=111)
            sup_cb, _ = make_callback(
                f"{CB_SUPPORT_PAGE_PREFIX}1",
                user_id=111,
                message=sup_msg,
            )
            await support_handler.cb_support_page(
                sup_cb, state=FakeState(), session=session
            )
            assert "Page:</b> 2/2" in sup_edits[-1]["text"]
            assert f"{CB_SUPPORT_REPLY_PREFIX}6:555" in _callback_data(
                sup_edits[-1]["reply_markup"]
            )


@pytest.mark.asyncio
async def test_withdraw_detail_card_shows_trust_snapshot_and_copy_payloads() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(
                balance="50.00", total_otps=5, total_earned="10.00"
            ),
            _withdraw(
                20,
                amount="100.00",
                method=WithdrawMethod.BKASH,
                account="01712345678",
            ),
            _withdraw(19, amount="30.00", status=WithdrawStatus.APPROVED),
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, answered = make_callback(
                f"{CB_WD_VIEW_PREFIX}20", user_id=111, message=msg
            )
            await withdraws_handler.cb_withdraw_view(
                cb, state=FakeState(), session=session
            )
            text = edits[-1]["text"]
            for expected in [
                "Withdraw Request #20",
                "Amount:</b> <code>100.00 BDT",
                "bKash",
                "01712345678",
                "User ID:</b> <code>555</code>",
                "Created:",
                "Processed:</b> —",
                "Current Balance: <code>50.00 BDT</code>",
                "Total OTPs: <b>5</b>",
                "Total Earned: <code>10.00 BDT</code>",
                "Previous Approved Withdraws: <b>1</b>",
                "30.00 BDT",
            ]:
                assert expected in text, expected

            buttons = [
                button
                for row in edits[-1]["reply_markup"].inline_keyboard
                for button in row
            ]
            by_text = {button.text: button for button in buttons}
            assert by_text["Copy Number"].copy_text.text == "01712345678"
            assert by_text["Copy Amount"].copy_text.text == "100.0000"
            assert by_text["Copy Number"].style == "primary"
            callbacks = _callback_data(edits[-1]["reply_markup"])
            assert f"{CB_WD_ADMIN_APPROVE_PREFIX}20" in callbacks
            assert f"{CB_WD_ADMIN_APPROVE_TRX_PREFIX}20" in callbacks
            assert f"{CB_WD_ADMIN_REJECT_PREFIX}20" in callbacks
            assert f"{CB_USER_VIEW_PREFIX}555" in callbacks
            assert answered[-1]["show_alert"] is False


@pytest.mark.asyncio
async def test_quick_approve_and_approve_with_trx_id_prevent_double_action(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(balance="400.00"),
            _withdraw(30, amount="50.00"),
            _withdraw(31, amount="60.00"),
        )
        async with factory() as session:
            user_bot = FakeBot()
            msg, edits = make_editable_message(chat_id=111)
            cb, answered = make_callback(
                f"{CB_WD_ADMIN_APPROVE_PREFIX}30",
                user_id=111,
                message=msg,
            )
            await withdraws_handler.cb_admin_quick_approve(
                cb,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            stored = await session.get(WithdrawRequest, 30)
            assert stored.status == WithdrawStatus.APPROVED
            assert stored.processed_at is not None
            assert stored.admin_note is None
            assert len(user_bot.sent) == 1
            assert "Withdrawal Approved" in user_bot.sent[0]["text"]
            assert "Approved" in edits[-1]["text"]

            # Double approve is blocked and sends no second notification.
            msg2, _ = make_editable_message(chat_id=111)
            cb2, answered2 = make_callback(
                f"{CB_WD_ADMIN_APPROVE_PREFIX}30",
                user_id=111,
                message=msg2,
            )
            await withdraws_handler.cb_admin_quick_approve(
                cb2,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert len(user_bot.sent) == 1
            assert answered2[-1]["show_alert"] is True
            assert "already approved" in answered2[-1]["text"]

            # Approve + TrxID FSM persists the note.
            trx_msg, _ = make_editable_message(chat_id=111)
            trx_cb, _ = make_callback(
                f"{CB_WD_ADMIN_APPROVE_TRX_PREFIX}31",
                user_id=111,
                message=trx_msg,
            )
            state = FakeState()
            await withdraws_handler.cb_admin_approve_trx(
                trx_cb, state=state, session=session
            )
            assert state.state == AdminWithdrawStates.entering_trx
            note_message, note_sent = make_message("TRX-9988", user_id=111)
            await withdraws_handler.trx_input(
                note_message,
                state=state,
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            stored = await session.get(WithdrawRequest, 31)
            assert stored.status == WithdrawStatus.APPROVED
            assert stored.admin_note == "TRX-9988"
            assert len(user_bot.sent) == 2
            assert "TRX-9988" in user_bot.sent[-1]["text"]
            assert "approved" in note_sent[-1]["text"].lower()


@pytest.mark.asyncio
async def test_reject_with_preset_and_custom_reason_refunds_once() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(balance="400.00"),
            _withdraw(40, amount="100.00"),
            _withdraw(41, amount="50.00"),
        )
        async with factory() as session:
            user_bot = FakeBot()
            reason_msg, _ = make_editable_message(chat_id=111)
            reason_cb, _ = make_callback(
                f"{CB_WD_ADMIN_REJECT_PREFIX}40",
                user_id=111,
                message=reason_msg,
            )
            await withdraws_handler.cb_admin_reject(
                reason_cb, state=FakeState(), session=session
            )

            preset_msg, _ = make_editable_message(chat_id=111)
            preset_cb, _ = make_callback(
                f"{CB_WD_REASON_PREFIX}40:suspicious",
                user_id=111,
                message=preset_msg,
            )
            await withdraws_handler.cb_reject_reason(
                preset_cb,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            stored = await session.get(WithdrawRequest, 40)
            assert stored.status == WithdrawStatus.REJECTED
            assert stored.reject_reason == "Suspicious Activity"
            assert stored.processed_at is not None
            user = await session.get(User, 555)
            assert user.balance_bdt == Decimal("500.0000")
            assert "Suspicious Activity" in user_bot.sent[-1]["text"]
            assert "100.00 BDT" in user_bot.sent[-1]["text"]

            # Double reject cannot refund twice.
            sent_before = len(user_bot.sent)
            again_msg, _ = make_editable_message(chat_id=111)
            again_cb, again_answered = make_callback(
                f"{CB_WD_REASON_PREFIX}40:wrong",
                user_id=111,
                message=again_msg,
            )
            await withdraws_handler.cb_reject_reason(
                again_cb,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert len(user_bot.sent) == sent_before
            assert (await session.get(User, 555)).balance_bdt == Decimal(
                "500.0000"
            )
            assert again_answered[-1]["show_alert"] is True

            # Custom reason path.
            custom_open_msg, _ = make_editable_message(chat_id=111)
            custom_open_cb, _ = make_callback(
                f"{CB_WD_ADMIN_REJECT_PREFIX}41",
                user_id=111,
                message=custom_open_msg,
            )
            await withdraws_handler.cb_admin_reject(
                custom_open_cb, state=FakeState(), session=session
            )
            custom_msg, _ = make_editable_message(chat_id=111)
            custom_cb, _ = make_callback(
                f"{CB_WD_REASON_PREFIX}41:custom",
                user_id=111,
                message=custom_msg,
            )
            custom_state = FakeState()
            await withdraws_handler.cb_reject_reason(
                custom_cb,
                state=custom_state,
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert custom_state.state == AdminWithdrawStates.entering_reject_reason
            reason_text, _ = make_message("Details do not match", user_id=111)
            await withdraws_handler.reject_reason_input(
                reason_text,
                state=custom_state,
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            stored = await session.get(WithdrawRequest, 41)
            assert stored.reject_reason == "Details do not match"
            assert (await session.get(User, 555)).balance_bdt == Decimal(
                "550.0000"
            )


@pytest.mark.asyncio
async def test_pause_toggle_and_payment_method_management(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(factory, {"withdraws_paused": "false"})
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, answered = make_callback(CB_WD_PAUSE, user_id=111, message=msg)
            await withdraws_handler.cb_withdraw_pause(
                cb,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            assert (await settings_repo.get_all(session))["withdraws_paused"] == "true"
            assert "⏸️ Paused" in edits[-1]["text"]
            assert any(
                "Resume Withdraws" in label
                for label in _labels(edits[-1]["reply_markup"])
            )
            assert "paused" in answered[-1]["text"].lower()

            resume_msg, resume_edits = make_editable_message(chat_id=111)
            resume_cb, _ = make_callback(
                CB_WD_PAUSE, user_id=111, message=resume_msg
            )
            await withdraws_handler.cb_withdraw_pause(
                resume_cb,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            assert (await settings_repo.get_all(session))["withdraws_paused"] == "false"
            assert "🟢 Active" in resume_edits[-1]["text"]

            methods_msg, methods_edits = make_editable_message(chat_id=111)
            methods_cb, _ = make_callback(
                CB_WD_METHODS, user_id=111, message=methods_msg
            )
            await withdraws_handler.cb_payment_methods(
                methods_cb,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            assert "bKash" in methods_edits[-1]["text"]
            assert "Nagad" in methods_edits[-1]["text"]

            toggle_msg, _ = make_editable_message(chat_id=111)
            toggle_cb, _ = make_callback(
                f"{CB_WD_METHOD_TOGGLE_PREFIX}0",
                user_id=111,
                message=toggle_msg,
            )
            await withdraws_handler.cb_method_toggle(
                toggle_cb,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            methods = json.loads(
                (await settings_repo.get_all(session))["withdraw_methods"]
            )
            assert methods[0] == {"name": "bKash", "enabled": False}

            delete_msg, _ = make_editable_message(chat_id=111)
            delete_cb, _ = make_callback(
                f"{CB_WD_METHOD_DELETE_PREFIX}1",
                user_id=111,
                message=delete_msg,
            )
            await withdraws_handler.cb_method_delete(
                delete_cb,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            methods = json.loads(
                (await settings_repo.get_all(session))["withdraw_methods"]
            )
            assert all(item["name"] != "Nagad" for item in methods)

            add_msg, _ = make_editable_message(chat_id=111)
            add_cb, _ = make_callback(
                CB_WD_METHOD_ADD, user_id=111, message=add_msg
            )
            add_state = FakeState()
            await withdraws_handler.cb_method_add(add_cb, state=add_state)
            assert add_state.state == AdminWithdrawStates.entering_method_name
            name_message, name_sent = make_message("Bank Transfer", user_id=111)
            await withdraws_handler.method_name_input(
                name_message,
                state=add_state,
                session=session,
                app_settings=app_settings,
            )
            methods = json.loads(
                (await settings_repo.get_all(session))["withdraw_methods"]
            )
            assert {"name": "Bank Transfer", "enabled": True} in methods
            assert "Bank Transfer" in name_sent[-1]["text"]
            assert "📱 Bank Transfer" not in name_sent[-1]["text"]


@pytest.mark.asyncio
async def test_paused_withdraws_block_user_flow_and_methods_filter_keyboard(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(balance="1000.00"))
        await seed_settings(
            factory,
            {
                "withdraws_paused": "true",
                "withdraw_methods": json.dumps(
                    [
                        {"name": "bKash", "enabled": True},
                        {"name": "Nagad", "enabled": False},
                        {"name": "Bank Transfer", "enabled": True},
                    ]
                ),
            },
        )
        async with factory() as session:
            user = await session.get(User, 555)
            settings = await settings_service.load_settings(session, app_settings)

            start_msg, _ = make_editable_message(chat_id=555)
            start_cb, start_answered = make_callback(
                CB_WITHDRAW_START, user_id=555, message=start_msg
            )
            await user_balance.cb_withdraw_start(
                start_cb,
                state=FakeState(),
                session=session,
                user=user,
                settings=settings,
            )
            assert start_answered[-1]["show_alert"] is True
            assert "paused" in start_answered[-1]["text"].lower()

            amount_msg, amount_sent = make_message("100", user_id=555)
            amount_state = FakeState(
                {
                    "method": "bKash",
                    "account_info": "01712345678",
                },
                state=WithdrawStates.entering_amount,
            )
            await user_balance.withdraw_amount_input(
                amount_msg,
                state=amount_state,
                session=session,
                user=user,
                settings=settings,
                bot=FakeBot(),
            )
            assert "paused" in amount_sent[0]["text"].lower()
            assert await withdraw_repo.get_pending_requests(session) == []
            assert (await session.get(User, 555)).balance_bdt == Decimal(
                "1000.0000"
            )

            resumed = replace(settings, withdraws_paused=False)
            resumed_msg, resumed_edits = make_editable_message(chat_id=555)
            resumed_cb, _ = make_callback(
                CB_WITHDRAW_START, user_id=555, message=resumed_msg
            )
            await user_balance.cb_withdraw_start(
                resumed_cb,
                state=FakeState(),
                session=session,
                user=user,
                settings=resumed,
            )
            method_callbacks = _callback_data(resumed_edits[-1]["reply_markup"])
            assert "wd:method:bKash" in method_callbacks
            assert "wd:method:Bank Transfer" in method_callbacks
            assert "wd:method:Nagad" not in method_callbacks


def test_processed_withdraw_card_and_user_notification_formatting() -> None:
    request = _withdraw(5, amount="60.00", method=WithdrawMethod.BKASH)
    request.processed_at = NOW
    approved = build_processed_withdraw_card(request, approved=True)
    assert "Approved" in approved
    assert "60.00 BDT" in approved
    assert "Refunded" not in approved
    rejected = build_processed_withdraw_card(
        request, approved=False, refunded_amount=Decimal("60.0000")
    )
    assert "Rejected &amp; Refunded" in rejected
    assert "Refunded:</b> <b>60.00 BDT" in rejected


# ─────────────────────────────────────────────────────────────────────────────
# Cross-bot bridge: withdraw + support notifications
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_withdraw_notification_uses_admin_bot_with_buttons_and_user_bot_fallback(
    app_settings,
) -> None:
    request = _withdraw(33, amount="75.00", method=WithdrawMethod.NAKED if False else WithdrawMethod.NAGAD, account="01799999999")
    user = _user(balance="425.00")

    admin_bot = FakeBot()
    delivered = await notify_admins_withdraw(
        admin_bot,
        app_settings.admin_ids,
        request,
        user,
        action_keyboard=withdraw_action_keyboard(33),
        fallback_bot=FakeBot(),
    )
    assert len(delivered) == 2
    assert [item["chat_id"] for item in admin_bot.sent] == [111, 222]
    for item in admin_bot.sent:
        text = item["text"]
        assert "User ID:" in text
        assert "Nagad" in text
        assert "01799999999" in text
        assert "75.00 BDT" in text
        assert "#33" in text
        assert _callback_data(item["reply_markup"]) == [
            "wd_approve:33",
            "wd_reject:33",
        ]

    # If the admin bot cannot deliver to the admins, retry via the user bot
    # with the plain (no admin-panel callback) card.
    blocked_admin_bot = FakeBot(forbidden_chats={111, 222})
    user_bot = FakeBot()
    delivered_fallback = await notify_admins_withdraw(
        blocked_admin_bot,
        app_settings.admin_ids,
        request,
        user,
        action_keyboard=withdraw_action_keyboard(33),
        fallback_bot=user_bot,
    )
    assert len(delivered_fallback) == 2
    assert [item["chat_id"] for item in user_bot.sent] == [111, 222]
    assert user_bot.sent[0]["reply_markup"] is None


@pytest.mark.asyncio
async def test_user_withdraw_submission_routes_to_admin_bot_when_configured() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(balance="500.00"),
            UserWallet(
                user_id=555,
                method_name=WithdrawMethod.BKASH,
                wallet_address="01712345678",
            ),
        )
        async with factory() as session:
            user = await session.get(User, 555)
            message, sent = make_message("100", user_id=555)
            state = FakeState(
                {
                    "method": WithdrawMethod.BKASH,
                    "account_info": "01712345678",
                },
                state=WithdrawStates.entering_amount,
            )
            admin_bot = FakeBot()
            user_bot = FakeBot()
            settings = settings_service.parse_settings(
                {}, SimpleNamespace(admin_ids=(111, 222), otp_group_id=-100)
            )
            await user_balance.withdraw_amount_input(
                message=message,
                state=state,
                session=session,
                user=user,
                settings=settings,
                bot=user_bot,
                admin_bot=admin_bot,
            )
            assert "Withdrawal Request Submitted" in sent[0]["text"]
            assert state.state is None
            assert len(admin_bot.sent) == 2
            assert user_bot.sent == []
            request = (await withdraw_repo.get_pending_requests(session))[0]
            assert request.amount_bdt == Decimal("100.0000")
            for item in admin_bot.sent:
                callbacks = _callback_data(item["reply_markup"])
                assert callbacks == [
                    f"wd_approve:{request.id}",
                    f"wd_reject:{request.id}",
                ]

            # Without an admin bot, the Phase 1 plain card goes via user bot.
            message2, sent2 = make_message("100", user_id=555)
            state2 = FakeState(
                {
                    "method": WithdrawMethod.BKASH,
                    "account_info": "01712345678",
                },
                state=WithdrawStates.entering_amount,
            )
            await user_balance.withdraw_amount_input(
                message=message2,
                state=state2,
                session=session,
                user=user,
                settings=settings,
                bot=user_bot,
            )
            assert len(user_bot.sent) == 2
            assert all(item["reply_markup"] is None for item in user_bot.sent)
            assert "Withdrawal Request Submitted" in sent2[0]["text"]


# ─────────────────────────────────────────────────────────────────────────────
# Support tickets
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_user_support_routes_to_admin_bot_or_falls_back_to_user_bot(
    app_settings,
) -> None:
    settings = settings_service.parse_settings({}, app_settings)
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            user = await session.get(User, 555)
            state = FakeState(state=SupportStates.waiting_message)
            message, sent = make_message("Help me please", user_id=555)
            admin_bot = FakeBot()
            user_bot = FakeBot()
            await user_support.support_message_input(
                message=message,
                state=state,
                session=session,
                user=user,
                settings=settings,
                bot=user_bot,
                admin_bot=admin_bot,
            )
            assert state.state is None
            assert len(admin_bot.sent) == 2
            assert user_bot.sent == []
            ticket = (await support_repo.get_open_tickets(session))[0]
            for item in admin_bot.sent:
                assert "Support" in item["text"]
                assert _callback_data(item["reply_markup"]) == [
                    f"adm_support_reply:{ticket.id}:555",
                    f"support_close:{ticket.id}",
                ]
            assert ticket.admin_message_id in {1001, 1002}

            # Admin reply unlocks the user for a new support request.
            await support_repo.mark_replied(session, ticket.id)
            # No admin bot -> old user-bot path with support_reply prefix.
            message2, _ = make_message("Need help again", user_id=555)
            state2 = FakeState(state=SupportStates.waiting_message)
            await user_support.support_message_input(
                message=message2,
                state=state2,
                session=session,
                user=user,
                settings=settings,
                bot=user_bot,
            )
            assert len(user_bot.sent) == 2
            ticket2 = (await support_repo.get_open_tickets(session))[0]
            for item in user_bot.sent:
                assert _callback_data(item["reply_markup"]) == [
                    f"support_reply:{ticket2.id}:555"
                ]


@pytest.mark.asyncio
async def test_support_tickets_list_and_admin_reply_delivered_via_user_bot() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            SupportTicket(
                id=1,
                user_id=555,
                message_text="My OTP did not arrive",
                status=TicketStatus.OPEN,
                created_at=NOW,
            ),
            SupportTicket(
                id=2,
                user_id=555,
                message_text="Already handled",
                status=TicketStatus.REPLIED,
                created_at=NOW,
            ),
        )
        async with factory() as session:
            message, sent = make_message(BTN_SUPPORT_TICKETS, user_id=111)
            await support_handler.show_support_tickets_message(
                message, session=session
            )
            assert len(sent) == 1
            assert "Open / unreplied:</b> 1" in sent[0]["text"]
            assert "Already handled" not in sent[0]["text"]
            callbacks = _callback_data(sent[0]["reply_markup"])
            assert f"{CB_SUPPORT_REPLY_PREFIX}1:555" in callbacks
            assert CB_ADMIN_HOME in callbacks

            # Start reply: prompt is sent to the admin via the callback bot.
            admin_cb_bot = FakeBot()
            cb_msg, _ = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                f"{CB_SUPPORT_REPLY_PREFIX}1:555",
                user_id=111,
                message=cb_msg,
                bot=admin_cb_bot,
            )
            state = FakeState()
            await support_handler.cb_start_reply(
                callback, state=state, session=session
            )
            assert state.state == AdminSupportReplyStates.waiting_reply
            assert state.data == {"ticket_id": 1, "user_id": 555}
            assert len(admin_cb_bot.sent) == 1
            assert admin_cb_bot.sent[0]["chat_id"] == 111
            assert "My OTP did not arrive" in admin_cb_bot.sent[0]["text"]
            assert "Reply mode active" in answered[-1]["text"]

            # Admin types the reply -> delivered via user bot, ticket marked replied.
            reply_message, reply_sent = make_message(
                "Please check again now", user_id=111
            )
            user_bot = FakeBot()
            await support_handler.admin_reply_input(
                reply_message,
                state=state,
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert state.state is None
            assert len(user_bot.sent) == 1
            assert user_bot.sent[0]["chat_id"] == 555
            assert "Please check again now" in user_bot.sent[0]["text"]
            assert "Ticket #1" in user_bot.sent[0]["text"]
            ticket = await support_repo.get_ticket(session, 1)
            assert ticket.status == TicketStatus.REPLIED
            assert "Reply delivered" in reply_sent[0]["text"]

            # Replying to an already replied ticket is blocked at the callback.
            cb_msg2, _ = make_editable_message(chat_id=111)
            callback2, answered2 = make_callback(
                f"{CB_SUPPORT_REPLY_PREFIX}1:555",
                user_id=111,
                message=cb_msg2,
                bot=FakeBot(),
            )
            state2 = FakeState()
            await support_handler.cb_start_reply(
                callback2, state=state2, session=session
            )
            assert state2.state is None
            assert "already been replied" in answered2[-1]["text"]
            assert answered2[-1]["show_alert"] is True


@pytest.mark.asyncio
async def test_support_reply_failure_keeps_ticket_open_and_cancel_works() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            SupportTicket(
                id=3,
                user_id=555,
                message_text="Issue",
                status=TicketStatus.OPEN,
                created_at=NOW,
            ),
        )
        async with factory() as session:
            state = FakeState(
                {"ticket_id": 3, "user_id": 555},
                state=AdminSupportReplyStates.waiting_reply,
            )
            message, sent = make_message("Here is help", user_id=111)
            await support_handler.admin_reply_input(
                message,
                state=state,
                session=session,
                bot=FakeBot(),
                user_bot=FakeBot(forbidden_chats={555}),
            )
            assert state.state is None
            assert "Could not deliver" in sent[0]["text"]
            ticket = await support_repo.get_ticket(session, 3)
            assert ticket.status == TicketStatus.OPEN

            # Cancel callback clears state and reports cancellation.
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                "adm_support_cancel", user_id=111, message=msg
            )
            state2 = FakeState(
                {"ticket_id": 3, "user_id": 555},
                state=AdminSupportReplyStates.waiting_reply,
            )
            await support_handler.cb_reply_cancel(callback, state=state2)
            assert state2.state is None
            assert "cancelled" in edits[-1]["text"].lower()
            assert CB_ADMIN_HOME in _callback_data(edits[-1]["reply_markup"])
            assert answered

            # Blank text keeps the reply state; expired state is cleared.
            state3 = FakeState(
                {"ticket_id": 3, "user_id": 555},
                state=AdminSupportReplyStates.waiting_reply,
            )
            blank, blank_sent = make_message("   ", user_id=111)
            await support_handler.admin_reply_input(
                blank, state=state3, session=session, bot=FakeBot()
            )
            assert state3.state == AdminSupportReplyStates.waiting_reply
            assert "reply as text" in blank_sent[0]["text"]

            expired = FakeState(state=AdminSupportReplyStates.waiting_reply)
            exp_msg, exp_sent = make_message("hello", user_id=111)
            await support_handler.admin_reply_input(
                exp_msg, state=expired, session=session, bot=FakeBot()
            )
            assert expired.state is None
            assert "expired" in exp_sent[0]["text"].lower()

            # Invalid callback payload and unknown ticket.
            bad_cb, bad_answered = make_callback(
                f"{CB_SUPPORT_REPLY_PREFIX}abc", user_id=111, message=msg
            )
            await support_handler.cb_start_reply(
                bad_cb, state=FakeState(), session=session
            )
            assert "Invalid" in bad_answered[-1]["text"]
            miss_msg, _ = make_editable_message(chat_id=111)
            miss_cb, miss_answered = make_callback(
                f"{CB_SUPPORT_REPLY_PREFIX}99:555", user_id=111, message=miss_msg
            )
            await support_handler.cb_start_reply(
                miss_cb, state=FakeState(), session=session
            )
            assert "not found" in miss_answered[-1]["text"].lower()


# ─────────────────────────────────────────────────────────────────────────────
# Users
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_users_search_by_id_and_username_and_card_contents() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(
                555,
                username="Alice",
                full_name="Alice A",
                balance="42.50",
                total_otps=7,
                total_earned="14.00",
            ),
            Number(
                id=1,
                msisdn="447700900555",
                range_name="UK Mobile",
                range_id="r1",
                status=NumberStatus.LOCKED,
                locked_by_user_id=555,
            ),
        )
        async with factory() as session:
            for query in ["555", "@alice"]:
                state = FakeState(state=AdminUserStates.waiting_search)
                message, sent = make_message(query, user_id=111)
                await users_handler.user_search_input(
                    message, state=state, session=session
                )
                assert state.state is None
                card = sent[0]["text"]
                assert "Alice A" in card
                assert "555" in card
                assert "@Alice" in card
                assert "42.50 BDT" in card
                assert "7" in card
                assert "14.00 BDT" in card
                assert "Active" in card
                assert "Used Numbers" not in card
                assert "UK Mobile" not in card
                callbacks = _callback_data(sent[0]["reply_markup"])
                assert f"{CB_USER_ADD_PREFIX}555" in callbacks
                assert f"{CB_USER_CUT_PREFIX}555" in callbacks
                assert f"{CB_USER_BAN_PREFIX}555" in callbacks

            state = FakeState(state=AdminUserStates.waiting_search)
            message, sent = make_message("@nobody", user_id=111)
            await users_handler.user_search_input(
                message, state=state, session=session
            )
            assert "User not found" in sent[0]["text"]
            assert state.state == AdminUserStates.waiting_search

            # Callback search prompt sets the waiting_search state.
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                CB_USERS_SEARCH, user_id=111, message=msg
            )
            state = FakeState()
            await users_handler.cb_users_search(callback, state=state)
            assert state.state == AdminUserStates.waiting_search
            assert "Users" in edits[-1]["text"]
            assert answered


@pytest.mark.asyncio
async def test_user_add_and_cut_balance_atomic_with_notifications() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(balance="50.00"))
        async with factory() as session:
            # Open Add Balance prompt from callback.
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                f"{CB_USER_ADD_PREFIX}555", user_id=111, message=msg
            )
            state = FakeState()
            await users_handler.cb_user_add_balance(
                callback, state=state, session=session
            )
            assert state.state == AdminUserStates.adding_balance
            assert state.data == {"target_user_id": 555}
            assert "Add Balance" in edits[-1]["text"]
            assert answered

            # Invalid input keeps the FSM active and does not modify balance.
            bad_message, bad_sent = make_message("abc", user_id=111)
            await users_handler.add_balance_input(
                bad_message,
                state=state,
                session=session,
                bot=FakeBot(),
                user_bot=FakeBot(),
            )
            assert state.state == AdminUserStates.adding_balance
            assert "Invalid amount" in bad_sent[0]["text"]
            assert (await session.get(User, 555)).balance_bdt == Decimal("50.0000")

            # Valid add credits atomically and notifies the user via user bot.
            user_bot = FakeBot()
            add_message, add_sent = make_message("100.25", user_id=111)
            await users_handler.add_balance_input(
                add_message,
                state=state,
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert state.state is None
            refreshed = await session.get(User, 555)
            assert refreshed.balance_bdt == Decimal("150.2500")
            assert len(user_bot.sent) == 1
            assert user_bot.sent[0]["chat_id"] == 555
            assert "Balance Added" in user_bot.sent[0]["text"]
            assert "100.25 BDT" in user_bot.sent[0]["text"]
            assert "150.25 BDT" in user_bot.sent[0]["text"]
            assert "Added 100.25 BDT" in add_sent[0]["text"]
            assert "Add Balance" not in add_sent[0]["text"]

            # Cut Balance clamps at zero.
            cut_msg, cut_edits = make_editable_message(chat_id=111)
            cut_cb, cut_answered = make_callback(
                f"{CB_USER_CUT_PREFIX}555", user_id=111, message=cut_msg
            )
            cut_state = FakeState()
            await users_handler.cb_user_cut_balance(
                cut_cb, state=cut_state, session=session
            )
            assert cut_state.state == AdminUserStates.cutting_balance
            assert "clamped" in cut_edits[-1]["text"].lower()
            cut_user_bot = FakeBot()
            cut_input, cut_sent = make_message("999", user_id=111)
            await users_handler.cut_balance_input(
                cut_input,
                state=cut_state,
                session=session,
                bot=FakeBot(),
                user_bot=cut_user_bot,
            )
            assert cut_state.state == AdminUserStates.entering_cut_note
            assert (await session.get(User, 555)).balance_bdt == Decimal("150.2500")
            assert "reason/note" in cut_sent[0]["text"].lower()
            assert cut_user_bot.sent == []

            note_msg, note_sent = make_message("testing deduction", user_id=111)
            await users_handler.cut_note_input(
                note_msg,
                state=cut_state,
                session=session,
                bot=FakeBot(),
                user_bot=cut_user_bot,
            )
            assert cut_state.state is None
            assert (await session.get(User, 555)).balance_bdt == Decimal("0.0000")
            assert "Deducted 150.25 BDT" in note_sent[0]["text"]
            assert "clamped" in note_sent[0]["text"].lower()
            assert "testing deduction" in note_sent[0]["text"]
            assert len(cut_user_bot.sent) == 1
            assert "150.25 BDT" in cut_user_bot.sent[0]["text"]
            assert "0.00 BDT" in cut_user_bot.sent[0]["text"]

            # Expired balance session clears state and points back to search.
            state_expired = FakeState(
                state=AdminUserStates.adding_balance
            )
            expired_message, expired_sent = make_message("10", user_id=111)
            await users_handler.add_balance_input(
                expired_message,
                state=state_expired,
                session=session,
                bot=FakeBot(),
            )
            assert state_expired.state is None
            assert "expired" in expired_sent[0]["text"].lower()


@pytest.mark.asyncio
async def test_user_ban_toggle_release_number_and_card_refresh() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(balance="10.00"),
            Number(
                id=1,
                msisdn="447700900777",
                range_name="UK",
                range_id="r1",
                status=NumberStatus.LOCKED,
                locked_by_user_id=555,
            ),
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                f"{CB_USER_BAN_PREFIX}555", user_id=111, message=msg
            )
            user_bot = FakeBot()
            await users_handler.cb_user_ban(
                callback,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert (await session.get(User, 555)).is_banned is True
            assert "Banned" in edits[-1]["text"]
            assert any(label.endswith("Unban") for label in _labels(edits[-1]["reply_markup"]))
            assert "banned" in answered[-1]["text"].lower()
            assert "banned" in user_bot.sent[0]["text"].lower()
            assert len(user_bot.sent) == 1

            # Unban toggles back off.
            msg2, edits2 = make_editable_message(chat_id=111)
            callback2, answered2 = make_callback(
                f"{CB_USER_BAN_PREFIX}555", user_id=111, message=msg2
            )
            await users_handler.cb_user_ban(
                callback2,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert (await session.get(User, 555)).is_banned is False
            assert any(label.endswith("Ban") for label in _labels(edits2[-1]["reply_markup"]))
            assert all("Unban" not in label for label in _labels(edits2[-1]["reply_markup"]))
            assert "unbanned" in answered2[-1]["text"].lower()
            assert len(user_bot.sent) == 2

            # Release Number unlocks the held number and notifies the user.
            msg3, edits3 = make_editable_message(chat_id=111)
            callback3, answered3 = make_callback(
                f"{CB_USER_RELEASE_PREFIX}555", user_id=111, message=msg3
            )
            await users_handler.cb_user_release(
                callback3,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert await number_repo.get_locked_number(session, 555) is None
            assert "Used Numbers" not in edits3[-1]["text"]
            assert "Released 1 number" in answered3[-1]["text"]
            assert "Number Released" in user_bot.sent[-1]["text"]
            assert len(user_bot.sent) == 3

            # Releasing again with no lock alerts the admin.
            msg4, edits4 = make_editable_message(chat_id=111)
            callback4, answered4 = make_callback(
                f"{CB_USER_RELEASE_PREFIX}555", user_id=111, message=msg4
            )
            await users_handler.cb_user_release(
                callback4,
                state=FakeState(),
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert len(user_bot.sent) == 3
            assert answered4[-1]["show_alert"] is True
            assert "no used numbers" in answered4[-1]["text"].lower()

            # Card refresh and invalid/missing identifiers.
            view_msg, view_edits = make_editable_message(chat_id=111)
            view_cb, view_answered = make_callback(
                f"{CB_USER_VIEW_PREFIX}555", user_id=111, message=view_msg
            )
            await users_handler.cb_user_view(
                view_cb, state=FakeState(), session=session
            )
            assert "User Card" in view_edits[-1]["text"]
            assert view_answered[-1]["text"] == "🔄 Updated!"
            bad_cb, bad_answered = make_callback(
                f"{CB_USER_VIEW_PREFIX}abc", user_id=111, message=view_msg
            )
            await users_handler.cb_user_view(
                bad_cb, state=FakeState(), session=session
            )
            assert "Invalid" in bad_answered[-1]["text"]
            missing_cb, missing_answered = make_callback(
                f"{CB_USER_VIEW_PREFIX}999", user_id=111, message=view_msg
            )
            await users_handler.cb_user_view(
                missing_cb, state=FakeState(), session=session
            )
            assert "not found" in missing_answered[-1]["text"].lower()


def test_user_card_html_escapes_user_controlled_fields() -> None:
    user = _user(
        555,
        username="<b>evil</b>",
        full_name="<script>alert(1)</script>",
        balance="12.34",
        total_otps=2,
        total_earned="4.00",
        is_banned=True,
    )
    locked = Number(
        id=1,
        msisdn="447700900001",
        range_name="<UK>",
        range_id="r1",
        status=NumberStatus.LOCKED,
    )
    card = build_user_card(user, locked)
    assert "&lt;script&gt;" in card
    assert "<script>" not in card
    assert "&lt;UK&gt;" in card
    assert "Banned" in card
    assert "447700900001" in card
    assert "12.34 BDT" in card


# ─────────────────────────────────────────────────────────────────────────────
# Settings
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_settings_screen_shows_all_rows_and_updates_decimals(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(
            factory,
            {
                "otp_reward_bdt": "2.00",
                "min_withdraw_bdt": "50.00",
                "welcome_message": "Hello <b>{full_name}</b>",
                "otp_group_id": "-100123",
                "maintenance_mode": "false",
                "credit_on_pending": "true",
                "enabled_services": json.dumps(["Facebook", "WhatsApp"]),
                "lamix_number_source": "cdrs",
                "custom_extra_key": "custom_extra_value",
            },
        )
        async with factory() as session:
            current = await settings_service.load_settings(session, app_settings)
            raw = await settings_repo.get_all(session)
            text = build_settings_text(current, raw)
            assert "custom_extra_key" not in text
            assert "custom_extra_value" not in text
            assert "Hello" not in text  # welcome body is not previewed
            assert "Economy &amp; Bonus" in text
            assert "OTP Reward:" in text
            assert "Min Withdraw:" in text
            assert "Facebook, WhatsApp" in text
            assert "Credit on Pending: ON" in text
            assert "Maintenance: OFF" in text
            assert "Source: <code>cdrs</code>" in text
            assert "OTP Group:" in text
            assert "OTP Group: <code>-100123</code>" in text
            assert "Daily Bonus:" in text and "Weekly Bonus:" in text

            # Open OTP reward prompt, then save a valid decimal.
            msg, edits = make_editable_message(chat_id=111)
            callback, answered = make_callback(
                CB_SET_REWARD, user_id=111, message=msg
            )
            state = FakeState(state="AdminSettingsStates:entering_otp_reward")
            await settings_handler.cb_set_reward(callback, state=state)
            assert state.state == AdminSettingsStates.entering_otp_reward

            bad_message, bad_sent = make_message("-1", user_id=111)
            await settings_handler.reward_input(
                bad_message,
                state=state,
                session=session,
                app_settings=app_settings,
            )
            assert state.state == AdminSettingsStates.entering_otp_reward
            assert "Invalid amount" in bad_sent[0]["text"]
            assert (await settings_repo.get_all(session))[
                "otp_reward_bdt"
            ] == "2.00"

            good_message, good_sent = make_message("3.5", user_id=111)
            await settings_handler.reward_input(
                good_message,
                state=state,
                session=session,
                app_settings=app_settings,
            )
            assert state.state is None
            raw = await settings_repo.get_all(session)
            assert raw["otp_reward_bdt"] == "3.5000"
            assert "OTP Reward updated" in good_sent[0]["text"]
            assert "3.50" in good_sent[0]["text"]
            assert "custom_extra_key" not in good_sent[0]["text"]

            # Minimum withdraw prompt + update.
            min_msg, _ = make_editable_message(chat_id=111)
            min_cb, _ = make_callback(
                CB_SET_MIN_WITHDRAW, user_id=111, message=min_msg
            )
            min_state = FakeState()
            await settings_handler.cb_set_min_withdraw(
                min_cb, state=min_state
            )
            assert min_state.state == AdminSettingsStates.entering_min_withdraw
            min_input, min_sent = make_message("125.75", user_id=111)
            await settings_handler.min_withdraw_input(
                min_input,
                state=min_state,
                session=session,
                app_settings=app_settings,
            )
            assert min_state.state is None
            assert (await settings_repo.get_all(session))[
                "min_withdraw_bdt"
            ] == "125.7500"
            assert "Minimum Withdraw updated" in min_sent[0]["text"]
            assert "125.75" in min_sent[0]["text"]


def test_parse_setting_decimal_validates_format_and_range() -> None:
    assert settings_handler.parse_setting_decimal("2.5") == Decimal("2.5000")
    assert settings_handler.parse_setting_decimal(" 0 ") == Decimal("0.0000")
    assert settings_handler.parse_setting_decimal("1,000.25") == Decimal("1000.2500")
    for invalid in ["", "-1", "abc", "1.23456", "NaN", "Infinity", "100000000"]:
        assert settings_handler.parse_setting_decimal(invalid) is None


@pytest.mark.asyncio
async def test_settings_instant_toggles_update_and_refresh_keyboard(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(factory, {})
        async with factory() as session:
            for callback_data, key, expected_initial in [
                (CB_TOGGLE_CREDIT, "credit_on_pending", True),
                (CB_TOGGLE_MAINTENANCE, "maintenance_mode", False),
            ]:
                msg, edits = make_editable_message(chat_id=111)
                callback, answered = make_callback(
                    callback_data, user_id=111, message=msg
                )
                state = FakeState()
                if key == "credit_on_pending":
                    await settings_handler.cb_toggle_credit(
                        callback,
                        state=state,
                        session=session,
                        app_settings=app_settings,
                    )
                else:
                    await settings_handler.cb_toggle_maintenance(
                        callback,
                        state=state,
                        session=session,
                        app_settings=app_settings,
                    )
                assert state.cleared == 1
                stored = (await settings_repo.get_all(session))[key]
                assert stored == ("false" if expected_initial else "true")
                new_label = (
                    "OFF" if expected_initial else "ON"
                )
                assert f": {new_label}" in answered[-1]["text"]

                # The overview only shows categories; the stateful toggle
                # lives in its category sub-menu.
                category = (
                    CB_SETTINGS_ECONOMY
                    if key == "credit_on_pending"
                    else CB_SETTINGS_GENERAL
                )
                cat_msg, cat_edits = make_editable_message(chat_id=111)
                cat_cb, _ = make_callback(
                    category, user_id=111, message=cat_msg
                )
                if key == "credit_on_pending":
                    await settings_handler.cb_settings_economy(
                        cat_cb,
                        state=FakeState(),
                        session=session,
                        app_settings=app_settings,
                    )
                else:
                    await settings_handler.cb_settings_general(
                        cat_cb,
                        state=FakeState(),
                        session=session,
                        app_settings=app_settings,
                    )
                assert any(
                    f": {new_label}" in label
                    for label in _labels(cat_edits[-1]["reply_markup"])
                )


@pytest.mark.asyncio
async def test_manage_services_add_duplicate_and_remove(app_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(
            factory,
            {"enabled_services": json.dumps(["Facebook", "WhatsApp"])},
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            callback, _ = make_callback(
                CB_SET_SERVICES, user_id=111, message=msg
            )
            await settings_handler.cb_manage_services(
                callback,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            labels = _labels(edits[-1]["reply_markup"])
            assert any("Remove Service: Facebook" in label for label in labels)
            assert any("Remove Service: WhatsApp" in label for label in labels)
            assert "Add Service" in labels
            assert "Back" in labels

            add_msg, add_edits = make_editable_message(chat_id=111)
            add_cb, add_answered = make_callback(
                "adm:set:svc:add", user_id=111, message=add_msg
            )
            state = FakeState()
            await settings_handler.cb_add_service(add_cb, state=state)
            assert state.state == AdminSettingsStates.entering_service_name
            assert "Add Service" in add_edits[-1]["text"]

            new_message, new_sent = make_message("Instagram", user_id=111)
            await settings_handler.service_name_input(
                new_message,
                state=state,
                session=session,
                app_settings=app_settings,
            )
            assert state.state is None
            services = json.loads(
                (await settings_repo.get_all(session))["enabled_services"]
            )
            assert services == ["Facebook", "WhatsApp", "Instagram"]
            assert "Service added" in new_sent[0]["text"]

            # Duplicate (case-insensitive) is ignored without changing the list.
            dup_state = FakeState(
                state=AdminSettingsStates.entering_service_name
            )
            dup_message, dup_sent = make_message("instagram", user_id=111)
            await settings_handler.service_name_input(
                dup_message,
                state=dup_state,
                session=session,
                app_settings=app_settings,
            )
            assert "already enabled" in dup_sent[0]["text"]
            services = json.loads(
                (await settings_repo.get_all(session))["enabled_services"]
            )
            assert services == ["Facebook", "WhatsApp", "Instagram"]

            # Remove index 1 (WhatsApp).
            del_msg, del_edits = make_editable_message(chat_id=111)
            del_cb, del_answered = make_callback(
                f"{CB_SET_SERVICE_DELETE_PREFIX}1",
                user_id=111,
                message=del_msg,
            )
            await settings_handler.cb_delete_service(
                del_cb,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            services = json.loads(
                (await settings_repo.get_all(session))["enabled_services"]
            )
            assert services == ["Facebook", "Instagram"]
            assert "WhatsApp" in del_edits[-1]["text"]
            assert "Removed WhatsApp" in del_answered[-1]["text"]

            # Out-of-range index alerts and leaves the list untouched.
            bad_msg, bad_edits = make_editable_message(chat_id=111)
            bad_cb, bad_answered = make_callback(
                f"{CB_SET_SERVICE_DELETE_PREFIX}99",
                user_id=111,
                message=bad_msg,
            )
            await settings_handler.cb_delete_service(
                bad_cb,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            assert bad_edits == []
            assert bad_answered[-1]["show_alert"] is True
            assert json.loads(
                (await settings_repo.get_all(session))["enabled_services"]
            ) == ["Facebook", "Instagram"]

            # Empty / overly long service names are rejected.
            bad_state = FakeState(
                state=AdminSettingsStates.entering_service_name
            )
            bad_name, bad_name_sent = make_message("   ", user_id=111)
            await settings_handler.service_name_input(
                bad_name,
                state=bad_state,
                session=session,
                app_settings=app_settings,
            )
            assert bad_state.state == AdminSettingsStates.entering_service_name
            assert "between 1 and 64" in bad_name_sent[0]["text"]


@pytest.mark.asyncio
async def test_settings_welcome_message_and_group_id(app_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(factory, {})
        async with factory() as session:
            msg, _ = make_editable_message(chat_id=111)
            cb, _ = make_callback(CB_SET_WELCOME, user_id=111, message=msg)
            state = FakeState()
            await settings_handler.cb_set_welcome(cb, state=state)
            assert state.state == AdminSettingsStates.entering_welcome

            welcome_message, welcome_sent = make_message(
                "Welcome friend", user_id=111
            )
            await settings_handler.welcome_input(
                welcome_message,
                state=state,
                session=session,
                app_settings=app_settings,
            )
            assert state.state is None
            assert (await settings_repo.get_all(session))[
                "welcome_message"
            ] == "Welcome friend"
            assert "Welcome Message updated" in welcome_sent[0]["text"]

            # Formatted Telegram message preserves HTML via html_text.
            grp_msg, _ = make_editable_message(chat_id=111)
            grp_cb, _ = make_callback(CB_SET_GROUP, user_id=111, message=grp_msg)
            grp_state = FakeState()
            await settings_handler.cb_set_group(grp_cb, state=grp_state)
            assert grp_state.state == AdminSettingsStates.entering_group_id

            bad_group, bad_sent = make_message("not-a-chat", user_id=111)
            await settings_handler.group_id_input(
                bad_group,
                state=grp_state,
                session=session,
                app_settings=app_settings,
            )
            assert grp_state.state == AdminSettingsStates.entering_group_id
            assert "Invalid chat ID" in bad_sent[0]["text"]

            good_group, good_sent = make_message("-1009876543210", user_id=111)
            await settings_handler.group_id_input(
                good_group,
                state=grp_state,
                session=session,
                app_settings=app_settings,
            )
            assert grp_state.state is None
            assert (await settings_repo.get_all(session))[
                "otp_group_id"
            ] == "-1009876543210"
            assert "-1009876543210" in good_sent[0]["text"]

    from aiogram.types import MessageEntity

    bold = MessageEntity(type="bold", offset=0, length=5)
    formatted, formatted_sent = make_formatted_message(
        "Hello bold world", entities=[bold], user_id=111
    )
    async with sqlite_factory() as factory:
        await seed_settings(factory, {})
        async with factory() as session:
            f_state = FakeState(
                state=AdminSettingsStates.entering_welcome
            )
            await settings_handler.welcome_input(
                formatted,
                state=f_state,
                session=session,
                app_settings=app_settings,
            )
            stored = (await settings_repo.get_all(session))["welcome_message"]
            assert stored == "<b>Hello</b> bold world"
            assert "Welcome Message updated" in formatted_sent[0]["text"]


@pytest.mark.asyncio
async def test_settings_numbers_per_allocation_and_otp_group_url(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(factory, {})
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, _ = make_callback(
                CB_SET_NUMBERS_PER_ALLOC, user_id=111, message=msg
            )
            state = FakeState()
            await settings_handler.cb_set_numbers_per_allocation(cb, state=state)
            assert state.state == AdminSettingsStates.entering_numbers_per_allocation
            assert "Numbers Per Allocation" in edits[-1]["text"]

            for invalid in ("0", "11", "abc", "-2"):
                bad, bad_sent = make_message(invalid, user_id=111)
                await settings_handler.numbers_per_allocation_input(
                    bad,
                    state=state,
                    session=session,
                    app_settings=app_settings,
                )
                assert state.state == AdminSettingsStates.entering_numbers_per_allocation
                assert "Invalid count" in bad_sent[0]["text"]
                assert (await settings_repo.get_all(session)).get(
                    "numbers_per_allocation", "3"
                ) == "3"

            good, good_sent = make_message("5", user_id=111)
            await settings_handler.numbers_per_allocation_input(
                good,
                state=state,
                session=session,
                app_settings=app_settings,
            )
            assert state.state is None
            assert (await settings_repo.get_all(session))[
                "numbers_per_allocation"
            ] == "5"
            assert "Numbers Per Allocation updated" in good_sent[0]["text"]
            assert "Per Allocation: <code>5</code>" in good_sent[0]["text"]

            # OTP group link: invalid keeps the FSM, valid saves, "clear" removes.
            url_msg, url_edits = make_editable_message(chat_id=111)
            url_cb, _ = make_callback(
                CB_SET_OTP_GROUP_URL, user_id=111, message=url_msg
            )
            url_state = FakeState()
            await settings_handler.cb_set_otp_group_url(url_cb, state=url_state)
            assert url_state.state == AdminSettingsStates.entering_otp_group_url
            assert "OTP Group Link" in url_edits[-1]["text"]

            bad_url, bad_url_sent = make_message("t.me/not-a-url", user_id=111)
            await settings_handler.otp_group_url_input(
                bad_url,
                state=url_state,
                session=session,
                app_settings=app_settings,
            )
            assert url_state.state == AdminSettingsStates.entering_otp_group_url
            assert "Invalid link" in bad_url_sent[0]["text"]

            good_url, good_url_sent = make_message(
                "https://t.me/otp_group", user_id=111
            )
            await settings_handler.otp_group_url_input(
                good_url,
                state=url_state,
                session=session,
                app_settings=app_settings,
            )
            assert url_state.state is None
            assert (await settings_repo.get_all(session))[
                "otp_group_url"
            ] == "https://t.me/otp_group"
            assert "OTP Group Link updated" in good_url_sent[0]["text"]

            clear_msg, _ = make_editable_message(chat_id=111)
            clear_cb, _ = make_callback(
                CB_SET_OTP_GROUP_URL, user_id=111, message=clear_msg
            )
            clear_state = FakeState()
            await settings_handler.cb_set_otp_group_url(clear_cb, state=clear_state)
            clear_input, clear_sent = make_message("clear", user_id=111)
            await settings_handler.otp_group_url_input(
                clear_input,
                state=clear_state,
                session=session,
                app_settings=app_settings,
            )
            assert (await settings_repo.get_all(session))["otp_group_url"] == ""
            assert "removed" in clear_sent[0]["text"]


@pytest.mark.asyncio
async def test_ranges_edit_custom_country_label_and_reset() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            Number(
                id=1,
                msisdn="8801496610532",
                range_name="BD Robi",
                range_id="r1",
                status=NumberStatus.AVAILABLE,
            ),
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, answered = make_callback(
                f"{CB_RANGE_LABEL_PREFIX}r1", user_id=111, message=msg
            )
            state = FakeState()
            await numbers_handler.cb_range_label(cb, state=state, session=session)
            assert state.state == NumberUploadStates.waiting_range_label
            assert state.data["label_range_name"] == "BD Robi"
            assert "Edit Range Label" in edits[-1]["text"]
            assert answered

            # Invalid (empty/too long) input keeps the FSM open.
            for invalid in ("   ", "x" * 49):
                bad, bad_sent = make_message(invalid, user_id=111)
                await numbers_handler.range_label_input(
                    bad, state=state, session=session
                )
                assert state.state == NumberUploadStates.waiting_range_label
                assert "between 1 and" in bad_sent[0]["text"]

            good, good_sent = make_message("🇧🇩 Bangladesh", user_id=111)
            await numbers_handler.range_label_input(
                good, state=state, session=session
            )
            assert state.state is None
            labels = json.loads(
                (await settings_repo.get_all(session))["range_display_labels"]
            )
            assert labels == {"BD Robi": "🇧🇩 Bangladesh"}
            assert "Label saved" in good_sent[0]["text"]
            assert "🇧🇩 Bangladesh" in good_sent[0]["text"]
            assert f"{CB_RANGE_DETAIL_PREFIX}r1" in _callback_data(
                good_sent[0]["reply_markup"]
            )

            # The detail card reflects the saved custom label.
            detail_msg, detail_edits = make_editable_message(chat_id=111)
            detail_cb, _ = make_callback(
                f"{CB_RANGE_DETAIL_PREFIX}r1",
                user_id=111,
                message=detail_msg,
            )
            await numbers_handler.cb_range_detail(
                detail_cb, state=FakeState(), session=session
            )
            assert "🇧🇩 Bangladesh" in detail_edits[-1]["text"]

            # /reset reverts to the raw range name.
            reset_msg, reset_edits = make_editable_message(chat_id=111)
            reset_cb, _ = make_callback(
                f"{CB_RANGE_LABEL_PREFIX}r1", user_id=111, message=reset_msg
            )
            reset_state = FakeState()
            await numbers_handler.cb_range_label(
                reset_cb, state=reset_state, session=session
            )
            command, _ = make_message("/reset", user_id=111)
            await numbers_handler.range_label_reset(
                command, state=reset_state, session=session
            )
            assert reset_state.state is None
            labels = json.loads(
                (await settings_repo.get_all(session))["range_display_labels"]
            )
            assert labels == {}

            # Unknown range is rejected cleanly.
            missing_msg, _ = make_editable_message(chat_id=111)
            missing_cb, missing_answered = make_callback(
                f"{CB_RANGE_LABEL_PREFIX}missing",
                user_id=111,
                message=missing_msg,
            )
            await numbers_handler.cb_range_label(
                missing_cb, state=FakeState(), session=session
            )
            assert missing_answered[-1]["show_alert"] is True


@pytest.mark.asyncio
async def test_range_assign_service_menu_and_unassign(bot_settings) -> None:
    custom = replace(
        bot_settings, enabled_services=("Facebook", "Instagram")
    )
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            Number(
                id=1,
                msisdn="213100000001",
                range_name="Algeria 1",
                range_id="r1",
                status=NumberStatus.AVAILABLE,
            ),
        )
        async with factory() as session:
            menu_msg, menu_edits = make_editable_message(chat_id=111)
            menu_cb, _ = make_callback(
                f"{CB_RANGE_SERVICE_PREFIX}r1",
                user_id=111,
                message=menu_msg,
            )
            await numbers_handler.cb_range_service(
                menu_cb,
                state=FakeState(),
                session=session,
                settings=custom,
            )
            assert "Assign Service" in menu_edits[-1]["text"]
            callbacks = _callback_data(menu_edits[-1]["reply_markup"])
            assert f"{CB_RANGE_SERVICE_SET_PREFIX}r1:0" in callbacks
            assert f"{CB_RANGE_SERVICE_SET_PREFIX}r1:1" in callbacks
            assert f"{CB_RANGE_SERVICE_SET_PREFIX}r1:none" in callbacks
            assert f"{CB_RANGE_DETAIL_PREFIX}r1" in callbacks

            assign_msg, assign_edits = make_editable_message(chat_id=111)
            assign_cb, _ = make_callback(
                f"{CB_RANGE_SERVICE_SET_PREFIX}r1:1",
                user_id=111,
                message=assign_msg,
            )
            await numbers_handler.cb_range_service_set(
                assign_cb,
                state=FakeState(),
                session=session,
                settings=custom,
            )
            assert "Service:</b>" in assign_edits[-1]["text"]
            assert "Instagram" in assign_edits[-1]["text"]
            assert "5319160079465857105" in assign_edits[-1]["text"]
            mapping = json.loads(
                (await settings_repo.get_all(session))["range_service_map"]
            )
            assert mapping == {"Algeria 1": "Instagram"}
            row = (
                await session.scalars(
                    select(Number)
                    .where(Number.id == 1)
                    .execution_options(populate_existing=True)
                )
            ).one()
            assert row.service_name == "Instagram"

            # A used row is never reassigned by the admin mapping action.
            row.status = NumberStatus.LOCKED
            row.locked_by_user_id = 555
            row.service_name = "Facebook"
            await session.commit()

            off_msg, off_edits = make_editable_message(chat_id=111)
            off_cb, _ = make_callback(
                f"{CB_RANGE_SERVICE_SET_PREFIX}r1:none",
                user_id=111,
                message=off_msg,
            )
            await numbers_handler.cb_range_service_set(
                off_cb,
                state=FakeState(),
                session=session,
                settings=custom,
            )
            assert "Unassigned (Hidden)" in off_edits[-1]["text"]
            mapping = json.loads(
                (await settings_repo.get_all(session))["range_service_map"]
            )
            assert mapping == {}
            row = (
                await session.scalars(
                    select(Number)
                    .where(Number.id == 1)
                    .execution_options(populate_existing=True)
                )
            ).one()
            assert row.status == NumberStatus.LOCKED
            assert row.service_name == "Facebook"


@pytest.mark.asyncio
async def test_removing_service_unassigns_its_ranges(app_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            Number(
                id=1,
                msisdn="213100000001",
                range_name="Algeria 1",
                range_id="r1",
                service_name="Instagram",
                status=NumberStatus.AVAILABLE,
            ),
        )
        await seed_settings(
            factory,
            {
                "enabled_services": json.dumps(["Facebook", "Instagram"]),
                "range_service_map": json.dumps({"Algeria 1": "Instagram"}),
            },
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, _ = make_callback(
                f"{CB_SET_SERVICE_DELETE_PREFIX}1",
                user_id=111,
                message=msg,
            )
            await settings_handler.cb_delete_service(
                cb,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            raw = await settings_repo.get_all(session)
            assert json.loads(raw["enabled_services"]) == ["Facebook"]
            assert json.loads(raw["range_service_map"]) == {}
            assert "Unassigned 1 range(s)" in edits[-1]["text"]
            row = (
                await session.scalars(
                    select(Number)
                    .where(Number.id == 1)
                    .execution_options(populate_existing=True)
                )
            ).one()
            assert row.service_name is None


# ─────────────────────────────────────────────────────────────────────────────
# Audit (end-to-end OTP test tool)
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_audit_panel_edits_toggle_and_end_to_end_send_credits(
    bot_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(111, username="admin", balance="10.00"),
            _user(222, username="target", balance="5.00"),
            Number(
                id=1,
                msisdn="8801496610532",
                range_name="BD Robi",
                range_id="r1",
                status=NumberStatus.AVAILABLE,
            ),
            Number(
                id=2,
                msisdn="393123455318",
                range_name="IT Mobile",
                range_id="r2",
                status=NumberStatus.LOCKED,
                locked_by_user_id=222,
            ),
        )
        async with factory() as session:
            settings = replace(
                bot_settings,
                otp_group_id=-1001234567890,
                otp_reward_bdt=Decimal("2.0000"),
            )
            state = FakeState()
            message, sent = make_message(BTN_AUDIT, user_id=111)
            await audit_handler.menu_audit(
                message, state, session=session, settings=settings
            )
            panel = sent[-1]["text"]
            assert "Audit · End-to-End OTP Test" in panel
            assert "<code>111</code>" in panel
            assert "Credit BDT:</b> ON" in panel
            assert "BD Robi" in panel
            assert "Group Preview" in panel
            callbacks = _callback_data(sent[-1]["reply_markup"])
            for expected in [
                CB_AUDIT_EDIT_NUMBER,
                CB_AUDIT_EDIT_OTP,
                CB_AUDIT_EDIT_TARGET,
                CB_AUDIT_EDIT_COUNTRY,
                CB_AUDIT_TOGGLE_CREDIT,
                CB_AUDIT_SEND_BOTH,
                CB_AUDIT_SEND_INBOX,
                CB_AUDIT_SEND_GROUP,
            ]:
                assert expected in callbacks

            # Edit number.
            edit_msg, _ = make_editable_message(chat_id=111)
            edit_cb, _ = make_callback(
                CB_AUDIT_EDIT_NUMBER, user_id=111, message=edit_msg
            )
            await audit_handler.cb_edit_number(edit_cb, state=state)
            assert state.state == AdminAuditStates.editing_number
            number_msg, number_sent = make_message("+39 312 345 5318", user_id=111)
            await audit_handler.number_input(number_msg, state, settings)
            assert "+393123455318" in number_sent[-1]["text"]

            # Edit OTP + SMS.
            otp_msg, _ = make_editable_message(chat_id=111)
            otp_cb, _ = make_callback(
                CB_AUDIT_EDIT_OTP, user_id=111, message=otp_msg
            )
            await audit_handler.cb_edit_otp(otp_cb, state=state)
            assert state.state == AdminAuditStates.editing_otp
            otp_input, otp_sent = make_message(
                "555111 | Custom audit SMS", user_id=111
            )
            await audit_handler.otp_input(otp_input, state, settings)
            assert "555111" in otp_sent[-1]["text"]
            assert "Custom audit SMS" in otp_sent[-1]["text"]

            # Edit target: picks the target's currently locked number.
            target_msg, _ = make_editable_message(chat_id=111)
            target_cb, _ = make_callback(
                CB_AUDIT_EDIT_TARGET, user_id=111, message=target_msg
            )
            await audit_handler.cb_edit_target(target_cb, state=state)
            assert state.state == AdminAuditStates.editing_target
            target_input, target_sent = make_message("222", user_id=111)
            await audit_handler.target_input(
                target_input, state, session=session, settings=settings
            )
            assert "<code>222</code>" in target_sent[-1]["text"]
            assert "+393123455318" in target_sent[-1]["text"]

            # Edit country + service.
            country_msg, _ = make_editable_message(chat_id=111)
            country_cb, _ = make_callback(
                CB_AUDIT_EDIT_COUNTRY, user_id=111, message=country_msg
            )
            await audit_handler.cb_edit_country(country_cb, state=state)
            assert state.state == AdminAuditStates.editing_country
            country_input, country_sent = make_message(
                "🇮🇹 Italy v1 (IT) | WhatsApp", user_id=111
            )
            await audit_handler.country_input(country_input, state, settings)
            assert "🇮🇹 Italy v1 (IT)" in country_sent[-1]["text"]
            assert "WhatsApp" in country_sent[-1]["text"]

            # Toggle credit OFF then back ON.
            toggle_msg, toggle_edits = make_editable_message(chat_id=111)
            toggle_cb, _ = make_callback(
                CB_AUDIT_TOGGLE_CREDIT, user_id=111, message=toggle_msg
            )
            await audit_handler.cb_toggle_credit(toggle_cb, state, settings)
            assert "Credit BDT:</b> OFF" in toggle_edits[-1]["text"]
            toggle_msg2, toggle_edits2 = make_editable_message(chat_id=111)
            toggle_cb2, _ = make_callback(
                CB_AUDIT_TOGGLE_CREDIT, user_id=111, message=toggle_msg2
            )
            await audit_handler.cb_toggle_credit(toggle_cb2, state, settings)
            assert "Credit BDT:</b> ON" in toggle_edits2[-1]["text"]

            # Send both legs and verify real SQLite crediting.
            user_bot = FakeBot()
            send_msg, send_edits = make_editable_message(chat_id=111)
            send_cb, _ = make_callback(
                CB_AUDIT_SEND_BOTH, user_id=111, message=send_msg
            )
            await audit_handler.cb_audit_send(
                send_cb,
                state=state,
                session=session,
                settings=settings,
                user_bot=user_bot,
            )
            assert [item["chat_id"] for item in user_bot.sent] == [
                222,
                -1001234567890,
            ]
            result = send_edits[-1]["text"]
            assert "Inbox:</b> ✅ OK" in result
            assert "Group:</b> ✅ OK" in result
            assert "Credit:</b> ✅" in result
            assert "new balance" in result
            target = await session.get(User, 222)
            assert target.balance_bdt == Decimal("7.0000")
            assert target.total_earned_bdt == Decimal("2.0000")
            assert target.total_otps == 1

            # Inbox-only credits again and never touches the group.
            before = len(user_bot.sent)
            inbox_msg, inbox_edits = make_editable_message(chat_id=111)
            inbox_cb, _ = make_callback(
                CB_AUDIT_SEND_INBOX, user_id=111, message=inbox_msg
            )
            await audit_handler.cb_audit_send(
                inbox_cb,
                state=state,
                session=session,
                settings=settings,
                user_bot=user_bot,
            )
            assert len(user_bot.sent) == before + 1
            assert user_bot.sent[-1]["chat_id"] == 222
            assert "Group:" not in inbox_edits[-1]["text"]
            target = await session.get(User, 222)
            assert target.balance_bdt == Decimal("9.0000")
            assert target.total_otps == 2

            # Group-only sends the group card without crediting.
            before = len(user_bot.sent)
            group_msg, group_edits = make_editable_message(chat_id=111)
            group_cb, _ = make_callback(
                CB_AUDIT_SEND_GROUP, user_id=111, message=group_msg
            )
            await audit_handler.cb_audit_send(
                group_cb,
                state=state,
                session=session,
                settings=settings,
                user_bot=user_bot,
            )
            assert len(user_bot.sent) == before + 1
            assert user_bot.sent[-1]["chat_id"] == -1001234567890
            assert "Inbox:" not in group_edits[-1]["text"]
            target = await session.get(User, 222)
            assert target.balance_bdt == Decimal("9.0000")

            # Group-only with no configured group reports a clean error.
            no_group = replace(settings, otp_group_id=None)
            no_group_msg, no_group_edits = make_editable_message(chat_id=111)
            no_group_cb, _ = make_callback(
                CB_AUDIT_SEND_GROUP, user_id=111, message=no_group_msg
            )
            await audit_handler.cb_audit_send(
                no_group_cb,
                state=state,
                session=session,
                settings=no_group,
                user_bot=user_bot,
            )
            assert "OTP_GROUP_ID is not configured" in no_group_edits[-1]["text"]

            # Inbox failure (blocked bot) is reported and does not credit.
            balance_before = (await session.get(User, 222)).balance_bdt
            blocked_msg, blocked_edits = make_editable_message(chat_id=111)
            blocked_cb, _ = make_callback(
                CB_AUDIT_SEND_INBOX, user_id=111, message=blocked_msg
            )
            await audit_handler.cb_audit_send(
                blocked_cb,
                state=state,
                session=session,
                settings=settings,
                user_bot=FakeBot(forbidden_chats={222}),
            )
            assert "Inbox:</b> ❌" in blocked_edits[-1]["text"]
            assert "blocked" in blocked_edits[-1]["text"]
            target = await session.get(User, 222)
            assert target.balance_bdt == balance_before


@pytest.mark.asyncio
async def test_audit_custom_sms_survives_country_edit_and_reaches_group(
    bot_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(111, username="admin", balance="10.00"))
        async with factory() as session:
            settings = replace(
                bot_settings,
                otp_group_id=-1001234567890,
                otp_reward_bdt=Decimal("2.0000"),
            )
            state = FakeState()
            message, _ = make_message(BTN_AUDIT, user_id=111)
            await audit_handler.menu_audit(
                message, state, session=session, settings=settings
            )

            italian = "556328 è il tuo codice Facebook"
            otp_msg, _ = make_editable_message(chat_id=111)
            otp_cb, _ = make_callback(
                CB_AUDIT_EDIT_OTP, user_id=111, message=otp_msg
            )
            await audit_handler.cb_edit_otp(otp_cb, state=state)
            otp_input, otp_sent = make_message(italian, user_id=111)
            await audit_handler.otp_input(otp_input, state, settings)

            draft = state.data["audit_draft"]
            assert draft["otp_code"] == "556328"
            assert draft["sms_content"] == italian
            assert draft["custom_sms"] is True
            assert italian in otp_sent[-1]["text"]
            assert "🇮🇹 Italian" in otp_sent[-1]["text"]

            # Country/service edit must not overwrite the custom SMS.
            country_msg, _ = make_editable_message(chat_id=111)
            country_cb, _ = make_callback(
                CB_AUDIT_EDIT_COUNTRY, user_id=111, message=country_msg
            )
            await audit_handler.cb_edit_country(country_cb, state=state)
            country_input, _ = make_message(
                "🇮🇹 Italy v1 (IT) | WhatsApp", user_id=111
            )
            await audit_handler.country_input(country_input, state, settings)
            draft = state.data["audit_draft"]
            assert draft["sms_content"] == italian
            assert draft["custom_sms"] is True
            assert draft["service"] == "WhatsApp"

            # Group-only send uses the exact custom SMS, not the default template.
            user_bot = FakeBot()
            send_msg, _ = make_editable_message(chat_id=111)
            send_cb, _ = make_callback(
                CB_AUDIT_SEND_GROUP, user_id=111, message=send_msg
            )
            await audit_handler.cb_audit_send(
                send_cb,
                state=state,
                session=session,
                settings=settings,
                user_bot=user_bot,
            )
            group = user_bot.sent[-1]
            assert group["chat_id"] == -1001234567890
            assert italian in group["text"]
            assert "is your WhatsApp code" not in group["text"]
            assert "Italian" in group["text"]
            rate_btn = group["reply_markup"].inline_keyboard[0][1]
            assert rate_btn.text == "0.00৳"
            assert rate_btn.copy_text.text == "0.00৳"
            assert rate_btn.icon_custom_emoji_id == "6235459831302460476"
            assert rate_btn.style == "success"


@pytest.mark.asyncio
async def test_audit_digits_only_otp_updates_default_sms(bot_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(111, username="admin", balance="10.00"))
        async with factory() as session:
            settings = replace(bot_settings, otp_group_id=-1001234567890)
            state = FakeState()
            message, _ = make_message(BTN_AUDIT, user_id=111)
            await audit_handler.menu_audit(
                message, state, session=session, settings=settings
            )

            otp_msg, _ = make_editable_message(chat_id=111)
            otp_cb, _ = make_callback(
                CB_AUDIT_EDIT_OTP, user_id=111, message=otp_msg
            )
            await audit_handler.cb_edit_otp(otp_cb, state=state)
            otp_input, otp_sent = make_message("998877", user_id=111)
            await audit_handler.otp_input(otp_input, state, settings)

            draft = state.data["audit_draft"]
            assert draft["otp_code"] == "998877"
            assert draft["sms_content"] == "998877 is your Facebook code"
            assert draft["custom_sms"] is False
            assert "998877 is your Facebook code" in otp_sent[-1]["text"]


# ─────────────────────────────────────────────────────────────────────────────
# Broadcast
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_broadcast_message_paces_and_handles_blocked_and_failed_users() -> None:
    bot = BroadcastBot(forbidden_chats={2}, bad_chats={3})
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    result = await broadcast_message(
        bot,
        [1, 2, 3, 4],
        kind="text",
        text="<b>Hello</b>",
        sleep=fake_sleep,
    )
    assert result.total == 4
    assert result.sent == 2
    assert result.blocked == 1
    assert result.failed == 1
    assert [item["chat_id"] for item in bot.sent] == [1, 4]
    assert all(item["parse_mode"] == "HTML" for item in bot.sent)
    # 4 recipients -> 3 pauses of 0.05s (no pause after the last message).
    assert delays == pytest.approx([0.05, 0.05, 0.05])

    # Photo broadcasts use send_photo with caption and keep going on errors.
    photo_bot = BroadcastBot(forbidden_chats={2}, bad_chats={3})
    photo_result = await broadcast_message(
        photo_bot,
        [1, 2, 3],
        kind="photo",
        text="<i>Caption</i>",
        photo_file_id="photo-file",
        sleep=fake_sleep,
    )
    assert (photo_result.sent, photo_result.blocked, photo_result.failed) == (1, 1, 1)
    assert photo_bot.photos == [
        {
            "chat_id": 1,
            "photo": "photo-file",
            "caption": "<i>Caption</i>",
            "parse_mode": "HTML",
            "reply_markup": None,
        }
    ]


@pytest.mark.asyncio
async def test_broadcast_message_empty_list_and_zero_delay() -> None:
    bot = BroadcastBot()
    result = await broadcast_message(bot, [], kind="text", text="x")
    assert (result.total, result.sent, result.blocked, result.failed) == (0, 0, 0, 0)
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    await broadcast_message(
        bot, [1, 2], kind="text", text="x", delay_seconds=0, sleep=fake_sleep
    )
    assert delays == []
    assert len(bot.sent) == 2


@pytest.mark.asyncio
async def test_broadcast_fsm_preview_and_send_summary_excludes_banned_users(
    monkeypatch,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(101),
            _user(102, username="two"),
            _user(103, is_banned=True),
        )
        async with factory() as session:
            state = FakeState()
            start_msg, edits = make_editable_message(chat_id=111)
            start_cb, start_answered = make_callback(
                CB_BROADCAST_START, user_id=111, message=start_msg
            )
            await broadcast_handler.cb_broadcast_start(start_cb, state=state)
            assert state.state == AdminBroadcastStates.waiting_message
            assert "Broadcast" in edits[-1]["text"]

            # Plain text message -> preview with recipient count and buttons.
            from aiogram.types import MessageEntity

            text_message, sent = make_formatted_message(
                "Big news for everyone",
                entities=[MessageEntity(type="bold", offset=0, length=3)],
                user_id=111,
            )
            await broadcast_handler.broadcast_message_input(
                text_message, state=state, session=session
            )
            assert state.state == AdminBroadcastStates.waiting_button_choice
            assert state.data["broadcast_kind"] == "text"
            assert state.data["broadcast_text"] == "<b>Big</b> news for everyone"

            skip_msg, skip_edits = make_editable_message(chat_id=111)
            skip_cb, _ = make_callback(
                CB_BROADCAST_SKIP_BUTTON, user_id=111, message=skip_msg
            )
            await broadcast_handler.cb_skip_button(
                skip_cb, state=state, session=session, bot=FakeBot()
            )
            assert state.state == AdminBroadcastStates.preview
            preview_text = skip_edits[-1]["text"]
            assert "Recipients:</b> 2" in preview_text
            assert "text" in preview_text.lower()
            preview_callbacks = _callback_data(
                skip_edits[-1]["reply_markup"]
            )
            assert "adm:bc:send" in preview_callbacks
            assert "adm:bc:cancel" in preview_callbacks
            assert "adm:bc:aud:all" in preview_callbacks
            assert "adm:bc:aud:active" in preview_callbacks

            # Send: deliver via user bot to non-banned users only.
            async def fake_broadcast(bot, user_ids, **kwargs):
                return await broadcast_message(
                    bot, user_ids, delay_seconds=0, **kwargs
                )

            monkeypatch.setattr(
                broadcast_handler, "broadcast_message", fake_broadcast
            )
            send_msg, send_edits = make_editable_message(chat_id=111)
            send_cb, send_answered = make_callback(
                CB_BROADCAST_SEND, user_id=111, message=send_msg
            )
            user_bot = FakeBot(forbidden_chats={102})
            await broadcast_handler.cb_broadcast_send(
                send_cb,
                state=state,
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert state.state is None
            assert [item["chat_id"] for item in user_bot.sent] == [101]
            assert user_bot.sent[0]["text"] == "<b>Big</b> news for everyone"
            assert send_answered[-1]["text"].startswith("🚀")
            summary = send_edits[-1]["text"]
            assert "Broadcast Finished" in summary
            assert "Recipients:</b> 2" in summary
            assert "Sent:</b> 1" in summary
            assert "Blocked:</b> 1" in summary
            assert "Failed:</b> 0" in summary
            assert CB_ADMIN_HOME in _callback_data(send_edits[-1]["reply_markup"])


@pytest.mark.asyncio
async def test_broadcast_photo_preview_validation_and_cancel() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(101))
        async with factory() as session:
            state = FakeState(state=AdminBroadcastStates.waiting_message)
            photo_message, sent, photos = make_photo_message(
                caption="Photo caption", user_id=111
            )
            await broadcast_handler.broadcast_message_input(
                photo_message, state=state, session=session
            )
            assert state.state == AdminBroadcastStates.waiting_button_choice
            assert state.data["broadcast_kind"] == "photo"
            assert state.data["broadcast_text"] == "Photo caption"
            assert state.data["broadcast_media_file_id"] == "photo-1"
            assert "Inline URL Button" in sent[0]["text"]
            assert photos == []

            # Cancel clears preview and reports cancellation.
            cancel_msg, cancel_edits = make_editable_message(chat_id=111)
            cancel_cb, cancel_answered = make_callback(
                CB_BROADCAST_CANCEL, user_id=111, message=cancel_msg
            )
            await broadcast_handler.cb_broadcast_cancel(
                cancel_cb, state=state
            )
            assert state.state is None
            assert "cancelled" in cancel_edits[-1]["text"].lower()
            assert CB_ADMIN_HOME in _callback_data(cancel_edits[-1]["reply_markup"])
            assert cancel_answered

            # Sending with an expired preview state alerts and does not send.
            send_msg, send_edits = make_editable_message(chat_id=111)
            send_cb, send_answered = make_callback(
                CB_BROADCAST_SEND, user_id=111, message=send_msg
            )
            expired_state = FakeState()
            user_bot = FakeBot()
            await broadcast_handler.cb_broadcast_send(
                send_cb,
                state=expired_state,
                session=session,
                bot=FakeBot(),
                user_bot=user_bot,
            )
            assert send_edits == []
            assert send_answered[-1]["show_alert"] is True
            assert "expired" in send_answered[-1]["text"].lower()
            assert user_bot.sent == []

            # Oversized media is rejected before download and keeps the state.
            bad_state = FakeState(state=AdminBroadcastStates.waiting_message)
            bad_message, bad_sent = make_document_message(
                file_name="a.pdf", file_size=20 * 1024 * 1024 + 1
            )
            await broadcast_handler.broadcast_message_input(
                bad_message, state=bad_state, session=session
            )
            assert bad_state.state == AdminBroadcastStates.waiting_message
            assert "too large" in bad_sent[0]["text"].lower()

            # Empty text is rejected.
            empty_state = FakeState(state=AdminBroadcastStates.waiting_message)
            empty_message, empty_sent = make_message("   ", user_id=111)
            await broadcast_handler.broadcast_message_input(
                empty_message, state=empty_state, session=session
            )
            assert empty_state.state == AdminBroadcastStates.waiting_message
            assert "non-empty" in empty_sent[0]["text"].lower()


@pytest.mark.asyncio
async def test_actions_notify_user_safe_handles_errors_without_raising() -> None:
    sent, error = await actions.notify_user_safe(
        FakeBot(forbidden_chats={555}), 555, "hello"
    )
    assert (sent, error) == (False, "blocked")
    sent_ok, error_ok = await actions.notify_user_safe(FakeBot(), 555, "hello")
    assert (sent_ok, error_ok) == (True, None)

    class BrokenBot:
        async def send_message(self, **kwargs):
            raise RuntimeError("network down")

    sent_fail, error_fail = await actions.notify_user_safe(
        BrokenBot(), 555, "hello"
    )
    assert sent_fail is False
    assert "network down" in (error_fail or "")


@pytest.mark.asyncio
async def test_raw_settings_debug_screen_is_escaped_bounded_and_backed(
    app_settings,
) -> None:
    long_value = ' <tg-emoji emoji-id="123">✅</tg-emoji>' + "X" * 2000
    async with sqlite_factory() as factory:
        await seed_settings(
            factory,
            {
                "welcome_message": long_value,
                "custom_extra_key": "custom_extra_value",
                "emoji_test": "✅ done",
                "range_display_labels": json.dumps(
                    {"🇧🇩 BD": "🇧🇩 Bangladesh"}
                ),
            },
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, _ = make_callback(
                CB_RAW_SETTINGS, user_id=111, message=msg
            )
            await settings_handler.cb_raw_settings(
                cb, state=FakeState(), session=session
            )
            text = edits[-1]["text"]
            assert "Raw / Debug" in text
            assert "welcome_message =" in text
            assert "custom_extra_key = custom_extra_value" in text
            assert "✅ done" in text
            assert "&lt;tg-emoji" in text
            assert "<tg-emoji" not in text
            assert "… (truncated)" in text
            assert len(text) < 4096
            button = edits[-1]["reply_markup"].inline_keyboard[0][0]
            assert button.callback_data == "adm:settings"
            assert button.icon_custom_emoji_id == "6206505206197261313"
            assert button.style in {"primary", "success", "danger"}


def test_broadcast_pacing_constant_is_about_twenty_per_second() -> None:
    assert broadcast_module.BROADCAST_DELAY_SECONDS == pytest.approx(0.05)
