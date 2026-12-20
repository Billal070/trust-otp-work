"""🏆 Weekly Top-5 leaderboard refresh callback."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.user_bot.constants import CB_REFRESH_LEADERBOARD
from app.user_bot.leaderboard import send_weekly_leaderboard
from app.user_bot.utils import answer_callback

router = Router(name="leaderboard")


@router.callback_query(F.data == CB_REFRESH_LEADERBOARD)
async def cb_refresh_leaderboard(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    if call.message is not None:
        await send_weekly_leaderboard(call.message, session)
    await answer_callback(call, "🔄 Updated!")
