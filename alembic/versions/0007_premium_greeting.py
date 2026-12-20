"""Replace the stock welcome greeting with the Premium ROMIO greeting.

Revision ID: 0007_premium_greeting
Revises: 0006_force_join_channels
Create Date: 2026-12-20 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_premium_greeting"
down_revision: str | None = "0006_force_join_channels"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_DEFAULT = '👋 <b>Welcome, {full_name}!</b>\n\n🚀 <b>Trust OTP</b> — virtual numbers &amp; real OTP rewards.\n\n📲 Take a number, receive OTPs, and earn <b>{otp_reward_bdt} BDT</b> for every successful OTP.\n💸 Withdraw via bKash, Nagad or Binance once you reach <b>{min_withdraw_bdt} BDT</b>.\n\nChoose an option below to get started. 👇'
NEW_GREETING = (
    '<tg-emoji emoji-id="5247133031235329609">👋</tg-emoji> ᴡᴇʟᴄᴏᴍᴇ '
    '<tg-emoji emoji-id="5211112665237175703">🧭</tg-emoji> {full_name}\n'
    "ᴛʜɪꜱ ʙᴏᴛ ᴘʀᴏᴠɪᴅᴇꜱ ꜰʀᴇᴇ ᴠɪʀᴛᴜᴀʟ ɴᴜᴍʙᴇʀꜱ "
    '<tg-emoji emoji-id="5787206511369391527">📱</tg-emoji> ꜰᴏʀ ꜱᴍꜱ ᴀɴᴅ ᴏᴛᴘ '
    "ᴠᴇʀɪꜰɪᴄᴀᴛɪᴏɴ "
    '<tg-emoji emoji-id="6300719046161604882">✅</tg-emoji>'
)

_UPDATE = sa.text(
    "UPDATE bot_settings SET value = :new_value "
    "WHERE key = 'welcome_message' AND value = :old_value"
)


def upgrade() -> None:
    # Only replace the untouched stock message; admin-customised greetings win.
    op.get_bind().execute(
        _UPDATE, {"new_value": NEW_GREETING, "old_value": OLD_DEFAULT}
    )


def downgrade() -> None:
    op.get_bind().execute(
        _UPDATE, {"new_value": OLD_DEFAULT, "old_value": NEW_GREETING}
    )
