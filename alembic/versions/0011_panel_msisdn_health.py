"""Panel-scoped MSISDN uniqueness and panel health tracking.

Revision ID: 0011_panel_msisdn_health
Revises: 0010_panels
Create Date: 2026-12-23 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "0011_panel_msisdn_health"
down_revision: str | None = "0010_panels"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    dialect = bind.dialect.name

    panel_columns = {
        column["name"] for column in inspector.get_columns("panels")
    }
    if "last_error" not in panel_columns:
        op.add_column(
            "panels", sa.Column("last_error", sa.String(length=500), nullable=True)
        )
    if "last_success_at" not in panel_columns:
        op.add_column(
            "panels",
            sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        )
    if "consecutive_failures" not in panel_columns:
        op.add_column(
            "panels",
            sa.Column(
                "consecutive_failures",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
        )
    if "last_alerted_at" not in panel_columns:
        op.add_column(
            "panels",
            sa.Column("last_alerted_at", sa.DateTime(timezone=True), nullable=True),
        )

    unique_names = [
        constraint["name"]
        for constraint in inspector.get_unique_constraints("numbers")
        if constraint.get("column_names") == ["msisdn"]
    ]
    for name in unique_names:
        if dialect == "sqlite":
            with op.batch_alter_table("numbers") as batch:
                batch.drop_constraint(name, type_="unique")
        else:
            op.drop_constraint(name, "numbers", type_="unique")

    index_names = {
        index["name"] for index in inspect(bind).get_indexes("numbers")
    }
    if "ix_numbers_msisdn" not in index_names:
        op.create_index("ix_numbers_msisdn", "numbers", ["msisdn"], unique=False)
    if "uq_numbers_panel_msisdn" not in index_names:
        op.create_index(
            "uq_numbers_panel_msisdn",
            "numbers",
            [sa.text("COALESCE(panel_id, 0)"), "msisdn"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    op.drop_index("uq_numbers_panel_msisdn", table_name="numbers")

    duplicates = bind.execute(
        sa.text(
            "SELECT COALESCE(panel_id, 0), msisdn, COUNT(*) "
            "FROM numbers GROUP BY COALESCE(panel_id, 0), msisdn "
            "HAVING COUNT(*) > 1 LIMIT 1"
        )
    ).first()
    if duplicates is not None:
        raise RuntimeError(
            "Cannot downgrade: duplicate msisdn values exist across panels"
        )

    if dialect == "sqlite":
        with op.batch_alter_table("numbers") as batch:
            batch.create_unique_constraint("uq_numbers_msisdn", ["msisdn"])
    else:
        op.create_unique_constraint("uq_numbers_msisdn", "numbers", ["msisdn"])
    op.drop_index("ix_numbers_msisdn", table_name="numbers")

    op.drop_column("panels", "last_alerted_at")
    op.drop_column("panels", "consecutive_failures")
    op.drop_column("panels", "last_success_at")
    op.drop_column("panels", "last_error")
