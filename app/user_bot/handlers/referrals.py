"""⭐ Referral dashboard (invite link, live stats and rules)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.services.otp_formatting import get_user_bot_username
from app.services.referrals import (
    REFERRAL_VERIFY_BONUS_BDT,
    REFERRAL_VERIFY_OTP_COUNT,
    REFERRAL_WITHDRAW_COMMISSION_RATE,
    build_invite_link,
    get_referral_dashboard,
)
from app.user_bot.constants import CB_REFER
from app.user_bot.keyboards.inline import referral_keyboard
from app.user_bot.utils import answer_callback, safe_edit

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
    link_line = (
        f"<code>{invite_link}</code>"
        if invite_link
        else "<i>Invite link unavailable right now.</i>"
    )
    text = (
        "👥 <b>Referral Dashboard</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🔗 <b>Your invite link:</b>\n{link_line}\n\n"
        f"👥 <b>Total Referred Users:</b> {stats.total_referred}\n"
        f"✅ <b>Verified Referrals "
        f"({REFERRAL_VERIFY_OTP_COUNT}+ OTPs):</b> "
        f"{stats.verified_referrals}\n"
        f"💎 <b>Total Referral Earnings:</b> "
        f"{stats.total_earnings_bdt:.2f}৳\n\n"
        "📌 <b>How it works</b>\n"
        f"• Friend receives {REFERRAL_VERIFY_OTP_COUNT} OTPs → Verified "
        f"&amp; you get <b>+{REFERRAL_VERIFY_BONUS_BDT:.2f}৳</b> "
        "automatically.\n"
        "• Every time your referred friend's withdrawal is approved → "
        f"you earn <b>{REFERRAL_WITHDRAW_COMMISSION_RATE:.0%}</b> "
        "lifetime commission."
    )
    await safe_edit(call, text, referral_keyboard(invite_link))
    await answer_callback(call)
