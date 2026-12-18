"""🏆 Leaderboard refresh callback."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.user_bot.constants import CB_REFRESH_LEADERBOARD
from app.user_bot.keyboards.inline import leaderboard_keyboard
from app.user_bot.utils import answer_callback, safe_edit
from app.user_bot.views import build_leaderboard_text

router = Router(name="leaderboard")


@router.callback_query(F.data == CB_REFRESH_LEADERBOARD)
async def cb_refresh_leaderboard(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await safe_edit(
        call,
        await build_leaderboard_text(session, call.from_user.id),
        leaderboard_keyboard(),
    )
    await answer_callback(call, "🔄 Updated!")
