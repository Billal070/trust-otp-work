"""Alembic async environment.

Database credentials are read from application settings (``DATABASE_URL``)
rather than stored in ``alembic.ini``.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config import get_settings, normalize_database_url
from app.db.models import Base

config = context.config
if config.config_file_name is not None and config.attributes.get(
    "configure_logger", True
):
    try:
        fileConfig(config.config_file_name, disable_existing_loggers=False)
    except Exception:
        # The app entrypoint may invoke Alembic with its own logging config;
        # a missing logging section must not block migrations.
        pass

target_metadata = Base.metadata


def _database_url() -> str:
    # Prefer an explicit sqlalchemy.url (e.g. ``alembic -x`` / tests); otherwise
    # use the same settings as the bot so Railway's DATABASE_URL works for both
    # the app engine and migrations.
    url = (config.get_main_option("sqlalchemy.url") or "").strip()
    if url:
        return normalize_database_url(url)
    return get_settings().database_url_async


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    configuration = config.get_section(config.config_ini_section, {}) or {}
    configuration["sqlalchemy.url"] = _database_url()
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
