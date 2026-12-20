"""Replace the stock welcome greeting with the Premium ROMIO greeting.

Revision ID: 0007_premium_greeting
Revises: 0006_force_join_channels
Create Date: 2026-12-20 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0007_premium_greeting"
down_revision: str | None = "0006_force_join_channels"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_DEFAULT = '👋 <b>Welcome, {full_name}!</b>\n\n🚀 <b>Trust OTP</b> — virtual numbers &amp; real OTP rewards.\n\n📲 Take a number, receive OTPs, and earn <b>{otp_reward_bdt} BDT</b> for every successful OTP.\n💸 Withdraw via bKash, Nagad or Binance once you reach <b>{min_withdraw_bdt} BDT</b>.\n\nChoose an option below to get started. 👇'
NEW_GREETING = '<tg-emoji emoji-id="5247133031235329609">??</tg-emoji> ??????? <tg-emoji emoji-id="5211112665237175703">??</tg-emoji> {full_name}\n???? ??? ???????? ???? ??????? ??????? <tg-emoji emoji-id="5787206511369391527">??</tg-emoji> ??? ??? ??? ??? ???????????? <tg-emoji emoji-id="6300719046161604882">?</tg-emoji>'


def upgrade() -> None:
    # Only replace the untouched stock message; admin-customised greetings win.
    op.execute(
        "UPDATE bot_settings SET value = "
        + op.inline_literal(NEW_GREETING)
        + " WHERE key = 'welcome_message' AND value = "
        + op.inline_literal(OLD_DEFAULT)
    )


def downgrade() -> None:
    op.execute(
        "UPDATE bot_settings SET value = "
        + op.inline_literal(OLD_DEFAULT)
        + " WHERE key = 'welcome_message' AND value = "
        + op.inline_literal(NEW_GREETING)
    )
