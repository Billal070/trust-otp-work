"""Admin-only middleware: strict allow-list, per-update DB session, settings."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, TelegramObject, User as TgUser

from app.config import Settings
from app.db.session import AsyncSessionLocal
from app.services.settings_service import load_settings
from app.user_bot.utils import answer_callback

logger = logging.getLogger(__name__)

ADMIN_ONLY_TEXT = (
    "⛔ <b>Admins only.</b>\n\nThis bot is restricted to administrators."
)


class AdminOnlyMiddleware(BaseMiddleware):
    """Allow only Telegram IDs listed in ``settings.admin_ids``.

    Runs as an outer middleware on every admin-bot message and callback
    query. Unauthorized users never reach a handler and no DB session is
    opened for them. Injects into handler data:
      * ``session``      — open :class:`AsyncSession` (closed after handler)
      * ``settings``     — typed :class:`BotSettings` snapshot for this update
      * ``app_settings`` — process :class:`Settings`
    """

    def __init__(self, app_settings: Settings) -> None:
        self._app_settings = app_settings

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user: TgUser | None = getattr(event, "from_user", None)
        if tg_user is None or tg_user.is_bot:
            return None

        if not self._app_settings.is_admin(tg_user.id):
            logger.warning(
                "Blocked unauthorized admin-bot access from user id=%s",
                tg_user.id,
            )
            await self._deny(event)
            return None

        async with AsyncSessionLocal() as session:
            current = await load_settings(session, self._app_settings)
            # Close the read transaction so handlers start from a clean
            # session; expire_on_commit=False keeps loaded values usable.
            await session.commit()

            if not current.is_admin(tg_user.id):
                await self._deny(event)
                return None

            data["session"] = session
            data["settings"] = current
            data["app_settings"] = self._app_settings
            return await handler(event, data)

    @staticmethod
    async def _deny(event: TelegramObject) -> None:
        if isinstance(event, CallbackQuery):
            await answer_callback(event, text=ADMIN_ONLY_TEXT, show_alert=True)
        elif isinstance(event, Message):
            try:
                await event.answer(ADMIN_ONLY_TEXT, parse_mode="HTML")
            except TelegramAPIError:
                logger.debug("Could not deliver admin denial message", exc_info=True)
