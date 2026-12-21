"""📊 Live Traffic refresh callback (in-place RichMessage edit)."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.settings_service import BotSettings
from app.user_bot.constants import CB_REFRESH_TRAFFIC
from app.user_bot.traffic_dashboard import edit_live_traffic
from app.user_bot.utils import answer_callback

router = Router(name="traffic")


@router.callback_query(F.data == CB_REFRESH_TRAFFIC)
async def cb_refresh_traffic(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
    bot: Bot,
) -> None:
    await state.clear()
    if call.message is None:
        await answer_callback(call, "⚠️ This message is no longer available.")
        return
    result = await edit_live_traffic(
        bot,
        session,
        settings,
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
    )
    if result.error:
        await answer_callback(call, "⚠️ Could not refresh this message.")
    elif result.updated:
        await answer_callback(call, "Refreshed")
    else:
        await answer_callback(call, "Already up to date")
