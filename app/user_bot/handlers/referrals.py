"""⭐ Referral dashboard (invite link, live stats and rules)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.services.otp_formatting import get_user_bot_username
from app.services.referrals import build_invite_link, get_referral_dashboard
from app.user_bot.constants import CB_REFER
from app.user_bot.keyboards.inline import referral_keyboard
from app.user_bot.referrals_dashboard import (
    build_referral_dashboard_html,
    build_referral_dashboard_rich,
)
from app.user_bot.utils import answer_callback

router = Router(name="referrals")


@router.callback_query(F.data == CB_REFER)
async def cb_refer(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
) -> None:
    await state.clear()
    stats = await get_referral_dashboard(session, user.telegram_id)
    invite_link = build_invite_link(
        get_user_bot_username(), user.telegram_id
    )
    if call.message is not None:
        try:
            await call.message.answer_rich(
                build_referral_dashboard_rich(stats, invite_link),
                reply_markup=referral_keyboard(invite_link),
            )
        except TelegramBadRequest:
            await call.message.answer(
                build_referral_dashboard_html(stats, invite_link),
                reply_markup=referral_keyboard(invite_link),
                parse_mode="HTML",
            )
    await answer_callback(call)
