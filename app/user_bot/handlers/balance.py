"""💰 Balance, withdraw FSM and withdraw history."""

from __future__ import annotations

import logging
import re
from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.keyboards.inline import withdraw_action_keyboard
from app.db.models import User, WithdrawMethod
from app.db.repositories import wallet_repo, withdraw_repo
from app.db.repositories.withdraw_repo import (
    ERR_BELOW_MINIMUM,
    ERR_INSUFFICIENT_BALANCE,
    ERR_INVALID_AMOUNT,
    ERR_METHOD_DISABLED,
    ERR_USER_NOT_FOUND,
    ERR_WITHDRAWS_PAUSED,
)
from app.services.settings_service import BotSettings
from app.user_bot.constants import (
    CB_WITHDRAW_BACK_ACCOUNT,
    CB_WITHDRAW_BACK_METHOD,
    CB_WITHDRAW_CANCEL,
    CB_WITHDRAW_HISTORY,
    CB_WITHDRAW_HISTORY_REFRESH,
    CB_WITHDRAW_METHOD_PREFIX,
    CB_WITHDRAW_START,
)
from app.user_bot.keyboards.inline import (
    balance_keyboard,
    withdraw_history_keyboard,
    withdraw_input_keyboard,
    withdraw_methods_keyboard,
    withdraw_missing_wallet_keyboard,
    withdraw_submitted_keyboard,
)
from app.user_bot.notifications import notify_admins_withdraw
from app.user_bot.states import WithdrawStates
from app.user_bot.utils import answer_callback, safe_edit
from app.user_bot.views import (
    build_balance_text,
    build_withdraw_account_prompt,
    build_withdraw_amount_prompt,
    build_withdraw_history_text,
    build_withdraw_methods_text,
    build_withdraw_success_text,
)
from app.utils import esc, format_bdt, parse_bdt_amount

logger = logging.getLogger(__name__)
router = Router(name="balance")

_BD_MOBILE_RE = re.compile(r"^01[3-9]\d{8}$")
_BINANCE_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_BINANCE_ID_RE = re.compile(r"^[A-Za-z0-9]{5,40}$")


async def _fresh_user(session: AsyncSession, telegram_id: int) -> User | None:
    return await session.scalar(
        select(User)
        .where(User.telegram_id == telegram_id)
        .execution_options(populate_existing=True)
    )


def _resolve_method(raw: str, settings: BotSettings) -> str | None:
    wanted = (raw or "").strip().casefold()
    for name in settings.enabled_withdraw_methods:
        if name.casefold() == wanted:
            return name
    return None


def _normalise_account(method: str, raw: str) -> tuple[str | None, str | None]:
    """Return ``(normalised_account, error_message)``."""
    text = raw.strip()
    if method in (WithdrawMethod.BKASH, WithdrawMethod.NAGAD):
        compact = text.replace(" ", "").replace("-", "")
        if compact.startswith("+880"):
            compact = "0" + compact[4:]
        elif compact.startswith("880") and len(compact) == 13:
            compact = "0" + compact[3:]
        elif compact.startswith("1") and len(compact) == 10:
            compact = "0" + compact
        if not _BD_MOBILE_RE.match(compact):
            return None, (
                f"❌ Please enter a valid <b>{method}</b> personal number "
                "(11 digits, e.g. <code>01XXXXXXXXX</code>)."
            )
        return compact, None

    if method == WithdrawMethod.BINANCE:
        compact = text.replace(" ", "")
        if _BINANCE_EMAIL_RE.match(compact) or _BINANCE_ID_RE.match(compact):
            return compact, None
        return None, (
            "❌ Please enter a valid <b>Binance Pay ID</b> "
            "(your Binance Pay email or numeric Pay ID)."
        )

    # Custom admin-configured methods accept free-form account details.
    if not text:
        return None, f"❌ Please enter your <b>{method}</b> account details."
    return text[:255], None


async def _session_expired(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    text = (
        "⚠️ <b>Your withdrawal session expired.</b>\n"
        "Please start the withdrawal again.\n\n"
        + await build_balance_text(session, user.telegram_id, settings)
    )
    await message.answer(text, reply_markup=balance_keyboard(), parse_mode="HTML")


# ─────────────────────────────────────────────────────────────────────────────
# Callback flow
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_WITHDRAW_START)
async def cb_withdraw_start(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    if settings.withdraws_paused:
        await answer_callback(
            call,
            "⏸️ Withdrawals are temporarily paused. Please try again later.",
            show_alert=True,
        )
        return
    enabled_methods = settings.enabled_withdraw_methods
    if not enabled_methods:
        await answer_callback(
            call,
            "😕 No withdrawal methods are available right now.",
            show_alert=True,
        )
        return
    fresh = await _fresh_user(session, user.telegram_id) or user
    balance = fresh.balance_bdt
    if balance < settings.min_withdraw_bdt:
        await answer_callback(
            call,
            f"❌ You need at least {format_bdt(settings.min_withdraw_bdt)} BDT to withdraw. "
            f"Your balance is {format_bdt(balance)} BDT.",
            show_alert=True,
        )
        return
    await state.set_state(WithdrawStates.choosing_method)
    await state.update_data(method=None, account_info=None)
    await safe_edit(
        call,
        build_withdraw_methods_text(balance, settings),
        withdraw_methods_keyboard(enabled_methods),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_WITHDRAW_METHOD_PREFIX))
async def cb_withdraw_method(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    key = (call.data or "")[len(CB_WITHDRAW_METHOD_PREFIX) :]
    method = _resolve_method(key, settings)
    if method is None:
        await answer_callback(call, "⚠️ Unknown withdrawal method.", show_alert=True)
        return
    wallet = await wallet_repo.get_wallet(
        session, call.from_user.id, method
    )
    if wallet is None:
        await state.clear()
        await safe_edit(
            call,
            f"⚠️ Please set your <b>{esc(method)}</b> wallet first before "
            "withdrawing.",
            withdraw_missing_wallet_keyboard(method),
        )
        await answer_callback(
            call,
            f"⚠️ Set your {method} wallet first.",
            show_alert=True,
        )
        return

    fresh = await _fresh_user(session, call.from_user.id)
    balance_bdt = fresh.balance_bdt if fresh is not None else Decimal("0")
    await state.set_state(WithdrawStates.entering_amount)
    await state.update_data(
        method=method, account_info=wallet.wallet_address
    )
    await safe_edit(
        call,
        build_withdraw_amount_prompt(
            method, wallet.wallet_address, balance_bdt, settings
        ),
        withdraw_input_keyboard(CB_WITHDRAW_BACK_METHOD),
    )
    await answer_callback(call, "✅ Saved wallet loaded.")


@router.callback_query(F.data == CB_WITHDRAW_BACK_METHOD)
async def cb_withdraw_back_method(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.set_state(WithdrawStates.choosing_method)
    await state.update_data(method=None, account_info=None)
    fresh = await _fresh_user(session, user.telegram_id) or user
    await safe_edit(
        call,
        build_withdraw_methods_text(fresh.balance_bdt, settings),
        withdraw_methods_keyboard(settings.enabled_withdraw_methods),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_WITHDRAW_BACK_ACCOUNT)
async def cb_withdraw_back_account(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    data = await state.get_data()
    method = data.get("method")
    if method not in settings.enabled_withdraw_methods:
        await state.set_state(WithdrawStates.choosing_method)
        fresh = await _fresh_user(session, user.telegram_id) or user
        await safe_edit(
            call,
            build_withdraw_methods_text(fresh.balance_bdt, settings),
            withdraw_methods_keyboard(settings.enabled_withdraw_methods),
        )
        await answer_callback(
            call, "⚠️ Session expired — please choose a method again.", show_alert=True
        )
        return
    await state.set_state(WithdrawStates.entering_account)
    await state.update_data(account_info=None)
    await safe_edit(
        call,
        build_withdraw_account_prompt(method),
        withdraw_input_keyboard(CB_WITHDRAW_BACK_METHOD),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_WITHDRAW_CANCEL)
async def cb_withdraw_cancel(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    text = (
        "❌ <b>Withdrawal cancelled.</b>\n\n"
        + await build_balance_text(session, user.telegram_id, settings)
    )
    await safe_edit(call, text, balance_keyboard())
    await answer_callback(call)


@router.callback_query(F.data.in_({CB_WITHDRAW_HISTORY, CB_WITHDRAW_HISTORY_REFRESH}))
async def cb_withdraw_history(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
) -> None:
    await state.clear()
    await safe_edit(
        call,
        await build_withdraw_history_text(session, user.telegram_id),
        withdraw_history_keyboard(),
    )
    if call.data == CB_WITHDRAW_HISTORY_REFRESH:
        await answer_callback(call, "🔄 Updated!")
    else:
        await answer_callback(call)


# ─────────────────────────────────────────────────────────────────────────────
# FSM: account number / Binance Pay ID
# ─────────────────────────────────────────────────────────────────────────────
@router.message(WithdrawStates.entering_account, ~F.text.startswith("/"))
async def withdraw_account_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    data = await state.get_data()
    method = data.get("method")
    if method not in settings.enabled_withdraw_methods:
        await _session_expired(message, state, session, user, settings)
        return

    if not message.text:
        await message.answer(
            "✍️ Please send your account details as text.",
            reply_markup=withdraw_input_keyboard(CB_WITHDRAW_BACK_METHOD),
            parse_mode="HTML",
        )
        return

    account, error = _normalise_account(method, message.text)
    if error is not None or account is None:
        await message.answer(
            error or "❌ Invalid account details. Please try again.",
            reply_markup=withdraw_input_keyboard(CB_WITHDRAW_BACK_METHOD),
            parse_mode="HTML",
        )
        return

    await state.update_data(account_info=account)
    await state.set_state(WithdrawStates.entering_amount)
    fresh = await _fresh_user(session, user.telegram_id) or user
    await message.answer(
        build_withdraw_amount_prompt(method, account, fresh.balance_bdt, settings),
        reply_markup=withdraw_input_keyboard(CB_WITHDRAW_BACK_ACCOUNT),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# FSM: amount → atomic deduction + pending request + admin notification
# ─────────────────────────────────────────────────────────────────────────────
@router.message(WithdrawStates.entering_amount, ~F.text.startswith("/"))
async def withdraw_amount_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
    bot: Bot,
    admin_bot: Bot | None = None,
) -> None:
    data = await state.get_data()
    method = data.get("method")
    account = data.get("account_info")
    if method not in settings.enabled_withdraw_methods or not account:
        await _session_expired(message, state, session, user, settings)
        return

    input_keyboard = withdraw_input_keyboard(CB_WITHDRAW_BACK_ACCOUNT)
    if settings.withdraws_paused:
        await message.answer(
            "⏸️ <b>Withdrawals are temporarily paused.</b>\n"
            "Your balance is unchanged. Please try again later.",
            reply_markup=input_keyboard,
            parse_mode="HTML",
        )
        return
    if not message.text:
        await message.answer(
            "✍️ Please send the amount as a number (for example <code>500</code>).",
            reply_markup=input_keyboard,
            parse_mode="HTML",
        )
        return

    amount = parse_bdt_amount(message.text)
    fresh = await _fresh_user(session, user.telegram_id) or user

    if amount is None:
        await message.answer(
            "❌ <b>Invalid amount.</b> Please send a positive number with up to "
            "2 decimal places (e.g. <code>500</code> or <code>500.50</code>).",
            reply_markup=input_keyboard,
            parse_mode="HTML",
        )
        return
    if amount < settings.min_withdraw_bdt:
        await message.answer(
            f"❌ <b>Below minimum.</b> The minimum withdrawal amount is "
            f"<code>{format_bdt(settings.min_withdraw_bdt)} BDT</code>. "
            "Please enter a higher amount.",
            reply_markup=input_keyboard,
            parse_mode="HTML",
        )
        return
    if amount > fresh.balance_bdt:
        await message.answer(
            f"❌ <b>Insufficient balance.</b> Your available balance is "
            f"<code>{format_bdt(fresh.balance_bdt)} BDT</code>. "
            "Please enter a lower amount.",
            reply_markup=input_keyboard,
            parse_mode="HTML",
        )
        return

    request, error = await withdraw_repo.create_withdraw_request(
        session,
        user_id=user.telegram_id,
        method=method,
        account_info=account,
        amount_bdt=amount,
        min_withdraw_bdt=settings.min_withdraw_bdt,
    )
    if error is not None or request is None:
        if error == ERR_USER_NOT_FOUND:
            await _session_expired(message, state, session, user, settings)
            return
        if error == ERR_INSUFFICIENT_BALANCE:
            text = (
                "❌ <b>Insufficient balance.</b> Your balance changed while "
                "processing. Please check your wallet and try again."
            )
        elif error == ERR_BELOW_MINIMUM:
            text = (
                "❌ <b>Below minimum.</b> The minimum withdrawal amount is "
                f"<code>{format_bdt(settings.min_withdraw_bdt)} BDT</code>."
            )
        elif error == ERR_INVALID_AMOUNT:
            text = "❌ <b>Invalid amount.</b> Please enter a positive amount."
        elif error == ERR_WITHDRAWS_PAUSED:
            text = (
                "⏸️ <b>Withdrawals are temporarily paused.</b> "
                "Your balance is unchanged; please try again later."
            )
        elif error == ERR_METHOD_DISABLED:
            text = (
                "⚠️ <b>This withdrawal method is no longer available.</b> "
                "Please choose another method."
            )
        else:
            text = "⚠️ Could not create the withdrawal request. Please try again."
        await message.answer(text, reply_markup=input_keyboard, parse_mode="HTML")
        return

    await state.clear()
    await message.answer(
        build_withdraw_success_text(request),
        reply_markup=withdraw_submitted_keyboard(),
        parse_mode="HTML",
    )

    fresh_user = await _fresh_user(session, user.telegram_id) or user
    if admin_bot is not None:
        await notify_admins_withdraw(
            admin_bot,
            settings.admin_ids,
            request,
            fresh_user,
            action_keyboard=withdraw_action_keyboard(request.id),
            fallback_bot=bot,
        )
    else:
        # No admin bot configured: deliver through the user bot with the
        # Phase 1 notification format (no admin-panel callback buttons).
        await notify_admins_withdraw(bot, settings.admin_ids, request, fresh_user)
