"""📊 Live Traffic refresh callback (last 10 minutes, RichMessage)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.settings_service import BotSettings
from app.user_bot.constants import CB_REFRESH_TRAFFIC
from app.user_bot.traffic_dashboard import send_live_traffic
from app.user_bot.utils import answer_callback

router = Router(name="traffic")


@router.callback_query(F.data == CB_REFRESH_TRAFFIC)
async def cb_refresh_traffic(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    await state.clear()
    if call.message is not None:
        await send_live_traffic(call.message, session, settings)
    await answer_callback(call, "Updated!")
