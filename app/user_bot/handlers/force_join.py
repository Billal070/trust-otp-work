"""Force Join verify callback."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.services.force_join import (
    check_user_force_join,
    invalidate_force_join_cache,
)
from app.services.settings_service import BotSettings
from app.user_bot.constants import CB_FJ_VERIFY
from app.user_bot.force_join import send_force_join_gate
from app.user_bot.keyboards.inline import home_keyboard
from app.user_bot.keyboards.reply import main_menu_keyboard
from app.user_bot.utils import answer_callback
from app.user_bot.views import build_welcome_text

router = Router(name="force_join")


async def _remove_gate(call: CallbackQuery) -> None:
    message = call.message
    delete = getattr(message, "delete", None)
    if delete is not None:
        try:
            await delete()
        except Exception:  # noqa: BLE001 - old message may already be gone
            pass


@router.callback_query(F.data == CB_FJ_VERIFY)
async def cb_verify_force_join(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
    bot: Bot,
) -> None:
    await state.clear()
    status = await check_user_force_join(
        bot, session, user.telegram_id, bypass_cache=True
    )
    if not status.all_joined:
        missing = ", ".join(status.missing_titles) or "the required channels"
        # Plain text only: callback alerts must never contain tg-emoji tags.
        await answer_callback(
            call,
            f"⚠️ You still need to join: {missing}",
            show_alert=True,
        )
        if call.message is not None:
            await _remove_gate(call)
            await send_force_join_gate(call.message, status)
        return

    invalidate_force_join_cache(user.telegram_id)
    await answer_callback(call, "✅ Verified! Welcome!")
    if call.message is not None:
        await _remove_gate(call)
        await call.message.answer(
            build_welcome_text(user, settings),
            reply_markup=main_menu_keyboard(),
            parse_mode="HTML",
        )
        await call.message.answer(
            "👇 <b>Quick start</b>",
            reply_markup=home_keyboard(),
            parse_mode="HTML",
        )
