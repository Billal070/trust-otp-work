"""Support media attachments and closed ticket status.

Revision ID: 0008_support_media
Revises: 0007_premium_greeting
Create Date: 2026-12-20 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "0008_support_media"
down_revision: str | None = "0007_premium_greeting"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = {
    "media_type": sa.String(length=24),
    "media_file_name": sa.String(length=255),
    "media_file_size": sa.Integer(),
    "user_bot_file_id": sa.String(length=255),
    "admin_bot_file_id": sa.String(length=255),
}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    existing = {
        column["name"]
        for column in inspector.get_columns("support_tickets")
    }
    for name, column_type in _COLUMNS.items():
        if name not in existing:
            op.add_column(
                "support_tickets",
                sa.Column(name, column_type, nullable=True),
            )

    for check in inspector.get_check_constraints("support_tickets"):
        sqltext = (check.get("sqltext") or "").lower()
        name = check.get("name") or ""
        if "status" in sqltext and "open" in sqltext:
            op.execute(
                f'ALTER TABLE support_tickets DROP CONSTRAINT IF EXISTS "{name}"'
            )
    op.execute(
        "ALTER TABLE support_tickets ADD CONSTRAINT status_valid "
        "CHECK (status IN ('open', 'replied', 'closed'))"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE support_tickets DROP CONSTRAINT IF EXISTS status_valid"
    )
    op.execute(
        "ALTER TABLE support_tickets ADD CONSTRAINT status_valid "
        "CHECK (status IN ('open', 'replied'))"
    )
    for name in reversed(list(_COLUMNS)):
        op.drop_column("support_tickets", name)
