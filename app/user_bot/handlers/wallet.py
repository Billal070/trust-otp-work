"""SET WALLET FSM and withdraw history for the wallet dashboard."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.db.repositories import wallet_repo, withdraw_repo
from app.services.settings_service import BotSettings
from app.user_bot.constants import (
    CB_WALLET_CANCEL,
    CB_WALLET_HISTORY,
    CB_WALLET_SET_METHOD_PREFIX,
    CB_SET_WALLET,
)
from app.user_bot.keyboards.inline import (
    set_wallet_methods_keyboard,
    set_wallet_prompt_keyboard,
    wallet_history_back_keyboard,
)
from app.user_bot.states import WalletStates
from app.user_bot.utils import answer_callback, safe_edit
from app.user_bot.wallet import (
    build_wallet_history_text,
    send_wallet_dashboard,
)
from app.utils import esc

router = Router(name="wallet")


@router.callback_query(F.data == CB_SET_WALLET)
async def cb_set_wallet(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    wallets = await wallet_repo.get_wallets(session, user.telegram_id)
    methods = [
        (name, wallets.get(name))
        for name in settings.enabled_withdraw_methods
    ]
    await safe_edit(
        call,
        "⚙️ <b>Set Wallet</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Choose a payment method to save or update your wallet address.",
        set_wallet_methods_keyboard(methods),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_WALLET_SET_METHOD_PREFIX))
async def cb_wallet_method(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    method = (call.data or "")[len(CB_WALLET_SET_METHOD_PREFIX) :]
    if method not in settings.enabled_withdraw_methods:
        await answer_callback(
            call,
            "⚠️ This payment method is no longer available.",
            show_alert=True,
        )
        return
    saved = await wallet_repo.get_wallet(session, user.telegram_id, method)
    await state.clear()
    await state.set_state(WalletStates.entering_address)
    await state.update_data(wallet_method=method)
    current = (
        f"<code>{esc(saved.wallet_address)}</code>"
        if saved is not None
        else "<i>Not Set</i>"
    )
    await safe_edit(
        call,
        f"⚙️ <b>Set {esc(method)} Wallet</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📌 <b>Current:</b> {current}\n\n"
        "✍️ Send your wallet number/address (3–200 characters).",
        set_wallet_prompt_keyboard(),
    )
    await answer_callback(call)


@router.message(WalletStates.entering_address, ~F.text.startswith("/"))
async def wallet_address_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    data = await state.get_data()
    method = data.get("wallet_method")
    address = (message.text or "").strip()
    if not method or method not in settings.enabled_withdraw_methods:
        await state.clear()
        await message.answer(
            "⚠️ Wallet session expired. Open the dashboard again.",
            parse_mode="HTML",
        )
        return
    if not 3 <= len(address) <= 200:
        await message.answer(
            "❌ Send a wallet address between 3 and 200 characters.",
            reply_markup=set_wallet_prompt_keyboard(),
            parse_mode="HTML",
        )
        return

    await wallet_repo.upsert_wallet(
        session,
        user_id=user.telegram_id,
        method_name=str(method),
        wallet_address=address,
    )
    await state.clear()
    await message.answer(
        f"✅ <b>{esc(method)} wallet saved:</b> "
        f"<code>{esc(address)}</code>",
        parse_mode="HTML",
    )
    await send_wallet_dashboard(message, session, user, settings)


@router.callback_query(F.data == CB_WALLET_CANCEL)
async def cb_wallet_cancel(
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


@router.callback_query(F.data == CB_WALLET_HISTORY)
async def cb_wallet_history(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
) -> None:
    await state.clear()
    requests = await withdraw_repo.get_history(
        session, user.telegram_id, limit=15
    )
    await safe_edit(
        call,
        build_wallet_history_text(requests),
        wallet_history_back_keyboard(),
    )
    await answer_callback(call)
