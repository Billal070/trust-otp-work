"""Withdraw management fields and dynamic payment methods.

Adds nullable admin/trx metadata and widens ``method`` so custom payment
methods are possible. The legacy fixed-method CHECK constraint is dropped.

Revision ID: 0002_withdraw_management
Revises: 0001_initial_schema
Create Date: 2026-12-19 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "0002_withdraw_management"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns() -> set[str]:
    bind = op.get_bind()
    return {column["name"] for column in inspect(bind).get_columns("withdraw_requests")}


def upgrade() -> None:
    columns = _columns()
    # Railway upgrades run against an existing database: only add what is
    # missing so a re-run/partial schema can never crash startup.
    if "admin_note" not in columns:
        op.add_column(
            "withdraw_requests",
            sa.Column("admin_note", sa.String(length=255), nullable=True),
        )
    if "reject_reason" not in columns:
        op.add_column(
            "withdraw_requests",
            sa.Column("reject_reason", sa.String(length=255), nullable=True),
        )
    if "processed_at" not in columns:
        op.add_column(
            "withdraw_requests",
            sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        )

    # Custom payment-method names are longer than the original 16 chars.
    op.alter_column(
        "withdraw_requests",
        "method",
        existing_type=sa.String(length=16),
        type_=sa.String(length=64),
        existing_nullable=False,
    )
    # The fixed bKash/Nagad/Binance constraint no longer applies. Drop any
    # check constraint that referenced the method column (names vary between
    # fresh installs and upgraded databases).
    bind = op.get_bind()
    for check in inspect(bind).get_check_constraints("withdraw_requests"):
        name = check.get("name") or ""
        sqltext = (check.get("sqltext") or "").lower()
        if "method" in name.lower() or "method" in sqltext:
            op.execute(
                f'ALTER TABLE withdraw_requests DROP CONSTRAINT IF EXISTS "{name}"'
            )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE withdraw_requests "
        "ADD CONSTRAINT method_valid "
        "CHECK (method IN ('bKash', 'Nagad', 'Binance'))"
    )
    op.alter_column(
        "withdraw_requests",
        "method",
        existing_type=sa.String(length=64),
        type_=sa.String(length=16),
        existing_nullable=False,
    )
    op.drop_column("withdraw_requests", "reject_reason")
    op.drop_column("withdraw_requests", "admin_note")
