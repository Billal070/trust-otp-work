"""Wallet dashboard RichMessage, persistent wallets, withdraw and history."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import pytest
from sqlalchemy import select, text
from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichTextBold,
    RichTextCode,
)

from app.db.models import User, WithdrawRequest, WithdrawStatus
from app.db.repositories import wallet_repo
from app.emojis import PREMIUM_EMOJI_MAP, get_payment_method_custom_emoji_id
from app.user_bot.handlers import wallet as wallet_handler
from app.user_bot.keyboards.inline import (
    set_wallet_methods_keyboard,
    wallet_dashboard_keyboard,
    wallet_history_back_keyboard,
    withdraw_missing_wallet_keyboard,
)
from app.user_bot.states import WithdrawStates, WalletStates
from app.user_bot.wallet import (
    build_wallet_dashboard_html,
    build_wallet_dashboard_rich,
    build_wallet_history_text,
)
from tests.admin_helpers import seed_rows, sqlite_factory
from tests.helpers import FakeState, make_callback, make_editable_message, make_message

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _user(balance: str = "12.34") -> User:
    return User(
        telegram_id=555,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal(balance),
    )


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("Bkash", "6237975191784266396"),
        ("bKash Personal", "6237975191784266396"),
        ("b-kash agent", "6237975191784266396"),
        ("Binance", "6237610939902858402"),
        ("Binance Pay", "6237610939902858402"),
        ("Rocket", "6235655011796261649"),
        ("DBBL Personal", "6235655011796261649"),
        ("nagad", "6235336389647407554"),
        ("Nagad Personal", "6235336389647407554"),
        ("Payeer", None),
        ("", None),
        (None, None),
    ],
)
def test_payment_method_brand_regex(method, expected) -> None:
    assert get_payment_method_custom_emoji_id(method) == expected


def _emoji_ids(node) -> list[str]:
    from aiogram.types import RichTextCustomEmoji

    if isinstance(node, RichTextCustomEmoji):
        return [node.custom_emoji_id]
    if isinstance(node, (list, tuple)):
        return [emoji_id for item in node for emoji_id in _emoji_ids(item)]
    child = getattr(node, "text", None)
    return _emoji_ids(child) if child is not None else []


def _label_text(node) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, (list, tuple)):
        return "".join(_label_text(item) for item in node)
    child = getattr(node, "text", None)
    return _label_text(child) if child is not None else ""


def test_wallet_dashboard_rich_pydantic_and_four_colored_buttons() -> None:
    user = _user()
    methods = [
        ("bKash", "01711111111"),
        ("Binance", None),
        ("Rocket", "018"),
        ("Nagad", None),
    ]
    rich = build_wallet_dashboard_rich(user, methods)
    assert isinstance(rich, InputRichMessage)

    heading, table, footer = rich.blocks
    assert isinstance(heading, InputRichBlockSectionHeading)
    assert _emoji_ids(heading.text) == [PREMIUM_EMOJI_MAP["👝"]]
    assert "USER WALLET DASHBOARD" in _label_text(heading.text)
    assert not isinstance(heading.text, str)
    assert "<tg-emoji" not in str(heading.text)

    assert isinstance(table, InputRichBlockTable)
    assert table.is_bordered is True
    assert len(table.cells) == 6
    assert all(len(row) == 2 for row in table.cells)

    assert _emoji_ids(table.cells[0][0].text) == [PREMIUM_EMOJI_MAP["📌"]]
    assert "User ID" in _label_text(table.cells[0][0].text)
    assert isinstance(table.cells[0][1].text, RichTextCode)
    assert table.cells[0][1].text.text == "555"

    assert _emoji_ids(table.cells[1][0].text) == [
        PREMIUM_EMOJI_MAP["💸"]
    ]
    assert "Available Balance" in _label_text(table.cells[1][0].text)
    assert isinstance(table.cells[1][1].text, RichTextBold)
    assert table.cells[1][1].text.text == "12.34৳"

    expected_methods = [
        ("bKash", "6237975191784266396", "01711111111"),
        ("Binance", "6237610939902858402", "Not Set"),
        ("Rocket", "6235655011796261649", "018"),
        ("Nagad", "6235336389647407554", "Not Set"),
    ]
    for row, (name, expected_id, address) in zip(
        table.cells[2:], expected_methods, strict=True
    ):
        assert _emoji_ids(row[0].text) == [expected_id]
        assert name in _label_text(row[0].text)
        assert row[1].text.text == address

    assert isinstance(footer, InputRichBlockBlockQuotation)
    footer_text = footer.blocks[0].text
    assert _emoji_ids(footer_text) == [PREMIUM_EMOJI_MAP["⚠️"]]
    assert "Double-check your wallet" in _label_text(footer_text)

    buttons = [
        button
        for row in wallet_dashboard_keyboard().inline_keyboard
        for button in row
    ]
    assert [button.text for button in buttons] == [
        "REFER",
        "SET WALLET",
        "WITHDRAW",
        "HISTORY",
    ]
    assert [button.style for button in buttons] == [
        "primary",
        "success",
        "danger",
        "primary",
    ]
    assert all(button.style is not None for button in buttons)


def test_wallet_keyboards_are_fully_colored() -> None:
    markups = [
        wallet_dashboard_keyboard(),
        set_wallet_methods_keyboard([("bKash", "017"), ("Binance", None)]),
        withdraw_missing_wallet_keyboard("bKash"),
        wallet_history_back_keyboard(),
    ]
    for markup in markups:
        for row in markup.inline_keyboard:
            for button in row:
                assert button.style in {"primary", "success", "danger"}


@pytest.mark.asyncio
async def test_wallet_persists_across_payment_method_disable_and_enable(
    bot_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            await wallet_repo.upsert_wallet(
                session,
                user_id=555,
                method_name="bKash",
                wallet_address="01711111111",
            )

        disabled = replace(
            bot_settings,
            withdraw_methods={"bKash": False, "Nagad": True},
        )
        async with factory() as session:
            wallets = await wallet_repo.get_wallets(session, 555)
            assert wallets["bKash"] == "01711111111"
            methods = [
                (name, wallets.get(name))
                for name in disabled.enabled_withdraw_methods
            ]
            rich = build_wallet_dashboard_rich(await session.get(User, 555), methods)
            table = rich.blocks[1]
            labels = [
                _label_text(row[0].text).strip()
                for row in table.cells[2:]
            ]
            assert "bKash" not in labels
            assert "Nagad" in labels

        enabled = replace(
            bot_settings,
            withdraw_methods={"bKash": True, "Nagad": True},
        )
        async with factory() as session:
            wallets = await wallet_repo.get_wallets(session, 555)
            methods = [
                (name, wallets.get(name))
                for name in enabled.enabled_withdraw_methods
            ]
            rich = build_wallet_dashboard_rich(await session.get(User, 555), methods)
            table = rich.blocks[1]
            bkash_row = next(
                row
                for row in table.cells
                if "bKash" in _label_text(row[0].text)
            )
            assert bkash_row[1].text.text == "01711111111"


@pytest.mark.asyncio
async def test_set_wallet_fsm_upserts_initial_and_updated_address(
    bot_settings, monkeypatch
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            user = await session.get(User, 555)
            delivered: list[tuple] = []

            async def fake_dashboard(message, session, user, settings):
                delivered.append((user.telegram_id, settings))

            monkeypatch.setattr(
                wallet_handler, "send_wallet_dashboard", fake_dashboard
            )
            state = FakeState()
            prompt_msg, _ = make_editable_message(chat_id=555)
            prompt_cb, _ = make_callback(
                "wallet:set:bKash", user_id=555, message=prompt_msg
            )
            await wallet_handler.cb_wallet_method(
                prompt_cb,
                state=state,
                session=session,
                user=user,
                settings=bot_settings,
            )
            assert state.state == WalletStates.entering_address

            address_msg, sent = make_message("01711111111", user_id=555)
            await wallet_handler.wallet_address_input(
                address_msg,
                state=state,
                session=session,
                user=user,
                settings=bot_settings,
            )
            assert state.state is None
            saved = await wallet_repo.get_wallet(session, 555, "bKash")
            assert saved.wallet_address == "01711111111"
            assert "wallet saved" in sent[0]["text"].lower()
            assert delivered[-1][0] == 555

            # Updating the same method keeps one row.
            state2 = FakeState()
            prompt2, _ = make_editable_message(chat_id=555)
            prompt_cb2, _ = make_callback(
                "wallet:set:bKash", user_id=555, message=prompt2
            )
            await wallet_handler.cb_wallet_method(
                prompt_cb2,
                state=state2,
                session=session,
                user=user,
                settings=bot_settings,
            )
            update_msg, _ = make_message("01799999999", user_id=555)
            await wallet_handler.wallet_address_input(
                update_msg,
                state=state2,
                session=session,
                user=user,
                settings=bot_settings,
            )
            saved = await wallet_repo.get_wallet(session, 555, "bKash")
            assert saved.wallet_address == "01799999999"
            count = (
                await session.execute(
                    text("SELECT COUNT(*) FROM user_wallets WHERE user_id=555")
                )
            ).scalar_one()
            assert count == 1


@pytest.mark.asyncio
async def test_withdraw_blocks_without_wallet_then_uses_saved_one(
    bot_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(balance="100.00"))
        async with factory() as session:
            blocked_msg, blocked_edits = make_editable_message(chat_id=555)
            blocked_cb, blocked_answered = make_callback(
                "wd:method:bKash", user_id=555, message=blocked_msg
            )
            from app.user_bot.handlers import balance as balance_handler

            await balance_handler.cb_withdraw_method(
                blocked_cb,
                state=FakeState(),
                session=session,
                settings=bot_settings,
            )
            assert blocked_answered[-1]["show_alert"] is True
            blocked_callbacks = [
                button.callback_data
                for row in blocked_edits[-1]["reply_markup"].inline_keyboard
                for button in row
                if button.callback_data
            ]
            assert "wallet:set:bKash" in blocked_callbacks

            await wallet_repo.upsert_wallet(
                session,
                user_id=555,
                method_name="bKash",
                wallet_address="01711111111",
            )
            ok_msg, ok_edits = make_editable_message(chat_id=555)
            ok_cb, ok_answered = make_callback(
                "wd:method:bKash", user_id=555, message=ok_msg
            )
            state = FakeState()
            await balance_handler.cb_withdraw_method(
                ok_cb,
                state=state,
                session=session,
                settings=bot_settings,
            )
            assert state.state == WithdrawStates.entering_amount
            assert state.data["account_info"] == "01711111111"
            assert "01711111111" in ok_edits[-1]["text"]
            assert ok_answered[-1]["show_alert"] is False


@pytest.mark.asyncio
async def test_history_renders_all_statuses_and_empty_state() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(),
            WithdrawRequest(
                id=1,
                user_id=555,
                method="bKash",
                account_info="01711111111",
                amount_bdt=Decimal("50.00"),
                status=WithdrawStatus.PENDING,
                created_at=NOW,
            ),
            WithdrawRequest(
                id=2,
                user_id=555,
                method="Nagad",
                account_info="01911111111",
                amount_bdt=Decimal("100.00"),
                status=WithdrawStatus.APPROVED,
                created_at=NOW,
            ),
            WithdrawRequest(
                id=3,
                user_id=555,
                method="Rocket",
                account_info="01811111111",
                amount_bdt=Decimal("25.50"),
                status=WithdrawStatus.REJECTED,
                created_at=NOW,
            ),
        )
        async with factory() as session:
            requests = (
                await session.scalars(select(WithdrawRequest))
            ).all()
            text = build_wallet_history_text(list(requests))
            assert "bKash" in text and "50.00৳" in text
            assert "01711111111" in text and "Pending" in text
            assert "Nagad" in text and "Approved" in text
            assert "Rocket" in text and "Rejected" in text
            assert "No withdrawal history yet" in build_wallet_history_text([])


def test_dashboard_html_fallback_matches_rich_data() -> None:
    user = _user()
    html = build_wallet_dashboard_html(
        user, [("bKash", "01711111111"), ("Binance", None)]
    )
    assert "USER WALLET DASHBOARD" in html
    assert "<code>555</code>" in html
    assert "12.34৳" in html
    assert "01711111111" in html
    assert "Not Set" in html
    assert "Double-check your wallet" in html
