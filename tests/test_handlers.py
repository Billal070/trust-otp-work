"""Handler-level tests for callback parsing, withdraw, support and errors."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from aiogram.types import ErrorEvent, Update

from app.db.models import WithdrawMethod, User as DBUser
from app.db.repositories.withdraw_repo import (
    ERR_BELOW_MINIMUM,
    ERR_INSUFFICIENT_BALANCE,
)
from app.user_bot.constants import CB_CHANGE_PREFIX, CB_RANGE_PREFIX
from app.user_bot.handlers import balance as balance_module
from app.user_bot.handlers import fallback as fallback_module
from app.user_bot.handlers import numbers as numbers_module
from app.user_bot.handlers import support as support_module
from app.user_bot.states import SupportReplyStates
from tests.helpers import (
    FakeBot,
    FakeSession,
    FakeState,
    make_callback,
    make_editable_message,
    make_message,
)


# ─────────────────────────────────────────────────────────────────────────────
# Callback parsing helpers
# ─────────────────────────────────────────────────────────────────────────────
def test_parse_service_index(bot_settings) -> None:
    assert numbers_module._parse_service_index("0", bot_settings) == (0, "Facebook")
    assert numbers_module._parse_service_index("2", bot_settings) == (2, "Telegram")
    assert numbers_module._parse_service_index("3", bot_settings) is None
    assert numbers_module._parse_service_index("-1", bot_settings) is None
    assert numbers_module._parse_service_index("abc", bot_settings) is None


def test_parse_service_and_key_handles_colons_in_local_range_keys(bot_settings) -> None:
    uuid = "0f8b4a1e-6c2d-4a77-9d31-2b5e8c9a4f10"
    assert numbers_module._parse_service_and_key(
        f"rng:0:{uuid}", CB_RANGE_PREFIX, bot_settings
    ) == (0, uuid)
    assert numbers_module._parse_service_and_key(
        "rng:1:n:deadbeef", CB_RANGE_PREFIX, bot_settings
    ) == (1, "n:deadbeef")
    assert numbers_module._parse_service_and_key(
        "chg:2:n:deadbeef", CB_CHANGE_PREFIX, bot_settings
    ) == (2, "n:deadbeef")
    assert numbers_module._parse_service_and_key(
        "rng:9:n:deadbeef", CB_RANGE_PREFIX, bot_settings
    ) is None
    assert numbers_module._parse_service_and_key(
        "rng:x:n:deadbeef", CB_RANGE_PREFIX, bot_settings
    ) is None
    assert numbers_module._parse_service_and_key(
        "rng:0:", CB_RANGE_PREFIX, bot_settings
    ) is None
    assert numbers_module._parse_service_and_key(
        "rng:0", CB_RANGE_PREFIX, bot_settings
    ) is None
    assert numbers_module._parse_service_and_key(
        "wrong:0:n:deadbeef", CB_RANGE_PREFIX, bot_settings
    ) is None


# ─────────────────────────────────────────────────────────────────────────────
# Withdraw account normalisation
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("01712345678", "01712345678"),
        ("01712-345678", "01712345678"),
        ("+8801712345678", "01712345678"),
        ("8801712345678", "01712345678"),
        ("1712345678", "01712345678"),
        (" 01912345678 ", "01912345678"),
    ],
)
def test_normalise_bd_mobile_numbers(raw: str, expected: str) -> None:
    account, error = balance_module._normalise_account(WithdrawMethod.BKASH, raw)
    assert account == expected
    assert error is None
    account_n, error_n = balance_module._normalise_account(WithdrawMethod.NAGAD, raw)
    assert account_n == expected
    assert error_n is None


@pytest.mark.parametrize(
    "raw",
    ["", "01212345678", "0171234567", "017123456789", "abc", "01712 3456789"],
)
def test_normalise_bd_mobile_rejects_invalid(raw: str) -> None:
    account, error = balance_module._normalise_account(WithdrawMethod.BKASH, raw)
    assert account is None
    assert error is not None and "bKash" in error


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("user@example.com", "user@example.com"),
        ("  USER.name+tag@sub.example.co.uk ", "USER.name+tag@sub.example.co.uk"),
        ("123456789", "123456789"),
        ("myPayId123", "myPayId123"),
    ],
)
def test_normalise_binance_accounts(raw: str, expected: str) -> None:
    account, error = balance_module._normalise_account(WithdrawMethod.BINANCE, raw)
    assert account == expected
    assert error is None


@pytest.mark.parametrize("raw", ["", "ab", "bad!id", "user@", "@example.com", "a b c"])
def test_normalise_binance_rejects_invalid(raw: str) -> None:
    account, error = balance_module._normalise_account(WithdrawMethod.BINANCE, raw)
    assert account is None
    assert error is not None and "Binance" in error


# ─────────────────────────────────────────────────────────────────────────────
# Withdraw FSM handlers
# ─────────────────────────────────────────────────────────────────────────────
def _user(balance: str = "100.00", telegram_id: int = 555):
    return SimpleNamespace(
        telegram_id=telegram_id,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal(balance),
        total_otps=3,
        total_earned_bdt=Decimal("6.00"),
        is_banned=False,
    )


def _withdraw_state():
    return FakeState(
        {"method": WithdrawMethod.BKASH, "account_info": "01712345678"},
        state="WithdrawStates:entering_amount",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("amount_text", "expected_fragment"),
    [
        ("abc", "Invalid amount"),
        ("0", "Invalid amount"),
        ("49.99", "Below minimum"),
        ("100.01", "Insufficient balance"),
    ],
)
async def test_withdraw_amount_validation_rejects_bad_input(
    amount_text: str, expected_fragment: str, bot_settings, monkeypatch
) -> None:
    called = False

    async def fake_create(**kwargs):  # pragma: no cover - must not run
        nonlocal called
        called = True

    monkeypatch.setattr(balance_module.withdraw_repo, "create_withdraw_request", fake_create)
    message, sent = make_message(amount_text)
    state = _withdraw_state()
    session = FakeSession(scalar_results=[_user()])
    bot = FakeBot()

    await balance_module.withdraw_amount_input(
        message=message,
        state=state,
        session=session,
        user=_user(),
        settings=bot_settings,
        bot=bot,
    )

    assert called is False
    assert len(sent) == 1
    assert expected_fragment in sent[0]["text"]
    assert "wd:back:account" in [
        b.callback_data
        for row in sent[0]["reply_markup"].inline_keyboard
        for b in row
    ]
    assert state.cleared == 0
    assert bot.sent == []


@pytest.mark.asyncio
async def test_withdraw_amount_success_deducts_creates_request_and_notifies_admins(
    bot_settings, monkeypatch
) -> None:
    user = _user()
    request = SimpleNamespace(
        id=12,
        user_id=555,
        method=WithdrawMethod.BKASH,
        account_info="01712345678",
        amount_bdt=Decimal("60.0000"),
        status="pending",
        created_at=datetime(2026, 8, 27, 9, 14, 3, tzinfo=timezone.utc),
    )
    captured: dict = {}

    async def fake_create(session, **kwargs):
        captured["session"] = session
        captured.update(kwargs)
        return request, None

    notified: dict = {}

    async def fake_notify(bot, admin_ids, req, fresh_user):
        notified.update({"bot": bot, "admin_ids": admin_ids, "request": req, "user": fresh_user})
        return [(111, 1)]

    monkeypatch.setattr(balance_module.withdraw_repo, "create_withdraw_request", fake_create)
    monkeypatch.setattr(balance_module, "notify_admins_withdraw", fake_notify)

    message, sent = make_message("60")
    state = _withdraw_state()
    session = FakeSession(scalar_results=[user, user])
    bot = FakeBot()

    await balance_module.withdraw_amount_input(
        message=message,
        state=state,
        session=session,
        user=user,
        settings=bot_settings,
        bot=bot,
    )

    assert captured["user_id"] == 555
    assert captured["method"] == WithdrawMethod.BKASH
    assert captured["account_info"] == "01712345678"
    assert captured["amount_bdt"] == Decimal("60.00")
    assert captured["min_withdraw_bdt"] == Decimal("50.0000")
    assert state.cleared == 1
    assert state.data == {}

    assert len(sent) == 1
    assert "Withdrawal Request Submitted" in sent[0]["text"]
    assert "#12" in sent[0]["text"]
    assert "60.00 BDT" in sent[0]["text"]
    callbacks = [
        b.callback_data for row in sent[0]["reply_markup"].inline_keyboard for b in row
    ]
    assert "wd:history" in callbacks
    assert "nav:balance" in callbacks

    assert notified["bot"] is bot
    assert notified["admin_ids"] == (111, 222)
    assert notified["request"] is request
    assert notified["user"] is user


@pytest.mark.asyncio
async def test_withdraw_amount_handles_repo_rejection_without_clearing_state(
    bot_settings, monkeypatch
) -> None:
    async def fake_create(session, **kwargs):
        return None, ERR_INSUFFICIENT_BALANCE

    monkeypatch.setattr(balance_module.withdraw_repo, "create_withdraw_request", fake_create)
    message, sent = make_message("60")
    state = _withdraw_state()
    session = FakeSession(scalar_results=[_user(balance="100.00")])

    await balance_module.withdraw_amount_input(
        message=message,
        state=state,
        session=session,
        user=_user(),
        settings=bot_settings,
        bot=FakeBot(),
    )

    assert state.cleared == 0
    assert "Insufficient balance" in sent[0]["text"]

    async def below_min(session, **kwargs):
        return None, ERR_BELOW_MINIMUM

    monkeypatch.setattr(balance_module.withdraw_repo, "create_withdraw_request", below_min)
    message2, sent2 = make_message("60")
    await balance_module.withdraw_amount_input(
        message=message2,
        state=state,
        session=FakeSession(scalar_results=[_user()]),
        user=_user(),
        settings=bot_settings,
        bot=FakeBot(),
    )
    assert "Below minimum" in sent2[0]["text"]


@pytest.mark.asyncio
async def test_withdraw_amount_non_text_prompts_again(bot_settings) -> None:
    message, sent = make_message(None)
    state = _withdraw_state()
    await balance_module.withdraw_amount_input(
        message=message,
        state=state,
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
        bot=FakeBot(),
    )
    assert "Please send the amount as a number" in sent[0]["text"]
    assert state.cleared == 0


@pytest.mark.asyncio
async def test_withdraw_amount_missing_state_data_expires_session(
    bot_settings, monkeypatch
) -> None:
    user = _user()
    session = FakeSession(scalar_results=[user, Decimal("0"), Decimal("0")])
    message, sent = make_message("60")
    state = FakeState({})

    await balance_module.withdraw_amount_input(
        message=message,
        state=state,
        session=session,
        user=user,
        settings=bot_settings,
        bot=FakeBot(),
    )
    assert state.cleared == 1
    assert "withdrawal session expired" in sent[0]["text"]
    assert "Your Wallet" in sent[0]["text"]
    assert "100.00 BDT" in sent[0]["text"]


@pytest.mark.asyncio
async def test_withdraw_account_input_validates_then_advances_to_amount(
    bot_settings, monkeypatch
) -> None:
    user = _user()
    message, sent = make_message("+880 1712-345678")
    state = FakeState(
        {"method": WithdrawMethod.NAGAD, "account_info": None},
        state="WithdrawStates:entering_account",
    )
    session = FakeSession(scalar_results=[user])

    await balance_module.withdraw_account_input(
        message=message,
        state=state,
        session=session,
        user=user,
        settings=bot_settings,
    )
    assert state.state == balance_module.WithdrawStates.entering_amount
    assert state.data["account_info"] == "01712345678"
    assert "Step 3 of 3" in sent[0]["text"]
    assert "01712345678" in sent[0]["text"]
    back_callbacks = [
        b.callback_data for row in sent[0]["reply_markup"].inline_keyboard for b in row
    ]
    assert "wd:back:account" in back_callbacks


@pytest.mark.asyncio
async def test_withdraw_account_input_rejects_invalid_number(bot_settings) -> None:
    message, sent = make_message("12345")
    state = FakeState(
        {"method": WithdrawMethod.BKASH, "account_info": None},
        state="WithdrawStates:entering_account",
    )
    await balance_module.withdraw_account_input(
        message=message,
        state=state,
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
    )
    assert state.state == "WithdrawStates:entering_account"
    assert "valid <b>bKash</b>" in sent[0]["text"]


@pytest.mark.asyncio
async def test_withdraw_start_blocks_when_balance_below_minimum(bot_settings) -> None:
    callback, answered = make_callback("wd:start")
    state = FakeState()
    session = FakeSession(scalar_results=[_user(balance="10.00")])

    await balance_module.cb_withdraw_start(
        call=callback,
        state=state,
        session=session,
        user=_user(balance="10.00"),
        settings=bot_settings,
    )

    assert answered[0]["show_alert"] is True
    assert "at least 50.00 BDT" in answered[0]["text"]
    assert "10.00 BDT" in answered[0]["text"]
    assert state.state is None


@pytest.mark.asyncio
async def test_withdraw_start_opens_method_selection(bot_settings) -> None:
    from tests.helpers import make_editable_message

    editable, edits = make_editable_message()
    callback, answered = make_callback("wd:start", message=editable)
    state = FakeState()
    session = FakeSession(scalar_results=[_user(balance="100.00")])

    await balance_module.cb_withdraw_start(
        call=callback,
        state=state,
        session=session,
        user=_user(balance="100.00"),
        settings=bot_settings,
    )

    assert state.state == balance_module.WithdrawStates.choosing_method
    assert "Step 1 of 3" in edits[0]["text"]
    assert "100.00 BDT" in edits[0]["text"]
    method_callbacks = [
        b.callback_data
        for row in edits[0]["reply_markup"].inline_keyboard
        for b in row
    ]
    assert "wd:method:bKash" in method_callbacks
    assert "wd:method:Nagad" in method_callbacks
    assert "wd:method:Binance" in method_callbacks
    assert answered[0]["show_alert"] is False


# ─────────────────────────────────────────────────────────────────────────────
# Support flow
# ─────────────────────────────────────────────────────────────────────────────
def _ticket(
    ticket_id: int = 5,
    user_id: int = 555,
    status: str = "open",
    message_text: str = "I need help with my number",
):
    return SimpleNamespace(
        id=ticket_id,
        user_id=user_id,
        message_text=message_text,
        status=status,
        created_at=datetime(2026, 8, 27, 9, 14, 3, tzinfo=timezone.utc),
    )


@pytest.mark.asyncio
async def test_support_message_creates_ticket_and_notifies_admins(
    bot_settings, monkeypatch
) -> None:
    created: dict = {}
    notified: dict = {}
    admin_msg_ids: list[tuple] = []

    async def fake_create(session, **kwargs):
        created.update(kwargs)
        return _ticket(message_text=kwargs["message_text"])

    async def fake_send_admin(bot, admin_ids, text, reply_markup=None):
        notified.update(
            {"bot": bot, "admin_ids": admin_ids, "text": text, "markup": reply_markup}
        )
        return [(111, 99), (222, 100)]

    async def fake_set_admin_msg(session, ticket_id, admin_message_id):
        admin_msg_ids.append((ticket_id, admin_message_id))

    async def no_pending(session, user_id):
        return None

    monkeypatch.setattr(
        support_module.support_repo, "get_pending_ticket_for_user", no_pending
    )
    monkeypatch.setattr(support_module.support_repo, "create_ticket", fake_create)
    monkeypatch.setattr(support_module, "send_admin_message", fake_send_admin)
    monkeypatch.setattr(support_module.support_repo, "set_admin_message_id", fake_set_admin_msg)

    message, sent = make_message("  My number is not receiving OTP  ", message_id=77)
    state = FakeState(state="SupportStates:waiting_message")
    session = FakeSession()
    bot = FakeBot()

    await support_module.support_message_input(
        message=message,
        state=state,
        session=session,
        user=_user(),
        settings=bot_settings,
        bot=bot,
    )

    assert created["user_id"] == 555
    assert created["message_text"] == "My number is not receiving OTP"
    assert created["user_message_id"] == 77
    assert notified["admin_ids"] == (111, 222)
    assert "New Support Ticket #5" in notified["text"]
    assert "My number is not receiving OTP" in notified["text"]
    button = notified["markup"].inline_keyboard[0][0]
    assert button.text == "Reply"
    assert button.callback_data == "support_reply:5:555"
    assert admin_msg_ids == [(5, 99)]
    assert state.cleared == 1
    assert "Support Ticket Submitted" in sent[0]["text"]
    assert "#5" in sent[0]["text"]


@pytest.mark.asyncio
async def test_support_message_rejects_non_text(bot_settings, monkeypatch) -> None:
    called = False

    async def fake_create(session, **kwargs):  # pragma: no cover - must not run
        nonlocal called
        called = True

    async def no_pending(session, user_id):
        return None

    monkeypatch.setattr(
        support_module.support_repo, "get_pending_ticket_for_user", no_pending
    )
    monkeypatch.setattr(support_module.support_repo, "create_ticket", fake_create)
    message, sent = make_message(None)
    state = FakeState(state="SupportStates:waiting_message")

    await support_module.support_message_input(
        message=message,
        state=state,
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
        bot=FakeBot(),
    )

    assert called is False
    assert "Send a text message or attach" in sent[0]["text"]
    assert state.cleared == 0


@pytest.mark.asyncio
async def test_admin_start_reply_rejects_non_admins(bot_settings) -> None:
    callback, answered = make_callback("support_reply:7:555", user_id=555)
    state = FakeState()

    await support_module.cb_admin_start_reply(
        call=callback, state=state, session=FakeSession(), settings=bot_settings
    )
    assert answered[0]["show_alert"] is True
    assert "Admins only" in answered[0]["text"]
    assert state.state is None


@pytest.mark.asyncio
async def test_admin_start_reply_activates_reply_mode(bot_settings, monkeypatch) -> None:
    ticket = _ticket(ticket_id=7)
    target = _user()
    called: list[tuple] = []

    async def fake_get_ticket(session, ticket_id):
        called.append((session, ticket_id))
        return ticket

    monkeypatch.setattr(support_module.support_repo, "get_ticket", fake_get_ticket)
    bot = FakeBot()
    callback, answered = make_callback(
        "support_reply:7:555", user_id=111, bot=bot
    )
    state = FakeState()
    session = FakeSession(get_results={(DBUser, 555): target})

    await support_module.cb_admin_start_reply(
        call=callback, state=state, session=session, settings=bot_settings
    )

    assert state.state == SupportReplyStates.waiting_reply
    assert state.data == {"ticket_id": 7, "user_id": 555}
    assert len(bot.sent) == 1
    prompt = bot.sent[0]
    assert prompt["chat_id"] == 111
    assert "Replying to Ticket #7" in prompt["text"]
    assert "Test User (@tester)" in prompt["text"]
    cancel_button = prompt["reply_markup"].inline_keyboard[0][0]
    assert cancel_button.callback_data == "support_reply:cancel"
    assert "Reply mode active" in answered[0]["text"]


@pytest.mark.asyncio
async def test_admin_start_reply_rejects_invalid_payloads(bot_settings, monkeypatch) -> None:
    async def fail_get_ticket(session, ticket_id):  # pragma: no cover - must not run
        raise AssertionError("ticket lookup must not happen for invalid payloads")

    monkeypatch.setattr(support_module.support_repo, "get_ticket", fail_get_ticket)
    for data in ("support_reply:cancel:extra", "support_reply:x:555", "support_reply:1"):
        callback, answered = make_callback(data, user_id=111)
        state = FakeState()
        await support_module.cb_admin_start_reply(
            call=callback, state=state, session=FakeSession(), settings=bot_settings
        )
        assert answered[0]["show_alert"] is True
        assert "Invalid reply button" in answered[0]["text"]
        assert state.state is None


@pytest.mark.asyncio
async def test_admin_start_reply_rejects_ticket_mismatch_and_replied(bot_settings, monkeypatch) -> None:
    callback, answered = make_callback("support_reply:7:555", user_id=111)
    state = FakeState()

    async def wrong_user(session, ticket_id):
        return _ticket(ticket_id=7, user_id=999)

    monkeypatch.setattr(support_module.support_repo, "get_ticket", wrong_user)
    await support_module.cb_admin_start_reply(
        call=callback, state=state, session=FakeSession(), settings=bot_settings
    )
    assert "not found" in answered[0]["text"].lower()
    assert state.state is None

    async def already_replied(session, ticket_id):
        return _ticket(ticket_id=7, status="replied")

    monkeypatch.setattr(support_module.support_repo, "get_ticket", already_replied)
    callback2, answered2 = make_callback("support_reply:7:555", user_id=111)
    await support_module.cb_admin_start_reply(
        call=callback2, state=state, session=FakeSession(), settings=bot_settings
    )
    assert "already been replied" in answered2[0]["text"]
    assert state.state is None


@pytest.mark.asyncio
async def test_admin_reply_delivers_to_user_and_marks_ticket_replied(
    bot_settings, monkeypatch
) -> None:
    ticket = _ticket(ticket_id=7)
    marked: list[int] = []

    async def fake_get_ticket(session, ticket_id):
        return ticket

    async def fake_mark(session, ticket_id):
        marked.append(ticket_id)

    monkeypatch.setattr(support_module.support_repo, "get_ticket", fake_get_ticket)
    monkeypatch.setattr(support_module.support_repo, "mark_replied", fake_mark)

    message, sent = make_message("Hello <user>, issue fixed & checked", user_id=111)
    state = FakeState(
        {"ticket_id": 7, "user_id": 555},
        state="SupportReplyStates:waiting_reply",
    )
    bot = FakeBot()

    await support_module.admin_reply_input(
        message=message,
        state=state,
        session=FakeSession(),
        settings=bot_settings,
        bot=bot,
    )

    assert len(bot.sent) == 1
    delivered = bot.sent[0]
    assert delivered["chat_id"] == 555
    assert delivered["parse_mode"] == "HTML"
    assert "Ticket #7" in delivered["text"]
    assert "Hello &lt;user&gt;, issue fixed &amp; checked" in delivered["text"]
    assert marked == [7]
    assert state.cleared == 1
    assert "Reply delivered" in sent[0]["text"]
    assert "#7" in sent[0]["text"]


@pytest.mark.asyncio
async def test_admin_reply_blocked_user_keeps_ticket_open(
    bot_settings, monkeypatch
) -> None:
    ticket = _ticket(ticket_id=7)
    marked: list[int] = []

    async def fake_get_ticket(session, ticket_id):
        return ticket

    async def fake_mark(session, ticket_id):  # pragma: no cover - must not run
        marked.append(ticket_id)

    monkeypatch.setattr(support_module.support_repo, "get_ticket", fake_get_ticket)
    monkeypatch.setattr(support_module.support_repo, "mark_replied", fake_mark)

    message, sent = make_message("Reply text", user_id=111)
    state = FakeState({"ticket_id": 7, "user_id": 555})
    bot = FakeBot(forbidden_chats={555})

    await support_module.admin_reply_input(
        message=message,
        state=state,
        session=FakeSession(),
        settings=bot_settings,
        bot=bot,
    )

    assert marked == []
    assert state.cleared == 1
    assert "Could not deliver" in sent[0]["text"]
    assert "remains open" in sent[0]["text"]


@pytest.mark.asyncio
async def test_admin_reply_rejects_non_admin_sender(bot_settings, monkeypatch) -> None:
    async def fail_get_ticket(session, ticket_id):  # pragma: no cover - must not run
        raise AssertionError("must not fetch ticket for non-admin")

    monkeypatch.setattr(support_module.support_repo, "get_ticket", fail_get_ticket)
    message, sent = make_message("pretending to reply", user_id=555)
    state = FakeState({"ticket_id": 7, "user_id": 555})
    bot = FakeBot()

    await support_module.admin_reply_input(
        message=message,
        state=state,
        session=FakeSession(),
        settings=bot_settings,
        bot=bot,
    )
    assert state.cleared == 1
    assert bot.sent == []
    assert "Admins only" in sent[0]["text"]


@pytest.mark.asyncio
async def test_admin_reply_expired_state_and_non_text(bot_settings, monkeypatch) -> None:
    message, sent = make_message("reply", user_id=111)
    state = FakeState({})
    bot = FakeBot()
    await support_module.admin_reply_input(
        message=message,
        state=state,
        session=FakeSession(),
        settings=bot_settings,
        bot=bot,
    )
    assert state.cleared == 1
    assert "Reply session expired" in sent[0]["text"]
    assert bot.sent == []

    # Non-text input while state is valid asks for text and keeps the state.
    non_text, sent2 = make_message(None, user_id=111)
    state2 = FakeState({"ticket_id": 7, "user_id": 555})
    await support_module.admin_reply_input(
        message=non_text,
        state=state2,
        session=FakeSession(),
        settings=bot_settings,
        bot=FakeBot(),
    )
    assert state2.cleared == 0
    assert "send your reply as text" in sent2[0]["text"]


@pytest.mark.asyncio
async def test_support_cancel_callbacks(bot_settings) -> None:
    editable, edits = make_editable_message(chat_id=111)
    callback, answered = make_callback(
        "support_reply:cancel", user_id=111, message=editable
    )
    state = FakeState({"ticket_id": 7, "user_id": 555})

    await support_module.cb_admin_reply_cancel(
        call=callback, state=state, settings=bot_settings
    )
    assert state.cleared == 1
    assert "Reply cancelled" in edits[0]["text"]
    assert answered[0]["text"] is None

    user_bot = FakeBot()
    callback_user, answered_user = make_callback(
        "support:cancel", user_id=555, bot=user_bot
    )
    await support_module.cb_support_cancel(call=callback_user, state=state)
    assert state.cleared == 2
    assert len(user_bot.sent) == 1
    assert "Main Menu" in user_bot.sent[0]["text"]


@pytest.mark.asyncio
async def test_support_reply_cancel_rejects_non_admin(bot_settings) -> None:
    callback, answered = make_callback("support_reply:cancel", user_id=555)
    state = FakeState()
    await support_module.cb_admin_reply_cancel(
        call=callback, state=state, settings=bot_settings
    )
    assert answered[0]["show_alert"] is True
    assert "Admins only" in answered[0]["text"]
    assert state.cleared == 0


# ─────────────────────────────────────────────────────────────────────────────
# Error handler
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_error_handler_logs_and_returns_true(caplog) -> None:
    event = ErrorEvent(update=Update(update_id=1), exception=RuntimeError("boom"))
    with caplog.at_level(logging.ERROR, logger="app.user_bot.handlers.fallback"):
        result = await fallback_module.error_handler(event)
    assert result is True
    assert any("Unhandled update error: boom" in record.getMessage() for record in caplog.records)
    assert any(record.exc_info for record in caplog.records)
