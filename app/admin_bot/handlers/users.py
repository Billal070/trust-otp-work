"""👥 Users: search, balance adjustments, ban toggle and forced release."""

from __future__ import annotations

import asyncio
import tempfile
import time
from decimal import Decimal
from math import ceil
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.actions import notify_user_safe
from app.emojis import bypass_premium_emojis
from app.services.settings_service import BotSettings
from app.services.users_export import write_users_export
from app.admin_bot.constants import (
    CB_USERS_DIR,
    CB_USERS_EXPORT,
    CB_USERS_MESSAGE_PREFIX,
    CB_USERS_OPEN_PREFIX,
    CB_USERS_PAGE_NOOP,
    CB_USERS_PAGE_PREFIX,
    CB_USERS_SEARCH,
    CB_USERS_WITHDRAW_HISTORY_PREFIX,
    CB_USER_ADD_PREFIX,
    CB_USER_BAN_PREFIX,
    CB_USER_CUT_PREFIX,
    CB_USER_RELEASE_PREFIX,
    CB_USER_VIEW_PREFIX,
)
from app.admin_bot.keyboards.inline import (
    balance_input_keyboard,
    fsm_cancel_keyboard,
    search_results_keyboard,
    user_card_keyboard,
    user_search_keyboard,
    user_withdraw_history_keyboard,
    users_directory_keyboard,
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
from app.db.models import BonusClaim, OTPLog, User, WithdrawRequest
from app.db.repositories import (
    number_repo,
    user_repo,
    wallet_repo,
    withdraw_repo,
)

from app.user_bot.utils import answer_callback, display_user, safe_edit
from app.utils import esc, format_bdt, parse_bdt_amount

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


USERS_PER_PAGE = 10


def _directory_text(total: int, active: int, banned: int, page: int, pages: int) -> str:
    return (
        "👥 <b>Users Directory</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 Total: <b>{total}</b> · 🟢 Active: <b>{active}</b> · "
        f"🔒 Banned: <b>{banned}</b>\n"
        f"📄 Page: <b>{page}/{pages}</b>\n\n"
        "Tap a user to open their detailed card."
    )


async def show_users_directory_message(
    message: Message, *, session: AsyncSession, page: int = 1
) -> None:
    total, active, banned = await user_repo.get_users_overview(session)
    pages = max(1, ceil(total / USERS_PER_PAGE))
    page = min(max(1, page), pages)
    users = await user_repo.list_users_page(
        session, offset=(page - 1) * USERS_PER_PAGE, limit=USERS_PER_PAGE
    )
    await message.answer(
        _directory_text(total, active, banned, page, pages),
        reply_markup=users_directory_keyboard(
            users, page=page, total_pages=pages
        ),
        parse_mode="HTML",
    )


async def _edit_directory(
    call: CallbackQuery, session: AsyncSession, page: int
) -> None:
    total, active, banned = await user_repo.get_users_overview(session)
    pages = max(1, ceil(total / USERS_PER_PAGE))
    page = min(max(1, page), pages)
    users = await user_repo.list_users_page(
        session, offset=(page - 1) * USERS_PER_PAGE, limit=USERS_PER_PAGE
    )
    await safe_edit(
        call,
        _directory_text(total, active, banned, page, pages),
        users_directory_keyboard(users, page=page, total_pages=pages),
    )


@router.callback_query(F.data == CB_USERS_DIR)
async def cb_users_directory(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await _edit_directory(call, session, 1)
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_USERS_PAGE_PREFIX))
async def cb_users_page(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    raw = (call.data or "")[len(CB_USERS_PAGE_PREFIX) :]
    await _edit_directory(call, session, int(raw) if raw.isdigit() else 1)
    await answer_callback(call)


@router.callback_query(F.data == CB_USERS_PAGE_NOOP)
async def cb_users_page_noop(call: CallbackQuery) -> None:
    await answer_callback(call, "Current page")


_EXPORT_LOCK = asyncio.Lock()
_EXPORT_LAST: dict[int, float] = {}
EXPORT_COOLDOWN_SECONDS = 60


@router.callback_query(F.data == CB_USERS_EXPORT)
async def cb_users_export(
    call: CallbackQuery,
    session: AsyncSession,
    bot: Bot,
) -> None:
    if call.message is None or call.message.chat.type != "private":
        await answer_callback(
            call,
            "⚠️ Export is only allowed in a private admin chat.",
            show_alert=True,
        )
        return
    admin_id = call.from_user.id
    now = time.monotonic()
    last = _EXPORT_LAST.get(admin_id, 0.0)
    if now - last < EXPORT_COOLDOWN_SECONDS:
        remaining = int(EXPORT_COOLDOWN_SECONDS - (now - last)) + 1
        await answer_callback(
            call, f"⏳ Wait {remaining}s before exporting again."
        )
        return
    if _EXPORT_LOCK.locked():
        await answer_callback(call, "⏳ Export already running.")
        return

    async with _EXPORT_LOCK:
        temp = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".txt", delete=False
        )
        temp.close()
        path = Path(temp.name)
        try:
            written, truncated = await write_users_export(session, path)
            stamp = time.strftime("%Y%m%d_%H%M", time.gmtime())
            caption = (
                f"Total Users: {written} | Generated: {stamp} BD"
            )
            if truncated:
                caption += "\n⚠️ Export truncated at upload-size guard."
            with bypass_premium_emojis():
                await bot.send_document(
                    chat_id=admin_id,
                    document=FSInputFile(
                        path, filename=f"users_export_{stamp}_BD.txt"
                    ),
                    caption=caption,
                )
            _EXPORT_LAST[admin_id] = time.monotonic()
        finally:
            await asyncio.to_thread(path.unlink, missing_ok=True)
    await answer_callback(call, "✅ Export sent.")


async def _user_detail_text(session: AsyncSession, user: User) -> str:
    from app.bd_time import format_bd_datetime
    from app.services.bonus import daily_window, weekly_window
    from app.utils import esc

    locked = await number_repo.get_locked_numbers(session, user.telegram_id)
    base = build_user_card(user, locked)
    total_withdrawn = await user_repo.get_total_withdrawn(
        session, user.telegram_id
    )
    pending = await user_repo.get_pending_withdrawn(
        session, user.telegram_id
    )
    daily = daily_window()
    weekly = weekly_window()
    today_count = int(
        await session.scalar(
            select(func.count(OTPLog.id)).where(
                OTPLog.user_id == user.telegram_id,
                OTPLog.credited_at.is_not(None),
                OTPLog.credited_at >= daily.start_utc,
            )
        )
        or 0
    )
    week_count = int(
        await session.scalar(
            select(func.count(OTPLog.id)).where(
                OTPLog.user_id == user.telegram_id,
                OTPLog.credited_at.is_not(None),
                OTPLog.credited_at >= weekly.start_utc,
            )
        )
        or 0
    )
    daily_claim = await session.scalar(
        select(BonusClaim.id).where(
            BonusClaim.user_id == user.telegram_id,
            BonusClaim.bonus_type == "daily",
            BonusClaim.period_key == daily.period_key,
        )
    )
    weekly_claim = await session.scalar(
        select(BonusClaim.id).where(
            BonusClaim.user_id == user.telegram_id,
            BonusClaim.bonus_type == "weekly",
            BonusClaim.period_key == weekly.period_key,
        )
    )
    referrals = int(
        await session.scalar(
            select(func.count(User.telegram_id)).where(
                User.referred_by_id == user.telegram_id
            )
        )
        or 0
    )
    wallets = await wallet_repo.get_wallets(session, user.telegram_id)
    last_active = await session.scalar(
        select(func.max(OTPLog.api_time)).where(
            OTPLog.user_id == user.telegram_id
        )
    )
    wallet_lines = (
        "\n".join(
            f"• {esc(name)}: <code>{esc(address)}</code>"
            for name, address in wallets.items()
        )
        or "• <i>No wallets set</i>"
    )
    return (
        f"{base}\n\n"
        "💵 <b>Finance</b>\n"
        f"• Current Balance: <code>{user.balance_bdt:.2f}৳</code>\n"
        f"• Total Earned: <code>{user.total_earned_bdt:.2f}৳</code>\n"
        f"• Total Withdrawn: <code>{total_withdrawn:.2f}৳</code>\n"
        f"• Pending Withdraw: <code>{pending:.2f}৳</code>\n\n"
        "🎁 <b>Activity &amp; Bonus</b>\n"
        f"• OTPs: Today <b>{today_count}</b> | Week <b>{week_count}</b> | "
        f"Total <b>{user.total_otps}</b>\n"
        f"• Bonus: Daily "
        f"{'Claimed' if daily_claim else 'Not Claimed'} | Weekly "
        f"{'Claimed' if weekly_claim else 'Not Claimed'}\n"
        f"• Referrals: <b>{referrals}</b>\n"
        f"• Joined: {esc(format_bd_datetime(user.created_at))}\n"
        f"• Last Active: "
        f"{esc(format_bd_datetime(last_active)) if last_active else '—'}\n\n"
        "💰 <b>Bound Payout Wallets</b>\n"
        f"{wallet_lines}"
    )


async def _answer_card(
    message: Message, session: AsyncSession, user: User
) -> None:
    locked = await number_repo.get_locked_numbers(session, user.telegram_id)
    await message.answer(
        await _user_detail_text(session, user),
        reply_markup=user_card_keyboard(
            user.telegram_id,
            is_banned=user.is_banned,
            has_locked=bool(locked),
        ),
        parse_mode="HTML",
    )


async def _edit_card(
    call: CallbackQuery, session: AsyncSession, user: User
) -> None:
    locked = await number_repo.get_locked_numbers(session, user.telegram_id)
    await safe_edit(
        call,
        await _user_detail_text(session, user),
        user_card_keyboard(
            user.telegram_id,
            is_banned=user.is_banned,
            has_locked=bool(locked),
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

    matches = await user_repo.search_admin_users(session, query, limit=10)
    if not matches:
        await message.answer(
            build_user_not_found_text(query),
            reply_markup=user_search_keyboard(),
            parse_mode="HTML",
        )
        return
    if len(matches) == 1:
        user = await _load_user(session, matches[0].telegram_id)
        if user is not None:
            await state.clear()
            await _answer_card(message, session, user)
            return
    await message.answer(
        f"🔍 <b>{len(matches)} match(es)</b> for "
        f"<code>{query}</code>:\n\nTap a user to open their card.",
        reply_markup=search_results_keyboard(matches),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith(CB_USERS_OPEN_PREFIX))
async def cb_users_open(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    payload = (call.data or "")[len(CB_USERS_OPEN_PREFIX) :]
    _, _, raw_id = payload.partition(":")
    if not raw_id.isdigit():
        await answer_callback(call, "⚠️ Invalid user ID.", show_alert=True)
        return
    user = await _load_user(session, int(raw_id))
    if user is None:
        await answer_callback(call, "⚠️ User not found.", show_alert=True)
        return
    await state.clear()
    await _edit_card(call, session, user)
    await answer_callback(call)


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


@router.callback_query(F.data.startswith(CB_USERS_WITHDRAW_HISTORY_PREFIX))
async def cb_user_withdraw_history(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    from app.bd_time import format_bd_datetime

    await state.clear()
    payload = (call.data or "")[len(CB_USERS_WITHDRAW_HISTORY_PREFIX) :]
    raw_id, _, raw_page = payload.partition(":")
    if not raw_id.isdigit():
        await answer_callback(call, "⚠️ Invalid user ID.", show_alert=True)
        return
    user_id = int(raw_id)
    page = max(1, int(raw_page)) if raw_page.isdigit() else 1
    total = int(
        await session.scalar(
            select(func.count(WithdrawRequest.id)).where(
                WithdrawRequest.user_id == user_id
            )
        )
        or 0
    )
    pages = max(1, ceil(total / 5))
    page = min(page, pages)
    requests = await withdraw_repo.get_user_history_page(
        session, user_id, limit=5, offset=(page - 1) * 5
    )
    lines = [
        f"💸 <b>Withdraw History · User {user_id}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📦 Total: <b>{total}</b> · Page <b>{page}/{pages}</b>",
        "",
    ]
    if not requests:
        lines.append("<i>No withdrawals for this user.</i>")
    for request in requests:
        badge = {
            "approved": "✅ Approved",
            "rejected": "❌ Rejected",
        }.get(request.status, "❗️ Pending")
        lines.extend(
            [
                f"#{request.id} · <b>{request.amount_bdt:.2f}৳</b> · "
                f"{badge}",
                f"🏦 {esc(request.method)} · "
                f"<code>{esc(request.account_info)}</code>",
                f"🕒 {esc(format_bd_datetime(request.created_at))}",
                "",
            ]
        )
    await safe_edit(
        call,
        "\n".join(lines).rstrip(),
        user_withdraw_history_keyboard(user_id, page, pages),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_USERS_MESSAGE_PREFIX))
async def cb_message_user(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    raw = (call.data or "")[len(CB_USERS_MESSAGE_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid user ID.", show_alert=True)
        return
    user = await _load_user(session, int(raw))
    if user is None:
        await answer_callback(call, "⚠️ User not found.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminUserStates.messaging_user)
    await state.update_data(message_target_user=int(raw))
    await safe_edit(
        call,
        f"✉️ <b>Message User</b> · <code>{user.telegram_id}</code>\n\n"
        "Send the text to deliver. Emojis are sent exactly as typed.",
        fsm_cancel_keyboard(f"{CB_USER_VIEW_PREFIX}{user.telegram_id}"),
    )
    await answer_callback(call)


@router.message(AdminUserStates.messaging_user, ~F.text.startswith("/"))
async def message_user_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    data = await state.get_data()
    target = data.get("message_target_user")
    text = (message.html_text or message.text or "").strip()
    if target is None:
        await state.clear()
        await message.answer("⚠️ Session expired. Open the user card again.")
        return
    if not text:
        await message.answer(
            "✍️ Send a non-empty message.",
            reply_markup=fsm_cancel_keyboard(f"{CB_USER_VIEW_PREFIX}{target}"),
        )
        return
    try:
        with bypass_premium_emojis():
            await bot.send_message(
                chat_id=int(target), text=text, parse_mode="HTML"
            )
    except TelegramForbiddenError:
        await state.clear()
        await message.answer(
            "❌ Could not deliver: the user blocked the bot or never started it."
        )
        return
    except TelegramAPIError as exc:
        await state.clear()
        await message.answer(f"❌ Delivery failed: {esc(str(exc))}")
        return

    await state.clear()
    user = await _load_user(session, int(target))
    await message.answer("✅ Message delivered.")
    if user is not None:
        await _answer_card(message, session, user)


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
        f"👛 <b>Current Balance:</b> <code>{format_bdt(user.balance_bdt)} BDT</code>\n\n"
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
        f"👛 <b>Current Balance:</b> <code>{format_bdt(user.balance_bdt)} BDT</code>\n\n"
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
    forced_amount: Decimal | None = None,
    note: str | None = None,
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

    amount = (
        forced_amount
        if forced_amount is not None
        else (parse_bdt_amount(message.text) if message.text else None)
    )
    if amount is None or amount >= MAX_BALANCE_ADJUSTMENT:
        await message.answer(
            "❌ <b>Invalid amount.</b> Send a positive number with up to 2 "
            "decimal places (e.g. <code>100</code> or <code>50.50</code>).",
            reply_markup=prompt_keyboard,
            parse_mode="HTML",
        )
        return

    if not added and note is None:
        await state.update_data(cut_amount=str(amount))
        await state.set_state(AdminUserStates.entering_cut_note)
        await message.answer(
            f"📝 Enter the reason/note for cutting ৳{amount:.2f} "
            "(required, 2–300 chars):",
            reply_markup=fsm_cancel_keyboard(back_callback),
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
        if note:
            header += f"📝 <b>Note:</b> {esc(note)}\n"
    if not notified:
        if notify_error == "blocked":
            header += "⚠️ <i>User could not be notified (bot blocked).</i>\n"
        else:
            header += "⚠️ <i>User notification failed.</i>\n"

    locked = await number_repo.get_locked_numbers(session, telegram_id)
    await message.answer(
        header + "\n" + build_user_card(user, locked),
        reply_markup=user_card_keyboard(
            telegram_id,
            is_banned=user.is_banned,
            has_locked=bool(locked),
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


@router.message(AdminUserStates.entering_cut_note, ~F.text.startswith("/"))
async def cut_note_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    note = (message.text or "").strip()
    if not 2 <= len(note) <= 300:
        await message.answer(
            "❌ A note between 2 and 300 characters is required.",
            reply_markup=fsm_cancel_keyboard(
                f"{CB_USER_VIEW_PREFIX}{(await state.get_data()).get('target_user_id')}"
            ),
            parse_mode="HTML",
        )
        return
    data = await state.get_data()
    raw_amount = data.get("cut_amount")
    if raw_amount is None:
        await state.clear()
        await message.answer("⚠️ Session expired. Open the user card again.")
        return
    await _adjust_balance_input(
        message,
        state,
        session,
        bot=bot,
        user_bot=user_bot,
        added=False,
        forced_amount=Decimal(str(raw_amount)),
        note=note,
    )


@router.callback_query(F.data.startswith(CB_USER_BAN_PREFIX))
async def cb_user_ban(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
    settings: BotSettings | None = None,
) -> None:
    telegram_id = _parse_id(call.data, CB_USER_BAN_PREFIX)
    await state.clear()
    if telegram_id is None:
        await answer_callback(call, "⚠️ Invalid user ID.", show_alert=True)
        return
    if settings is not None and telegram_id in settings.admin_id_set:
        target = await _load_user(session, telegram_id)
        if target is not None and not target.is_banned:
            await answer_callback(
                call,
                "⚠️ You cannot ban another admin.",
                show_alert=True,
            )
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
        call, "ℹ️ This user has no used numbers.", show_alert=True
    )
