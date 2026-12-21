"""Withdraw flow security: no legacy wallet fallback or manual account entry."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from app.db.models import User, UserWallet
from app.db.repositories import withdraw_repo
from app.db.repositories.withdraw_repo import ERR_WALLET_NOT_SET
from app.user_bot.handlers import balance as balance_handler
from app.user_bot.handlers import menu as menu_handler
from app.user_bot.states import WithdrawStates
from tests.admin_helpers import seed_rows, sqlite_factory
from tests.helpers import FakeBot, FakeSession, FakeState, make_callback, make_editable_message, make_message


def _user(balance: str = "100.00") -> User:
    return User(
        telegram_id=555,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal(balance),
    )


@pytest.mark.asyncio
async def test_below_minimum_stays_in_amount_state_and_never_accepts_account_text(
    bot_settings,
) -> None:
    settings = replace(bot_settings, min_withdraw_bdt=Decimal("10.00"))
    user = _user()
    session = FakeSession(scalar_results=[user])
    state = FakeState(
        {"method": "bKash", "account_info": "TAMPERED"},
        state=WithdrawStates.entering_amount,
    )
    message, sent = make_message("5", user_id=555)
    await balance_handler.withdraw_amount_input(
        message=message,
        state=state,
        session=session,
        user=user,
        settings=settings,
        bot=FakeBot(),
    )
    assert state.state == WithdrawStates.entering_amount
    assert state.cleared == 0
    assert "Minimum withdrawal" in sent[0]["text"]
    assert "Step 2 of 3" not in sent[0]["text"]
    assert "Account details" not in sent[0]["text"]

    # A phone number is just an invalid amount, never a payout destination.
    message2, sent2 = make_message("01799999999", user_id=555)
    await balance_handler.withdraw_amount_input(
        message=message2,
        state=state,
        session=FakeSession(scalar_results=[user]),
        user=user,
        settings=settings,
        bot=FakeBot(),
    )
    assert state.state == WithdrawStates.entering_amount
    assert state.cleared == 0
    assert "Insufficient balance" in sent2[0]["text"] or "Minimum" in sent2[0]["text"]


@pytest.mark.asyncio
async def test_create_withdraw_always_uses_db_wallet() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            UserWallet(
                user_id=555,
                method_name="bKash",
                wallet_address="01914582371",
            ),
        )
        async with factory() as session:
            request, error = await withdraw_repo.create_withdraw_request(
                session,
                user_id=555,
                method="bKash",
                account_info="HACKED-ACCOUNT",
                amount_bdt=Decimal("60.00"),
                min_withdraw_bdt=Decimal("50.00"),
            )
            assert error is None
            assert request is not None
            assert request.account_info == "01914582371"

            missing, missing_error = await withdraw_repo.create_withdraw_request(
                session,
                user_id=555,
                method="Nagad",
                account_info="TAMPERED",
                amount_bdt=Decimal("10.00"),
                min_withdraw_bdt=Decimal("1.00"),
            )
            assert missing is None
            assert missing_error == ERR_WALLET_NOT_SET


@pytest.mark.asyncio
async def test_cancel_and_back_render_only_rich_wallet_dashboard(
    bot_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            user = await session.get(User, 555)
            cancel_msg, cancel_edits = make_editable_message(chat_id=555)
            cancel_cb, _ = make_callback(
                "wd:cancel", user_id=555, message=cancel_msg
            )
            await balance_handler.cb_withdraw_cancel(
                cancel_cb,
                state=FakeState(state=WithdrawStates.entering_amount),
                session=session,
                user=user,
                settings=bot_settings,
            )
            assert any("rich_message" in item for item in cancel_edits)
            assert all(
                "Your Wallet" not in str(item) for item in cancel_edits
            )

            back_msg, back_edits = make_editable_message(chat_id=555)
            back_cb, _ = make_callback(
                "nav:balance", user_id=555, message=back_msg
            )
            await menu_handler.cb_nav_balance(
                back_cb,
                state=FakeState(state=WithdrawStates.entering_amount),
                session=session,
                user=user,
                settings=bot_settings,
            )
            assert any("rich_message" in item for item in back_edits)
            assert all("Your Wallet" not in str(item) for item in back_edits)


def test_legacy_wallet_and_manual_account_code_are_gone() -> None:
    app_dir = Path(__file__).resolve().parents[1] / "app"
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in app_dir.rglob("*.py")
    )
    assert "Your Wallet" not in source
    assert "Step 2 of 3 · Account details" not in source
    assert "entering_account" not in source
    assert "CB_WITHDRAW_BACK_ACCOUNT" not in source
    assert "CB_WITHDRAW_BACK_METHOD" not in source
