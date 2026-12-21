"""🎁 OTP Bonus Center (daily/weekly milestones and claims)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.emojis import button_text_matches, premium_emoji_html
from app.premium_emoji_data import BONUS_BTN_EMOJI_ID
from app.services.bonus import get_bonus_status, claim_bonus
from app.services.settings_service import BotSettings
from app.user_bot.constants import (
    BTN_BONUS,
    CB_BONUS_CLAIM_PREFIX,
    CB_BONUS_REFRESH,
)
from app.user_bot.keyboards.inline import bonus_keyboard
from app.user_bot.utils import answer_callback, safe_edit

router = Router(name="bonus")


def _section(state, title: str, reset_line: str) -> list[str]:
    if state.claimed:
        badge = f"✅ Claimed {title}"
    elif state.otp_count >= state.target:
        badge = "🎁 Ready to Claim!"
    else:
        badge = "🔒 Ineligible"
    return [
        f"<b>{title} Bonus</b>",
        f"💵 <b>Reward:</b> ৳{state.reward_bdt:.2f}",
        f"📊 <b>Progress:</b> {state.otp_count} / {state.target} OTP",
        f"{state.progress_bar} {state.progress_pct}%",
        f"📌 <b>Status:</b> {badge}",
        f"<i>{reset_line}</i>",
        "",
    ]


def build_bonus_text(status) -> str:
    header = premium_emoji_html(BONUS_BTN_EMOJI_ID, "🎁")
    lines = [f"{header} <b>OTP BONUS CENTER</b>", "━━━━━━━━━━━━━━━━━━━━", ""]
    if not status.any_enabled:
        lines.append("<i>Bonuses are currently paused.</i>")
        return "\n".join(lines)
    if status.daily.enabled:
        lines.extend(
            _section(
                status.daily,
                "Daily",
                "Resets daily at 12:00 AM (BD Time)",
            )
        )
    if status.weekly.enabled:
        lines.extend(
            _section(
                status.weekly,
                "Weekly",
                "Resets every Monday at 12:00 AM (BD Time)",
            )
        )
    return "\n".join(lines).rstrip()


async def _send_card(
    message: Message,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    status = await get_bonus_status(session, user.telegram_id, settings)
    await message.answer(
        build_bonus_text(status),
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


@router.callback_query(F.data == CB_BONUS_REFRESH)
async def cb_bonus_refresh(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    status = await get_bonus_status(session, user.telegram_id, settings)
    await safe_edit(call, build_bonus_text(status), bonus_keyboard(status))
    await answer_callback(call, "Updated!")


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
    result = await claim_bonus(
        session, user.telegram_id, bonus_type, settings
    )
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
        await answer_callback(call, "⚠️ Could not claim this bonus.", show_alert=True)
        return

    await answer_callback(call, "🎉 Bonus claimed!")
    status = await get_bonus_status(session, user.telegram_id, settings)
    await safe_edit(call, build_bonus_text(status), bonus_keyboard(status))
    if call.message is not None:
        await call.message.answer(
            f"🎉 <b>{title} Bonus Claimed!</b>\n\n"
            f"💰 <b>Credited:</b> +৳{result.reward_bdt:.2f}\n"
            f"👛 <b>New Balance:</b> "
            f"<code>{result.new_balance:.2f}৳</code>",
            parse_mode="HTML",
        )
