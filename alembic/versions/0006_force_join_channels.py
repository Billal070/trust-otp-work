"""Force-join channel gate configuration.

Revision ID: 0006_force_join_channels
Revises: 0005_user_wallets
Create Date: 2026-12-20 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "0006_force_join_channels"
down_revision: str | None = "0005_user_wallets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "force_join_channels" in set(inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "force_join_channels",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("chat_id", sa.String(length=128), nullable=False),
        sa.Column("invite_url", sa.String(length=512), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "sort_order", sa.Integer(), server_default="0", nullable=False
        ),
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
        sa.PrimaryKeyConstraint("id", name="pk_force_join_channels"),
        sa.UniqueConstraint("chat_id", name="uq_force_join_channels_chat_id"),
    )


def downgrade() -> None:
    op.drop_table("force_join_channels")
