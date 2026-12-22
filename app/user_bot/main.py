"""User bot entrypoint: migrations → bot, OTP poller, number sync, health server."""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from app.config import Settings, get_settings
from app.db.migrate import run_migrations
from app.db.repositories import panel_repo
from app.db.session import AsyncSessionLocal, dispose_engine
from app.emojis import register_premium_emoji_middleware
from app.logging_config import configure_logging
from app.services.lamix_client import LamixClient
from app.services.number_sync import NumberSyncService
from app.services.otp_formatting import set_user_bot_username
from app.services.panel_bootstrap import ensure_default_panel
from app.services.otp_poller import OTPPoller
from app.services.panel_worker import MultiPanelWorker
from app.services.settings_service import seed_default_settings
from app.user_bot.handlers import build_root_router
from app.user_bot.health import start_health_server
from app.user_bot.middlewares import AccessMiddleware

logger = logging.getLogger(__name__)


def build_dispatcher(app_settings: Settings) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    access = AccessMiddleware(app_settings)
    dp.message.outer_middleware(access)
    dp.callback_query.outer_middleware(access)
    dp.include_router(build_root_router())
    return dp


async def _set_bot_commands(bot: Bot) -> None:
    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="🏠 Main menu"),
                BotCommand(command="cancel", description="❌ Cancel current action"),
            ]
        )
    except TelegramAPIError as exc:
        logger.warning("Could not set bot commands: %s", exc)


async def run_bot(app_settings: Settings | None = None) -> None:
    """Start the bot and its background workers; clean up on shutdown."""
    app_settings = app_settings or get_settings()

    bot = Bot(
        token=app_settings.user_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    register_premium_emoji_middleware(
        bot, enabled=app_settings.premium_emojis_enabled
    )
    lamix = LamixClient(
        base_url=app_settings.lamix_api_base_url,
        token=app_settings.lamix_api_token,
    )
    dp = build_dispatcher(app_settings)

    poller = OTPPoller(
        client=lamix,
        bot=bot,
        session_factory=AsyncSessionLocal,
        app_settings=app_settings,
    )
    number_sync = NumberSyncService(
        client=lamix,
        session_factory=AsyncSessionLocal,
        interval_seconds=app_settings.number_sync_interval_seconds,
    )

    health_server: asyncio.AbstractServer | None = None
    background_tasks: list[asyncio.Task] = []

    try:
        if not app_settings.admin_ids:
            logger.warning(
                "ADMIN_IDS is empty: withdraw alerts and support replies cannot "
                "reach an admin until at least one admin ID is configured"
            )
        if app_settings.otp_group_id is None:
            logger.warning(
                "OTP_GROUP_ID is not configured: OTP cards will not be forwarded "
                "to a Telegram group"
            )

        # Guarantee default settings exist even if the migration seed was
        # skipped; existing (admin-edited) values are never overwritten.
        panel_count = 0
        async with AsyncSessionLocal() as session:
            await seed_default_settings(session, app_settings)
            await ensure_default_panel(session, app_settings)
            try:
                panel_count = await panel_repo.count_panels(session)
            except Exception:  # noqa: BLE001 - legacy fallback
                logger.warning("Could not count panels", exc_info=True)

        await _set_bot_commands(bot)
        me = await bot.get_me()
        set_user_bot_username(me.username)
        logger.info("Starting user bot @%s (id=%s)", me.username, me.id)

        if app_settings.port:
            health_server = await start_health_server(app_settings.port)

        if panel_count > 0:
            panel_worker = MultiPanelWorker(
                session_factory=AsyncSessionLocal,
                bot=bot,
                app_settings=app_settings,
                otp_poller=poller,
                otp_interval_seconds=app_settings.otp_poll_interval_seconds,
                sync_interval_seconds=app_settings.number_sync_interval_seconds,
                admin_ids=tuple(app_settings.admin_ids),
            )
            background_tasks = [
                asyncio.create_task(
                    panel_worker.run_otp_loop(), name="multi-panel-otp-poller"
                ),
                asyncio.create_task(
                    panel_worker.run_sync_loop(), name="multi-panel-number-sync"
                ),
            ]
        else:
            background_tasks = [
                asyncio.create_task(number_sync.run(), name="lamix-number-sync"),
                asyncio.create_task(poller.run(), name="lamix-otp-poller"),
            ]

        allowed_updates = dp.resolve_used_update_types()
        await dp.start_polling(bot, allowed_updates=allowed_updates)
    finally:
        for task in background_tasks:
            task.cancel()
        for task in background_tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001
                logger.exception("Background task %s stopped with an error", task.get_name())

        if health_server is not None:
            health_server.close()
            try:
                await health_server.wait_closed()
            except Exception:  # noqa: BLE001
                logger.debug("Health server shutdown error", exc_info=True)

        try:
            await lamix.aclose()
        finally:
            await bot.session.close()
            await dispose_engine()
        logger.info("User bot stopped cleanly")


def main() -> None:
    app_settings = get_settings()
    configure_logging(app_settings.log_level)
    logger.info("Applying database migrations...")
    run_migrations()
    asyncio.run(run_bot(app_settings))


if __name__ == "__main__":
    main()
