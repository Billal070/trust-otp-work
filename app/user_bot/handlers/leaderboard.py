"""🏆 Weekly Top-5 leaderboard refresh callback (in-place edit)."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.user_bot.constants import (
    CB_LEADERBOARD_DAILY,
    CB_LEADERBOARD_WEEKLY,
    CB_REFRESH_LEADERBOARD,
)
from app.user_bot.leaderboard import edit_weekly_leaderboard
from app.user_bot.utils import answer_callback

router = Router(name="leaderboard")


@router.callback_query(F.data.in_({CB_LEADERBOARD_DAILY, CB_LEADERBOARD_WEEKLY}))
async def cb_switch_leaderboard(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    await state.clear()
    if call.message is None:
        await answer_callback(call, "⚠️ This message is no longer available.")
        return
    period = "daily" if call.data == CB_LEADERBOARD_DAILY else "weekly"
    result = await edit_weekly_leaderboard(
        bot,
        session,
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        period=period,
    )
    if result.error:
        await answer_callback(call, "⚠️ Could not update this message.")
    elif result.updated:
        await answer_callback(call, f"Switched to {period.title()}")
    else:
        await answer_callback(call, "Already up to date")


@router.callback_query(F.data == CB_REFRESH_LEADERBOARD)
async def cb_refresh_leaderboard(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    await state.clear()
    if call.message is None:
        await answer_callback(call, "⚠️ This message is no longer available.")
        return
    result = await edit_weekly_leaderboard(
        bot,
        session,
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
    )
    if result.error:
        await answer_callback(call, "⚠️ Could not refresh this message.")
    elif result.updated:
        await answer_callback(call, "Refreshed")
    else:
        await answer_callback(call, "Already up to date")
