"""Unit tests for shared helpers, OTP extraction and HTML cards."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.emojis import PREMIUM_EMOJI_MAP
from app.services.otp_formatting import (
    build_credit_notification,
    build_group_card,
    build_group_forward_card,
    build_user_inbox_card,
    build_user_otp_card,
    country_for_number,
    detect_country_prefix,
    detect_sms_language,
    extract_otp,
    flag_from_iso,
    iso_from_flag,
    mask_group_number,
)
from app.utils import (
    esc,
    format_bdt,
    format_reward,
    format_utc,
    iso_utc,
    mask_msisdn,
    parse_api_time,
    parse_bdt_amount,
    render_welcome,
    service_label,
    truncate,
)

CREDIT_LINE = "💰 আপনার অ্যাকাউন্টে 2.00 BDT অ্যাড করা হয়েছে!"
FB_BRAND = '<tg-emoji emoji-id="5323261730283863478">🔹</tg-emoji>'
WA_BRAND = '<tg-emoji emoji-id="5334998226636390258">🔹</tg-emoji>'
TG_BRAND = '<tg-emoji emoji-id="5330237710655306682">🔹</tg-emoji>'


# ─────────────────────────────────────────────────────────────────────────────
# parse_bdt_amount / formatting
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("500", "500.00"),
        ("500.5", "500.50"),
        ("500.50", "500.50"),
        ("1,000.25", "1000.25"),
        ("৳ 50", "50.00"),
        ("  25  ", "25.00"),
        ("50.999", None),
        ("0", None),
        ("0.00", None),
        ("-5", None),
        ("abc", None),
        ("", None),
        ("1e3", None),
        (".5", None),
        ("5.", None),
    ],
)
def test_parse_bdt_amount(text: str, expected: str | None) -> None:
    result = parse_bdt_amount(text)
    if expected is None:
        assert result is None
    else:
        assert result == Decimal(expected)


def test_format_bdt_and_reward() -> None:
    assert format_bdt(Decimal("1234.5")) == "1,234.50"
    assert format_bdt("0") == "0.00"
    assert format_bdt(None) == "0.00"
    assert format_reward(Decimal("2.0000")) == "2.00"
    assert format_reward(Decimal("2.5000")) == "2.50"
    assert format_reward(Decimal("0.1250")) == "0.125"
    assert format_reward(Decimal("0.0001")) == "0.0001"


def test_mask_msisdn_never_reveals_full_number() -> None:
    masked = mask_msisdn("447700900123")
    assert masked.startswith("4477")
    assert masked.endswith("123")
    assert "*" in masked
    assert masked != "447700900123"
    assert "0" not in masked[4:-3]
    assert mask_msisdn("12345") == "1**45"
    assert mask_msisdn("1234567") == "1****67"
    assert mask_msisdn("") == "—"
    assert mask_msisdn("12") == "••"


def test_parse_and_format_times() -> None:
    parsed = parse_api_time("2026-08-27T09:14:03.117Z")
    assert parsed.tzinfo is timezone.utc
    assert parsed.microsecond == 117000
    naive = parse_api_time("2026-08-27T09:14:03")
    assert naive == datetime(2026, 8, 27, 9, 14, 3, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        parse_api_time("not-a-date")
    with pytest.raises(ValueError):
        parse_api_time("")
    assert iso_utc(parsed) == "2026-08-27T09:14:03.117Z"
    assert format_utc(parsed) == "27 Aug 2026, 09:14:03 UTC"
    assert format_utc(None) == "—"


def test_esc_truncate_and_service_label() -> None:
    assert esc("<b>a & b</b>") == "&lt;b&gt;a &amp; b&lt;/b&gt;"
    assert esc(None) == ""
    assert truncate("hello", 10) == "hello"
    assert truncate("hello world", 8) == "hello w…"
    assert truncate("hello", 0) == ""
    # No automatic/default emoji is prepended to service names.
    assert service_label("Facebook") == "Facebook"
    assert service_label("SomeNewService") == "SomeNewService"
    assert service_label("🧪 Custom") == "🧪 Custom"


def test_render_welcome_escapes_and_keeps_unknown_placeholders() -> None:
    template = (
        "Hi {full_name}, earn {otp_reward_bdt} BDT, min {min_withdraw_bdt}. {other}"
    )
    rendered = render_welcome(
        template,
        full_name="<Evil>",
        reward_bdt=Decimal("2.00"),
        min_withdraw_bdt=Decimal("50"),
    )
    assert rendered == (
        "Hi &lt;Evil&gt;, earn 2.00 BDT, min 50.00. {other}"
    )
    assert "{other}" in rendered


# ─────────────────────────────────────────────────────────────────────────────
# OTP extraction
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("Your code is 481920", "481920"),
        ("Your verification code is 123-456", "123456"),
        ("Your verification code is 123 456", "123456"),
        ("G-123456 is your Google verification code", "123456"),
        ("Use 482910 to verify your phone", "482910"),
        ("OTP: 12345678", "12345678"),
        ("Your PIN is 4829 for login", "4829"),
        ("Your OTP code is 98765.", "98765"),
        ("Your code: 1234 5678", "12345678"),
        ("Hello\nYour OTP is 654321\nDo not share", "654321"),
        ("Your code is 4819", "4819"),
        ("Your code is 481920. Don't share it.", "481920"),
        ("Security code: 55 66 77", "556677"),
    ],
)
def test_extract_otp_positive(content: str, expected: str) -> None:
    assert extract_otp(content) == expected


@pytest.mark.parametrize(
    "content",
    [
        None,
        "",
        "   ",
        "No digits in this message at all",
        "Call 01712345678 for support",
        "Your OTP code is 123456789",
        "Order 123 shipped today",
    ],
)
def test_extract_otp_negative(content: str | None) -> None:
    assert extract_otp(content) is None


# ─────────────────────────────────────────────────────────────────────────────
# OTP cards
# ─────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def api_time() -> datetime:
    return datetime(2026, 8, 27, 9, 14, 3, tzinfo=timezone.utc)


def test_group_card_contains_expected_fields_and_escapes(api_time: datetime) -> None:
    card = build_group_card(
        msisdn="447700900123",
        cli="WhatsApp",
        range_name="UK Mobile 4477",
        otp_code="481920",
        content="Your code is 481920",
        api_time=api_time,
        api_status="cleared",
    )
    assert "NEW OTP RECEIVED" in card
    assert "<code>447700900123</code>" in card
    assert "<code>481920</code>" in card
    assert "WhatsApp" in card
    assert "27 Aug 2026, 09:14:03 UTC" in card
    assert "Cleared" in card

    evil = build_group_card(
        msisdn="447700900123",
        cli="<b>bad</b>",
        range_name="Range <script>",
        otp_code=None,
        content="<script>alert(1)</script>",
        api_time=api_time,
        api_status="pending",
    )
    assert "<b>bad</b>" not in evil
    assert "<script>" not in evil
    assert "&lt;b&gt;bad&lt;/b&gt;" in evil
    assert "Pending" in evil


def test_user_card_credited_has_exact_bangla_credit_line(api_time: datetime) -> None:
    card = build_user_otp_card(
        msisdn="447700900123",
        cli="WhatsApp",
        range_name="UK Mobile",
        otp_code="481920",
        content="Your code is 481920",
        api_time=api_time,
        api_status="cleared",
        reward_bdt=Decimal("2.0000"),
        credited=True,
    )
    assert "<code>481920</code>" in card
    assert CREDIT_LINE in card
    assert card.splitlines()[-1] == CREDIT_LINE
    assert "pending" not in card.lower()


def test_user_card_pending_uncredited_has_no_credit_line(api_time: datetime) -> None:
    card = build_user_otp_card(
        msisdn="447700900123",
        cli="WhatsApp",
        range_name="UK Mobile",
        otp_code="481920",
        content="Your code is 481920",
        api_time=api_time,
        api_status="pending",
        reward_bdt=None,
        credited=False,
    )
    assert "<code>481920</code>" in card
    assert "অ্যাড করা" not in card
    assert "pending" in card.lower()


@pytest.mark.parametrize(
    ("flag", "iso"),
    [("🇮🇹", "IT"), ("🇬🇧", "GB"), ("🇧🇩", "BD"), ("🇺🇸", "US")],
)
def test_flag_to_iso_short_code(flag: str, iso: str) -> None:
    assert iso_from_flag(flag) == iso
    assert flag_from_iso(iso) == flag
    assert iso_from_flag("") is None
    assert iso_from_flag("🔥") is None


def test_country_prefix_detection_and_label_flag() -> None:
    assert detect_country_prefix("+393123455318") == ("39", "IT")
    assert detect_country_prefix("447481582630") == ("44", "GB")
    assert detect_country_prefix("8801496610532") == ("880", "BD")
    assert detect_country_prefix("15551234567") == ("1", "US")
    # Unknown calling code falls back to the first two digits.
    assert detect_country_prefix("999123456") == ("99", "")

    flag, iso = country_for_number("447481582630", "🇮🇹 Italy v1 (IT)")
    assert (flag, iso) == ("🇮🇹", "IT")
    flag, iso = country_for_number("8801496610532", "Bangladesh")
    assert (flag, iso) == ("🇧🇩", "BD")
    flag, iso = country_for_number("447481582630", "")
    assert (flag, iso) == ("🇬🇧", "GB")


@pytest.mark.parametrize(
    ("msisdn", "expected"),
    [
        ("+393123455318", "<b>+39XXXX5318</b>"),
        ("447481582630", "<b>+44XXXX2630</b>"),
        ("8801496610532", "<b>+880XXXX0532</b>"),
        ("15551234567", "<b>+1XXXX4567</b>"),
    ],
)
def test_mask_group_number_is_full_bold(msisdn: str, expected: str) -> None:
    masked = mask_group_number(msisdn)
    assert masked == expected
    assert masked.startswith("<b>+") and masked.endswith("</b>")
    assert "XXXX" in masked


def test_user_inbox_card_format_and_copy_button() -> None:
    card = build_user_inbox_card(
        msisdn="447481582630",
        cli="Facebook",
        range_label="🇬🇧 United_2 (GB)",
        otp_code="53326",
        content="53326 is your Facebook code",
        reward_bdt=Decimal("2.0000"),
    )
    assert card.text.splitlines() == [
        f"🇬🇧 United_2 (GB)-{FB_BRAND}Facebook",
        "+<code>447481582630</code>-<code>53326</code>",
        "💰 <b>Earned: +2.00৳</b> 💵",
    ]
    button = card.reply_markup.inline_keyboard[0][0]
    assert button.text == "53326"
    assert button.icon_custom_emoji_id == "6217663806110175239"
    assert button.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["📑"]
    assert button.copy_text.text == "53326"
    assert button.style == "success"

    # A label without a flag gets the flag derived from the number.
    no_flag = build_user_inbox_card(
        msisdn="8801496610532",
        cli="WhatsApp",
        range_label="Bangladesh",
        otp_code="123456",
        content="123456 is your WhatsApp code",
        reward_bdt=Decimal("2.5"),
    )
    assert (
        no_flag.text.splitlines()[0]
        == f"🇧🇩Bangladesh-{WA_BRAND}WhatsApp"
    )


def test_group_forward_card_format_and_buttons() -> None:
    card = build_group_forward_card(
        msisdn="447481582630",
        cli="Facebook",
        range_label="🇬🇧 United_2 (GB)",
        otp_code="53326",
        content="53326 is your Facebook code",
        user_bot_username="TrustOtpBot",
    )
    assert f"🇬🇧 <b>GB</b> {FB_BRAND} <b>+44XXXX2630</b>" in card.text
    assert "\n\n💬💬💬\n\n" in card.text
    assert (
        '<pre><code class="language-copy">53326 is your Facebook code'
        "</code></pre>" in card.text
    )

    code_btn, language_btn = card.reply_markup.inline_keyboard[0]
    assert code_btn.text == "53326"
    assert code_btn.icon_custom_emoji_id == "6217663806110175239"
    assert code_btn.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["📑"]
    assert code_btn.copy_text.text == "53326"
    assert code_btn.style == "primary"
    assert language_btn.text == "English"
    assert language_btn.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["🇬🇧"]
    assert language_btn.copy_text.text == "53326 is your Facebook code"
    assert language_btn.style == "primary"
    get_number = card.reply_markup.inline_keyboard[1][0]
    assert get_number.text == "GET NUMBER"
    assert get_number.icon_custom_emoji_id == "6190647358011744387"
    assert get_number.url == "https://t.me/TrustOtpBot"
    assert get_number.style == "danger"

    # Content is escaped inside the copyable code block.
    evil = build_group_forward_card(
        msisdn="+393123455318",
        cli="Telegram",
        range_label="🇮🇹 Italy v1 (IT)",
        otp_code="999111",
        content="<script>alert(1)</script>",
        user_bot_username="TrustOtpBot",
    )
    assert "<script>" not in evil.text
    assert "&lt;script&gt;" in evil.text
    assert f"🇮🇹 <b>IT</b> {TG_BRAND} <b>+39XXXX5318</b>" in evil.text


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("556328 è il tuo codice Facebook", ("🇮🇹", "Italian")),
        (
            "123456 is your Facebook verification code",
            ("🇬🇧", "English"),
        ),
        (
            "123456 est votre code de vérification",
            ("🇫🇷", "French"),
        ),
        (
            "123456 es tu código de verificación",
            ("🇪🇸", "Spanish"),
        ),
        ("Ihr Code lautet 123456", ("🇩🇪", "German")),
        ("رمز التحقق الخاص بك هو 123456", ("🇸🇦", "Arabic")),
        ("আপনার যাচাইকরণ কোড 123456", ("🇧🇩", "Bengali")),
        ("Ваш код подтверждения: 123456", ("🇷🇺", "Russian")),
        ("123456 is your code", ("🇬🇧", "English")),
        ("Hello 123456", ("🌐", "English")),
        ("123456", ("🌐", "SMS")),
        ("", ("🌐", "SMS")),
    ],
)
def test_detect_sms_language(
    content: str, expected: tuple[str, str]
) -> None:
    assert detect_sms_language(content) == expected


def test_group_language_copy_button_truncates_to_256_chars() -> None:
    content = "A" * 300
    card = build_group_forward_card(
        msisdn="+393123455318",
        cli="Telegram",
        range_label="🇮🇹 Italy v1 (IT)",
        otp_code="999111",
        content=content,
        user_bot_username="TrustOtpBot",
    )
    language_btn = card.reply_markup.inline_keyboard[0][1]
    assert language_btn.text == "English"
    assert language_btn.icon_custom_emoji_id == PREMIUM_EMOJI_MAP["🌐"]
    assert language_btn.style == "primary"
    assert len(language_btn.copy_text.text) == 256
    assert language_btn.copy_text.text == content[:256]


def test_credit_notification_first_line_is_exact() -> None:
    text = build_credit_notification(
        msisdn="447700900123",
        cli="WhatsApp",
        otp_code="481920",
        content="Your code is 481920",
        reward_bdt=Decimal("2.0000"),
    )
    assert text.splitlines()[0] == CREDIT_LINE
    assert "<code>481920</code>" in text
