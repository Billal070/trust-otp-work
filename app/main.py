"""Unified Phase 2 process entrypoint.

Runs, inside one Railway web process:

* the HTTP health server (when ``PORT`` is set),
* Alembic migrations + default ``bot_settings`` seeding (from :func:`main`),
* shared background workers (``OTPPoller`` + ``NumberSyncService``),
* the User Bot polling loop, and
* the Admin Panel Bot polling loop **only** when ``ADMIN_BOT_TOKEN`` is set.

If ``ADMIN_BOT_TOKEN`` is missing/blank, a clear warning is logged and the
user bot keeps running normally; admin notifications fall back to the user bot.
"""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand

from app.admin_bot.main import ADMIN_COMMANDS, build_admin_dispatcher
from app.config import Settings, get_settings
from app.db.migrate import run_migrations
from app.db.repositories import panel_repo
from app.db.session import AsyncSessionLocal, dispose_engine
from app.emojis import register_premium_emoji_middleware
from app.logging_config import configure_logging
from app.services.auto_backup import run_auto_backup_loop
from app.services.lamix_client import LamixClient
from app.services.number_sync import NumberSyncService
from app.services.otp_formatting import set_user_bot_username
from app.services.panel_bootstrap import ensure_default_panel
from app.services.otp_poller import OTPPoller
from app.services.panel_worker import MultiPanelWorker
from app.services.settings_service import seed_default_settings
from app.user_bot.health import start_health_server
from app.user_bot.main import build_dispatcher as build_user_dispatcher

logger = logging.getLogger(__name__)

USER_COMMANDS = [
    BotCommand(command="start", description="🏠 Main menu"),
    BotCommand(command="cancel", description="❌ Cancel current action"),
]


def create_bots(app_settings: Settings) -> tuple[Bot, Bot | None]:
    """Create the user bot and (if configured) the admin panel bot."""
    properties = DefaultBotProperties(parse_mode=ParseMode.HTML)
    user_bot = Bot(token=app_settings.user_bot_token, default=properties)
    register_premium_emoji_middleware(
        user_bot, enabled=app_settings.premium_emojis_enabled
    )

    admin_bot: Bot | None = None
    admin_token = (app_settings.admin_bot_token or "").strip()
    if admin_token:
        admin_bot = Bot(token=admin_token, default=properties)
        register_premium_emoji_middleware(
            admin_bot, enabled=app_settings.premium_emojis_enabled
        )
    else:
        logger.warning(
            "ADMIN_BOT_TOKEN is not configured: admin panel bot polling is "
            "disabled and the user bot will continue normally; admin "
            "notifications will fall back to the user bot"
        )
    return user_bot, admin_bot


async def _set_bot_commands(
    bot: Bot, commands: list[BotCommand], label: str
) -> None:
    try:
        await bot.set_my_commands(commands)
    except TelegramAPIError as exc:
        logger.warning("Could not set %s commands: %s", label, exc)


async def _wait_for_pollers(
    pollers: list[tuple[Dispatcher, asyncio.Task]],
) -> None:
    """Wait until a poller stops (signal/error), then stop the others cleanly."""
    tasks = [task for _, task in pollers]
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    if pending:
        for dispatcher, task in pollers:
            if not task.done():
                try:
                    await dispatcher.stop_polling()
                except Exception:  # noqa: BLE001 - best-effort shutdown
                    logger.debug("stop_polling failed", exc_info=True)
        results = await asyncio.gather(*pending, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception) and not isinstance(
                result, asyncio.CancelledError
            ):
                logger.warning("Poller stopped with an error: %s", result)

    for task in done:
        if task.cancelled():
            continue
        exc = task.exception()
        if exc is not None:
            raise exc


async def run_application(app_settings: Settings | None = None) -> None:
    """Start both bots and shared workers; clean up on shutdown."""
    app_settings = app_settings or get_settings()

    user_bot, admin_bot = create_bots(app_settings)
    lamix = LamixClient(
        base_url=app_settings.lamix_api_base_url,
        token=app_settings.lamix_api_token,
    )
    user_dp = build_user_dispatcher(app_settings)
    admin_dp: Dispatcher | None = (
        build_admin_dispatcher(app_settings) if admin_bot is not None else None
    )

    poller = OTPPoller(
        client=lamix,
        bot=user_bot,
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
    pollers: list[tuple[Dispatcher, asyncio.Task]] = []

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
            except Exception:  # noqa: BLE001 - fall back to legacy workers
                logger.warning(
                    "Could not count panels; using legacy workers",
                    exc_info=True,
                )

        await _set_bot_commands(user_bot, USER_COMMANDS, "user bot")
        me = await user_bot.get_me()
        set_user_bot_username(me.username)
        logger.info("Starting user bot @%s (id=%s)", me.username, me.id)

        if admin_bot is not None:
            try:
                await _set_bot_commands(admin_bot, ADMIN_COMMANDS, "admin bot")
                admin_me = await admin_bot.get_me()
                logger.info(
                    "Starting admin panel bot @%s (id=%s)", admin_me.username, admin_me.id
                )
            except TelegramAPIError as exc:
                logger.error(
                    "Admin bot could not start (%s); continuing with the user bot only",
                    exc,
                )
                try:
                    await admin_bot.session.close()
                finally:
                    admin_bot = None
                    admin_dp = None

        if app_settings.port:
            health_server = await start_health_server(app_settings.port)

        if panel_count > 0:
            panel_worker = MultiPanelWorker(
                session_factory=AsyncSessionLocal,
                bot=user_bot,
                app_settings=app_settings,
                otp_poller=poller,
                otp_interval_seconds=app_settings.otp_poll_interval_seconds,
                sync_interval_seconds=app_settings.number_sync_interval_seconds,
                alert_bot=admin_bot,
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
            logger.info("Started multi-panel workers for %d panel(s)", panel_count)
        else:
            background_tasks = [
                asyncio.create_task(number_sync.run(), name="lamix-number-sync"),
                asyncio.create_task(poller.run(), name="lamix-otp-poller"),
            ]
            logger.info("No panels found; using legacy Lamix workers")

        background_tasks.append(
            asyncio.create_task(
                run_auto_backup_loop(
                    admin_bot or user_bot,
                    AsyncSessionLocal,
                    app_settings,
                ),
                name="auto-backup",
            )
        )

        user_polling = asyncio.create_task(
            user_dp.start_polling(
                user_bot,
                allowed_updates=user_dp.resolve_used_update_types(),
                close_bot_session=False,
                handle_signals=False,
                admin_bot=admin_bot,
            ),
            name="user-bot-polling",
        )
        pollers.append((user_dp, user_polling))

        if admin_bot is not None and admin_dp is not None:
            admin_polling = asyncio.create_task(
                admin_dp.start_polling(
                    admin_bot,
                    allowed_updates=admin_dp.resolve_used_update_types(),
                    close_bot_session=False,
                    handle_signals=False,
                    user_bot=user_bot,
                    admin_bot=admin_bot,
                    number_sync=number_sync,
                ),
                name="admin-bot-polling",
            )
            pollers.append((admin_dp, admin_polling))
            logger.info("Admin panel bot polling enabled for %d admin(s)", len(app_settings.admin_ids))
        else:
            logger.warning(
                "Admin panel bot is not polling (ADMIN_BOT_TOKEN missing or "
                "invalid); user bot is running normally"
            )

        await _wait_for_pollers(pollers)
    finally:
        all_tasks = [*(task for _, task in pollers), *background_tasks]
        for task in all_tasks:
            if not task.done():
                task.cancel()
        for task in all_tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001
                logger.exception(
                    "Task %s stopped with an error", task.get_name()
                )

        if health_server is not None:
            health_server.close()
            try:
                await health_server.wait_closed()
            except Exception:  # noqa: BLE001
                logger.debug("Health server shutdown error", exc_info=True)

        try:
            await lamix.aclose()
        finally:
            try:
                await user_bot.session.close()
            finally:
                try:
                    if admin_bot is not None:
                        await admin_bot.session.close()
                finally:
                    await dispose_engine()
        logger.info("Unified bot process stopped cleanly")


def main() -> None:
    app_settings = get_settings()
    configure_logging(app_settings.log_level)
    logger.info("Applying database migrations...")
    run_migrations()
    asyncio.run(run_application(app_settings))


if __name__ == "__main__":
    main()
