"""Seed the per-range OTP rate configuration row.

Rates are stored in ``bot_settings.range_otp_rates`` as a JSON object
(``range_name -> BDT``), keeping the existing key/value architecture. The
insert is idempotent so Railway upgrades never crash on re-runs.

Revision ID: 0003_range_otp_rates
Revises: 0002_withdraw_management
Create Date: 2026-12-20 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_range_otp_rates"
down_revision: str | None = "0002_withdraw_management"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO bot_settings (key, value) "
        "VALUES ('range_otp_rates', '{}') "
        "ON CONFLICT (key) DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM bot_settings WHERE key = 'range_otp_rates'")
