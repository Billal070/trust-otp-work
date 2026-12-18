"""Initial Phase 1 schema and default bot settings.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-18 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(12, 4)

DEFAULT_WELCOME_MESSAGE = (
    "👋 <b>Welcome, {full_name}!</b>\n\n"
    "🚀 <b>Trust OTP</b> — virtual numbers &amp; real OTP rewards.\n\n"
    "📲 Take a number, receive OTPs, and earn <b>{otp_reward_bdt} BDT</b> "
    "for every successful OTP.\n"
    "💸 Withdraw via bKash, Nagad or Binance once you reach "
    "<b>{min_withdraw_bdt} BDT</b>.\n\n"
    "Choose an option below to get started. 👇"
)

DEFAULT_SETTINGS = (
    ("otp_reward_bdt", "2.00"),
    ("min_withdraw_bdt", "50.00"),
    ("welcome_message", DEFAULT_WELCOME_MESSAGE),
    ("otp_group_id", ""),
    ("maintenance_mode", "false"),
    ("credit_on_pending", "true"),
    ("enabled_services", '["Facebook", "WhatsApp", "Telegram"]'),
)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("telegram_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("balance_bdt", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("total_otps", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "total_earned_bdt", MONEY, server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "is_banned",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "balance_bdt >= 0", name="balance_non_negative"
        ),
        sa.PrimaryKeyConstraint("telegram_id", name="pk_users"),
    )

    op.create_table(
        "bot_settings",
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("key", name="pk_bot_settings"),
    )

    op.create_table(
        "numbers",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("msisdn", sa.String(length=32), nullable=False),
        sa.Column("range_name", sa.String(length=128), nullable=False),
        sa.Column("range_id", sa.String(length=64), nullable=True),
        sa.Column("service_name", sa.String(length=64), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default=sa.text("'available'"),
            nullable=False,
        ),
        sa.Column("locked_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('available', 'locked', 'inactive')",
            name="status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["locked_by_user_id"],
            ["users.telegram_id"],
            name="fk_numbers_locked_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_numbers"),
        sa.UniqueConstraint("msisdn", name="uq_numbers_msisdn"),
    )
    op.create_index("ix_numbers_status", "numbers", ["status"], unique=False)
    op.create_index(
        "ix_numbers_range_name", "numbers", ["range_name"], unique=False
    )
    op.create_index(
        "ix_numbers_service_name", "numbers", ["service_name"], unique=False
    )
    op.create_index(
        "ix_numbers_locked_by_user_id",
        "numbers",
        ["locked_by_user_id"],
        unique=False,
    )

    op.create_table(
        "otp_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("msisdn", sa.String(length=32), nullable=False),
        sa.Column("cli", sa.String(length=128), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("otp_code", sa.String(length=64), nullable=True),
        sa.Column("range_name", sa.String(length=128), nullable=False),
        sa.Column("api_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("api_status", sa.String(length=24), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("reward_bdt", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("credited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "forwarded_to_group",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "forwarded_to_user",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.telegram_id"],
            name="fk_otp_logs_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_otp_logs"),
        sa.UniqueConstraint(
            "msisdn",
            "cli",
            "api_time",
            "content",
            name="uq_otp_logs_dedup",
        ),
    )
    op.create_index("ix_otp_logs_api_time", "otp_logs", ["api_time"], unique=False)
    op.create_index("ix_otp_logs_user_id", "otp_logs", ["user_id"], unique=False)
    op.create_index("ix_otp_logs_msisdn", "otp_logs", ["msisdn"], unique=False)

    op.create_table(
        "withdraw_requests",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("account_info", sa.String(length=255), nullable=False),
        sa.Column("amount_bdt", MONEY, nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "amount_bdt > 0", name="amount_positive"
        ),
        sa.CheckConstraint(
            "method IN ('bKash', 'Nagad', 'Binance')",
            name="method_valid",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.telegram_id"],
            name="fk_withdraw_requests_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_withdraw_requests"),
    )
    op.create_index(
        "ix_withdraw_requests_user_id",
        "withdraw_requests",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_withdraw_requests_status",
        "withdraw_requests",
        ["status"],
        unique=False,
    )

    op.create_table(
        "support_tickets",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("user_message_id", sa.BigInteger(), nullable=True),
        sa.Column("admin_message_id", sa.BigInteger(), nullable=True),
        sa.Column("message_text", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default=sa.text("'open'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('open', 'replied')",
            name="status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.telegram_id"],
            name="fk_support_tickets_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_support_tickets"),
    )
    op.create_index(
        "ix_support_tickets_user_id",
        "support_tickets",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_support_tickets_status",
        "support_tickets",
        ["status"],
        unique=False,
    )

    insert_sql = sa.text(
        "INSERT INTO bot_settings (key, value) VALUES (:key, :value) "
        "ON CONFLICT (key) DO NOTHING"
    ).bindparams(sa.bindparam("key"), sa.bindparam("value"))
    for key, value in DEFAULT_SETTINGS:
        op.execute(insert_sql.bindparams(key=key, value=value))


def downgrade() -> None:
    op.drop_index("ix_support_tickets_status", table_name="support_tickets")
    op.drop_index("ix_support_tickets_user_id", table_name="support_tickets")
    op.drop_table("support_tickets")

    op.drop_index("ix_withdraw_requests_status", table_name="withdraw_requests")
    op.drop_index("ix_withdraw_requests_user_id", table_name="withdraw_requests")
    op.drop_table("withdraw_requests")

    op.drop_index("ix_otp_logs_msisdn", table_name="otp_logs")
    op.drop_index("ix_otp_logs_user_id", table_name="otp_logs")
    op.drop_index("ix_otp_logs_api_time", table_name="otp_logs")
    op.drop_table("otp_logs")

    op.drop_index("ix_numbers_locked_by_user_id", table_name="numbers")
    op.drop_index("ix_numbers_service_name", table_name="numbers")
    op.drop_index("ix_numbers_range_name", table_name="numbers")
    op.drop_index("ix_numbers_status", table_name="numbers")
    op.drop_table("numbers")

    op.drop_table("bot_settings")
    op.drop_table("users")
