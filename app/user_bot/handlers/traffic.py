"""📊 Live Traffic refresh callback."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.settings_service import BotSettings
from app.user_bot.constants import CB_REFRESH_TRAFFIC
from app.user_bot.keyboards.inline import traffic_keyboard
from app.user_bot.utils import answer_callback, safe_edit
from app.user_bot.views import build_traffic_text

router = Router(name="traffic")


@router.callback_query(F.data == CB_REFRESH_TRAFFIC)
async def cb_refresh_traffic(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings | None = None,
) -> None:
    await state.clear()
    await safe_edit(
        call, await build_traffic_text(session, settings), traffic_keyboard()
    )
    await answer_callback(call, "🔄 Updated!")
