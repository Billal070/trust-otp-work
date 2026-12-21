"""Keyboards, screen builders and callback-data safety tests."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.db.models import WithdrawMethod
from app.emojis import plain_button_text
from app.db.repositories.number_repo import RangeOption
from app.user_bot import views
from app.user_bot.constants import (
    BTN_BACK,
    BTN_CHANGE_NUMBER,
    BTN_GET_NUMBER,
    BTN_LIVE_TRAFFIC,
    BTN_BALANCE,
    BTN_BONUS,
    BTN_LEADERBOARD,
    BTN_REFER,
    BTN_RELEASE_NUMBER,
    BTN_REPLY,
    BTN_SELECT_SERVICE,
    BTN_SUPPORT,
    BTN_VIEW_OTP,
    BTN_WITHDRAW,
    BTN_WITHDRAW_HISTORY,
    CB_HOME,
    CB_NAV_BALANCE,
    CB_RELEASE,
    CB_SERVICES,
    CB_SUPPORT_REPLY_CANCEL,
    CB_WITHDRAW_BACK_ACCOUNT,
    CB_WITHDRAW_BACK_METHOD,
    CB_WITHDRAW_CANCEL,
    CB_WITHDRAW_HISTORY,
    CB_WITHDRAW_HISTORY_REFRESH,
    CB_WITHDRAW_START,
)
from app.user_bot.keyboards import inline as kb
from app.user_bot.keyboards.reply import main_menu_keyboard


def _rows(markup):
    return [[(b.text, b.callback_data) for b in row] for row in markup.inline_keyboard]


def _all_callbacks(markup) -> list[str]:
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data is not None
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Reply keyboard
# ─────────────────────────────────────────────────────────────────────────────
def test_main_menu_keyboard_matches_required_layout() -> None:
    markup = main_menu_keyboard()
    labels = [[button.text for button in row] for row in markup.keyboard]
    assert labels == [
        ["𝗚𝗲𝘁 𝗡𝘂𝗺𝗯𝗲𝗿"],
        ["𝗟𝗶𝘃𝗲 𝗧𝗿𝗮𝗳𝗳𝗶𝗰", "𝗟𝗲𝗮𝗱𝗲𝗿𝗯𝗼𝗮𝗿𝗱"],
        ["𝗕𝗮𝗹𝗮𝗻𝗰𝗲", "𝗥𝗲𝗳𝗲𝗿"],
        ["𝗕𝗼𝗻𝘂𝘀", "𝗦𝘂𝗽𝗽𝗼𝗿𝘁"],
    ]
    # Every button still routes to the same ASCII handler text.
    assert [
        [plain_button_text(text) for text in row] for row in labels
    ] == [
        ["Get Number"],
        ["Live Traffic", "Leaderboard"],
        ["Balance", "Refer"],
        ["Bonus", "Support"],
    ]
    assert markup.is_persistent is False
    assert markup.resize_keyboard is True
    assert markup.one_time_keyboard is False
    styles = {
        plain_button_text(button.text): button.style
        for row in markup.keyboard
        for button in row
    }
    assert styles == {
        plain_button_text(BTN_GET_NUMBER): "primary",
        plain_button_text(BTN_LIVE_TRAFFIC): "primary",
        plain_button_text(BTN_BALANCE): "success",
        plain_button_text(BTN_SUPPORT): "success",
        plain_button_text(BTN_LEADERBOARD): "primary",
        plain_button_text(BTN_REFER): "primary",
        plain_button_text(BTN_BONUS): "success",
    }
    refer_button = markup.keyboard[2][1]
    assert refer_button.icon_custom_emoji_id == "5193063022226086560"
    flat = [text for row in labels for text in row]
    assert not any("2FA" in text or "Bulk" in text for text in flat)


# ─────────────────────────────────────────────────────────────────────────────
# Inline keyboards
# ─────────────────────────────────────────────────────────────────────────────
def test_home_and_services_keyboards() -> None:
    assert _rows(kb.home_keyboard()) == [
        [(plain_button_text(BTN_SELECT_SERVICE), CB_SERVICES)]
    ]

    markup = kb.services_keyboard(("Facebook", "Instagram", "Telegram"))
    rows = _rows(markup)
    # Exact stored service names: no automatic 📱 (or any) emoji prefix.
    assert [row[0][0] for row in rows[:-1]] == [
        "Facebook",
        "Instagram",
        "Telegram",
    ]
    assert rows[0][0][1] == "svc:0"
    assert rows[1][0][1] == "svc:1"
    assert rows[2][0][1] == "svc:2"
    assert rows[-1] == [(plain_button_text(BTN_BACK), CB_HOME)]
    assert markup.inline_keyboard[0][0].style == "primary"
    assert markup.inline_keyboard[-1][0].style == "danger"
    assert max(len(c.encode()) for c in _all_callbacks(markup)) <= 64


def test_ranges_keyboard_supports_uuid_and_local_range_keys() -> None:
    options = [
        RangeOption(
            key="0f8b4a1e-6c2d-4a77-9d31-2b5e8c9a4f10",
            range_name="UK Mobile",
            range_id="0f8b4a1e-6c2d-4a77-9d31-2b5e8c9a4f10",
            available_count=12,
        ),
        RangeOption(
            key="n:deadbeef",
            range_name="Local Fallback Range With A Very Long Name Indeed",
            range_id=None,
            available_count=3,
        ),
    ]
    markup = kb.ranges_keyboard(
        1, options, {"UK Mobile": "🇬🇧 United Kingdom", "Local Fallback Range With A Very Long Name Indeed": "🇺🇸 USA"}
    )
    rows = _rows(markup)
    assert rows[0][0][1] == "rng:1:0f8b4a1e-6c2d-4a77-9d31-2b5e8c9a4f10"
    assert rows[0][1][1] == "rng:1:n:deadbeef"
    assert rows[0][0][0] == "United Kingdom • 0.00৳"
    assert rows[0][1][0] == "USA • 0.00৳"
    assert len(rows[0][1][0]) <= 48
    assert rows[-1] == [("BACK", CB_SERVICES)]
    assert markup.inline_keyboard[0][0].style == "primary"
    assert markup.inline_keyboard[0][1].style == "primary"
    assert markup.inline_keyboard[-1][0].style == "danger"
    assert max(len(c.encode()) for c in _all_callbacks(markup)) <= 64


def test_number_keyboard_has_change_release_and_back() -> None:
    rows = _rows(kb.number_keyboard(0, "n:deadbeef"))
    assert rows[0] == [
        (plain_button_text(BTN_CHANGE_NUMBER), "chg:0:n:deadbeef")
    ]
    assert rows[1] == [(plain_button_text(BTN_RELEASE_NUMBER), CB_RELEASE)]
    assert rows[2] == [(plain_button_text(BTN_BACK), CB_SERVICES)]

    rows_uuid = _rows(
        kb.number_keyboard(2, "0f8b4a1e-6c2d-4a77-9d31-2b5e8c9a4f10")
    )
    assert rows_uuid[0][0][1] == "chg:2:0f8b4a1e-6c2d-4a77-9d31-2b5e8c9a4f10"


def test_numbers_keyboard_tap_to_copy_flag_and_otp_url(bot_settings) -> None:
    from dataclasses import replace

    numbers = [
        SimpleNamespace(msisdn="8801496610532"),
        SimpleNamespace(msisdn="+8801712345678"),
    ]
    markup = kb.numbers_keyboard(
        1, "n:abc", numbers, bot_settings, display_label="🇧🇩 Bangladesh"
    )
    rows = markup.inline_keyboard
    assert rows[0][0].text == "1496610532"
    assert rows[0][0].copy_text.text == "1496610532"
    assert rows[0][0].callback_data is None
    assert rows[0][0].style == "success"
    assert rows[1][0].text == "1712345678"
    assert rows[1][0].copy_text.text == "1712345678"
    assert rows[1][0].style == "success"
    assert (rows[2][0].text, rows[2][0].callback_data) == (
        plain_button_text(BTN_VIEW_OTP),
        "otp:view",
    )
    assert rows[2][0].style == "danger"
    assert (rows[2][1].text, rows[2][1].callback_data) == (
        "Add CC | +880",
        "num:cc:toggle",
    )
    assert rows[2][1].style == "success"
    assert (rows[3][0].text, rows[3][0].callback_data) == (
        "Change",
        "chg:1:n:abc",
    )
    assert rows[3][0].style == "primary"
    assert (rows[3][1].text, rows[3][1].callback_data) == (
        "COUNTRY",
        "ctry:1",
    )
    assert rows[3][1].style == "primary"

    with_url = replace(bot_settings, otp_group_url="https://t.me/otp_group")
    markup_url = kb.numbers_keyboard(
        0, "r1", numbers[:1], with_url, display_label="Bangladesh"
    )
    action = markup_url.inline_keyboard[1]
    assert action[0].text == plain_button_text(BTN_VIEW_OTP)
    assert action[0].url == "https://t.me/otp_group"
    assert action[0].callback_data is None
    assert action[0].style == "danger"
    assert action[1].callback_data == "num:cc:toggle"
    # No flag in the label -> no flag prefix on the number button.
    assert markup_url.inline_keyboard[0][0].text == "1496610532"


def test_every_submenu_keyboard_has_back_button() -> None:
    submenus = {
        "services": kb.services_keyboard(("Facebook",)),
        "ranges": kb.ranges_keyboard(
            0, [RangeOption(key="n:1", range_name="R", range_id=None, available_count=1)]
        ),
        "number": kb.number_keyboard(0, "n:1"),
        "released": kb.released_keyboard(),
        "balance": kb.balance_keyboard(),
        "withdraw_methods": kb.withdraw_methods_keyboard(),
        "withdraw_account": kb.withdraw_input_keyboard(CB_WITHDRAW_BACK_METHOD),
        "withdraw_amount": kb.withdraw_input_keyboard(CB_WITHDRAW_BACK_ACCOUNT),
        "withdraw_history": kb.withdraw_history_keyboard(),
        "withdraw_submitted": kb.withdraw_submitted_keyboard(),
        "leaderboard": kb.leaderboard_keyboard(),
        "support_prompt": kb.support_prompt_keyboard(),
    }
    for name, markup in submenus.items():
        labels = [b.text for row in markup.inline_keyboard for b in row]
        has_back = any("back" in label.lower() for label in labels)
        assert has_back, f"{name} is missing a Back button"
        assert max(len(c.encode()) for c in _all_callbacks(markup)) <= 64, name


def test_balance_withdraw_and_support_keyboards() -> None:
    assert _rows(kb.balance_keyboard()) == [
        [(plain_button_text(BTN_WITHDRAW), CB_WITHDRAW_START)],
        [(plain_button_text(BTN_WITHDRAW_HISTORY), CB_WITHDRAW_HISTORY)],
        [(plain_button_text(BTN_BACK), CB_HOME)],
    ]
    methods = _rows(kb.withdraw_methods_keyboard())
    assert methods[0] == [
        ("bKash", "wd:method:bKash"),
        ("Nagad", "wd:method:Nagad"),
    ]
    assert methods[1] == [("Binance", "wd:method:Binance")]
    custom = _rows(kb.withdraw_methods_keyboard(("Binance", "Bank Transfer")))
    assert custom[0] == [
        ("Binance", "wd:method:Binance"),
        ("Bank Transfer", "wd:method:Bank Transfer"),
    ]
    assert methods[2] == [(plain_button_text(BTN_BACK), CB_NAV_BALANCE)]

    account_kb = _rows(kb.withdraw_input_keyboard(CB_WITHDRAW_BACK_METHOD))
    assert account_kb == [
        [
            (plain_button_text(BTN_BACK), CB_WITHDRAW_BACK_METHOD),
            (plain_button_text("❌ Cancel"), CB_WITHDRAW_CANCEL),
        ]
    ]
    amount_kb = _rows(kb.withdraw_input_keyboard(CB_WITHDRAW_BACK_ACCOUNT))
    assert amount_kb[0][0] == (plain_button_text(BTN_BACK), CB_WITHDRAW_BACK_ACCOUNT)

    history = _rows(kb.withdraw_history_keyboard())
    assert history[0][0][1] == CB_WITHDRAW_HISTORY_REFRESH
    assert history[-1][0][1] == CB_NAV_BALANCE
    submitted = _rows(kb.withdraw_submitted_keyboard())
    assert submitted[0][0][1] == CB_WITHDRAW_HISTORY
    assert submitted[-1][0][1] == CB_NAV_BALANCE

    support = _rows(kb.support_prompt_keyboard())
    assert support[0] == [
        (plain_button_text(BTN_BACK), CB_HOME),
        (plain_button_text("❌ Cancel"), "support:cancel"),
    ]
    admin_reply = _rows(kb.admin_reply_prompt_keyboard())
    assert admin_reply == [
        [(plain_button_text("❌ Cancel"), CB_SUPPORT_REPLY_CANCEL)]
    ]

    ticket = _rows(kb.admin_ticket_keyboard(ticket_id=7, user_id=555))
    assert ticket == [[(plain_button_text(BTN_REPLY), "support_reply:7:555")]]


def test_traffic_and_leaderboard_keyboards_have_refresh() -> None:
    traffic = _rows(kb.traffic_keyboard())
    assert traffic == [[("Refresh", "refresh:traffic")]]
    leaderboard = _rows(kb.leaderboard_keyboard())
    assert leaderboard[0][0][1] == "refresh:leaderboard"
    assert leaderboard[-1][0][1] == CB_HOME


def test_withdraw_method_constants() -> None:
    assert WithdrawMethod.ALL == ("bKash", "Nagad", "Binance")


# ─────────────────────────────────────────────────────────────────────────────
# View builders
# ─────────────────────────────────────────────────────────────────────────────
def _user(**overrides):
    base = dict(
        telegram_id=555,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal("125.5000"),
        total_otps=12,
        total_earned_bdt=Decimal("240.0000"),
        is_banned=False,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_welcome_and_services_text(bot_settings) -> None:
    text = views.build_welcome_text(_user(full_name="A <B>"), bot_settings)
    assert "A &lt;B&gt;" in text
    assert "ᴡᴇʟᴄᴏᴍᴇ" in text
    assert 'emoji-id="5247133031235329609"' in text
    assert 'emoji-id="6300719046161604882"' in text
    assert "{" not in text

    services_text = views.build_services_text(bot_settings)
    assert "Step 1 of 2" in services_text

    from dataclasses import replace

    empty = replace(bot_settings, enabled_services=())
    assert "No services are enabled" in views.build_services_text(empty)


def test_ranges_and_number_text(bot_settings) -> None:
    ranges = [
        RangeOption(key="r1", range_name="UK Mobile", range_id="r1", available_count=4),
        RangeOption(key="n:aa", range_name="US <Mobile>", range_id=None, available_count=2),
    ]
    text = views.build_ranges_text("Facebook", ranges)
    assert text == "🗺️ <b>Select Country for: Facebook:</b>"
    assert "No numbers are available" in views.build_ranges_text("Facebook", [])

    number = SimpleNamespace(msisdn="8801496610532", range_name="BD Robi")
    card = views.build_numbers_text(
        [number],
        "WhatsApp",
        bot_settings,
        display_label="🇧🇩 Bangladesh",
    )
    assert "<b>WhatsApp</b>" in card
    assert "<b>Bangladesh</b>" in card
    assert "BD Robi" not in card  # raw/native name must not be shown
    assert "5334998226636390258" in card  # WhatsApp brand icon
    assert "5291824687096027834" in card  # 🇧🇩 country flag icon
    assert "Waiting for OTP..." in card
    assert 'emoji-id="6255561528083221310"' in card
    assert card.count("<tg-emoji") == card.count("</tg-emoji>")
    assert "৳0.00" in card and "Per OTP" in card
    assert "Stay active &amp; keep earning!" in card
    assert "$" not in card

    # Legacy single-number card remains available for older callers.
    legacy = views.build_number_text(number, "WhatsApp", bot_settings)
    assert "<code>8801496610532</code>" in legacy
    assert "WhatsApp" in legacy
    assert "2.00 BDT" in legacy


@pytest.mark.asyncio
async def test_traffic_text_hides_full_numbers_and_codes(monkeypatch) -> None:
    logs = [
        SimpleNamespace(
            msisdn="447700900123",
            cli="WhatsApp",
            range_name="UK Mobile 4477",
            api_status="cleared",
            api_time=datetime(2026, 8, 27, 9, 14, 3, tzinfo=timezone.utc),
            otp_code="481920",
            content="Your code is 481920",
        ),
        SimpleNamespace(
            msisdn="447700900999",
            cli="Telegram",
            range_name="UK Mobile 4477",
            api_status="pending",
            api_time=None,
            otp_code=None,
            content="secret body",
        ),
    ]

    async def fake_logs(session, limit=10):
        assert limit == 10
        return logs

    async def fake_overview(session):
        return [("UK Mobile 4477", 9), ("US Promo", 3)]

    monkeypatch.setattr(views.otp_repo, "get_recent_logs", fake_logs)
    monkeypatch.setattr(views.number_repo, "get_available_ranges_overview", fake_overview)

    text = await views.build_traffic_text(object())
    assert "Live Traffic" in text
    assert "WhatsApp" in text
    assert "481920" not in text
    assert "447700900123" not in text
    assert "447700900999" not in text
    assert "secret body" not in text
    assert "4477" in text and "123" in text
    assert "UK Mobile 4477" in text
    assert "<b>12</b> number(s) available" in text
    assert "Recent OTPs" in text


@pytest.mark.asyncio
async def test_traffic_text_empty_states(monkeypatch) -> None:
    async def fake_logs(session, limit=10):
        return []

    async def fake_overview(session):
        return []

    monkeypatch.setattr(views.otp_repo, "get_recent_logs", fake_logs)
    monkeypatch.setattr(views.number_repo, "get_available_ranges_overview", fake_overview)
    text = await views.build_traffic_text(object())
    assert "No OTP activity yet" in text
    assert "No numbers are currently available" in text


@pytest.mark.asyncio
async def test_balance_text(bot_settings, monkeypatch) -> None:
    user = _user()
    session = SimpleNamespace(scalar=lambda stmt: _async(user))

    async def fake_total(session, telegram_id):
        return Decimal("100.0000")

    async def fake_pending(session, telegram_id):
        return Decimal("50.0000")

    monkeypatch.setattr(views.user_repo, "get_total_withdrawn", fake_total)
    monkeypatch.setattr(views.user_repo, "get_pending_withdrawn", fake_pending)

    text = await views.build_balance_text(session, 555, bot_settings)
    assert "125.50 BDT" in text
    assert "<code>12</code>" in text
    assert "240.00 BDT" in text
    assert "100.00 BDT" in text
    assert "50.00 BDT" in text
    assert "Minimum Withdrawal" in text


def _async(value):
    async def _coro():
        return value

    return _coro()


@pytest.mark.asyncio
async def test_leaderboard_text_medals_and_own_rank(monkeypatch) -> None:
    ranked = [
        _user(telegram_id=1, username="gold", full_name="Gold User", total_otps=50, total_earned_bdt=Decimal("100")),
        _user(telegram_id=2, username="silver", full_name="Silver User", total_otps=40, total_earned_bdt=Decimal("80")),
        _user(telegram_id=3, username="bronze", full_name="Bronze User", total_otps=30, total_earned_bdt=Decimal("60")),
        _user(telegram_id=4, username=None, full_name="Fourth <User>", total_otps=20, total_earned_bdt=Decimal("40")),
    ]
    me = _user(telegram_id=555, total_otps=12, total_earned_bdt=Decimal("24"))
    session = SimpleNamespace(scalar=lambda stmt: _async(me))

    async def fake_leaderboard(session, limit=10):
        assert limit == 10
        return ranked

    async def fake_rank(session, telegram_id):
        return 7

    monkeypatch.setattr(views.user_repo, "get_leaderboard", fake_leaderboard)
    monkeypatch.setattr(views.user_repo, "get_user_rank", fake_rank)

    text = await views.build_leaderboard_text(session, 555)
    assert "🥇" in text and "🥈" in text and "🥉" in text
    assert "4. <b>Fourth &lt;User&gt;</b>" in text
    assert "@gold" in text
    assert "Your Rank" in text and "#7" in text
    assert "24.00 BDT" in text


def test_withdraw_prompts_and_success_text() -> None:
    from app.services.settings_service import parse_settings
    from app.config import Settings

    settings = parse_settings(
        {"otp_reward_bdt": "2.00", "min_withdraw_bdt": "50.00"},
        Settings(
            _env_file=None,
            user_bot_token="123456789:AAHtest-token-value",
            database_url="postgresql://localhost/db",
            lamix_api_token="t",
        ),
    )
    methods = views.build_withdraw_methods_text(Decimal("125.50"), settings)
    assert "125.50 BDT" in methods and "50.00 BDT" in methods and "Step 1 of 3" in methods

    assert "bKash" in views.build_withdraw_account_prompt("bKash")
    assert "Nagad" in views.build_withdraw_account_prompt("Nagad")
    assert "Binance Pay ID" in views.build_withdraw_account_prompt("Binance")

    amount_prompt = views.build_withdraw_amount_prompt(
        "bKash", "01712345678", Decimal("125.50"), settings
    )
    assert "01712345678" in amount_prompt
    assert "Step 3 of 3" in amount_prompt

    request = SimpleNamespace(
        id=12,
        user_id=555,
        method="bKash",
        account_info="01712345678",
        amount_bdt=Decimal("60.0000"),
        status="pending",
        created_at=datetime(2026, 8, 27, 9, 14, 3, tzinfo=timezone.utc),
    )
    success = views.build_withdraw_success_text(request)
    assert "#12" in success
    assert "01712345678" in success
    assert "60.00 BDT" in success
    assert "Pending" in success

    admin = views.build_withdraw_admin_card(request, _user())
    assert "New Withdraw Request #12" in admin
    assert "60.00 BDT" in admin
    assert "Test User (@tester)" in admin


@pytest.mark.asyncio
async def test_withdraw_history_text(monkeypatch) -> None:
    requests = [
        SimpleNamespace(
            id=3,
            method="Binance",
            account_info="user@example.com",
            amount_bdt=Decimal("100.0000"),
            status="approved",
            created_at=datetime(2026, 12, 19, 10, 58, 5, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            id=2,
            method="Nagad",
            account_info="01712345678",
            amount_bdt=Decimal("55.5000"),
            status="rejected",
            created_at=datetime(2026, 8, 26, 9, 0, 0, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            id=1,
            method="bKash",
            account_info="01912345678",
            amount_bdt=Decimal("20.0000"),
            status="pending",
            created_at=datetime(
                2026, 8, 26, 10, 0, 0
            ),  # naive UTC must be handled safely
        ),
    ]

    async def fake_history(session, telegram_id, limit=10):
        return requests

    monkeypatch.setattr(views.withdraw_repo, "get_history", fake_history)
    text = await views.build_withdraw_history_text(object(), 555)

    # Approved entry uses all four dedicated premium IDs.
    assert "5190899075968441286" in text  # payout / destination
    assert "5282843764451195532" in text  # status prefix
    assert "5206607081334906820" in text  # approved badge
    assert "6238042150324409739" in text  # calendar
    assert "Binance" in text and "100.00৳" in text
    assert "user@example.com" in text
    # Exact BD conversion for the approved record.
    assert "19 Dec 2026, 04:58:05 PM BD" in text
    assert "UTC" not in text

    # Rejected / pending keep their own badges but share prefix + calendar.
    assert "❌ Rejected" in text
    assert "❗️ Pending" in text
    assert "26 Aug 2026, 03:00:00 PM BD" in text
    assert "26 Aug 2026, 04:00:00 PM BD" in text

    # No nested / double-wrapped tg-emoji tags.
    assert text.count("<tg-emoji") == text.count("</tg-emoji>")
    assert "<tg-emoji emoji-id=\"<tg-emoji" not in text

    async def empty_history(session, telegram_id, limit=10):
        return []

    monkeypatch.setattr(views.withdraw_repo, "get_history", empty_history)
    assert "No withdrawal requests yet" in await views.build_withdraw_history_text(object(), 555)


def test_support_ticket_cards_escape_user_content() -> None:
    ticket = SimpleNamespace(
        id=5,
        user_id=555,
        message_text="Help <script>alert(1)</script> & more",
        status="open",
        created_at=datetime(2026, 8, 27, 9, 14, 3, tzinfo=timezone.utc),
    )
    user = _user()
    card = views.build_support_admin_card(ticket, user)
    assert "New Support Ticket #5" in card
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; more" in card
    assert "<script>" not in card
    assert "support_reply" not in card  # buttons carry the callback, not text

    prompt = views.build_support_reply_prompt(ticket, user)
    assert "Replying to Ticket #5" in prompt
    assert "<script>" not in prompt
    reply = views.build_support_reply_to_user(5, "Hello <b>there</b>")
    assert "Ticket #5" in reply
    assert "&lt;b&gt;there&lt;/b&gt;" in reply
    submitted = views.build_support_ticket_submitted_text(9)
    assert "#9" in submitted
