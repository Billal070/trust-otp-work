"""Inline Back navigation edits the current message in place."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText
from aiogram.types import Chat, Message, User as TgUser

from app.db.models import User
from app.user_bot.handlers import balance as balance_handler
from app.user_bot.handlers import menu as menu_handler
from app.user_bot.handlers import wallet as wallet_handler
from app.user_bot.states import WalletStates, WithdrawStates
from tests.admin_helpers import seed_rows, sqlite_factory
from tests.helpers import FakeState, make_callback, make_editable_message

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


def _user() -> User:
    return User(
        telegram_id=555,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal("10.00"),
    )


@pytest.mark.asyncio
async def test_back_from_withdraw_history_edits_balance_in_place(
    bot_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            user = await session.get(User, 555)
            message, edits = make_editable_message(chat_id=555)
            callback, answered = make_callback(
                "nav:balance", user_id=555, message=message
            )
            state = FakeState(state=WithdrawStates.entering_amount)
            await menu_handler.cb_nav_balance(
                callback,
                state=state,
                session=session,
                user=user,
                settings=bot_settings,
            )
            assert state.cleared == 1
            assert len(edits) == 1
            assert edits[0]["rich_message"] is not None
            assert edits[0]["text"] is None
            assert edits[0]["reply_markup"] is not None
            assert answered[-1]["text"] is None


@pytest.mark.asyncio
async def test_cancel_set_wallet_clears_state_and_edits_in_place(
    bot_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            user = await session.get(User, 555)
            message, edits = make_editable_message(chat_id=555)
            callback, _ = make_callback(
                "wallet:cancel", user_id=555, message=message
            )
            state = FakeState(
                {"wallet_method": "bKash"},
                state=WalletStates.entering_address,
            )
            await wallet_handler.cb_wallet_cancel(
                callback,
                state=state,
                session=session,
                user=user,
                settings=bot_settings,
            )
            assert state.cleared == 1
            assert len(edits) == 1
            assert edits[0]["rich_message"] is not None
            assert edits[0]["text"] is None


@pytest.mark.asyncio
async def test_cancel_withdraw_edits_balance_in_place(bot_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            user = await session.get(User, 555)
            message, edits = make_editable_message(chat_id=555)
            callback, _ = make_callback(
                "wd:cancel", user_id=555, message=message
            )
            state = FakeState(
                {"method": "bKash", "account_info": "017"},
                state=WithdrawStates.entering_amount,
            )
            await balance_handler.cb_withdraw_cancel(
                callback,
                state=state,
                session=session,
                user=user,
                settings=bot_settings,
            )
            assert state.cleared == 1
            assert len(edits) == 1
            assert edits[0]["rich_message"] is not None


@pytest.mark.asyncio
async def test_not_modified_is_ignored_without_fallback(bot_settings) -> None:
    calls: list[int] = []

    class NotModifiedMessage(Message):
        async def edit_text(self, text=None, **kwargs):
            calls.append(1)
            raise TelegramBadRequest(
                method=EditMessageText(chat_id=555, message_id=1),
                message="Bad Request: message is not modified",
            )

    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            user = await session.get(User, 555)
            message = NotModifiedMessage(
                message_id=1,
                date=NOW,
                chat=Chat(id=555, type="private"),
                from_user=TgUser(id=555, is_bot=False, first_name="T"),
                text="old",
            )
            callback, answered = make_callback(
                "nav:balance", user_id=555, message=message
            )
            await menu_handler.cb_nav_balance(
                callback,
                state=FakeState(),
                session=session,
                user=user,
                settings=bot_settings,
            )
            assert calls == [1]
            assert answered
