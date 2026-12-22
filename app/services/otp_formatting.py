"""OTP regex extraction and Telegram HTML cards."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from aiogram.types import CopyTextButton, InlineKeyboardMarkup

from app.button_styles import styled_inline_btn
from app.db.models import OTPStatus
from app.emojis import (
    PREMIUM_EMOJI_MAP,
    get_service_custom_emoji_id,
    premium_emoji_html,
    service_brand_icon_html,
)
from app.premium_emoji_data import GROUP_FWD_EMOJI_IDS
from app.utils import (
    esc,
    format_reward,
    format_utc,
    split_leading_flag,
    truncate,
)

# 1) A 4–8 digit code near an OTP/code keyword (allows "123-456" / "123 456").
_KEYWORD_OTP_RE = re.compile(
    r"(?i)\b(?:verification\s+code|security\s+code|login\s+code|"
    r"confirmation\s+code|one[- ]time\s+(?:password|code)|"
    r"otp|code|pin|passcode|password)\b"
    r"[^0-9\n]{0,28}?(?<!\d)(\d(?:[ -]?\d){3,7})(?!\d)"
)
# 2) Vendor-prefixed codes such as "G-123456" or "FB-123456".
_PREFIXED_OTP_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])[A-Za-z]{1,4}-\s?(\d{4,8})(?!\d)"
)
# 3) Last resort: the first standalone 4–8 digit run (or "123-456").
_GENERIC_OTP_RE = re.compile(r"(?<!\d)(\d{4,8}|\d{3}[ -]\d{3})(?!\d)")


def extract_otp(content: str | None) -> str | None:
    """Extract the most likely OTP code from an SMS body, or ``None``."""
    if not content:
        return None
    text = str(content)

    for pattern in (_KEYWORD_OTP_RE, _PREFIXED_OTP_RE, _GENERIC_OTP_RE):
        match = pattern.search(text)
        if match:
            digits = re.sub(r"[^0-9]", "", match.group(1))
            if 4 <= len(digits) <= 8:
                return digits
    return None


def _status_badge(api_status: str) -> str:
    if api_status == OTPStatus.CLEARED:
        return "✅ Cleared"
    if api_status == OTPStatus.PENDING:
        return "⏳ Pending"
    return f"ℹ️ {esc(api_status.title())}"


def _code_or_content(otp_code: str | None, content: str) -> str:
    if otp_code:
        return otp_code
    fallback = truncate((content or "").strip(), 64)
    return fallback or "Not detected"


def build_group_card(
    *,
    msisdn: str,
    cli: str,
    range_name: str,
    otp_code: str | None,
    content: str,
    api_time: datetime,
    api_status: str,
) -> str:
    """Formatted card forwarded to OTP_GROUP_ID for every new OTP."""
    code_display = esc(_code_or_content(otp_code, content))
    return (
        "🔔 <b>NEW OTP RECEIVED</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📱 <b>Service / CLI:</b> {esc(cli or 'Unknown')}\n"
        f"🌍 <b>Range:</b> {esc(range_name or 'Unknown')}\n"
        f"☎️ <b>Number:</b> <code>{esc(msisdn)}</code>\n"
        f"🔐 <b>OTP Code:</b> <code>{code_display}</code>\n"
        f"🕒 <b>Time:</b> {esc(format_utc(api_time))}\n"
        f"📌 <b>Status:</b> {_status_badge(api_status)}"
    )


def build_user_otp_card(
    *,
    msisdn: str,
    cli: str,
    range_name: str,
    otp_code: str | None,
    content: str,
    api_time: datetime,
    api_status: str,
    reward_bdt: Decimal | None = None,
    credited: bool = False,
) -> str:
    """OTP card sent to the user who currently holds the number."""
    code_display = esc(_code_or_content(otp_code, content))
    lines = [
        "📩 <b>NEW OTP FOR YOUR NUMBER</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "",
        f"📱 <b>Service:</b> {esc(cli or 'Unknown')}",
        f"🌍 <b>Range:</b> {esc(range_name or 'Unknown')}",
        f"☎️ <b>Number:</b> <code>{esc(msisdn)}</code>",
        f"🔐 <b>OTP Code:</b> <code>{code_display}</code>",
        f"🕒 <b>Time:</b> {esc(format_utc(api_time))}",
        f"📌 <b>Status:</b> {_status_badge(api_status)}",
    ]
    if credited and reward_bdt is not None:
        lines.extend(
            [
                "",
                f"💰 আপনার অ্যাকাউন্টে {format_reward(reward_bdt)} BDT অ্যাড করা হয়েছে!",
            ]
        )
    elif api_status == OTPStatus.PENDING:
        lines.extend(
            [
                "",
                "⏳ <i>This OTP is pending. The reward will be credited once it is cleared.</i>",
            ]
        )
    return "\n".join(lines)


def build_credit_notification(
    *,
    msisdn: str,
    cli: str,
    otp_code: str | None,
    content: str,
    reward_bdt: Decimal,
) -> str:
    """Credit alert sent when a previously pending OTP later clears."""
    code_display = esc(_code_or_content(otp_code, content))
    return (
        f"💰 আপনার অ্যাকাউন্টে {format_reward(reward_bdt)} BDT অ্যাড করা হয়েছে!\n\n"
        f"📱 <b>Service:</b> {esc(cli or 'Unknown')}\n"
        f"☎️ <b>Number:</b> <code>{esc(msisdn)}</code>\n"
        f"🔐 <b>OTP Code:</b> <code>{code_display}</code>"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Country flag / ISO / number masking helpers
# ─────────────────────────────────────────────────────────────────────────────
# Calling code -> ISO country. Longest prefix wins (880 before 8, 44 before 4).
CALLING_CODE_TO_ISO: dict[str, str] = {
    "1": "US",
    "7": "RU",
    "20": "EG",
    "27": "ZA",
    "30": "GR",
    "31": "NL",
    "32": "BE",
    "33": "FR",
    "34": "ES",
    "36": "HU",
    "39": "IT",
    "40": "RO",
    "41": "CH",
    "43": "AT",
    "44": "GB",
    "45": "DK",
    "46": "SE",
    "47": "NO",
    "48": "PL",
    "49": "DE",
    "51": "PE",
    "52": "MX",
    "54": "AR",
    "55": "BR",
    "56": "CL",
    "57": "CO",
    "58": "VE",
    "60": "MY",
    "61": "AU",
    "62": "ID",
    "63": "PH",
    "64": "NZ",
    "65": "SG",
    "66": "TH",
    "81": "JP",
    "82": "KR",
    "84": "VN",
    "86": "CN",
    "90": "TR",
    "91": "IN",
    "92": "PK",
    "93": "AF",
    "94": "LK",
    "95": "MM",
    "98": "IR",
    "212": "MA",
    "213": "DZ",
    "216": "TN",
    "218": "LY",
    "220": "GM",
    "221": "SN",
    "233": "GH",
    "234": "NG",
    "254": "KE",
    "255": "TZ",
    "256": "UG",
    "260": "ZM",
    "263": "ZW",
    "351": "PT",
    "352": "LU",
    "353": "IE",
    "354": "IS",
    "355": "AL",
    "356": "MT",
    "357": "CY",
    "358": "FI",
    "359": "BG",
    "370": "LT",
    "371": "LV",
    "372": "EE",
    "373": "MD",
    "380": "UA",
    "381": "RS",
    "385": "HR",
    "386": "SI",
    "387": "BA",
    "420": "CZ",
    "421": "SK",
    "852": "HK",
    "855": "KH",
    "880": "BD",
    "886": "TW",
    "961": "LB",
    "962": "JO",
    "963": "SY",
    "964": "IQ",
    "965": "KW",
    "966": "SA",
    "967": "YE",
    "968": "OM",
    "971": "AE",
    "972": "IL",
    "973": "BH",
    "974": "QA",
    "977": "NP",
    "994": "AZ",
    "995": "GE",
    "998": "UZ",
}

# Complete ITU-T E.164 geographic calling codes (1–3 digits).
ALL_CALLING_CODES: frozenset[str] = frozenset(
    {
        "1", "7",
        "20", "27", "30", "31", "32", "33", "34", "36", "39", "40", "41",
        "43", "44", "45", "46", "47", "48", "49", "51", "52", "53", "54",
        "55", "56", "57", "58", "60", "61", "62", "63", "64", "65", "66",
        "81", "82", "84", "86", "90", "91", "92", "93", "94", "95", "98",
        "211", "212", "213", "216", "218", "220", "221", "222", "223",
        "224", "225", "226", "227", "228", "229", "230", "231", "232",
        "233", "234", "235", "236", "237", "238", "239", "240", "241",
        "242", "243", "244", "245", "246", "247", "248", "249", "250",
        "251", "252", "253", "254", "255", "256", "257", "258", "260",
        "261", "262", "263", "264", "265", "266", "267", "268", "269",
        "290", "291", "297", "298", "299", "350", "351", "352", "353",
        "354", "355", "356", "357", "358", "359", "370", "371", "372",
        "373", "374", "375", "376", "377", "378", "380", "381", "382",
        "383", "385", "386", "387", "389", "420", "421", "423", "500",
        "501", "502", "503", "504", "505", "506", "507", "508", "509",
        "590", "591", "592", "593", "594", "595", "596", "597", "598",
        "599", "670", "672", "673", "674", "675", "676", "677", "678",
        "679", "680", "681", "682", "683", "685", "686", "687", "688",
        "689", "690", "691", "692", "850", "852", "853", "855", "856",
        "880", "886", "960", "961", "962", "963", "964", "965", "966",
        "967", "968", "970", "971", "972", "973", "974", "975", "976",
        "977", "992", "993", "994", "995", "996", "998",
    }
)

_SORTED_CALLING_CODES = tuple(
    sorted(ALL_CALLING_CODES, key=len, reverse=True)
)

_REGIONAL_INDICATOR_START = 0x1F1E6
_REGIONAL_INDICATOR_END = 0x1F1FF

_USER_BOT_USERNAME: str | None = None


def set_user_bot_username(username: str | None) -> None:
    """Cache the User Bot username (called once at startup via get_me())."""
    global _USER_BOT_USERNAME
    _USER_BOT_USERNAME = (username or "").strip().lstrip("@") or None


def get_user_bot_username() -> str | None:
    return _USER_BOT_USERNAME


def digits_only(msisdn: str | None) -> str:
    return re.sub(r"\D", "", msisdn or "")


def iso_from_flag(flag: str | None) -> str | None:
    """Derive the 2-letter ISO code from a flag's regional indicators."""
    indicators = [
        char
        for char in (flag or "")
        if _REGIONAL_INDICATOR_START <= ord(char) <= _REGIONAL_INDICATOR_END
    ]
    if len(indicators) != 2:
        return None
    return "".join(
        chr(ord(char) - _REGIONAL_INDICATOR_START + ord("A"))
        for char in indicators
    )


def flag_from_iso(iso: str | None) -> str:
    """Build a flag emoji from a 2-letter ISO code (``IT`` -> ``🇮🇹``)."""
    code = (iso or "").strip().upper()
    if len(code) != 2 or not all("A" <= char <= "Z" for char in code):
        return ""
    return "".join(
        chr(_REGIONAL_INDICATOR_START + ord(char) - ord("A")) for char in code
    )


def detect_country_prefix(msisdn: str | None) -> tuple[str, str]:
    """Return ``(calling_code, iso)`` for a number.

    Uses the longest matching calling-code prefix, falling back to the first
    two digits when the country is unknown.
    """
    digits = digits_only(msisdn)
    for prefix in _SORTED_CALLING_CODES:
        if digits.startswith(prefix):
            return prefix, CALLING_CODE_TO_ISO.get(prefix, "")
    return digits[:2], ""


def split_country_code(msisdn: str | None) -> tuple[str, str]:
    """Split an E.164-ish number into ``(calling_code, local_number)``.

    Returns ``("", raw_digits)`` when the calling code is unknown so callers
    can safely hide the Add CC control.
    """
    digits = digits_only(msisdn)
    if not digits:
        return "", ""
    calling_code, _ = detect_country_prefix(digits)
    if (
        calling_code not in ALL_CALLING_CODES
        or not digits.startswith(calling_code)
        or len(digits) - len(calling_code) < 4
    ):
        return "", digits
    return calling_code, digits[len(calling_code) :]


def format_number_with_cc(
    msisdn: str | None, *, include_cc: bool = False
) -> str:
    """Format a number with or without its country calling code."""
    calling_code, local = split_country_code(msisdn)
    if include_cc and calling_code:
        return f"+{calling_code}{local}"
    return local


_COUNTRY_NAME_TO_ISO: dict[str, str] = {
    "afghanistan": "AF",
    "algeria": "DZ",
    "australia": "AU",
    "bangladesh": "BD",
    "brazil": "BR",
    "canada": "CA",
    "china": "CN",
    "egypt": "EG",
    "france": "FR",
    "germany": "DE",
    "ghana": "GH",
    "india": "IN",
    "indonesia": "ID",
    "iran": "IR",
    "italy": "IT",
    "japan": "JP",
    "kenya": "KE",
    "malaysia": "MY",
    "mexico": "MX",
    "myanmar": "MM",
    "nepal": "NP",
    "nigeria": "NG",
    "pakistan": "PK",
    "philippines": "PH",
    "portugal": "PT",
    "russia": "RU",
    "saudi arabia": "SA",
    "south africa": "ZA",
    "south korea": "KR",
    "spain": "ES",
    "sri lanka": "LK",
    "tanzania": "TZ",
    "thailand": "TH",
    "turkey": "TR",
    "uae": "AE",
    "united arab emirates": "AE",
    "united kingdom": "GB",
    "united states": "US",
    "usa": "US",
    "uzbekistan": "UZ",
    "vietnam": "VN",
    "argentina": "AR",
    "angola": "AO",
    "albania": "AL",
    "austria": "AT",
    "bahrain": "BH",
    "belarus": "BY",
    "belgium": "BE",
    "bolivia": "BO",
    "bulgaria": "BG",
    "cameroon": "CM",
    "chile": "CL",
    "colombia": "CO",
    "congo": "CG",
    "dr congo": "CD",
    "cote d'ivoire": "CI",
    "ivory coast": "CI",
    "croatia": "HR",
    "czech republic": "CZ",
    "czechia": "CZ",
    "denmark": "DK",
    "ecuador": "EC",
    "estonia": "EE",
    "ethiopia": "ET",
    "finland": "FI",
    "greece": "GR",
    "hong kong": "HK",
    "hungary": "HU",
    "ireland": "IE",
    "israel": "IL",
    "jordan": "JO",
    "kazakhstan": "KZ",
    "kuwait": "KW",
    "latvia": "LV",
    "lebanon": "LB",
    "libya": "LY",
    "lithuania": "LT",
    "morocco": "MA",
    "mozambique": "MZ",
    "netherlands": "NL",
    "new zealand": "NZ",
    "norway": "NO",
    "oman": "OM",
    "palestine": "PS",
    "paraguay": "PY",
    "peru": "PE",
    "poland": "PL",
    "qatar": "QA",
    "romania": "RO",
    "senegal": "SN",
    "serbia": "RS",
    "singapore": "SG",
    "slovakia": "SK",
    "slovenia": "SI",
    "sudan": "SD",
    "sweden": "SE",
    "switzerland": "CH",
    "syria": "SY",
    "taiwan": "TW",
    "tunisia": "TN",
    "uganda": "UG",
    "ukraine": "UA",
    "venezuela": "VE",
    "yemen": "YE",
    "zambia": "ZM",
    "zimbabwe": "ZW",
}
_KNOWN_ISO_CODES = frozenset(_COUNTRY_NAME_TO_ISO.values()) | {"GB", "US"}
_ISO_TOKEN_ALIASES = {"UK": "GB", "USA": "US", "UAE": "AE"}


def resolve_iso_code(
    msisdn: str | None, range_name: str | None = None
) -> str:
    """Best-effort uppercase ISO code from the range name or calling code."""
    label = (range_name or "").strip()
    flag, _ = split_leading_flag(label)
    iso = iso_from_flag(flag)
    if iso:
        return iso
    lowered = label.lower()
    for name, code in sorted(
        _COUNTRY_NAME_TO_ISO.items(), key=lambda item: len(item[0]), reverse=True
    ):
        if name in lowered:
            return code
    for token in re.findall(r"\b([A-Z]{2,3})\b", label):
        if token in _ISO_TOKEN_ALIASES:
            return _ISO_TOKEN_ALIASES[token]
        if token in _KNOWN_ISO_CODES:
            return token
    _, iso = detect_country_prefix(msisdn)
    return iso or "??"


def _mask_parts(msisdn: str | None) -> tuple[str, str]:
    digits = digits_only(msisdn)
    if len(digits) <= 3:
        return digits, ""
    if len(digits) > 7:
        return digits[:-7], digits[-3:]
    return digits[:-3], digits[-3:]


def mask_phone_with_fire(msisdn: str | None) -> str:
    """Cover the 4 digits before the last 3 with one Flame custom emoji."""
    digits = digits_only(msisdn)
    if len(digits) <= 3:
        return f"+{digits}" if digits else ""
    prefix, last3 = _mask_parts(msisdn)
    fire = premium_emoji_html(GROUP_FWD_EMOJI_IDS["fire"], "🔥")
    return f"+{prefix}{fire}{last3}"


def detect_sms_language_name(content: str) -> str:
    _, name = detect_sms_language(content)
    return "Bangla" if name == "Bengali" else name


def country_for_number(
    msisdn: str | None, range_label: str | None = None
) -> tuple[str, str]:
    """Return ``(flag, iso_short_code)`` using the label flag first."""
    flag, _ = split_leading_flag(range_label or "")
    iso = iso_from_flag(flag) or resolve_iso_code(msisdn, range_label)
    calling_code, _ = detect_country_prefix(msisdn)
    if not flag and iso and iso != "??":
        flag = flag_from_iso(iso)
    return flag, (iso if iso != "??" else calling_code)


def mask_group_number(msisdn: str | None) -> str:
    """Mask a number as FULL BOLD ``<b>+{cc}XXXX{last4}</b>``."""
    digits = digits_only(msisdn)
    if not digits:
        return "<b>+XXXX</b>"
    calling_code, _ = detect_country_prefix(digits)
    last4 = digits[-4:]
    return f"<b>+{calling_code}XXXX{last4}</b>"


_SCRIPT_LANGUAGES: tuple[tuple[str, str, str], ...] = (
    # (language, flag, regex character class)
    ("Arabic", "🇸🇦", r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]"),
    ("Bengali", "🇧🇩", r"[\u0980-\u09FF]"),
    ("Russian", "🇷🇺", r"[\u0400-\u04FF]"),
    ("Hindi", "🇮🇳", r"[\u0900-\u097F]"),
    ("Thai", "🇹🇭", r"[\u0E00-\u0E7F]"),
    ("Greek", "🇬🇷", r"[\u0370-\u03FF]"),
    ("Hebrew", "🇮🇱", r"[\u0590-\u05FF]"),
    ("Chinese", "🇨🇳", r"[\u3400-\u4DBF\u4E00-\u9FFF]"),
)
_JAPANESE_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF]")
_KOREAN_RE = re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]")

# Phrase hints for Latin-script languages. Longer, more specific phrases are
# listed first; the language with the most matches wins.
_LANGUAGE_HINTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "Italian",
        "🇮🇹",
        (
            "è il tuo codice",
            "e il tuo codice",
            "codice di verifica",
            "il tuo codice",
            "codice otp",
        ),
    ),
    (
        "French",
        "🇫🇷",
        (
            "est votre code",
            "code de vérification",
            "code de verification",
            "votre code",
        ),
    ),
    (
        "Spanish",
        "🇪🇸",
        (
            "es tu código",
            "es tu codigo",
            "código de verificación",
            "codigo de verificacion",
            "tu código",
            "tu codigo",
        ),
    ),
    (
        "German",
        "🇩🇪",
        (
            "ist dein",
            "bestätigungscode",
            "bestaetigungscode",
            "ihr code",
            "verifizierungscode",
        ),
    ),
    (
        "Portuguese",
        "🇧🇷",
        (
            "é o seu código",
            "e o seu codigo",
            "código de verificação",
            "codigo de verificacao",
            "seu código",
            "seu codigo",
        ),
    ),
    (
        "Turkish",
        "🇹🇷",
        ("doğrulama kodunuz", "dogrulama kodunuz", "kodunuz"),
    ),
    (
        "Indonesian",
        "🇮🇩",
        ("adalah kode", "kode verifikasi", "kode anda"),
    ),
    (
        "Vietnamese",
        "🇻🇳",
        ("mã xác nhận", "ma xac nhan", "là mã", "la ma"),
    ),
    (
        "English",
        "🇬🇧",
        (
            "is your",
            "verification code",
            "your code",
            "your otp",
            "one-time password",
        ),
    ),
)

_VIETNAMESE_CHARS = frozenset("đĐơƠưƯ")


def detect_sms_language(content: str) -> tuple[str, str]:
    """Return ``(flag, language_name)`` for an OTP SMS body.

    Script detection runs first (Arabic, Bengali, Cyrillic, Devanagari, Thai,
    Japanese, Korean, Chinese), then Latin-script phrase hints. No network or
    ML model is involved.
    """
    text = content or ""
    if not text.strip():
        return "🌐", "SMS"

    if _JAPANESE_RE.search(text):
        return "🇯🇵", "Japanese"
    if _KOREAN_RE.search(text):
        return "🇰🇷", "Korean"
    for language, flag, pattern in _SCRIPT_LANGUAGES:
        if re.search(pattern, text):
            return flag, language

    lowered = text.casefold()
    if _VIETNAMESE_CHARS & set(text):
        return "🇻🇳", "Vietnamese"

    scores: dict[str, tuple[int, str]] = {}
    for language, flag, phrases in _LANGUAGE_HINTS:
        score = sum(1 for phrase in phrases if phrase in lowered)
        if score:
            scores[language] = (score, flag)
    if scores:
        best = max(scores, key=lambda name: scores[name][0])
        return scores[best][1], best

    if re.search(r"[A-Za-z]", text):
        return "🌐", "English"
    return "🌐", "SMS"


def _label_with_flag(range_label: str | None, flag: str) -> str:
    label = (range_label or "Unknown Range").strip() or "Unknown Range"
    existing, _ = split_leading_flag(label)
    if not flag or existing:
        return label
    return f"{flag}{label}"


@dataclass(frozen=True, slots=True)
class OTPCard:
    """A rendered OTP message plus its (fully styled) inline keyboard."""

    text: str
    reply_markup: InlineKeyboardMarkup


def _otp_value(otp_code: str | None, content: str) -> str:
    return otp_code or _code_or_content(otp_code, content)


def build_user_inbox_card(
    *,
    msisdn: str,
    cli: str,
    range_label: str,
    otp_code: str | None,
    content: str,
    reward_bdt: Decimal,
) -> OTPCard:
    """User-facing OTP inbox card with a one-tap copy OTP button."""
    flag, _ = country_for_number(msisdn, range_label)
    label = _label_with_flag(range_label, flag)
    service = cli or "Unknown"
    code = _otp_value(otp_code, content)
    earned_line = (
        f"💰 <b>Earned: +{reward_bdt:.2f}৳</b> 💵"
        if reward_bdt > Decimal("0")
        else "💰 <b>Earned: 0.00৳</b> (No Credit)"
    )
    text = (
        f"{esc(label)}-{service_brand_icon_html(service)}{esc(service)}\n"
        f"+<code>{esc(digits_only(msisdn))}</code>-<code>{esc(code)}</code>\n"
        f"{earned_line}"
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                styled_inline_btn(
                    f"📑 {code}",
                    "success",
                    copy_text=CopyTextButton(text=str(code)),
                )
            ]
        ]
    )
    return OTPCard(text=text, reply_markup=keyboard)


def build_group_forward_card(
    *,
    msisdn: str,
    cli: str,
    range_label: str,
    otp_code: str | None,
    content: str,
    user_bot_username: str | None = None,
    rate_bdt: Decimal | None = None,
    worker_name: str | None = None,
    today_income_bdt: Decimal | None = None,
    total_balance_bdt: Decimal | None = None,
) -> OTPCard:
    """Hybrid group card: crisp header, worker stats quote, SMS quote."""
    service = cli or "Unknown"
    code = _otp_value(otp_code, content)
    rate = (rate_bdt or Decimal("0.00")).quantize(Decimal("0.01"))
    iso = resolve_iso_code(msisdn, range_label)
    flag, _ = country_for_number(msisdn, range_label)
    flag_icon = premium_emoji_html(
        PREMIUM_EMOJI_MAP.get(flag), flag or "🚩"
    )
    brand_icon = service_brand_icon_html(service, fallback="")
    prefix, last3 = _mask_parts(msisdn)
    fire = premium_emoji_html(GROUP_FWD_EMOJI_IDS["fire"], "🔥")
    # tg-emoji fallback text MUST be one valid regular emoji (never » / >).
    lang_arrow = premium_emoji_html(
        GROUP_FWD_EMOJI_IDS["lang_arrow"], "➡️"
    )
    language = detect_sms_language_name(content)

    header = (
        f"{flag_icon} <b>{esc(iso)}</b> {brand_icon} | "
        f"<b>+{prefix}</b>{fire}<b>{last3}</b> | "
        f"{lang_arrow} <b>{esc(language)}</b>"
    )

    user_icon = premium_emoji_html(GROUP_FWD_EMOJI_IDS["user"], "👤")
    rate_cash = premium_emoji_html(
        GROUP_FWD_EMOJI_IDS["rate_cash"], "💸"
    )
    today_icon = premium_emoji_html(GROUP_FWD_EMOJI_IDS["today"], "🗓️")
    money_bag = premium_emoji_html(
        GROUP_FWD_EMOJI_IDS["money_bag"], "💰"
    )
    sms_icon = premium_emoji_html(GROUP_FWD_EMOJI_IDS["sms"], "✉️")

    if worker_name:
        stats_lines = [
            f"{user_icon} <b>User:</b> {esc(worker_name)}",
            f"{rate_cash} <b>Rate:</b> ৳{rate:.2f} / OTP",
            f"{today_icon} <b>Today:</b> "
            f"৳{(today_income_bdt or Decimal('0.00')):.2f}",
            f"{money_bag} <b>Balance:</b> "
            f"৳{(total_balance_bdt or Decimal('0.00')):.2f}",
        ]
    else:
        stats_lines = [f"{rate_cash} <b>Rate:</b> ৳{rate:.2f} / OTP"]
    stats_block = "<blockquote>" + "\n".join(stats_lines) + "</blockquote>"
    sms_block = (
        f"<blockquote>{sms_icon} "
        f"{esc(truncate(content or '', 3000))}</blockquote>"
    )
    text = f"{header}\n\n{stats_block}\n\n{sms_block}"

    username = (user_bot_username or get_user_bot_username() or "").strip()
    get_number = (
        styled_inline_btn(
            "Get Number",
            "primary",
            url=f"https://t.me/{username}",
            icon_custom_emoji_id=GROUP_FWD_EMOJI_IDS["robot"],
        )
        if username
        else styled_inline_btn(
            "Get Number",
            "primary",
            callback_data="otp:view",
            icon_custom_emoji_id=GROUP_FWD_EMOJI_IDS["robot"],
        )
    )
    brand_id = get_service_custom_emoji_id(service)
    code_button = styled_inline_btn(
        str(code),
        "success",
        copy_text=CopyTextButton(text=str(code)),
        icon_custom_emoji_id=brand_id,
    )
    rate_button = styled_inline_btn(
        f"{rate:.2f}৳",
        "success",
        copy_text=CopyTextButton(text=f"{rate:.2f}৳"),
        icon_custom_emoji_id=GROUP_FWD_EMOJI_IDS["money_bag"],
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [code_button, rate_button],
            [get_number],
        ]
    )
    return OTPCard(text=text, reply_markup=keyboard)
