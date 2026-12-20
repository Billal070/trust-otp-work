"""RichMessage referral dashboard (table + How It Works quote)."""

from __future__ import annotations

from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichBlockTableCell,
    RichTextBold,
    RichTextCode,
)

from app.services.referrals import (
    REFERRAL_VERIFY_BONUS_BDT,
    REFERRAL_VERIFY_OTP_COUNT,
    REFERRAL_WITHDRAW_COMMISSION_RATE,
    ReferralDashboard,
)
from app.user_bot.rich_helpers import rich_emoji_label


def _cell(text, *, align: str = "left") -> RichBlockTableCell:
    return RichBlockTableCell(align=align, valign="middle", text=text)


def _how_it_works_blocks() -> list:
    return [
        InputRichBlockParagraph(text=rich_emoji_label("🔥", "How It Works")),
        InputRichBlockParagraph(
            text=(
                f"• Friend receives {REFERRAL_VERIFY_OTP_COUNT} OTPs -> "
                f"Verified & you earn +{REFERRAL_VERIFY_BONUS_BDT:.2f}৳ "
                "automatically."
            )
        ),
        InputRichBlockParagraph(
            text=(
                "• Every approved withdrawal by your referral -> you earn "
                f"{REFERRAL_WITHDRAW_COMMISSION_RATE:.0%} lifetime commission."
            )
        ),
    ]


def build_referral_dashboard_rich(
    stats: ReferralDashboard, invite_link: str
) -> InputRichMessage:
    rows = [
        [
            _cell(rich_emoji_label("⭐", "Total Referred")),
            _cell(RichTextCode(text=str(stats.total_referred)), align="right"),
        ],
        [
            _cell(rich_emoji_label("✅", "Verified (10+ OTPs)")),
            _cell(
                RichTextCode(text=str(stats.verified_referrals)),
                align="right",
            ),
        ],
        [
            _cell(rich_emoji_label("💸", "Referral Earnings")),
            _cell(
                RichTextBold(text=f"{stats.total_earnings_bdt:.2f}৳"),
                align="right",
            ),
        ],
        [
            _cell(rich_emoji_label("🌐", "Invite Link")),
            _cell(
                RichTextCode(text=invite_link or "Unavailable"),
                align="right",
            ),
        ],
    ]
    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                text=rich_emoji_label("⭐", "REFERRAL DASHBOARD"), size=1
            ),
            InputRichBlockTable(cells=rows, is_bordered=True),
            InputRichBlockBlockQuotation(blocks=_how_it_works_blocks()),
        ]
    )


def build_referral_dashboard_html(
    stats: ReferralDashboard, invite_link: str
) -> str:
    return (
        "⭐ <b>REFERRAL DASHBOARD</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"⭐ <b>Total Referred:</b> <code>{stats.total_referred}</code>\n"
        f"✅ <b>Verified (10+ OTPs):</b> "
        f"<code>{stats.verified_referrals}</code>\n"
        f"💸 <b>Referral Earnings:</b> "
        f"<b>{stats.total_earnings_bdt:.2f}৳</b>\n"
        f"🌐 <b>Invite Link:</b> <code>{invite_link or 'Unavailable'}</code>\n\n"
        "<blockquote>🔥 <b>How It Works</b>\n"
        f"• Friend receives {REFERRAL_VERIFY_OTP_COUNT} OTPs -> Verified & "
        f"you earn +{REFERRAL_VERIFY_BONUS_BDT:.2f}৳ automatically.\n"
        "• Every approved withdrawal by your referral -> you earn "
        f"{REFERRAL_WITHDRAW_COMMISSION_RATE:.0%} lifetime commission."
        "</blockquote>"
    )
