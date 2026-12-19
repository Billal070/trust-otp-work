"""Small shared formatting / parsing helpers."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

_TWO_DP = Decimal("0.01")
_AMOUNT_RE = re.compile(r"^\d+(?:\.\d{1,2})?$")
# Leading regional-indicator flag emoji (e.g. 🇧🇩, 🇮🇹).
_FLAG_RE = re.compile(r"^([\U0001F1E6-\U0001F1FF]{2})\s*")

_SERVICE_EMOJIS = {
    "facebook": "📘",
    "whatsapp": "💬",
    "telegram": "✈️",
    "google": "🔍",
    "instagram": "📸",
    "tiktok": "🎵",
    "twitter": "🐦",
    "x": "🐦",
    "apple": "🍎",
    "microsoft": "🪟",
    "amazon": "📦",
    "netflix": "🎬",
    "uber": "🚗",
    "paypal": "💳",
    "snapchat": "👻",
    "discord": "🎮",
    "linkedin": "💼",
    "yahoo": "📧",
    "signal": "🔒",
    "viber": "📞",
    "line": "💚",
    "wechat": "💚",
    "openai": "🤖",
    "chatgpt": "🤖",
    "binance": "💛",
    "steam": "🎮",
    "tinder": "🔥",
    "bumble": "🐝",
    "shopee": "🛍️",
    "grab": "🚕",
}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def esc(value: object) -> str:
    """Escape text for Telegram HTML parse mode."""
    if value is None:
        return ""
    return html.escape(str(value), quote=False)


def truncate(value: str, limit: int, ellipsis: str = "…") -> str:
    if limit <= 0:
        return ""
    if len(value) <= limit:
        return value
    if limit <= len(ellipsis):
        return value[:limit]
    return value[: limit - len(ellipsis)] + ellipsis


def to_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value if value is not None else "0"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def format_bdt(amount: object) -> str:
    """Format a BDT amount with two decimals and thousands separators."""
    value = to_decimal(amount).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    return f"{value:,.2f}"


def format_reward(amount: object) -> str:
    """Reward text as shown to users (keeps up to 4 decimals when needed)."""
    value = to_decimal(amount)
    two = value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    if value == two:
        return f"{two:.2f}"
    return format(quantize_money(value).normalize(), "f")


def parse_bdt_amount(text: str) -> Decimal | None:
    """Parse a user-entered BDT amount (up to 2 decimal places)."""
    cleaned = text.strip().replace(",", "").replace("৳", "").strip()
    if not _AMOUNT_RE.match(cleaned):
        return None
    try:
        value = Decimal(cleaned).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value <= 0:
        return None
    return value


def split_leading_flag(label: str) -> tuple[str, str]:
    """Split a display label into ``(flag_emoji, remaining_text)``.

    Returns ``("", label)`` when the label does not start with a flag.
    """
    text = label or ""
    match = _FLAG_RE.match(text)
    if not match:
        return "", text
    return match.group(1), text[match.end() :]


def normalize_msisdn(value: object) -> str:
    """Canonical phone form used everywhere: digits only, no ``+``/spaces."""
    return re.sub(r"\D", "", str(value or ""))


def format_msisdn(msisdn: str) -> str:
    """Render a phone number with one leading ``+`` and digits only."""
    digits = normalize_msisdn(msisdn)
    return f"+{digits}" if digits else ""


def parse_api_time(value: str) -> datetime:
    """Parse a Lamix ISO-8601 UTC timestamp into an aware UTC datetime."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Empty API timestamp")
    raw = value.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso_utc(value: datetime) -> str:
    """Format an aware datetime as ISO-8601 UTC with millisecond precision."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    value = value.astimezone(timezone.utc)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def format_utc(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M:%S UTC")


def mask_msisdn(msisdn: str) -> str:
    value = (msisdn or "").strip()
    if len(value) <= 4:
        return "•" * len(value) if value else "—"
    if len(value) <= 8:
        stars = len(value) - 3
        if stars < 1:
            return "*" * len(value)
        return value[:1] + "*" * stars + value[-2:]
    return f"{value[:4]}{'*' * max(3, len(value) - 7)}{value[-3:]}"


def service_emoji(service_name: str) -> str:
    name = (service_name or "").strip().lower()
    if name in _SERVICE_EMOJIS:
        return _SERVICE_EMOJIS[name]
    for key, emoji in _SERVICE_EMOJIS.items():
        if key in name:
            return emoji
    return "📱"


def service_label(service_name: str) -> str:
    """Exact service string for buttons (no automatic emoji prefix)."""
    return service_name or ""


def full_name_from_telegram(
    first_name: str | None, last_name: str | None, username: str | None, fallback: str
) -> str:
    parts = [part.strip() for part in (first_name, last_name) if part and part.strip()]
    name = " ".join(parts).strip()
    if name:
        return name[:255]
    if username:
        return username[:255]
    return fallback


def render_welcome(
    template: str, *, full_name: str, reward_bdt: object, min_withdraw_bdt: object
) -> str:
    """Fill the supported placeholders without using ``str.format``."""
    text = template or ""
    replacements = {
        "{full_name}": esc(full_name or "Friend"),
        "{otp_reward_bdt}": esc(format_reward(reward_bdt)),
        "{min_withdraw_bdt}": esc(format_bdt(min_withdraw_bdt)),
    }
    for placeholder, value in replacements.items():
        text = text.replace(placeholder, value)
    return text
