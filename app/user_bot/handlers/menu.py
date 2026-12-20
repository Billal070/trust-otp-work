"""Commands, persistent-menu buttons and shared navigation callbacks."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.db.repositories import support_repo, user_repo
from app.services.force_join import check_user_force_join
from app.services.settings_service import BotSettings
from app.user_bot.force_join import send_force_join_gate
from app.user_bot.constants import (
    BTN_BALANCE,
    BTN_GET_NUMBER,
    BTN_LEADERBOARD,
    BTN_LIVE_TRAFFIC,
    BTN_SUPPORT,
    CB_HOME,
    CB_NAV_BALANCE,
    CB_SERVICES,
)
from app.user_bot.keyboards.inline import (
    home_keyboard,
    services_keyboard,
    support_prompt_keyboard,
)
from app.user_bot.keyboards.reply import main_menu_keyboard
from app.user_bot.leaderboard import send_weekly_leaderboard
from app.user_bot.states import SupportStates
from app.user_bot.traffic_dashboard import send_live_traffic
from app.user_bot.wallet import send_wallet_dashboard
from app.emojis import plain_button_text
from app.user_bot.utils import answer_callback, safe_edit, telegram_full_name
from app.utils import esc
from app.user_bot.views import (
    HOME_TEXT,
    SUPPORT_PROMPT_TEXT,
    build_services_text,
    build_welcome_text,
)

router = Router(name="menu")


# ─────────────────────────────────────────────────────────────────────────────
# Commands
# ─────────────────────────────────────────────────────────────────────────────
@router.message(CommandStart())
async def cmd_start(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
    is_new_user: bool = False,
    command: CommandObject | None = None,
    bot: Bot | None = None,
) -> None:
    await state.clear()
    if message.from_user is not None:
        refreshed = await user_repo.update_profile(
            session,
            telegram_id=user.telegram_id,
            username=message.from_user.username,
            full_name=telegram_full_name(message.from_user),
        )
        if refreshed is not None:
            user = refreshed

    # Referral deep link: /start ref_<referrer_id>. Only brand-new users can
    # ever be linked; existing users, self-referrals and bad IDs are ignored.
    args = (command.args if command is not None else None) or ""
    if is_new_user and args.startswith("ref_"):
        raw_id = args[len("ref_") :].strip()
        if raw_id.isdigit():
            referrer_id = int(raw_id)
            if referrer_id != user.telegram_id:
                referrer = await session.get(User, referrer_id)
                if referrer is not None and await user_repo.link_referrer(
                    session,
                    user_id=user.telegram_id,
                    referrer_id=referrer_id,
                ):
                    referrer_name = (
                        referrer.full_name
                        or referrer.username
                        or "User"
                    )
                    await message.answer(
                        "⭐ You were referred by "
                        f"<b>{esc(referrer_name)}</b>!",
                        parse_mode="HTML",
                    )

    # Gate after referral linking so a referral is never lost. The middleware
    # exempts /start for exactly this reason.
    if bot is not None:
        fj_status = await check_user_force_join(
            bot, session, user.telegram_id, bypass_cache=True
        )
        if not fj_status.all_joined:
            await send_force_join_gate(message, fj_status)
            return

    # Message 1 carries the persistent reply keyboard; Telegram allows only
    # one reply_markup per message, so the inline quick-start menu follows.
    await message.answer(
        build_welcome_text(user, settings),
        reply_markup=main_menu_keyboard(),
        parse_mode="HTML",
    )
    await message.answer(
        "👇 <b>Quick start</b>\nTap the button below to choose a service.",
        reply_markup=home_keyboard(),
        parse_mode="HTML",
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "✅ <b>Action cancelled.</b>\n\nUse the menu below to continue.",
        reply_markup=main_menu_keyboard(),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Persistent reply-keyboard buttons
# ─────────────────────────────────────────────────────────────────────────────
@router.message(F.text == plain_button_text(BTN_GET_NUMBER))
async def menu_get_number(
    message: Message,
    state: FSMContext,
    settings: BotSettings,
) -> None:
    await state.clear()
    await message.answer(
        build_services_text(settings),
        reply_markup=services_keyboard(settings.enabled_services),
        parse_mode="HTML",
    )


@router.message(F.text == plain_button_text(BTN_LIVE_TRAFFIC))
async def menu_live_traffic(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings | None = None,
) -> None:
    await state.clear()
    await send_live_traffic(message, session, settings)


@router.message(F.text == plain_button_text(BTN_BALANCE))
async def menu_balance(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    await send_wallet_dashboard(message, session, user, settings)


@router.message(F.text == plain_button_text(BTN_LEADERBOARD))
async def menu_leaderboard(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
) -> None:
    await state.clear()
    await send_weekly_leaderboard(message, session)


@router.message(F.text == plain_button_text(BTN_SUPPORT))
async def menu_support(
    message: Message,
    state: FSMContext,
    session: AsyncSession | None = None,
) -> None:
    await state.clear()
    if session is not None:
        pending = await support_repo.get_pending_ticket_for_user(
            session, message.from_user.id if message.from_user else 0
        )
        if pending is not None:
            await message.answer(
                "⏳ You already have an active support request "
                f"(#{pending.id}) waiting for an admin reply. Please wait "
                "until an admin replies or resolves it before sending a new "
                "message.",
                parse_mode="HTML",
            )
            return
    await state.set_state(SupportStates.waiting_message)
    await message.answer(
        SUPPORT_PROMPT_TEXT,
        reply_markup=support_prompt_keyboard(),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Shared inline navigation (also clears any active FSM flow)
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_HOME)
async def cb_home(
    call: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await safe_edit(call, HOME_TEXT, home_keyboard())
    await answer_callback(call)


@router.callback_query(F.data == CB_SERVICES)
async def cb_services_list(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
) -> None:
    await state.clear()
    await safe_edit(
        call,
        build_services_text(settings),
        services_keyboard(settings.enabled_services),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_NAV_BALANCE)
async def cb_nav_balance(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    if call.message is not None:
        await send_wallet_dashboard(call.message, session, user, settings)
    await answer_callback(call)
