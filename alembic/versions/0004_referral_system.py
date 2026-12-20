"""Referral system columns and audit ledger.

Revision ID: 0004_referral_system
Revises: 0003_range_otp_rates
Create Date: 2026-12-20 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "0004_referral_system"
down_revision: str | None = "0003_range_otp_rates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _user_columns() -> set[str]:
    return {
        column["name"]
        for column in inspect(op.get_bind()).get_columns("users")
    }


def upgrade() -> None:
    columns = _user_columns()
    if "referred_by_id" not in columns:
        op.add_column(
            "users",
            sa.Column("referred_by_id", sa.BigInteger(), nullable=True),
        )
        op.create_foreign_key(
            "fk_users_referred_by_id_users",
            "users",
            "users",
            ["referred_by_id"],
            ["telegram_id"],
            ondelete="SET NULL",
        )
    if "referral_verified_at" not in columns:
        op.add_column(
            "users",
            sa.Column(
                "referral_verified_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        )
    if "referral_bonus_paid" not in columns:
        op.add_column(
            "users",
            sa.Column(
                "referral_bonus_paid",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )

    indexes = {
        index["name"] for index in inspect(op.get_bind()).get_indexes("users")
    }
    if "ix_users_referred_by_id" not in indexes:
        op.create_index(
            "ix_users_referred_by_id", "users", ["referred_by_id"], unique=False
        )

    tables = set(inspect(op.get_bind()).get_table_names())
    if "referral_earnings" not in tables:
        op.create_table(
            "referral_earnings",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("referrer_id", sa.BigInteger(), nullable=False),
            sa.Column("referred_user_id", sa.BigInteger(), nullable=False),
            sa.Column("event_type", sa.String(length=32), nullable=False),
            sa.Column("amount_bdt", sa.Numeric(12, 2), nullable=False),
            sa.Column("withdraw_request_id", sa.BigInteger(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(
                ["referrer_id"],
                ["users.telegram_id"],
                name="fk_referral_earnings_referrer_id_users",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["referred_user_id"],
                ["users.telegram_id"],
                name="fk_referral_earnings_referred_user_id_users",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["withdraw_request_id"],
                ["withdraw_requests.id"],
                name="fk_referral_earnings_withdraw_request_id_withdraw_requests",
                ondelete="SET NULL",
            ),
            sa.PrimaryKeyConstraint("id", name="pk_referral_earnings"),
            sa.UniqueConstraint(
                "withdraw_request_id",
                name="uq_referral_earnings_withdraw_request_id",
            ),
        )
        op.create_index(
            "ix_referral_earnings_referrer_id",
            "referral_earnings",
            ["referrer_id"],
            unique=False,
        )
        op.create_index(
            "ix_referral_earnings_referred_user_id",
            "referral_earnings",
            ["referred_user_id"],
            unique=False,
        )
        op.create_index(
            "uq_referral_earnings_verify_bonus",
            "referral_earnings",
            ["referred_user_id"],
            unique=True,
            postgresql_where=sa.text("event_type = 'verify_bonus'"),
        )


def downgrade() -> None:
    op.drop_index(
        "uq_referral_earnings_verify_bonus", table_name="referral_earnings"
    )
    op.drop_index(
        "ix_referral_earnings_referred_user_id", table_name="referral_earnings"
    )
    op.drop_index(
        "ix_referral_earnings_referrer_id", table_name="referral_earnings"
    )
    op.drop_table("referral_earnings")
    op.drop_index("ix_users_referred_by_id", table_name="users")
    op.drop_column("users", "referral_bonus_paid")
    op.drop_column("users", "referral_verified_at")
    op.drop_constraint(
        "fk_users_referred_by_id_users", "users", type_="foreignkey"
    )
    op.drop_column("users", "referred_by_id")
