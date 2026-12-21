"""🎁 OTP Bonus Center (daily/weekly milestones and claims)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.emojis import button_text_matches, premium_emoji_html
from app.premium_emoji_data import BONUS_EMOJI_IDS
from app.services.bonus import claim_bonus, get_bonus_status
from app.services.settings_service import BotSettings
from app.user_bot.bonus_view import build_bonus_html, build_bonus_rich
from app.user_bot.constants import BTN_BONUS, CB_BONUS_CLAIM_PREFIX
from app.user_bot.keyboards.inline import bonus_keyboard
from app.user_bot.utils import answer_callback

router = Router(name="bonus")


async def _send_card(
    message: Message,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    status = await get_bonus_status(session, user.telegram_id, settings)
    try:
        await message.answer_rich(
            build_bonus_rich(status), reply_markup=bonus_keyboard(status)
        )
    except TelegramBadRequest:
        await message.answer(
            build_bonus_html(status),
            reply_markup=bonus_keyboard(status),
            parse_mode="HTML",
        )


@router.message(button_text_matches(BTN_BONUS))
async def menu_bonus(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    await _send_card(message, session, user, settings)


@router.callback_query(F.data.startswith(CB_BONUS_CLAIM_PREFIX))
async def cb_bonus_claim(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    bonus_type = (call.data or "")[len(CB_BONUS_CLAIM_PREFIX) :]
    title = "Daily" if bonus_type == "daily" else "Weekly"
    result = await claim_bonus(session, user.telegram_id, bonus_type, settings)
    if result.status == "ineligible":
        await answer_callback(
            call,
            f"❌ Not eligible yet! You have {result.otp_count}/"
            f"{result.target} OTPs. Complete {result.remaining} more OTPs "
            "to unlock this bonus.",
            show_alert=True,
        )
        return
    if result.status == "already_claimed":
        await answer_callback(
            call,
            f"✅ You have already claimed your {title} Bonus for this "
            "period. Come back after the next reset!",
            show_alert=True,
        )
        return
    if result.status == "disabled":
        await answer_callback(
            call, f"⚠️ {title} bonus is disabled.", show_alert=True
        )
        return
    if result.status != "claimed":
        await answer_callback(
            call, "⚠️ Could not claim this bonus.", show_alert=True
        )
        return

    await answer_callback(call, "🎉 Bonus claimed!")
    status = await get_bonus_status(session, user.telegram_id, settings)
    if call.message is not None:
        try:
            await call.message.edit_reply_markup(
                reply_markup=bonus_keyboard(status)
            )
        except TelegramBadRequest:
            pass

        gem = premium_emoji_html(BONUS_EMOJI_IDS["congrats"], "💎")
        trophy = premium_emoji_html(BONUS_EMOJI_IDS["reward"], "🏆")
        await call.message.answer(
            f"{gem} <b>{title} Bonus Claimed!</b>\n\n"
            f"{trophy} <b>Reward:</b> +৳{result.reward_bdt:.2f}\n"
            f"👛 <b>New Balance:</b> "
            f"<code>{result.new_balance:.2f}৳</code>",
            parse_mode="HTML",
        )
