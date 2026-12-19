"""💸 Withdraw requests: pending list and atomic approve/reject actions."""

from __future__ import annotations

from math import ceil

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.actions import (
    already_processed_alert,
    apply_withdraw_decision,
    decision_result_alert,
)
from app.admin_bot.constants import (
    CB_WD_APPROVE_PREFIX,
    CB_WD_REJECT_PREFIX,
    CB_WITHDRAW_LIST,
    CB_WITHDRAW_PAGE_PREFIX,
)
from app.admin_bot.keyboards.inline import (
    WITHDRAWS_PER_PAGE,
    withdraw_list_back_keyboard,
    withdraw_page_keyboard,
)
from app.admin_bot.views import (
    build_no_pending_withdraws_text,
    build_pending_withdraws_header,
    build_withdraw_admin_card,
)
from app.db.models import User
from app.db.repositories import withdraw_repo
from app.db.repositories.withdraw_repo import (
    OUTCOME_ALREADY_PROCESSED,
    OUTCOME_APPROVED,
    OUTCOME_NOT_FOUND,
    OUTCOME_REJECTED,
)
from app.user_bot.utils import answer_callback, safe_edit

router = Router(name="admin_withdraws")


async def _render_withdraws_page(
    session: AsyncSession, page: int = 0
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Return ``(text, keyboard)`` for one withdraw page, or None if empty."""
    count, total = await withdraw_repo.get_pending_totals(session)
    if count == 0:
        return None
    total_pages = max(1, ceil(count / WITHDRAWS_PER_PAGE))
    page = min(max(page, 0), total_pages - 1)
    requests = await withdraw_repo.get_pending_requests(session, limit=count)
    window = requests[
        page * WITHDRAWS_PER_PAGE : (page + 1) * WITHDRAWS_PER_PAGE
    ]
    cards: list[str] = []
    for request in window:
        user = await session.get(User, request.user_id)
        cards.append(build_withdraw_admin_card(request, user))
    text = build_pending_withdraws_header(
        count, total, page=page, total_pages=total_pages
    )
    if cards:
        text += "\n\n" + "\n\n".join(cards)
    return text, withdraw_page_keyboard(page, total_pages, window)


async def show_withdraws_message(
    message: Message, *, session: AsyncSession, page: int = 0
) -> None:
    rendered = await _render_withdraws_page(session, page)
    if rendered is None:
        await message.answer(
            build_no_pending_withdraws_text(),
            reply_markup=withdraw_list_back_keyboard(),
            parse_mode="HTML",
        )
        return
    text, keyboard = rendered
    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


@router.callback_query(F.data == CB_WITHDRAW_LIST)
async def cb_withdraw_refresh(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    rendered = await _render_withdraws_page(session, 0)
    if rendered is None:
        await safe_edit(
            call, build_no_pending_withdraws_text(), withdraw_list_back_keyboard()
        )
    else:
        text, keyboard = rendered
        await safe_edit(call, text, keyboard)
    await answer_callback(call, "🔄 Updated!")


@router.callback_query(F.data.startswith(CB_WITHDRAW_PAGE_PREFIX))
async def cb_withdraw_page(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    raw = (call.data or "")[len(CB_WITHDRAW_PAGE_PREFIX) :]
    page = int(raw) if raw.isdigit() else 0
    rendered = await _render_withdraws_page(session, page)
    if rendered is None:
        await safe_edit(
            call, build_no_pending_withdraws_text(), withdraw_list_back_keyboard()
        )
    else:
        text, keyboard = rendered
        await safe_edit(call, text, keyboard)
    await answer_callback(call)


def _parse_request_id(data: str | None, prefix: str) -> int | None:
    raw = (data or "")[len(prefix) :]
    if not raw.isdigit():
        return None
    try:
        return int(raw)
    except ValueError:  # pragma: no cover - isdigit already guarantees digits
        return None


async def _handle_decision(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    *,
    bot: Bot,
    user_bot: Bot | None,
    approve: bool,
) -> None:
    prefix = CB_WD_APPROVE_PREFIX if approve else CB_WD_REJECT_PREFIX
    request_id = _parse_request_id(call.data, prefix)
    await state.clear()
    if request_id is None:
        await answer_callback(call, "⚠️ Invalid withdraw request ID.", show_alert=True)
        return

    notify_bot = user_bot if user_bot is not None else bot
    result = await apply_withdraw_decision(
        session,
        request_id=request_id,
        approve=approve,
        notify_bot=notify_bot,
    )

    if result.outcome == OUTCOME_NOT_FOUND:
        await answer_callback(
            call, "⚠️ Withdraw request not found.", show_alert=True
        )
        return

    if result.outcome == OUTCOME_ALREADY_PROCESSED:
        if result.admin_text:
            await safe_edit(call, result.admin_text, None)
        await answer_callback(
            call,
            already_processed_alert(result.already_status),
            show_alert=True,
        )
        return

    if result.outcome in {OUTCOME_APPROVED, OUTCOME_REJECTED}:
        if result.admin_text:
            await safe_edit(call, result.admin_text, None)
        await answer_callback(
            call,
            decision_result_alert(result, approve=approve),
            show_alert=not result.user_notified,
        )
        return

    # Defensive fallback for an unexpected repository outcome.
    await answer_callback(call, "⚠️ Could not process this request.", show_alert=True)


@router.callback_query(F.data.startswith(CB_WD_APPROVE_PREFIX))
async def cb_withdraw_approve(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    await _handle_decision(
        call, state, session, bot=bot, user_bot=user_bot, approve=True
    )


@router.callback_query(F.data.startswith(CB_WD_REJECT_PREFIX))
async def cb_withdraw_reject(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    await _handle_decision(
        call, state, session, bot=bot, user_bot=user_bot, approve=False
    )
