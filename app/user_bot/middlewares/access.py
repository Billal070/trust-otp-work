"""Per-update DB session, user registration, ban and maintenance guard."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, TelegramObject, User as TgUser

from app.config import Settings
from app.db.models import User
from app.db.repositories import user_repo
from app.db.session import AsyncSessionLocal
from app.services.force_join import check_user_force_join
from app.services.settings_service import load_settings
from app.user_bot.constants import CB_FJ_VERIFY
from app.user_bot.force_join import send_force_join_gate
from app.user_bot.utils import answer_callback, telegram_full_name

logger = logging.getLogger(__name__)

BANNED_TEXT = (
    "🚫 <b>Your account has been banned.</b>\n\n"
    "If you believe this is a mistake, please contact support."
)
MAINTENANCE_TEXT = (
    "🛠 <b>Under Maintenance</b>\n\n"
    "We are upgrading the system right now. Please try again shortly."
)


class AccessMiddleware(BaseMiddleware):
    """Resolve the Telegram user, open a DB session, enforce access rules.

    Injects into handler data:
      * ``session``  — an open :class:`AsyncSession` (closed after the handler)
      * ``user``     — the ORM :class:`app.db.models.User` row
      * ``settings`` — a typed :class:`BotSettings` snapshot for this update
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

        full_name = telegram_full_name(tg_user)

        async with AsyncSessionLocal() as session:
            # Capture newness before get_or_create inserts the row: referral
            # links may only ever attach to brand-new users.
            existing_user = await session.get(User, tg_user.id)
            user = await user_repo.get_or_create(
                session,
                telegram_id=tg_user.id,
                username=tg_user.username,
                full_name=full_name,
            )
            current = await load_settings(session, self._app_settings)
            # Finish the setup transaction so handlers start from a clean
            # session (expire_on_commit=False keeps ``user`` attributes loaded).
            # Repository writes also go through app.db.transaction.atomic(),
            # which tolerates a read transaction started by an earlier SELECT.
            await session.commit()

            if user.is_banned:
                await self._deny(event, BANNED_TEXT)
                return None

            if current.maintenance_mode and not current.is_admin(user.telegram_id):
                await self._deny(event, MAINTENANCE_TEXT)
                return None

            # Force Join gate: /start and the Verify callback are exempt here
            # (referral linking must finish first; Verify checks fresh itself).
            bot = data.get("bot")
            needs_gate = not (
                isinstance(event, CallbackQuery)
                and event.data == CB_FJ_VERIFY
            ) and not (
                isinstance(event, Message)
                and (event.text or "").startswith("/start")
            )
            if bot is not None and needs_gate:
                fj_status = await check_user_force_join(
                    bot, session, user.telegram_id
                )
                if not fj_status.all_joined:
                    target = (
                        event
                        if isinstance(event, Message)
                        else event.message
                    )
                    if target is not None:
                        await send_force_join_gate(target, fj_status)
                    if isinstance(event, CallbackQuery):
                        await answer_callback(event)
                    return None

            data["session"] = session
            data["user"] = user
            data["settings"] = current
            data["is_new_user"] = existing_user is None
            return await handler(event, data)

    @staticmethod
    async def _deny(event: TelegramObject, text: str) -> None:
        if isinstance(event, CallbackQuery):
            await answer_callback(event, text=text, show_alert=True)
        elif isinstance(event, Message):
            try:
                await event.answer(text, parse_mode="HTML")
            except TelegramAPIError:
                logger.debug("Could not deliver access denial message", exc_info=True)
