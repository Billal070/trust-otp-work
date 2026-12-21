"""Direct handler tests for the Get Number flow and persistent-menu handlers."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from aiogram.types import ReplyKeyboardMarkup

from app.db.repositories.number_repo import RangeOption
from app.user_bot.handlers import menu as menu_module
from app.user_bot.handlers import numbers as numbers_module
from app.user_bot.states import SupportStates
from tests.helpers import FakeSession, FakeState, make_callback, make_editable_message, make_message

UUID = "0f8b4a1e-6c2d-4a77-9d31-2b5e8c9a4f10"


def _user():
    return SimpleNamespace(
        telegram_id=555,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal("100.00"),
        total_otps=3,
        total_earned_bdt=Decimal("6.00"),
        is_banned=False,
    )


def _option(key: str = UUID, name: str = "UK Mobile", count: int = 2) -> RangeOption:
    return RangeOption(
        key=key,
        range_name=name,
        range_id=None if key.startswith("n:") else key,
        available_count=count,
    )


def _number(msisdn: str = "447700900123", range_name: str = "UK Mobile"):
    return SimpleNamespace(msisdn=msisdn, range_name=range_name)


def _callbacks(markup) -> list[str]:
    return [
        b.callback_data
        for row in markup.inline_keyboard
        for b in row
        if b.callback_data
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Service → Range → Number
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_select_service_shows_ranges(bot_settings, monkeypatch) -> None:
    options = [_option(UUID, "UK Mobile", 2), _option("n:deadbeef", "Local Range", 5)]
    requested: list[tuple] = []

    async def fake_ranges(session, service_name):
        requested.append(service_name)
        return options

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fake_ranges)
    editable, edits = make_editable_message()
    callback, answered = make_callback("svc:0", message=editable)
    state = FakeState(state="some:old:state")

    await numbers_module.cb_select_service(
        call=callback, state=state, session=FakeSession(), settings=bot_settings
    )

    assert requested == ["Facebook"]
    assert state.cleared == 1
    assert edits[0]["text"] == "🗺️ <b>Select Country for: Facebook:</b>"
    assert "rng:0:" + UUID in _callbacks(edits[0]["reply_markup"])
    assert "rng:0:n:deadbeef" in _callbacks(edits[0]["reply_markup"])
    assert "svc:list" in _callbacks(edits[0]["reply_markup"])
    assert answered[0]["show_alert"] is False


@pytest.mark.asyncio
async def test_select_service_rejects_out_of_range_index(bot_settings, monkeypatch) -> None:
    async def fail_ranges(session, service_name):  # pragma: no cover - must not run
        raise AssertionError("must not query ranges")

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fail_ranges)
    callback, answered = make_callback("svc:9")
    await numbers_module.cb_select_service(
        call=callback, state=FakeState(), session=FakeSession(), settings=bot_settings
    )
    assert answered[0]["show_alert"] is True
    assert "no longer available" in answered[0]["text"]


@pytest.mark.asyncio
async def test_country_callback_returns_to_same_service_grid(
    bot_settings, monkeypatch
) -> None:
    requested: list[str] = []

    async def fake_ranges(session, service_name):
        requested.append(service_name)
        return [_option(UUID, "UK Mobile", 2), _option("n:aa", "Local", 1)]

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fake_ranges)
    editable, edits = make_editable_message()
    callback, answered = make_callback("ctry:1", message=editable)
    state = FakeState(state="some:state")

    await numbers_module.cb_country(
        call=callback,
        state=state,
        session=FakeSession(),
        settings=bot_settings,
    )
    assert requested == ["WhatsApp"]
    assert state.cleared == 1
    assert edits[0]["text"] == "🗺️ <b>Select Country for: WhatsApp:</b>"
    rows = edits[0]["reply_markup"].inline_keyboard
    assert [b.callback_data for b in rows[0]] == ["rng:1:" + UUID, "rng:1:n:aa"]
    assert rows[-1][0].text == "BACK"
    assert rows[-1][0].callback_data == "svc:list"
    assert answered[0]["show_alert"] is False

    bad_cb, bad_answered = make_callback("ctry:99")
    await numbers_module.cb_country(
        call=bad_cb,
        state=FakeState(),
        session=FakeSession(),
        settings=bot_settings,
    )
    assert bad_answered[0]["show_alert"] is True


@pytest.mark.asyncio
async def test_view_otp_without_configured_url_alerts() -> None:
    callback, answered = make_callback("otp:view")
    await numbers_module.cb_view_otp(call=callback)
    assert answered[0]["show_alert"] is True
    assert "not configured" in answered[0]["text"]


@pytest.mark.asyncio
async def test_select_range_allocates_and_shows_number_card(bot_settings, monkeypatch) -> None:
    option = _option(UUID)
    allocated: dict = {}

    async def fake_ranges(session, service_name):
        return [option]

    async def fake_request(session, **kwargs):
        allocated.update(kwargs)
        return [_number()]

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fake_ranges)
    monkeypatch.setattr(numbers_module.number_repo, "request_numbers", fake_request)

    editable, edits = make_editable_message()
    callback, answered = make_callback(f"rng:0:{UUID}", message=editable)
    state = FakeState(state="some:old:state")
    session = FakeSession()

    await numbers_module.cb_select_range(
        call=callback,
        state=state,
        session=session,
        user=_user(),
        settings=bot_settings,
    )

    assert allocated == {
        "user_id": 555,
        "service_name": "Facebook",
        "range_key": UUID,
        "range_name": "UK Mobile",
        "count": 3,
    }
    assert state.cleared == 1
    card = edits[0]["text"]
    assert "<b>Facebook</b>" in card
    assert "<b>UK Mobile</b>" in card
    assert "Waiting for OTP" in card
    assert "৳2.00" in card and "Per OTP" in card
    assert "Stay active &amp; keep earning!" in card
    assert _callbacks(edits[0]["reply_markup"]) == [
        "otp:view",
        "num:cc:toggle",
        f"chg:0:{UUID}",
        "ctry:0",
    ]
    assert answered[0]["show_alert"] is False
    assert "1 number(s) assigned" in (answered[0]["text"] or "")


@pytest.mark.asyncio
async def test_select_range_handles_local_fallback_range_key(bot_settings, monkeypatch) -> None:
    option = _option("n:deadbeef", "Local Range", 3)
    allocated: dict = {}

    async def fake_ranges(session, service_name):
        return [option]

    async def fake_request(session, **kwargs):
        allocated.update(kwargs)
        return [_number(range_name="Local Range")]

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fake_ranges)
    monkeypatch.setattr(numbers_module.number_repo, "request_numbers", fake_request)
    editable, edits = make_editable_message()
    callback, answered = make_callback("rng:1:n:deadbeef", message=editable)

    await numbers_module.cb_select_range(
        call=callback,
        state=FakeState(),
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
    )
    assert allocated["service_name"] == "WhatsApp"
    assert allocated["range_key"] == "n:deadbeef"
    assert allocated["range_name"] == "Local Range"
    assert _callbacks(edits[0]["reply_markup"]) == [
        "otp:view",
        "num:cc:toggle",
        "chg:1:n:deadbeef",
        "ctry:1",
    ]


@pytest.mark.asyncio
async def test_select_range_stale_range_refreshes_and_alerts(
    bot_settings, monkeypatch
) -> None:
    calls = {"ranges": 0, "request": 0}

    async def fake_ranges(session, service_name):
        calls["ranges"] += 1
        return [_option("n:other", "Other Range", 1)]

    async def fake_request(session, **kwargs):  # pragma: no cover - must not run
        calls["request"] += 1
        return _number()

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fake_ranges)
    monkeypatch.setattr(numbers_module.number_repo, "request_number", fake_request)
    editable, edits = make_editable_message()
    callback, answered = make_callback(f"rng:0:{UUID}", message=editable)

    await numbers_module.cb_select_range(
        call=callback,
        state=FakeState(),
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
    )
    assert calls == {"ranges": 1, "request": 0}
    assert answered[0]["show_alert"] is True
    assert "no longer available" in answered[0]["text"]
    assert "rng:0:n:other" in _callbacks(edits[0]["reply_markup"])


@pytest.mark.asyncio
async def test_select_range_when_allocation_returns_none_alerts(
    bot_settings, monkeypatch
) -> None:
    calls = {"ranges": 0}

    async def fake_ranges(session, service_name):
        calls["ranges"] += 1
        return [_option(UUID, count=max(0, 2 - calls["ranges"]))]

    async def fake_request(session, **kwargs):
        return []

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fake_ranges)
    monkeypatch.setattr(numbers_module.number_repo, "request_numbers", fake_request)
    editable, edits = make_editable_message()
    callback, answered = make_callback(f"rng:0:{UUID}", message=editable)

    await numbers_module.cb_select_range(
        call=callback,
        state=FakeState(),
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
    )
    assert calls["ranges"] == 2
    assert answered[0]["show_alert"] is True
    assert "No numbers are available" in answered[0]["text"]
    assert len(edits) == 1


@pytest.mark.asyncio
async def test_select_range_rejects_malformed_callback(bot_settings, monkeypatch) -> None:
    async def fail_ranges(session, service_name):  # pragma: no cover - must not run
        raise AssertionError("must not query ranges")

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fail_ranges)
    for data in ("rng:99:abc", "rng:0:", "rng:x:abc"):
        callback, answered = make_callback(data)
        await numbers_module.cb_select_range(
            call=callback,
            state=FakeState(),
            session=FakeSession(),
            user=_user(),
            settings=bot_settings,
        )
        assert answered[0]["show_alert"] is True
        assert "no longer available" in answered[0]["text"].lower()


# ─────────────────────────────────────────────────────────────────────────────
# Change number / release number
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_change_number_allocates_alternative(bot_settings, monkeypatch) -> None:
    option = _option("n:deadbeef", "Local Range", 4)
    allocated: dict = {}

    async def fake_ranges(session, service_name):
        return [option]

    async def fake_request(session, **kwargs):
        allocated.update(kwargs)
        return [_number("447700900999", "Local Range")]

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fake_ranges)
    monkeypatch.setattr(numbers_module.number_repo, "request_numbers", fake_request)
    editable, edits = make_editable_message()
    callback, answered = make_callback("chg:2:n:deadbeef", message=editable)
    state = FakeState()

    await numbers_module.cb_change_number(
        call=callback,
        state=state,
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
    )

    assert allocated["service_name"] == "Telegram"
    assert allocated["range_key"] == "n:deadbeef"
    assert allocated["count"] == 3
    assert state.cleared == 1
    assert "<b>Telegram</b>" in edits[0]["text"]
    assert "<b>Local Range</b>" in edits[0]["text"]
    assert _callbacks(edits[0]["reply_markup"]) == [
        "otp:view",
        "num:cc:toggle",
        "chg:2:n:deadbeef",
        "ctry:2",
    ]
    assert "Changed to 1 new number" in (answered[0]["text"] or "")


@pytest.mark.asyncio
async def test_change_number_without_alternative_keeps_current_lock(
    bot_settings, monkeypatch
) -> None:
    async def fake_ranges(session, service_name):
        return []

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fake_ranges)
    callback, answered = make_callback(f"chg:0:{UUID}")
    await numbers_module.cb_change_number(
        call=callback,
        state=FakeState(),
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
    )
    assert answered[0]["show_alert"] is True
    assert "No other numbers available" in answered[0]["text"]


@pytest.mark.asyncio
async def test_change_number_when_request_returns_none_alerts(bot_settings, monkeypatch) -> None:
    async def fake_ranges(session, service_name):
        return [_option(UUID)]

    async def fake_request(session, **kwargs):
        return []

    monkeypatch.setattr(numbers_module.number_repo, "get_available_ranges", fake_ranges)
    monkeypatch.setattr(numbers_module.number_repo, "request_numbers", fake_request)
    callback, answered = make_callback(f"chg:0:{UUID}")
    await numbers_module.cb_change_number(
        call=callback,
        state=FakeState(),
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
    )
    assert answered[0]["show_alert"] is True
    assert "No other numbers available" in answered[0]["text"]


@pytest.mark.asyncio
async def test_release_number(monkeypatch) -> None:
    async def fake_release(session, user_id):
        assert user_id == 555
        return 1

    monkeypatch.setattr(numbers_module.number_repo, "release_user_numbers", fake_release)
    editable, edits = make_editable_message()
    callback, answered = make_callback("rel:num", message=editable)
    state = FakeState()

    await numbers_module.cb_release_number(
        call=callback, state=state, session=FakeSession(), user=_user()
    )
    assert state.cleared == 1
    assert "Number Released" in edits[0]["text"]
    assert "svc:list" in _callbacks(edits[0]["reply_markup"])
    assert answered[0]["show_alert"] is False


@pytest.mark.asyncio
async def test_release_number_when_nothing_to_release(monkeypatch) -> None:
    async def fake_release(session, user_id):
        return 0

    monkeypatch.setattr(numbers_module.number_repo, "release_user_numbers", fake_release)
    editable, edits = make_editable_message()
    callback, answered = make_callback("rel:num", message=editable)

    await numbers_module.cb_release_number(
        call=callback, state=FakeState(), session=FakeSession(), user=_user()
    )
    assert "No Number Released" in edits[0]["text"]
    assert "svc:list" in _callbacks(edits[0]["reply_markup"])


# ─────────────────────────────────────────────────────────────────────────────
# Persistent menu + /start
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_cmd_start_sends_welcome_with_menu_and_inline_quick_start(
    bot_settings, monkeypatch
) -> None:
    updated_user = _user()
    updated_user.full_name = "New Name"
    profile_calls: list[dict] = []

    async def fake_update_profile(session, **kwargs):
        profile_calls.append(kwargs)
        return updated_user

    monkeypatch.setattr(menu_module.user_repo, "update_profile", fake_update_profile)
    message, sent = make_message("/start")
    state = FakeState(state="WithdrawStates:entering_amount", data={"method": "bKash"})

    await menu_module.cmd_start(
        message=message,
        state=state,
        session=FakeSession(),
        user=_user(),
        settings=bot_settings,
    )

    assert state.cleared == 1
    assert profile_calls[0]["telegram_id"] == 555
    assert profile_calls[0]["full_name"] == "Test"
    assert len(sent) == 2
    welcome, quickstart = sent

    assert "ᴡᴇʟᴄᴏᴍᴇ" in welcome["text"]
    assert "New Name" in welcome["text"]
    assert 'emoji-id="5247133031235329609"' in welcome["text"]
    assert isinstance(welcome["reply_markup"], ReplyKeyboardMarkup)
    layout = [[b.text for b in row] for row in welcome["reply_markup"].keyboard]
    assert layout == [
        ["𝗚𝗲𝘁 𝗡𝘂𝗺𝗯𝗲𝗿"],
        ["𝗟𝗶𝘃𝗲 𝗧𝗿𝗮𝗳𝗳𝗶𝗰", "𝗟𝗲𝗮𝗱𝗲𝗿𝗯𝗼𝗮𝗿𝗱"],
        ["𝗕𝗮𝗹𝗮𝗻𝗰𝗲", "𝗥𝗲𝗳𝗲𝗿"],
        ["𝗕𝗼𝗻𝘂𝘀", "𝗦𝘂𝗽𝗽𝗼𝗿𝘁"],
    ]
    assert "svc:0" in _callbacks(quickstart["reply_markup"])
    assert quickstart["reply_markup"].inline_keyboard[0][0].text == "Facebook"
    assert all(
        "Select Service" not in item.get("text", "") for item in sent
    )


@pytest.mark.asyncio
async def test_menu_get_number_sends_services_keyboard(bot_settings) -> None:
    message, sent = make_message("➡️ Get Number")
    state = FakeState(state="WithdrawStates:entering_account")
    await menu_module.menu_get_number(message=message, state=state, settings=bot_settings)

    assert state.cleared == 1
    assert "Step 1 of 2" in sent[0]["text"]
    assert _callbacks(sent[0]["reply_markup"]) == [
        "svc:0",
        "svc:1",
        "svc:2",
        "nav:home",
    ]


@pytest.mark.asyncio
async def test_menu_support_enters_support_state() -> None:
    message, sent = make_message("🔴 Support")
    state = FakeState(state="WithdrawStates:entering_amount")
    await menu_module.menu_support(message=message, state=state)

    assert state.state == SupportStates.waiting_message
    assert "Support Center" in sent[0]["text"]
    assert _callbacks(sent[0]["reply_markup"]) == ["support:cancel"]


@pytest.mark.asyncio
async def test_menu_live_traffic_clears_state_and_sends_traffic(
    bot_settings, monkeypatch
) -> None:
    delivered: list[tuple] = []

    async def fake_traffic(message, session, settings):
        delivered.append((message, session, settings))

    monkeypatch.setattr(menu_module, "send_live_traffic", fake_traffic)
    message, _ = make_message("📊 Live Traffic")
    state = FakeState(state="WithdrawStates:entering_amount")
    session = FakeSession()

    await menu_module.menu_live_traffic(
        message=message,
        state=state,
        session=session,
        settings=bot_settings,
    )
    assert state.cleared == 1
    assert delivered == [(message, session, bot_settings)]


@pytest.mark.asyncio
async def test_menu_balance_clears_state(bot_settings, monkeypatch) -> None:
    delivered: list[tuple] = []

    async def fake_dashboard(message, session, user, settings):
        delivered.append((message, session, user, settings))

    monkeypatch.setattr(menu_module, "send_wallet_dashboard", fake_dashboard)
    message, _ = make_message("💰 Balance", user_id=555)
    state = FakeState(state="WithdrawStates:entering_amount")
    session = FakeSession()
    user = _user()

    await menu_module.menu_balance(
        message=message,
        state=state,
        session=session,
        user=user,
        settings=bot_settings,
    )
    assert state.cleared == 1
    assert delivered == [(message, session, user, bot_settings)]


@pytest.mark.asyncio
async def test_menu_leaderboard_clears_state(monkeypatch) -> None:
    delivered: list[tuple] = []

    async def fake_send(message, session):
        delivered.append((message, session))

    monkeypatch.setattr(menu_module, "send_weekly_leaderboard", fake_send)
    message, _ = make_message("🏆 Leaderboard")
    state = FakeState(state="WithdrawStates:entering_amount")
    session = FakeSession()

    await menu_module.menu_leaderboard(
        message=message, state=state, session=session, user=_user()
    )
    assert state.cleared == 1
    assert delivered == [(message, session)]


def _async_return(value):
    async def fake(*args, **kwargs):
        return value

    return fake
