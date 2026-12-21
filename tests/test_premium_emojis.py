"""Premium custom emoji registry, HTML injection and styled-button tests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from aiogram.enums import ParseMode
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage

from app.button_styles import styled_inline_btn, styled_reply_btn
from app.emojis import (
    EMOJI_VARIANTS,
    PREMIUM_EMOJI_MAP,
    PremiumEmojiMiddleware,
    apply_premium_emojis,
    bypass_premium_emojis,
    button_icon,
    button_text_matches,
    get_service_custom_emoji_id,
    plain_button_text,
    normalize_emoji,
    service_brand_icon_html,
)
from app.premium_emoji_data import PREMIUM_EMOJI_ROWS

ENGLAND_FLAG = "🏴󠁧󠁢󠁥󠁮󠁧󠁿"


def test_registry_loads_all_ui_icons_and_country_flags() -> None:
    assert len(PREMIUM_EMOJI_ROWS) == 245
    assert len(PREMIUM_EMOJI_MAP) >= 245

    for emoji in ["🔥", "⚙️", "✅", "✔️", "❌", "🔔", "⭐", "⚠️", "💬", "💎", "🌐", "📊", "❗️", "💵", "📌", "➕", "✉️", "🥇", "🥈", "🥉"]:
        assert emoji in PREMIUM_EMOJI_MAP, emoji
        assert PREMIUM_EMOJI_MAP[emoji].isdigit()

    for flag in ["🇧🇩", "🇩🇿", "🇮🇹", "🇻🇳", "🇬🇧", "🇺🇸", ENGLAND_FLAG]:
        assert flag in PREMIUM_EMOJI_MAP, flag
        assert PREMIUM_EMOJI_MAP[flag].isdigit()

    assert PREMIUM_EMOJI_MAP["✅"] == "5895665142946859880"
    assert PREMIUM_EMOJI_MAP["✔️"] == "6255591515544882364"
    assert PREMIUM_EMOJI_MAP["💵"] == "5409048419211682843"
    assert PREMIUM_EMOJI_MAP["🇧🇩"] == "5291824687096027834"
    assert PREMIUM_EMOJI_MAP["☑️"] == "5206607081334906820"
    assert PREMIUM_EMOJI_MAP["⏱️"] == "5386367538735104399"
    assert PREMIUM_EMOJI_MAP["💸"] == "5864068125112144897"
    assert PREMIUM_EMOJI_MAP["👤"] == "5193063022226086560"
    assert PREMIUM_EMOJI_MAP["👥"] == "5193063022226086560"
    assert PREMIUM_EMOJI_MAP["👑"] == "5217822164362739968"

    # Alternate IDs for duplicated emojis are preserved, default first.
    for emoji in ["🔥", "⚠️", "💬", "💎"]:
        key = normalize_emoji(emoji)
        assert key in EMOJI_VARIANTS
        assert len(EMOJI_VARIANTS[key]) >= 2
        assert PREMIUM_EMOJI_MAP[emoji] == EMOJI_VARIANTS[key][0]


def test_variation_selector_normalization() -> None:
    assert normalize_emoji("⚙️") == "⚙"
    for with_selector, without in [
        ("⚙️", "⚙"),
        ("⚠️", "⚠"),
        ("✔️", "✔"),
        ("✉️", "✉"),
        ("❗️", "❗"),
        ("🎚️", "🎚"),
    ]:
        assert PREMIUM_EMOJI_MAP[with_selector] == PREMIUM_EMOJI_MAP[without]


def test_apply_wraps_mapped_emojis_and_multi_codepoint_flags() -> None:
    text = apply_premium_emojis("✅ done 🇧🇩 🇩🇿 🇮🇹 🇻🇳")
    assert f'<tg-emoji emoji-id="{PREMIUM_EMOJI_MAP["✅"]}">✅</tg-emoji> done' in text
    for flag in ["🇧🇩", "🇩🇿", "🇮🇹", "🇻🇳"]:
        assert (
            f'<tg-emoji emoji-id="{PREMIUM_EMOJI_MAP[flag]}">{flag}</tg-emoji>'
            in text
        )

    england = apply_premium_emojis(f"Flag {ENGLAND_FLAG}")
    assert (
        f'<tg-emoji emoji-id="{PREMIUM_EMOJI_MAP[ENGLAND_FLAG]}">{ENGLAND_FLAG}'
        "</tg-emoji>" in england
    )


def test_apply_handles_fe0f_variants() -> None:
    for raw in ["⚙️ Settings", "⚙ Settings"]:
        text = apply_premium_emojis(raw)
        assert (
            f'<tg-emoji emoji-id="{PREMIUM_EMOJI_MAP["⚙"]}">' in text
        )
        assert "Settings" in text


def test_apply_skips_code_pre_attributes_and_existing_wrappers() -> None:
    html = (
        '<a href="https://t.me/🇧🇩">link</a> '
        "<code>🔥 123456</code> "
        "<pre><code class=\"language-copy\">✅ 53326</code></pre> "
        "⚠️ warning"
    )
    result = apply_premium_emojis(html)
    assert 'href="https://t.me/🇧🇩"' in result
    assert "<code>🔥 123456</code>" in result
    assert 'class="language-copy">✅ 53326</code></pre>' in result
    assert (
        f'<tg-emoji emoji-id="{PREMIUM_EMOJI_MAP["⚠️"]}">⚠️</tg-emoji> warning'
        in result
    )

    once = apply_premium_emojis("🔥 fire")
    twice = apply_premium_emojis(once)
    assert once == twice
    assert twice.count("<tg-emoji") == 1


@pytest.mark.asyncio
async def test_request_middleware_injects_only_html_messages() -> None:
    seen = []

    async def make_request(bot, method):
        seen.append(method)
        return "ok"

    bot = SimpleNamespace(default=SimpleNamespace(parse_mode=ParseMode.HTML))
    middleware = PremiumEmojiMiddleware(enabled=True)

    send = SendMessage(chat_id=1, text="✅ done", parse_mode="HTML")
    await middleware(make_request, bot, send)
    assert send.text.startswith('<tg-emoji emoji-id="')

    edit = EditMessageText(
        chat_id=1, message_id=2, text="⚙️ Settings", parse_mode=ParseMode.HTML
    )
    await middleware(make_request, bot, edit)
    assert edit.text.startswith('<tg-emoji emoji-id="')

    # Default parse mode HTML from the bot is honoured too.
    implicit = SendMessage(chat_id=1, text="🔥 fire")
    await middleware(make_request, bot, implicit)
    assert implicit.text.startswith('<tg-emoji emoji-id="')

    # Callback alerts are plain text and must NEVER be modified.
    alert = AnswerCallbackQuery(callback_query_id="cb", text="✅ done", show_alert=True)
    original = alert.text
    await middleware(make_request, bot, alert)
    assert alert.text == original

    # Non-HTML messages are untouched.
    plain = SendMessage(chat_id=1, text="✅ done", parse_mode=None)
    plain_bot = SimpleNamespace(default=SimpleNamespace(parse_mode=None))
    await middleware(make_request, plain_bot, plain)
    assert plain.text == "✅ done"

    # Feature flag off means no injection at all.
    disabled = SendMessage(chat_id=1, text="✅ done", parse_mode="HTML")
    await PremiumEmojiMiddleware(enabled=False)(make_request, bot, disabled)
    assert disabled.text == "✅ done"

    assert len(seen) == 6


def test_bypass_scope_skips_mapping_and_resets_on_exception() -> None:
    mapped = apply_premium_emojis("✅ done")
    assert mapped.startswith('<tg-emoji emoji-id="')

    with bypass_premium_emojis():
        assert apply_premium_emojis("✅ done") == "✅ done"
        # Intentional custom emoji markup is preserved untouched.
        payload = '<tg-emoji emoji-id="123">✅</tg-emoji>'
        assert apply_premium_emojis(payload) == payload

    assert apply_premium_emojis("✅ done").startswith('<tg-emoji emoji-id="')

    with pytest.raises(RuntimeError):
        with bypass_premium_emojis():
            raise RuntimeError("boom")
    # ContextVar token reset even after an exception.
    assert apply_premium_emojis("✅ done").startswith('<tg-emoji emoji-id="')


@pytest.mark.asyncio
async def test_request_middleware_respects_bypass_scope() -> None:
    async def make_request(bot, method):
        return method

    bot = SimpleNamespace(default=SimpleNamespace(parse_mode=ParseMode.HTML))
    middleware = PremiumEmojiMiddleware(enabled=True)
    method = SendMessage(chat_id=1, text="✅ done", parse_mode="HTML")
    with bypass_premium_emojis():
        await middleware(make_request, bot, method)
    assert method.text == "✅ done"

    method2 = SendMessage(chat_id=1, text="✅ done", parse_mode="HTML")
    await middleware(make_request, bot, method2)
    assert method2.text.startswith('<tg-emoji emoji-id="')


def test_styled_buttons_attach_premium_icon_and_strip_duplicate() -> None:
    approve = styled_inline_btn("✅ Approve", "success", callback_data="approve")
    assert approve.text == "Approve"
    assert approve.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["✅"]
    assert approve.style == "success"
    assert approve.callback_data == "approve"

    algeria = styled_inline_btn("🇩🇿 Algeria", "primary", callback_data="dz")
    assert algeria.text == "Algeria"
    assert algeria.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["🇩🇿"]
    assert algeria.style == "primary"

    warning = styled_inline_btn("⚠️ Danger", "danger", callback_data="warn")
    assert warning.text == "Danger"
    assert warning.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["⚠️"]

    # Emoji-only labels are never stripped to an empty string.
    only = styled_inline_btn("✅", "success", callback_data="only")
    assert only.text == "✅"
    assert only.icon_custom_emoji_id is None

    plain = styled_inline_btn("Plain label", "danger", callback_data="plain")
    assert plain.text == "Plain label"
    assert plain.icon_custom_emoji_id is None
    assert plain.style == "danger"

    reply = styled_reply_btn("📊 Dashboard", "primary")
    assert reply.text == "Dashboard"
    assert reply.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["📊"]
    assert reply.style == "primary"


def test_plain_button_text_normalizes_bold_and_legacy_labels() -> None:
    for bold, legacy in [
        ("𝗚𝗲𝘁 𝗡𝘂𝗺𝗯𝗲𝗿", "Get Number"),
        ("𝗟𝗶𝘃𝗲 𝗧𝗿𝗮𝗳𝗳𝗶𝗰", "Live Traffic"),
        ("𝗕𝗮𝗹𝗮𝗻𝗰𝗲", "Balance"),
        ("𝗟𝗲𝗮𝗱𝗲𝗿𝗯𝗼𝗮𝗿𝗱", "Leaderboard"),
        ("𝗦𝘂𝗽𝗽𝗼𝗿𝘁", "Support"),
        ("𝗥𝗲𝗳𝗲𝗿", "Refer"),
    ]:
        assert plain_button_text(bold) == legacy
        assert plain_button_text(legacy) == legacy


def test_global_back_button_emoji_is_centralized_and_applied() -> None:
    from app.admin_bot.keyboards.inline import (
        dashboard_keyboard,
        fsm_cancel_keyboard,
    )
    from app.premium_emoji_data import BACK_BTN_EMOJI_ID
    from app.user_bot.keyboards.inline import withdraw_methods_keyboard

    assert BACK_BTN_EMOJI_ID == "6206505206197261313"
    markups = [
        withdraw_methods_keyboard(),
        dashboard_keyboard(),
        fsm_cancel_keyboard("adm:settings"),
    ]
    found = 0
    for markup in markups:
        for row in markup.inline_keyboard:
            for button in row:
                if not button.text.lower().startswith("back"):
                    continue
                found += 1
                assert button.icon_custom_emoji_id == BACK_BTN_EMOJI_ID
                assert button.style is not None
                assert not any(
                    arrow in button.text
                    for arrow in ("⬅️", "🔙", "◀️", "↩️")
                )
    assert found >= 3


def test_button_text_filter_matches_bold_and_legacy_messages() -> None:
    from app.user_bot.constants import BTN_GET_NUMBER

    predicate = button_text_matches(BTN_GET_NUMBER)
    assert predicate(SimpleNamespace(text="𝗚𝗲𝘁 𝗡𝘂𝗺𝗯𝗲𝗿")) is True
    assert predicate(SimpleNamespace(text="Get Number")) is True
    assert predicate(SimpleNamespace(text="𝗕𝗮𝗹𝗮𝗻𝗰𝗲")) is False
    assert predicate(SimpleNamespace(text=None)) is False


def test_button_icon_returns_clean_label_for_all_buttons() -> None:
    assert button_icon("❌ Cancel") == ("Cancel", PREMIUM_EMOJI_MAP["❌"])
    assert button_icon("Plain") == ("Plain", None)


def test_key_user_and_admin_buttons_carry_premium_icon_ids(bot_settings) -> None:
    from app.admin_bot.keyboards import inline as admin_kb
    from app.db.repositories.number_repo import RangeOption
    from app.user_bot.keyboards import inline as user_kb

    from app.user_bot.keyboards.reply import main_menu_keyboard

    get_number = main_menu_keyboard().keyboard[0][0]
    assert plain_button_text(get_number.text) == "Get Number"
    assert get_number.icon_custom_emoji_id == "5465169893580086142"
    leaderboard = main_menu_keyboard().keyboard[1][1]
    assert plain_button_text(leaderboard.text) == "Leaderboard"
    assert leaderboard.icon_custom_emoji_id == "5188344996356448758"
    balance = main_menu_keyboard().keyboard[2][0]
    assert plain_button_text(balance.text) == "Balance"
    assert balance.icon_custom_emoji_id == "6235459831302460476"
    refer = main_menu_keyboard().keyboard[2][1]
    assert plain_button_text(refer.text) == "Refer"
    assert refer.icon_custom_emoji_id == "5193063022226086560"
    bonus = main_menu_keyboard().keyboard[3][0]
    assert plain_button_text(bonus.text) == "Bonus"
    assert bonus.icon_custom_emoji_id == "6242063403649606355"

    home = user_kb.home_keyboard().inline_keyboard[0][0]
    assert home.icon_custom_emoji_id == "5211112665237175703"
    assert home.text == "Select Service"

    ranges = user_kb.ranges_keyboard(
        0,
        [
            RangeOption(
                key="r1",
                range_name="BD Robi",
                range_id="r1",
                available_count=2,
            )
        ],
        {"BD Robi": "🇧🇩 Bangladesh"},
    ).inline_keyboard[0][0]
    assert ranges.text == "Bangladesh • 0.00৳"
    assert ranges.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["🇧🇩"]

    allocated = user_kb.numbers_keyboard(
        0,
        "r1",
        [SimpleNamespace(msisdn="8801496610532")],
        bot_settings,
        display_label="🇧🇩 Bangladesh",
    ).inline_keyboard
    assert allocated[0][0].icon_custom_emoji_id == PREMIUM_EMOJI_MAP["🇧🇩"]
    assert allocated[1][0].icon_custom_emoji_id == PREMIUM_EMOJI_MAP["✉️"]
    assert allocated[1][1].icon_custom_emoji_id == PREMIUM_EMOJI_MAP["➕"]
    assert allocated[2][0].icon_custom_emoji_id == "6219501618321173646"

    dashboard = admin_kb.dashboard_keyboard().inline_keyboard[0][0]
    assert dashboard.text == "Refresh"
    assert dashboard.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["⚙️"]

    approve, reject = admin_kb.withdraw_action_keyboard(1).inline_keyboard[0]
    assert approve.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["✅"]
    assert reject.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["❌"]


@pytest.mark.parametrize(
    ("service", "expected"),
    [
        ("Facebook", "5323261730283863478"),
        ("Facebook v1", "5323261730283863478"),
        ("FB", "5323261730283863478"),
        ("Instagram", "5319160079465857105"),
        ("Instagram v1", "5319160079465857105"),
        ("Instagram v2", "5319160079465857105"),
        ("IG", "5319160079465857105"),
        ("Telegram v2", "5330237710655306682"),
        ("TG", "5330237710655306682"),
        ("Whatsapp", "5334998226636390258"),
        ("WhatsApp Business", "5334998226636390258"),
        ("Whats app", "5334998226636390258"),
        ("WA", "5334998226636390258"),
        ("X", "5330337435500951363"),
        ("X v1", "5330337435500951363"),
        ("X (Twitter)", "5330337435500951363"),
        ("Twitter", "5330337435500951363"),
    ],
)
def test_service_brand_regex_matches(service: str, expected: str) -> None:
    assert get_service_custom_emoji_id(service) == expected


@pytest.mark.parametrize(
    "service",
    ["Netflix", "Max", "Flex", "Google", "CustomApp", "v1x", "", None],
)
def test_service_brand_regex_never_false_positives(service) -> None:
    assert get_service_custom_emoji_id(service) is None


def test_service_brand_icon_html_respects_toggle_and_fallback() -> None:
    icon = service_brand_icon_html("Facebook v1", enabled=True)
    assert icon == (
        '<tg-emoji emoji-id="5323261730283863478">🔹</tg-emoji>'
    )
    # Already a tg-emoji node: the HTML injector must not double-wrap it.
    assert apply_premium_emojis(icon) == icon
    assert service_brand_icon_html("Unknown", fallback="📱", enabled=True) == "📱"
    assert service_brand_icon_html("Facebook", fallback="📱", enabled=False) == "📱"


def test_service_buttons_use_brand_icons_without_forced_emoji(bot_settings) -> None:
    from app.admin_bot.keyboards import inline as admin_kb
    from app.user_bot.keyboards import inline as user_kb

    services = ("Facebook v1", "Instagram v2", "X v1", "Netflix")
    user_buttons = [
        button
        for row in user_kb.services_keyboard(services).inline_keyboard[:-1]
        for button in row
    ]
    assert [button.text for button in user_buttons] == list(services)
    assert [button.icon_custom_emoji_id for button in user_buttons] == [
        "5323261730283863478",
        "5319160079465857105",
        "5330337435500951363",
        None,
    ]
    assert all(button.style == "primary" for button in user_buttons)

    upload_buttons = [
        button
        for row in admin_kb.upload_services_keyboard(services).inline_keyboard[:-2]
        for button in row
    ]
    assert [button.text for button in upload_buttons] == list(services)
    assert [button.icon_custom_emoji_id for button in upload_buttons] == [
        "5323261730283863478",
        "5319160079465857105",
        "5330337435500951363",
        None,
    ]

    manage_buttons = [
        row[0]
        for row in admin_kb.services_manage_keyboard(services).inline_keyboard[:-2]
    ]
    assert [button.icon_custom_emoji_id for button in manage_buttons[:3]] == [
        "5323261730283863478",
        "5319160079465857105",
        "5330337435500951363",
    ]
    assert all("Netflix" in button.text for button in manage_buttons[3:])
    assert all(button.style == "danger" for button in manage_buttons)


def test_unmapped_emojis_are_upgraded_through_logical_aliases() -> None:
    from app.emojis import EMOJI_ALIASES

    assert EMOJI_ALIASES["📋"] == "✔️"
    assert EMOJI_ALIASES["💰"] == "💵"
    assert EMOJI_ALIASES["🔄"] == "⚙️"
    assert EMOJI_ALIASES["🔙"] == "❌"

    assert button_icon("📋 Copy Number") == (
        "Copy Number",
        PREMIUM_EMOJI_MAP["✔️"],
    )
    assert button_icon("💰 Copy Amount") == (
        "Copy Amount",
        PREMIUM_EMOJI_MAP["💵"],
    )
    text = apply_premium_emojis("📋 Copy ✅ done")
    assert f'<tg-emoji emoji-id="{PREMIUM_EMOJI_MAP["✔️"]}">✔️</tg-emoji>' in text
    assert f'<tg-emoji emoji-id="{PREMIUM_EMOJI_MAP["✅"]}">✅</tg-emoji>' in text
