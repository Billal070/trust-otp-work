"""Persistent per-method user wallets.

Revision ID: 0005_user_wallets
Revises: 0004_referral_system
Create Date: 2026-12-20 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "0005_user_wallets"
down_revision: str | None = "0004_referral_system"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "user_wallets" in set(inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "user_wallets",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("method_name", sa.String(length=64), nullable=False),
        sa.Column("wallet_address", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.telegram_id"],
            name="fk_user_wallets_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_user_wallets"),
        sa.UniqueConstraint(
            "user_id", "method_name", name="uq_user_wallets_user_method"
        ),
    )
    op.create_index(
        "ix_user_wallets_user_id", "user_wallets", ["user_id"], unique=False
    )
    op.create_index(
        "ix_user_wallets_method_name",
        "user_wallets",
        ["method_name"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_user_wallets_method_name", table_name="user_wallets")
    op.drop_index("ix_user_wallets_user_id", table_name="user_wallets")
    op.drop_table("user_wallets")
