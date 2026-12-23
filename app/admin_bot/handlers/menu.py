"""Admin menu: commands, persistent reply buttons and shared navigation.

Included before every FSM router so pressing a persistent menu button always
exits any active FSM flow instead of being treated as text input.
"""

from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    ADMIN_MENU_ROWS,
    BTN_BROADCAST,
    BTN_DASHBOARD,
    BTN_NUMBERS,
    BTN_SETTINGS,
    BTN_SUPPORT_TICKETS,
    BTN_USERS,
    BTN_WITHDRAWS,
    CB_ADMIN_HOME,
    CB_CANCEL,
)
from app.admin_bot.handlers.broadcast import begin_broadcast_message
from app.admin_bot.handlers.dashboard import show_dashboard_message
from app.admin_bot.handlers.numbers_sync import show_numbers_message
from app.admin_bot.handlers.settings import show_settings_message
from app.admin_bot.handlers.support import show_support_tickets_message
from app.admin_bot.handlers.users import (
    begin_user_search_message,
    show_users_directory_message,
)
from app.admin_bot.handlers.withdraws import show_withdraws_message
from app.admin_bot.keyboards.inline import home_keyboard
from app.admin_bot.keyboards.reply import admin_main_menu_keyboard
from app.admin_bot.views import ADMIN_HOME_TEXT, ADMIN_START_TEXT
from app.config import Settings
from app.services import admin_rbac
from app.services.settings_service import BotSettings
from app.user_bot.utils import answer_callback, safe_edit
from app.emojis import button_text_matches

router = Router(name="admin_menu")


def _general_access(
    app_settings: Settings, settings: BotSettings, user_id: int
) -> bool:
    return admin_rbac.has_scope(
        app_settings, settings, user_id, "general"
    )


def _allowed_reply_labels(
    app_settings: Settings, settings: BotSettings, user_id: int
) -> set[str]:
    if _general_access(app_settings, settings, user_id):
        return {label for row in ADMIN_MENU_ROWS for label in row}
    allowed: set[str] = set()
    if admin_rbac.has_scope(app_settings, settings, user_id, "support"):
        allowed.add(BTN_SUPPORT_TICKETS)
    if admin_rbac.has_scope(app_settings, settings, user_id, "numbers"):
        allowed.add(BTN_NUMBERS)
    if admin_rbac.has_scope(app_settings, settings, user_id, "withdrawals"):
        allowed.add(BTN_WITHDRAWS)
    return allowed


def _scoped_access_text(
    app_settings: Settings, settings: BotSettings, user_id: int
) -> str:
    scopes = [
        scope.title()
        for scope in admin_rbac.SCOPES
        if admin_rbac.has_scope(app_settings, settings, user_id, scope)
    ]
    if not scopes:
        return (
            "🛡️ <b>Admin Panel</b>\n\n"
            "No sections assigned yet — contact Owner."
        )
    return (
        "🛡️ <b>Admin Panel</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🔐 <b>Access:</b> {', '.join(scopes)}"
    )


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    state: FSMContext,
    settings: BotSettings | None = None,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    if (
        settings is not None
        and app_settings is not None
        and message.from_user is not None
        and not _general_access(app_settings, settings, message.from_user.id)
    ):
        await message.answer(
            _scoped_access_text(app_settings, settings, message.from_user.id),
            reply_markup=admin_main_menu_keyboard(
                _allowed_reply_labels(
                    app_settings, settings, message.from_user.id
                )
            ),
            parse_mode="HTML",
        )
        return
    await message.answer(
        ADMIN_START_TEXT,
        reply_markup=admin_main_menu_keyboard(),
        parse_mode="HTML",
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "✅ <b>Action cancelled.</b>\n\nUse the admin menu below to continue.",
        reply_markup=admin_main_menu_keyboard(),
        parse_mode="HTML",
    )


@router.message(button_text_matches(BTN_DASHBOARD))
async def menu_dashboard(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    number_sync: Any = None,
) -> None:
    await state.clear()
    await show_dashboard_message(message, session=session, number_sync=number_sync)


@router.message(button_text_matches(BTN_NUMBERS))
async def menu_numbers(
    message: Message,
    state: FSMContext,
    settings: BotSettings,
    number_sync: Any = None,
    session: AsyncSession | None = None,
) -> None:
    await state.clear()
    await show_numbers_message(
        message,
        settings=settings,
        number_sync=number_sync,
        session=session,
    )


@router.message(button_text_matches(BTN_WITHDRAWS))
async def menu_withdraws(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    await state.clear()
    await show_withdraws_message(message, session=session, settings=settings)


@router.message(button_text_matches(BTN_USERS))
async def menu_users(
    message: Message,
    state: FSMContext,
    session: AsyncSession | None = None,
) -> None:
    await state.clear()
    if session is None:
        await begin_user_search_message(message, state)
    else:
        await show_users_directory_message(message, session=session)


@router.message(button_text_matches(BTN_SETTINGS))
async def menu_settings(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    await show_settings_message(
        message, session=session, app_settings=app_settings
    )


@router.message(button_text_matches(BTN_BROADCAST))
async def menu_broadcast(
    message: Message,
    state: FSMContext,
) -> None:
    await begin_broadcast_message(message, state)


@router.message(button_text_matches(BTN_SUPPORT_TICKETS))
async def menu_support_tickets(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await show_support_tickets_message(message, session=session)


@router.callback_query(F.data == CB_ADMIN_HOME)
async def cb_admin_home(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings | None = None,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    if (
        settings is not None
        and app_settings is not None
        and not _general_access(app_settings, settings, call.from_user.id)
    ):
        await safe_edit(
            call,
            _scoped_access_text(app_settings, settings, call.from_user.id),
        )
    else:
        await safe_edit(call, ADMIN_HOME_TEXT, home_keyboard())
    await answer_callback(call)


@router.callback_query(F.data == CB_CANCEL)
async def cb_cancel(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_edit(
        call,
        "❌ <b>Action cancelled.</b>\n\nUse the admin menu below to continue.",
        home_keyboard(),
    )
    await answer_callback(call, "Cancelled.")
