"""👥 Users: search, balance adjustments, ban toggle and forced release."""

from __future__ import annotations

from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.actions import notify_user_safe
from app.admin_bot.constants import (
    CB_USERS_SEARCH,
    CB_USER_ADD_PREFIX,
    CB_USER_BAN_PREFIX,
    CB_USER_CUT_PREFIX,
    CB_USER_RELEASE_PREFIX,
    CB_USER_VIEW_PREFIX,
)
from app.admin_bot.keyboards.inline import (
    balance_input_keyboard,
    user_card_keyboard,
    user_search_keyboard,
)
from app.admin_bot.states import AdminUserStates
from app.admin_bot.views import (
    USER_SEARCH_PROMPT_TEXT,
    build_balance_adjusted_notification,
    build_user_ban_notification,
    build_user_card,
    build_user_not_found_text,
    build_user_release_notification,
)
from app.db.models import User
from app.db.repositories import number_repo, user_repo
from app.user_bot.utils import answer_callback, display_user, safe_edit
from app.utils import format_bdt, parse_bdt_amount

router = Router(name="admin_users")

MAX_BALANCE_ADJUSTMENT = Decimal("100000000")


async def _load_user(session: AsyncSession, telegram_id: int) -> User | None:
    stmt = (
        select(User)
        .where(User.telegram_id == telegram_id)
        .execution_options(populate_existing=True)
    )
    return await session.scalar(stmt)


def _parse_id(data: str | None, prefix: str) -> int | None:
    raw = (data or "")[len(prefix) :]
    if not raw.isdigit():
        return None
    try:
        return int(raw)
    except ValueError:  # pragma: no cover - isdigit already guarantees digits
        return None


async def _answer_card(
    message: Message, session: AsyncSession, user: User
) -> None:
    locked = await number_repo.get_locked_number(session, user.telegram_id)
    await message.answer(
        build_user_card(user, locked),
        reply_markup=user_card_keyboard(
            user.telegram_id,
            is_banned=user.is_banned,
            has_locked=locked is not None,
        ),
        parse_mode="HTML",
    )


async def _edit_card(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    locked = await number_repo.get_locked_number(session, user.telegram_id)
    await safe_edit(
        call,
        build_user_card(user, locked),
        user_card_keyboard(
            user.telegram_id,
            is_banned=user.is_banned,
            has_locked=locked is not None,
        ),
    )


async def begin_user_search_message(
    message: Message, state: FSMContext
) -> None:
    await state.clear()
    await state.set_state(AdminUserStates.waiting_search)
    await message.answer(
        USER_SEARCH_PROMPT_TEXT,
        reply_markup=user_search_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_USERS_SEARCH)
async def cb_users_search(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminUserStates.waiting_search)
    await safe_edit(call, USER_SEARCH_PROMPT_TEXT, user_search_keyboard())
    await answer_callback(call)


@router.message(AdminUserStates.waiting_search, ~F.text.startswith("/"))
async def user_search_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    query = (message.text or "").strip()
    if not query:
        await message.answer(
            USER_SEARCH_PROMPT_TEXT,
            reply_markup=user_search_keyboard(),
            parse_mode="HTML",
        )
        return

    user = await user_repo.find_user(session, query)
    if user is None:
        await message.answer(
            build_user_not_found_text(query),
            reply_markup=user_search_keyboard(),
            parse_mode="HTML",
        )
        return

    await state.clear()
    await _answer_card(message, session, user)


@router.callback_query(F.data.startswith(CB_USER_VIEW_PREFIX))
async def cb_user_view(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    telegram_id = _parse_id(call.data, CB_USER_VIEW_PREFIX)
    if telegram_id is None:
        await answer_callback(call, "⚠️ Invalid user ID.", show_alert=True)
        return
    user = await _load_user(session, telegram_id)
    if user is None:
        await answer_callback(call, "⚠️ User not found.", show_alert=True)
        return
    await _edit_card(call, session, user)
    await answer_callback(call, "🔄 Updated!")


@router.callback_query(F.data.startswith(CB_USER_ADD_PREFIX))
async def cb_user_add_balance(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    telegram_id = _parse_id(call.data, CB_USER_ADD_PREFIX)
    if telegram_id is None:
        await answer_callback(call, "⚠️ Invalid user ID.", show_alert=True)
        return
    user = await _load_user(session, telegram_id)
    if user is None:
        await answer_callback(call, "⚠️ User not found.", show_alert=True)
        return

    await state.clear()
    await state.set_state(AdminUserStates.adding_balance)
    await state.update_data(target_user_id=telegram_id)
    prompt = (
        "➕ <b>Add Balance</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>User:</b> {display_user(user.telegram_id, user.username, user.full_name)}\n"
        f"💰 <b>Current Balance:</b> <code>{format_bdt(user.balance_bdt)} BDT</code>\n\n"
        "✍️ Send the amount in BDT to add (e.g. <code>100</code> or <code>50.50</code>)."
    )
    await safe_edit(
        call,
        prompt,
        balance_input_keyboard(f"{CB_USER_VIEW_PREFIX}{telegram_id}"),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_USER_CUT_PREFIX))
async def cb_user_cut_balance(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    telegram_id = _parse_id(call.data, CB_USER_CUT_PREFIX)
    if telegram_id is None:
        await answer_callback(call, "⚠️ Invalid user ID.", show_alert=True)
        return
    user = await _load_user(session, telegram_id)
    if user is None:
        await answer_callback(call, "⚠️ User not found.", show_alert=True)
        return

    await state.clear()
    await state.set_state(AdminUserStates.cutting_balance)
    await state.update_data(target_user_id=telegram_id)
    prompt = (
        "➖ <b>Cut Balance</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>User:</b> {display_user(user.telegram_id, user.username, user.full_name)}\n"
        f"💰 <b>Current Balance:</b> <code>{format_bdt(user.balance_bdt)} BDT</code>\n\n"
        "✍️ Send the amount in BDT to deduct (e.g. <code>100</code>).\n"
        "<i>The balance can never go below 0.00 BDT; larger deductions are "
        "clamped.</i>"
    )
    await safe_edit(
        call,
        prompt,
        balance_input_keyboard(f"{CB_USER_VIEW_PREFIX}{telegram_id}"),
    )
    await answer_callback(call)


async def _adjust_balance_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    *,
    bot: Bot,
    user_bot: Bot | None,
    added: bool,
) -> None:
    data = await state.get_data()
    target_user_id = data.get("target_user_id")
    if target_user_id is None:
        await state.clear()
        await message.answer(
            "⚠️ <b>Balance session expired.</b> Please search for the user again.",
            reply_markup=user_search_keyboard(),
            parse_mode="HTML",
        )
        return
    telegram_id = int(target_user_id)
    back_callback = f"{CB_USER_VIEW_PREFIX}{telegram_id}"
    prompt_keyboard = balance_input_keyboard(back_callback)

    amount = parse_bdt_amount(message.text) if message.text else None
    if amount is None or amount >= MAX_BALANCE_ADJUSTMENT:
        await message.answer(
            "❌ <b>Invalid amount.</b> Send a positive number with up to 2 "
            "decimal places (e.g. <code>100</code> or <code>50.50</code>).",
            reply_markup=prompt_keyboard,
            parse_mode="HTML",
        )
        return

    delta = amount if added else -amount
    user, actual_delta = await user_repo.adjust_balance(
        session, telegram_id, delta=delta
    )
    if user is None:
        await state.clear()
        await message.answer(
            "⚠️ <b>User not found.</b>",
            reply_markup=user_search_keyboard(),
            parse_mode="HTML",
        )
        return

    await state.clear()
    applied = abs(actual_delta)
    sender = user_bot if user_bot is not None else bot
    notified, notify_error = await notify_user_safe(
        sender,
        telegram_id,
        build_balance_adjusted_notification(
            added=added, amount=applied, new_balance=user.balance_bdt
        ),
    )

    if added:
        header = (
            f"✅ <b>Added {format_bdt(applied)} BDT</b> to "
            f"<code>{telegram_id}</code>.\n"
        )
    else:
        header = (
            f"✅ <b>Deducted {format_bdt(applied)} BDT</b> from "
            f"<code>{telegram_id}</code>.\n"
        )
        if applied < amount:
            header += "<i>Balance clamped at 0.00 BDT.</i>\n"
    if not notified:
        if notify_error == "blocked":
            header += "⚠️ <i>User could not be notified (bot blocked).</i>\n"
        else:
            header += "⚠️ <i>User notification failed.</i>\n"

    locked = await number_repo.get_locked_number(session, telegram_id)
    await message.answer(
        header + "\n" + build_user_card(user, locked),
        reply_markup=user_card_keyboard(
            telegram_id,
            is_banned=user.is_banned,
            has_locked=locked is not None,
        ),
        parse_mode="HTML",
    )


@router.message(AdminUserStates.adding_balance, ~F.text.startswith("/"))
async def add_balance_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    await _adjust_balance_input(
        message, state, session, bot=bot, user_bot=user_bot, added=True
    )


@router.message(AdminUserStates.cutting_balance, ~F.text.startswith("/"))
async def cut_balance_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    await _adjust_balance_input(
        message, state, session, bot=bot, user_bot=user_bot, added=False
    )


@router.callback_query(F.data.startswith(CB_USER_BAN_PREFIX))
async def cb_user_ban(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    telegram_id = _parse_id(call.data, CB_USER_BAN_PREFIX)
    await state.clear()
    if telegram_id is None:
        await answer_callback(call, "⚠️ Invalid user ID.", show_alert=True)
        return
    user = await user_repo.set_banned(session, telegram_id, banned=None)
    if user is None:
        await answer_callback(call, "⚠️ User not found.", show_alert=True)
        return

    sender = user_bot if user_bot is not None else bot
    notified, _ = await notify_user_safe(
        sender,
        telegram_id,
        build_user_ban_notification(banned=user.is_banned),
    )
    await _edit_card(call, session, user)
    if user.is_banned:
        text = "🚫 User banned."
    else:
        text = "✅ User unbanned."
    if not notified:
        text += " (User could not be notified.)"
    await answer_callback(call, text)


@router.callback_query(F.data.startswith(CB_USER_RELEASE_PREFIX))
async def cb_user_release(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    telegram_id = _parse_id(call.data, CB_USER_RELEASE_PREFIX)
    await state.clear()
    if telegram_id is None:
        await answer_callback(call, "⚠️ Invalid user ID.", show_alert=True)
        return
    user = await _load_user(session, telegram_id)
    if user is None:
        await answer_callback(call, "⚠️ User not found.", show_alert=True)
        return

    released = await number_repo.release_user_numbers(session, telegram_id)
    if released > 0:
        sender = user_bot if user_bot is not None else bot
        notified, _ = await notify_user_safe(
            sender,
            telegram_id,
            build_user_release_notification(released_count=released),
        )
        user = await _load_user(session, telegram_id) or user
        await _edit_card(call, session, user)
        text = f"🔓 Released {released} number(s)."
        if not notified:
            text += " (User could not be notified.)"
        await answer_callback(call, text)
        return

    user = await _load_user(session, telegram_id) or user
    await _edit_card(call, session, user)
    await answer_callback(
        call, "ℹ️ This user has no locked numbers.", show_alert=True
    )
