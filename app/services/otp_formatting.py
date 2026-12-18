"""OTP regex extraction and Telegram HTML cards."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

from app.db.models import OTPStatus
from app.utils import esc, format_reward, format_utc, truncate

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
