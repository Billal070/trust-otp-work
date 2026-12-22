"""Unit tests for shared helpers, OTP extraction and HTML cards."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.emojis import PREMIUM_EMOJI_MAP, apply_premium_emojis
from app.services.otp_formatting import (
    build_credit_notification,
    build_group_card,
    build_group_forward_card,
    build_user_inbox_card,
    build_user_otp_card,
    country_for_number,
    detect_country_prefix,
    extract_otp,
    flag_from_iso,
    iso_from_flag,
    mask_group_number,
    resolve_iso_code,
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
    ("msisdn", "range_name", "expected"),
    [
        ("93786750488", "afghanistan C1 9376632", "AF"),
        ("93786750488", "Afghanistan 1807 MIX", "AF"),
        ("923001234567", "PK Jazz 92300", "PK"),
        ("447481582630", "UK Mobile 4477", "GB"),
        ("93786750488", "Range-12", "AF"),
        ("8801711111111", "Range-12", "BD"),
    ],
)
def test_resolve_iso_code_handles_noisy_range_names(
    msisdn: str, range_name: str, expected: str
) -> None:
    assert resolve_iso_code(msisdn, range_name) == expected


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
        range_label="United_2 (GB)",
        otp_code="53326",
        content="53326 is your Facebook code",
        user_bot_username="TrustOtpBot",
        rate_bdt=Decimal("1.50"),
        worker_name="Shuvo <Kundu>",
        today_income_bdt=Decimal("12.30"),
        total_balance_bdt=Decimal("45.67"),
    )
    text = card.text
    assert "<b>GB</b>" in text
    assert "5323261730283863478" in text
    assert "<b>+44748</b>" in text
    assert "5424972470023104089" in text
    assert "<b>630</b>" in text
    assert "6143027659736622370" in text
    assert "<b>English</b>" in text
    assert text.count("<blockquote>") == 2
    for emoji_id in (
        "5193063022226086560",
        "5864068125112144897",
        "6238042150324409739",
        "6235459831302460476",
        "5253742260054409879",
    ):
        assert emoji_id in text
    assert "Shuvo &lt;Kundu&gt;" in text
    assert "\u09f31.50 / OTP" in text
    assert "Today:</b> \u09f312.30" in text
    assert "Balance:</b> \u09f345.67" in text
    assert "$" not in text
    assert "language-copy" not in text

    code_btn, rate_btn = card.reply_markup.inline_keyboard[0]
    assert code_btn.text == "53326"
    assert code_btn.icon_custom_emoji_id == "5323261730283863478"
    assert code_btn.copy_text.text == "53326"
    assert code_btn.style == "success"
    assert rate_btn.text == "1.50\u09f3"
    assert rate_btn.copy_text.text == "1.50\u09f3"
    assert rate_btn.icon_custom_emoji_id == "6235459831302460476"
    assert rate_btn.style == "success"
    get_number = card.reply_markup.inline_keyboard[1][0]
    assert get_number.text == "Get Number"
    assert get_number.icon_custom_emoji_id == "4940635119791637363"
    assert get_number.url == "https://t.me/TrustOtpBot"
    assert get_number.style == "primary"

    evil = build_group_forward_card(
        msisdn="+393123455318",
        cli="Telegram",
        range_label="Italy v1 (IT)",
        otp_code="999111",
        content="<script>alert(1)</script>",
        user_bot_username="TrustOtpBot",
    )
    assert "<script>" not in evil.text
    assert "&lt;script&gt;" in evil.text
    assert "<b>IT</b>" in evil.text


def test_group_forward_long_sms_is_safely_truncated() -> None:
    card = build_group_forward_card(
        msisdn="8801712345678",
        cli="WhatsApp",
        range_label="Bangladesh",
        otp_code="123456",
        content="A" * 5000,
        user_bot_username="TrustOtpBot",
        rate_bdt=Decimal("0.30"),
    )
    assert len(card.text) < 4096
    assert "A" * 100 in card.text
    assert card.reply_markup.inline_keyboard[0][1].text == "0.30\u09f3"


def _valid_regular_emoji(text: str) -> bool:
    if not text or text.isspace() or re.search(r"[A-Za-z0-9]", text):
        return False
    if text in {"»", ">", "&gt;", "<", "&lt;"} or "<" in text:
        return False
    ranges = (
        (0x1F000, 0x1FAFF),
        (0x2600, 0x27BF),
        (0x2190, 0x21FF),
        (0x2B00, 0x2BFF),
    )
    return any(
        low <= ord(char) <= high
        for char in text
        for low, high in ranges
    )


def test_group_forward_tg_emoji_fallbacks_are_single_valid_emojis() -> None:
    card = build_group_forward_card(
        msisdn="8801712345678",
        cli="Facebook",
        range_label="Bangladesh",
        otp_code="123456",
        content="123456 is your Facebook code",
        user_bot_username="TrustOtpBot",
        rate_bdt=Decimal("1.50"),
        worker_name="Shuvo Kundu",
        today_income_bdt=Decimal("4.00"),
        total_balance_bdt=Decimal("9.00"),
    )
    rendered = apply_premium_emojis(card.text)
    tags = re.findall(
        r'<tg-emoji emoji-id="(\d+)">(.*?)</tg-emoji>', rendered, re.S
    )
    assert tags
    for emoji_id, fallback in tags:
        assert emoji_id.isdigit()
        assert fallback == fallback.strip()
        assert "<tg-emoji" not in fallback
        assert _valid_regular_emoji(fallback), (emoji_id, fallback)
    # The invalid » fallback must be gone.
    assert not any(fallback == "»" for _, fallback in tags)
    assert rendered.count("<tg-emoji") == rendered.count("</tg-emoji>")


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
