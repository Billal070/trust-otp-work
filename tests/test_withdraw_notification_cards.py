"""Withdrawal confirmation cards use dynamic brand + updated premium emojis."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.admin_bot.views import build_withdraw_user_notification
from app.db.models import WithdrawRequest, WithdrawStatus
from app.emojis import PREMIUM_EMOJI_MAP
from app.user_bot.views import build_withdraw_success_text

NOW = datetime(2026, 12, 19, 10, 58, 5, tzinfo=timezone.utc)

BRAND_IDS = {
    "bKash": "6237975191784266396",
    "Binance": "6237610939902858402",
    "Nagad": "6235336389647407554",
    "Rocket": "6235655011796261649",
    "Payeer": PREMIUM_EMOJI_MAP["💵"],
}

UPDATED_IDS = [
    "5206607081334906820",  # approved header
    "5282843764451195532",  # request ID / status prefix
    "5190899075968441286",  # payout / account
    "5864068125112144897",  # amount (💸)
    "6238042150324409739",  # calendar
]


def _request(method: str, status: str = WithdrawStatus.PENDING) -> WithdrawRequest:
    return WithdrawRequest(
        id=4,
        user_id=555,
        method=method,
        account_info="01914582371",
        amount_bdt=Decimal("10.00"),
        status=status,
        created_at=NOW,
        processed_at=NOW if status != WithdrawStatus.PENDING else None,
    )


def _assert_no_duplicate_icons(text: str) -> None:
    assert text.count("<tg-emoji") == text.count("</tg-emoji>")
    assert '<tg-emoji emoji-id="<tg-emoji' not in text
    assert text.count("💗") == 0


@pytest.mark.parametrize("method", list(BRAND_IDS))
def test_withdrawal_approved_card_uses_dynamic_brand_and_updated_emojis(
    method: str,
) -> None:
    request = _request(method, WithdrawStatus.APPROVED)
    request.admin_note = "TRX-123"
    text = build_withdraw_user_notification(request, approved=True)

    assert f'emoji-id="{BRAND_IDS[method]}"' in text
    for emoji_id in UPDATED_IDS:
        assert f'emoji-id="{emoji_id}"' in text
    for forbidden in ("💗", "📌", "📩"):
        assert forbidden not in text
    assert "Withdrawal Approved" in text
    assert "TRX-123" in text
    assert "19 Dec 2026, 04:58:05 PM BD" in text
    _assert_no_duplicate_icons(text)


@pytest.mark.parametrize("method", ["bKash", "Binance", "Rocket", "Payeer"])
def test_withdrawal_rejected_card_uses_dynamic_brand(method: str) -> None:
    request = _request(method, WithdrawStatus.REJECTED)
    request.reject_reason = "Wrong Number"
    text = build_withdraw_user_notification(
        request, approved=False, refunded_amount=Decimal("10.00")
    )

    assert f'emoji-id="{BRAND_IDS[method]}"' in text
    for emoji_id in UPDATED_IDS[1:]:
        assert f'emoji-id="{emoji_id}"' in text
    assert "💗" not in text
    assert "Withdrawal Rejected" in text
    assert "Wrong Number" in text
    assert "19 Dec 2026, 04:58:05 PM BD" in text
    _assert_no_duplicate_icons(text)


@pytest.mark.parametrize("method", ["Nagad", "Rocket", "Payeer"])
def test_withdrawal_submitted_card_uses_dynamic_brand(method: str) -> None:
    request = _request(method)
    text = build_withdraw_success_text(request)

    assert f'emoji-id="{BRAND_IDS[method]}"' in text
    for emoji_id in UPDATED_IDS[1:]:
        assert f'emoji-id="{emoji_id}"' in text
    assert f'emoji-id="{PREMIUM_EMOJI_MAP["✉️"]}"' in text
    assert f'emoji-id="{PREMIUM_EMOJI_MAP["❗️"]}"' in text
    assert "💗" not in text
    assert "Withdrawal Request Submitted" in text
    assert "19 Dec 2026, 04:58:05 PM BD" in text
    _assert_no_duplicate_icons(text)
