"""💸 Withdraws Hub: summary, tabs, search, detail, approve/reject, controls."""

from __future__ import annotations

import json
from math import ceil

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.actions import (
    already_processed_alert,
    apply_withdraw_decision,
    decision_result_alert,
)
from app.admin_bot.constants import (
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
)
from app.admin_bot.keyboards.inline import (
    fsm_cancel_keyboard,
    payment_methods_keyboard,
    reject_reason_keyboard,
    withdraw_detail_keyboard,
    withdraw_history_keyboard,
    withdraw_hub_keyboard,
    withdraw_tab_keyboard,
)
from app.admin_bot.states import AdminWithdrawStates
from app.admin_bot.views import (
    build_payment_methods_text,
    build_withdraw_detail_text,
    build_withdraw_hub_text,
    build_withdraw_reject_reason_text,
    build_withdraw_tab_header,
    build_withdraw_trx_prompt,
)
from app.config import Settings
from app.db.models import User, WithdrawRequest
from app.db.repositories import user_repo, withdraw_repo
from app.db.repositories.withdraw_repo import (
    OUTCOME_ALREADY_PROCESSED,
    OUTCOME_APPROVED,
    OUTCOME_NOT_FOUND,
    OUTCOME_REJECTED,
)
from app.services import settings_service
from app.services.settings_service import (
    MAX_WITHDRAW_METHOD_NAME,
    BotSettings,
    load_settings,
)
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, truncate

router = Router(name="admin_withdraws")

PAGE_SIZE = 5
VALID_TABS = {"pending", "approved", "rejected"}
REASON_LABELS = {
    "wrong": "Wrong Number",
    "notpersonal": "Not Personal Account",
    "suspicious": "Suspicious Activity",
}


async def _current_settings(
    session: AsyncSession, app_settings: Settings | None = None
) -> BotSettings:
    return await load_settings(session, app_settings)


async def _hub(session: AsyncSession, settings: BotSettings):
    summary = await withdraw_repo.get_withdraw_summary(session)
    return (
        build_withdraw_hub_text(summary, settings.withdraws_paused),
        withdraw_hub_keyboard(summary, settings.withdraws_paused),
    )


async def show_withdraws_message(
    message: Message, *, session: AsyncSession, settings: BotSettings | None = None
) -> None:
    settings = settings or await _current_settings(session)
    text, keyboard = await _hub(session, settings)
    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


@router.callback_query(F.data == CB_WITHDRAW_LIST)
async def cb_withdraw_hub(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    await state.clear()
    text, keyboard = await _hub(session, settings)
    await safe_edit(call, text, keyboard)
    await answer_callback(call)


async def _render_tab(
    call: CallbackQuery, session: AsyncSession, status: str, page: int
) -> None:
    count, total = await withdraw_repo.get_status_totals(session, status)
    total_pages = max(1, ceil(count / PAGE_SIZE))
    page = min(max(page, 0), total_pages - 1)
    requests = await withdraw_repo.get_requests_by_status(
        session, status, limit=PAGE_SIZE, offset=page * PAGE_SIZE
    )
    await safe_edit(
        call,
        build_withdraw_tab_header(
            status,
            count=count,
            total_bdt=total,
            page=page,
            total_pages=total_pages,
        ),
        withdraw_tab_keyboard(status, page, total_pages, requests),
    )


@router.callback_query(F.data.startswith(CB_WD_TAB_PREFIX))
async def cb_withdraw_tab(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    status = (call.data or "")[len(CB_WD_TAB_PREFIX) :]
    if status not in VALID_TABS:
        await answer_callback(call, "⚠️ Unknown withdraw tab.", show_alert=True)
        return
    await state.clear()
    await _render_tab(call, session, status, 0)
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_WITHDRAW_PAGE_PREFIX))
async def cb_withdraw_page(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    payload = (call.data or "")[len(CB_WITHDRAW_PAGE_PREFIX) :]
    status, _, raw_page = payload.partition(":")
    if status not in VALID_TABS:
        await answer_callback(call, "⚠️ Unknown withdraw tab.", show_alert=True)
        return
    await state.clear()
    await _render_tab(call, session, status, int(raw_page) if raw_page.isdigit() else 0)
    await answer_callback(call)


async def _send_detail(
    target: Message,
    session: AsyncSession,
    request: WithdrawRequest,
) -> None:
    user = await session.get(User, request.user_id)
    prior_count, prior_total = await withdraw_repo.get_user_approved_totals(
        session, request.user_id
    )
    await target.answer(
        build_withdraw_detail_text(
            request,
            user,
            prior_approved_count=prior_count,
            prior_approved_bdt=prior_total,
        ),
        reply_markup=withdraw_detail_keyboard(request),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith(CB_WD_VIEW_PREFIX))
async def cb_withdraw_view(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    raw = (call.data or "")[len(CB_WD_VIEW_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid withdraw ID.", show_alert=True)
        return
    request = await session.get(WithdrawRequest, int(raw))
    if request is None:
        await answer_callback(call, "⚠️ Withdraw request not found.", show_alert=True)
        return
    user = await session.get(User, request.user_id)
    prior_count, prior_total = await withdraw_repo.get_user_approved_totals(
        session, request.user_id
    )
    await safe_edit(
        call,
        build_withdraw_detail_text(
            request,
            user,
            prior_approved_count=prior_count,
            prior_approved_bdt=prior_total,
        ),
        withdraw_detail_keyboard(request),
    )
    await answer_callback(call)


# ─────────────────────────────────────────────────────────────────────────────
# Search
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_WD_SEARCH)
async def cb_withdraw_search(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminWithdrawStates.waiting_search)
    await safe_edit(
        call,
        "🔍 <b>Search Withdraws</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Send a <b>Withdraw ID</b> (<code>12</code> / <code>#12</code>), a "
        "<b>Telegram user ID</b>, or an <b>@username</b>.",
        fsm_cancel_keyboard(CB_WITHDRAW_LIST),
    )
    await answer_callback(call)


@router.message(AdminWithdrawStates.waiting_search, ~F.text.startswith("/"))
async def withdraw_search_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    raw = (message.text or "").strip()
    if not raw:
        await message.answer(
            "✍️ Send a Withdraw ID, user ID or @username.",
            reply_markup=fsm_cancel_keyboard(CB_WITHDRAW_LIST),
            parse_mode="HTML",
        )
        return

    candidate = raw.lstrip("#")
    if candidate.isdigit():
        request = await session.get(WithdrawRequest, int(candidate))
        if request is not None:
            await state.clear()
            await _send_detail(message, session, request)
            return

    user = await user_repo.find_user(session, raw)
    if user is None:
        await message.answer(
            f"❌ No user or withdraw request matches "
            f"<code>{esc(truncate(raw, 48))}</code>.",
            reply_markup=fsm_cancel_keyboard(CB_WITHDRAW_LIST),
            parse_mode="HTML",
        )
        return

    history = await withdraw_repo.get_user_withdraw_history(
        session, user.telegram_id, limit=20
    )
    await state.clear()
    await message.answer(
        f"💸 <b>Withdraw History</b> · {esc(user.full_name or 'User')} "
        f"(<code>{user.telegram_id}</code>)\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{len(history)} recent request(s). Tap one to open its detail card.",
        reply_markup=withdraw_history_keyboard(history),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Pause toggle + payment methods
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_WD_PAUSE)
async def cb_withdraw_pause(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    settings = await _current_settings(session, app_settings)
    new_value = not settings.withdraws_paused
    await settings_service.update_setting(
        session, "withdraws_paused", "true" if new_value else "false"
    )
    settings = await _current_settings(session, app_settings)
    text, keyboard = await _hub(session, settings)
    await safe_edit(call, text, keyboard)
    await answer_callback(
        call, "⏸️ Withdraws paused." if new_value else "▶️ Withdraws resumed."
    )


async def _show_methods(
    call: CallbackQuery,
    session: AsyncSession,
    app_settings: Settings | None,
    *,
    notice: str | None = None,
) -> BotSettings:
    settings = await _current_settings(session, app_settings)
    text = build_payment_methods_text(
        settings.withdraw_methods, settings.withdraws_paused
    )
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, payment_methods_keyboard(settings.withdraw_methods))
    return settings


@router.callback_query(F.data == CB_WD_METHODS)
async def cb_payment_methods(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    await _show_methods(call, session, app_settings)
    await answer_callback(call)


def _methods_json(methods: dict[str, bool]) -> str:
    return json.dumps(
        [{"name": name, "enabled": enabled} for name, enabled in methods.items()],
        ensure_ascii=False,
    )


@router.callback_query(F.data.startswith(CB_WD_METHOD_TOGGLE_PREFIX))
async def cb_method_toggle(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    raw_index = (call.data or "")[len(CB_WD_METHOD_TOGGLE_PREFIX) :]
    settings = await _current_settings(session, app_settings)
    items = list(settings.withdraw_methods.items())
    if not raw_index.isdigit() or int(raw_index) >= len(items):
        await answer_callback(call, "⚠️ Method list changed. Reopen it.", show_alert=True)
        return
    index = int(raw_index)
    name, enabled = items[index]
    settings.withdraw_methods[name] = not enabled
    await settings_service.update_setting(
        session, "withdraw_methods", _methods_json(settings.withdraw_methods)
    )
    await _show_methods(
        call,
        session,
        app_settings,
        notice=f"{'🚫 Disabled' if enabled else '✅ Enabled'} {esc(name)}.",
    )
    await answer_callback(call, f"{'🚫 Disabled' if enabled else '✅ Enabled'} {name}.")


@router.callback_query(F.data.startswith(CB_WD_METHOD_DELETE_PREFIX))
async def cb_method_delete(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    raw_index = (call.data or "")[len(CB_WD_METHOD_DELETE_PREFIX) :]
    settings = await _current_settings(session, app_settings)
    items = list(settings.withdraw_methods.items())
    if not raw_index.isdigit() or int(raw_index) >= len(items):
        await answer_callback(call, "⚠️ Method list changed. Reopen it.", show_alert=True)
        return
    index = int(raw_index)
    removed = items[index][0]
    del settings.withdraw_methods[removed]
    await settings_service.update_setting(
        session, "withdraw_methods", _methods_json(settings.withdraw_methods)
    )
    await _show_methods(
        call,
        session,
        app_settings,
        notice=f"🗑️ Deleted {esc(removed)}.",
    )
    await answer_callback(call, f"🗑️ Deleted {removed}.")


@router.callback_query(F.data == CB_WD_METHOD_ADD)
async def cb_method_add(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminWithdrawStates.entering_method_name)
    await safe_edit(
        call,
        "➕ <b>Add Payment Method</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"✍️ Send the method name (1–{MAX_WITHDRAW_METHOD_NAME} characters). "
        "No emoji is added automatically.",
        fsm_cancel_keyboard(CB_WD_METHODS),
    )
    await answer_callback(call)


@router.message(AdminWithdrawStates.entering_method_name, ~F.text.startswith("/"))
async def method_name_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    name = (message.text or "").strip()
    if not name or len(name) > MAX_WITHDRAW_METHOD_NAME:
        await message.answer(
            f"❌ Send a method name between 1 and "
            f"{MAX_WITHDRAW_METHOD_NAME} characters.",
            reply_markup=fsm_cancel_keyboard(CB_WD_METHODS),
            parse_mode="HTML",
        )
        return
    settings = await _current_settings(session, app_settings)
    if any(existing.casefold() == name.casefold() for existing in settings.withdraw_methods):
        await message.answer(
            f"ℹ️ <b>{esc(name)}</b> already exists.",
            reply_markup=fsm_cancel_keyboard(CB_WD_METHODS),
            parse_mode="HTML",
        )
        return
    settings.withdraw_methods[name] = True
    await settings_service.update_setting(
        session, "withdraw_methods", _methods_json(settings.withdraw_methods)
    )
    await state.clear()
    fresh = await _current_settings(session, app_settings)
    await message.answer(
        f"✅ <b>Method added:</b> {esc(name)}\n\n"
        + build_payment_methods_text(
            fresh.withdraw_methods, fresh.withdraws_paused
        ),
        reply_markup=payment_methods_keyboard(fresh.withdraw_methods),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Approve / reject
# ─────────────────────────────────────────────────────────────────────────────
def _parse_request_id(data: str | None, prefix: str) -> int | None:
    raw = (data or "")[len(prefix) :]
    return int(raw) if raw.isdigit() else None


async def _apply(
    session: AsyncSession,
    *,
    request_id: int,
    approve: bool,
    notify_bot: Bot,
    admin_note: str | None = None,
    reject_reason: str | None = None,
):
    return await apply_withdraw_decision(
        session,
        request_id=request_id,
        approve=approve,
        notify_bot=notify_bot,
        admin_note=admin_note,
        reject_reason=reject_reason,
    )


async def _decide(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    *,
    bot: Bot,
    user_bot: Bot | None,
    approve: bool,
    admin_note: str | None = None,
    reject_reason: str | None = None,
    request_id: int | None = None,
    prefix: str | None = None,
) -> None:
    await state.clear()
    if request_id is None and prefix is not None:
        request_id = _parse_request_id(call.data, prefix)
    if request_id is None:
        await answer_callback(call, "⚠️ Invalid withdraw request ID.", show_alert=True)
        return
    notify_bot = user_bot if user_bot is not None else bot
    result = await _apply(
        session,
        request_id=request_id,
        approve=approve,
        notify_bot=notify_bot,
        admin_note=admin_note,
        reject_reason=reject_reason,
    )
    if result.outcome == OUTCOME_NOT_FOUND:
        await answer_callback(
            call, "⚠️ Withdraw request not found.", show_alert=True
        )
        return
    if result.outcome == OUTCOME_ALREADY_PROCESSED:
        if result.admin_text:
            await safe_edit(
                call,
                result.admin_text,
                withdraw_detail_keyboard(result.request)
                if result.request is not None
                else None,
            )
        await answer_callback(
            call, already_processed_alert(result.already_status), show_alert=True
        )
        return
    if result.outcome in {OUTCOME_APPROVED, OUTCOME_REJECTED}:
        if result.admin_text:
            await safe_edit(
                call,
                result.admin_text,
                withdraw_detail_keyboard(result.request)
                if result.request is not None
                else None,
            )
        await answer_callback(
            call,
            decision_result_alert(result, approve=approve),
            show_alert=not result.user_notified,
        )
        return
    await answer_callback(call, "⚠️ Could not process this request.", show_alert=True)


@router.callback_query(F.data.startswith(CB_WD_ADMIN_APPROVE_PREFIX))
async def cb_admin_quick_approve(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    await _decide(
        call,
        state,
        session,
        bot=bot,
        user_bot=user_bot,
        approve=True,
        prefix=CB_WD_ADMIN_APPROVE_PREFIX,
    )


@router.callback_query(F.data.startswith(CB_WD_ADMIN_APPROVE_TRX_PREFIX))
async def cb_admin_approve_trx(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    request_id = _parse_request_id(call.data, CB_WD_ADMIN_APPROVE_TRX_PREFIX)
    if request_id is None:
        await answer_callback(call, "⚠️ Invalid withdraw request ID.", show_alert=True)
        return
    request = await session.get(WithdrawRequest, request_id)
    if request is None:
        await answer_callback(call, "⚠️ Withdraw request not found.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminWithdrawStates.entering_trx)
    await state.update_data(request_id=request_id)
    await safe_edit(
        call,
        build_withdraw_trx_prompt(request),
        fsm_cancel_keyboard(f"{CB_WD_VIEW_PREFIX}{request_id}"),
    )
    await answer_callback(call)


@router.message(AdminWithdrawStates.entering_trx, ~F.text.startswith("/"))
async def trx_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    data = await state.get_data()
    request_id = data.get("request_id")
    note = (message.text or "").strip()
    if request_id is None:
        await state.clear()
        await message.answer("⚠️ Session expired. Open the request again.")
        return
    if not note or len(note) > 255:
        await message.answer(
            "❌ Send a TrxID / note between 1 and 255 characters.",
            reply_markup=fsm_cancel_keyboard(f"{CB_WD_VIEW_PREFIX}{request_id}"),
            parse_mode="HTML",
        )
        return
    notify_bot = user_bot if user_bot is not None else bot
    result = await _apply(
        session,
        request_id=int(request_id),
        approve=True,
        notify_bot=notify_bot,
        admin_note=note,
    )
    await state.clear()
    if result.request is not None and result.admin_text:
        await message.answer(
            result.admin_text,
            reply_markup=withdraw_detail_keyboard(result.request),
            parse_mode="HTML",
        )
    await message.answer(
        decision_result_alert(result, approve=True), parse_mode="HTML"
    )


@router.callback_query(F.data.startswith(CB_WD_ADMIN_REJECT_PREFIX))
async def cb_admin_reject(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    request_id = _parse_request_id(call.data, CB_WD_ADMIN_REJECT_PREFIX)
    if request_id is None:
        await answer_callback(call, "⚠️ Invalid withdraw request ID.", show_alert=True)
        return
    request = await session.get(WithdrawRequest, request_id)
    if request is None:
        await answer_callback(call, "⚠️ Withdraw request not found.", show_alert=True)
        return
    await state.clear()
    await safe_edit(
        call,
        build_withdraw_reject_reason_text(request),
        reject_reason_keyboard(request_id),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_WD_REASON_PREFIX))
async def cb_reject_reason(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    payload = (call.data or "")[len(CB_WD_REASON_PREFIX) :]
    raw_id, _, key = payload.partition(":")
    if not raw_id.isdigit():
        await answer_callback(call, "⚠️ Invalid withdraw request ID.", show_alert=True)
        return
    request_id = int(raw_id)
    if key == "custom":
        await state.clear()
        await state.set_state(AdminWithdrawStates.entering_reject_reason)
        await state.update_data(request_id=request_id)
        await safe_edit(
            call,
            "✏️ <b>Custom Rejection Reason</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "Send the reason (maximum 255 characters). It will be shown to "
            "the user together with the refund.",
            fsm_cancel_keyboard(f"{CB_WD_VIEW_PREFIX}{request_id}"),
        )
        await answer_callback(call)
        return
    reason = REASON_LABELS.get(key)
    await _decide(
        call,
        state,
        session,
        bot=bot,
        user_bot=user_bot,
        approve=False,
        reject_reason=reason,
        request_id=request_id,
    )


@router.message(AdminWithdrawStates.entering_reject_reason, ~F.text.startswith("/"))
async def reject_reason_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    data = await state.get_data()
    request_id = data.get("request_id")
    reason = (message.text or "").strip()
    if request_id is None:
        await state.clear()
        await message.answer("⚠️ Session expired. Open the request again.")
        return
    if not reason or len(reason) > 255:
        await message.answer(
            "❌ Send a reason between 1 and 255 characters.",
            reply_markup=fsm_cancel_keyboard(f"{CB_WD_VIEW_PREFIX}{request_id}"),
            parse_mode="HTML",
        )
        return
    notify_bot = user_bot if user_bot is not None else bot
    result = await _apply(
        session,
        request_id=int(request_id),
        approve=False,
        notify_bot=notify_bot,
        reject_reason=reason,
    )
    await state.clear()
    if result.request is not None and result.admin_text:
        await message.answer(
            result.admin_text,
            reply_markup=withdraw_detail_keyboard(result.request),
            parse_mode="HTML",
        )
    await message.answer(
        decision_result_alert(result, approve=False), parse_mode="HTML"
    )


# Legacy notification-card callbacks (wd_approve:/wd_reject:) stay functional.
@router.callback_query(F.data.startswith(CB_WD_APPROVE_PREFIX))
async def cb_withdraw_approve(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    await _decide(
        call,
        state,
        session,
        bot=bot,
        user_bot=user_bot,
        approve=True,
        prefix=CB_WD_APPROVE_PREFIX,
    )


@router.callback_query(F.data.startswith(CB_WD_REJECT_PREFIX))
async def cb_withdraw_reject(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    await _decide(
        call,
        state,
        session,
        bot=bot,
        user_bot=user_bot,
        approve=False,
        prefix=CB_WD_REJECT_PREFIX,
    )
