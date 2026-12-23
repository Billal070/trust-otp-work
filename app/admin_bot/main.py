"""Admin panel bot dispatcher assembly (Phase 2).

The admin bot is not run as a separate process: :mod:`app.main` runs it next
to the user bot with the shared Lamix workers and health server.
"""

from __future__ import annotations

from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from app.admin_bot.handlers import build_root_router
from app.admin_bot.middlewares import AdminOnlyMiddleware
from app.admin_bot.scope_guard import ScopeGuardMiddleware
from app.config import Settings

ADMIN_COMMANDS = [
    BotCommand(command="start", description="🛡️ Admin panel"),
    BotCommand(command="cancel", description="❌ Cancel current action"),
]


def build_admin_dispatcher(app_settings: Settings) -> Dispatcher:
    """Create the admin dispatcher with strict admin-only middleware."""
    dp = Dispatcher(storage=MemoryStorage())
    admin_only = AdminOnlyMiddleware(app_settings)
    dp.message.outer_middleware(admin_only)
    dp.callback_query.outer_middleware(admin_only)
    scope_guard = ScopeGuardMiddleware(app_settings)
    dp.message.outer_middleware(scope_guard)
    dp.callback_query.outer_middleware(scope_guard)
    dp.include_router(build_root_router())
    return dp
