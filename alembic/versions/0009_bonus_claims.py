"""Daily/weekly OTP bonus claim ledger.

Revision ID: 0009_bonus_claims
Revises: 0008_support_media
Create Date: 2026-12-21 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "0009_bonus_claims"
down_revision: str | None = "0008_support_media"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "bonus_claims" in set(inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "bonus_claims",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("bonus_type", sa.String(length=16), nullable=False),
        sa.Column("period_key", sa.String(length=32), nullable=False),
        sa.Column("otp_count_at_claim", sa.Integer(), nullable=False),
        sa.Column("target_at_claim", sa.Integer(), nullable=False),
        sa.Column("reward_bdt", sa.Numeric(12, 2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.telegram_id"],
            name="fk_bonus_claims_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_bonus_claims"),
        sa.UniqueConstraint(
            "user_id",
            "bonus_type",
            "period_key",
            name="uq_bonus_claims_user_type_period",
        ),
    )
    op.create_index(
        "ix_bonus_claims_user_id", "bonus_claims", ["user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_bonus_claims_user_id", table_name="bonus_claims")
    op.drop_table("bonus_claims")
