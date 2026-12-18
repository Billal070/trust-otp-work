"""💸 Withdraw requests: pending list and atomic approve/reject actions."""

from __future__ import annotations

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
    CB_WD_APPROVE_PREFIX,
    CB_WD_REJECT_PREFIX,
)
from app.admin_bot.keyboards.inline import (
    withdraw_action_keyboard,
    withdraw_list_back_keyboard,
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


async def show_withdraws_message(
    message: Message, *, session: AsyncSession
) -> None:
    count, total = await withdraw_repo.get_pending_totals(session)
    if count == 0:
        await message.answer(
            build_no_pending_withdraws_text(),
            reply_markup=withdraw_list_back_keyboard(),
            parse_mode="HTML",
        )
        return

    requests = await withdraw_repo.get_pending_requests(session, limit=25)
    await message.answer(
        build_pending_withdraws_header(len(requests), total),
        reply_markup=withdraw_list_back_keyboard(),
        parse_mode="HTML",
    )
    for request in requests:
        user = await session.get(User, request.user_id)
        await message.answer(
            build_withdraw_admin_card(request, user),
            reply_markup=withdraw_action_keyboard(request.id),
            parse_mode="HTML",
        )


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
