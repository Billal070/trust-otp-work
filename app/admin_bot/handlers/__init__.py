"""Router assembly for the Phase 2 admin panel bot.

``menu`` is included first so persistent reply-keyboard buttons and commands
always clear any active FSM flow. ``fallback`` is included last, and its error
handler is registered on the root router.
"""

from __future__ import annotations

from aiogram import Router

from app.admin_bot.handlers import (
    admins,
    audit,
    backup,
    broadcast,
    dashboard,
    fallback,
    force_join,
    manage_files,
    menu,
    numbers_sync,
    panels,
    settings,
    support,
    users,
    withdraws,
)


def build_root_router() -> Router:
    root = Router(name="admin_bot_root")
    root.include_router(menu.router)
    root.include_router(dashboard.router)
    root.include_router(numbers_sync.router)
    root.include_router(manage_files.router)
    root.include_router(withdraws.router)
    root.include_router(support.router)
    root.include_router(users.router)
    root.include_router(admins.router)
    root.include_router(settings.router)
    root.include_router(panels.router)
    root.include_router(force_join.router)
    root.include_router(backup.router)
    root.include_router(broadcast.router)
    root.include_router(audit.router)
    root.include_router(fallback.router)
    root.errors.register(fallback.error_handler)
    return root
