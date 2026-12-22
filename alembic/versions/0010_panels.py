"""Multi-panel foundation: panels table and panel_id columns.

Revision ID: 0010_panels
Revises: 0009_bonus_claims
Create Date: 2026-12-21 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "0010_panels"
down_revision: str | None = "0009_bonus_claims"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if "panels" not in set(inspector.get_table_names()):
        op.create_table(
            "panels",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("provider_type", sa.String(length=50), nullable=False),
            sa.Column("base_url", sa.String(length=500), nullable=False),
            sa.Column("api_key_encrypted", sa.Text(), nullable=False),
            sa.Column(
                "is_active",
                sa.Boolean(),
                server_default=sa.text("true"),
                nullable=False,
            ),
            sa.Column("poll_cursor", sa.String(length=255), nullable=True),
            sa.Column("extra_config", sa.Text(), nullable=True),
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
            sa.PrimaryKeyConstraint("id", name="pk_panels"),
            sa.UniqueConstraint("name", name="uq_panels_name"),
        )
        op.create_index(
            "ix_panels_provider_type", "panels", ["provider_type"], unique=False
        )
        op.create_index(
            "ix_panels_is_active", "panels", ["is_active"], unique=False
        )

    for table in ("numbers", "otp_logs"):
        columns = {
            column["name"]
            for column in inspect(bind).get_columns(table)
        }
        if "panel_id" not in columns:
            op.add_column(
                table,
                sa.Column("panel_id", sa.Integer(), nullable=True),
            )
            op.create_foreign_key(
                f"fk_{table}_panel_id_panels",
                table,
                "panels",
                ["panel_id"],
                ["id"],
                ondelete="SET NULL",
            )
            op.create_index(
                f"ix_{table}_panel_id", table, ["panel_id"], unique=False
            )


def downgrade() -> None:
    op.drop_index("ix_otp_logs_panel_id", table_name="otp_logs")
    op.drop_constraint(
        "fk_otp_logs_panel_id_panels", "otp_logs", type_="foreignkey"
    )
    op.drop_column("otp_logs", "panel_id")
    op.drop_index("ix_numbers_panel_id", table_name="numbers")
    op.drop_constraint(
        "fk_numbers_panel_id_panels", "numbers", type_="foreignkey"
    )
    op.drop_column("numbers", "panel_id")
    op.drop_index("ix_panels_is_active", table_name="panels")
    op.drop_index("ix_panels_provider_type", table_name="panels")
    op.drop_table("panels")
