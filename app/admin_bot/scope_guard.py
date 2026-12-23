"""Backend section-permission guard for the Admin Bot."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.admin_bot import constants as c
from app.admin_bot.constants import (
    BTN_BROADCAST,
    BTN_DASHBOARD,
    BTN_NUMBERS,
    BTN_SETTINGS,
    BTN_SUPPORT_TICKETS,
    BTN_USERS,
    BTN_WITHDRAWS,
)
from app.config import Settings
from app.emojis import plain_button_text
from app.services import admin_rbac
from app.services.settings_service import BotSettings
from app.user_bot.utils import answer_callback

logger = logging.getLogger(__name__)

DENIED = "You don't have permission for this section."


def _starts(value: str | None, prefix: str) -> bool:
    return (value or "").startswith(prefix)


def scope_for_callback(data: str | None) -> str | None:
    if not data:
        return None
    if _starts(data, c.CB_MANAGE_ADMINS) or _starts(data, c.CB_BACKUP):
        return "manage_admins"
    if (
        _starts(data, c.CB_SUPPORT_LIST)
        or _starts(data, c.CB_SUPPORT_PAGE_PREFIX)
        or _starts(data, c.CB_SUPPORT_REPLY_PREFIX)
        or _starts(data, c.CB_SUPPORT_CLOSE_PREFIX)
    ):
        return "support"
    if (
        _starts(data, c.CB_NUMBERS)
        or _starts(data, c.CB_RANGES)
        or _starts(data, c.CB_RANGE_DETAIL_PREFIX)
        or _starts(data, c.CB_SYNC_NOW)
        or _starts(data, c.CB_UPLOAD)
        or _starts(data, "adm:panel")
        or _starts(data, c.CB_FILES)
        or _starts(data, c.CB_SOURCE_TOGGLE)
    ):
        return "numbers"
    if (
        _starts(data, c.CB_WITHDRAW_LIST)
        or _starts(data, c.CB_WITHDRAW_PAGE_PREFIX)
        or _starts(data, c.CB_WD_TAB_PREFIX)
        or _starts(data, c.CB_WD_VIEW_PREFIX)
        or _starts(data, c.CB_WD_SEARCH)
        or _starts(data, c.CB_WD_PAUSE)
        or _starts(data, c.CB_WD_METHODS)
        or _starts(data, c.CB_WD_METHOD_TOGGLE_PREFIX)
        or _starts(data, c.CB_WD_METHOD_DELETE_PREFIX)
        or _starts(data, c.CB_WD_METHOD_ADD)
        or _starts(data, c.CB_WD_ADMIN_APPROVE_PREFIX)
        or _starts(data, c.CB_WD_ADMIN_APPROVE_TRX_PREFIX)
        or _starts(data, c.CB_WD_ADMIN_REJECT_PREFIX)
        or _starts(data, c.CB_WD_REASON_PREFIX)
        or _starts(data, c.CB_WD_APPROVE_PREFIX)
        or _starts(data, c.CB_WD_REJECT_PREFIX)
    ):
        return "withdrawals"
    if (
        _starts(data, c.CB_DASHBOARD)
        or _starts(data, c.CB_USERS_DIR)
        or _starts(data, c.CB_USERS_PAGE_PREFIX)
        or _starts(data, c.CB_USERS_SEARCH)
        or _starts(data, c.CB_USERS_EXPORT)
        or _starts(data, c.CB_USER_VIEW_PREFIX)
        or _starts(data, c.CB_USER_ADD_PREFIX)
        or _starts(data, c.CB_USER_CUT_PREFIX)
        or _starts(data, c.CB_USER_BAN_PREFIX)
        or _starts(data, c.CB_SETTINGS)
        or _starts(data, c.CB_RAW_SETTINGS)
        or _starts(data, c.CB_BROADCAST_START)
    ):
        return "general"
    return None


def scope_for_message(text: str | None) -> str | None:
    label = plain_button_text(text or "")
    if label == plain_button_text(BTN_SUPPORT_TICKETS):
        return "support"
    if label == plain_button_text(BTN_NUMBERS):
        return "numbers"
    if label == plain_button_text(BTN_WITHDRAWS):
        return "withdrawals"
    if label in {
        plain_button_text(BTN_DASHBOARD),
        plain_button_text(BTN_USERS),
        plain_button_text(BTN_BROADCAST),
        plain_button_text(BTN_SETTINGS),
    }:
        return "general"
    return None


class ScopeGuardMiddleware(BaseMiddleware):
    def __init__(self, app_settings: Settings) -> None:
        self._app_settings = app_settings

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        settings: BotSettings | None = data.get("settings")
        user_id = getattr(getattr(event, "from_user", None), "id", None)
        if settings is None or user_id is None:
            return await handler(event, data)
        scope = (
            scope_for_callback(event.data)
            if isinstance(event, CallbackQuery)
            else scope_for_message(getattr(event, "text", None))
            if isinstance(event, Message)
            else None
        )
        if scope is not None and not admin_rbac.has_scope(
            self._app_settings, settings, user_id, scope
        ):
            logger.warning(
                "Blocked %s section access for admin %s", scope, user_id
            )
            if isinstance(event, CallbackQuery):
                await answer_callback(event, DENIED, show_alert=True)
            elif isinstance(event, Message):
                await event.answer(DENIED)
            return None
        return await handler(event, data)
