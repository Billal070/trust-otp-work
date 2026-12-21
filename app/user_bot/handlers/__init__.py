"""Router assembly for the user bot.

Inclusion order is deliberate:
1. ``menu`` handles every command/menu button/navigation callback first, so
   pressing a persistent menu button always exits any active FSM flow.
2. Feature callback/FSM routers follow.
3. ``fallback`` is last; its error handler is registered on the root router so
   exceptions from every child router propagate to it.
"""

from __future__ import annotations

from aiogram import Router

from app.user_bot.handlers import (
    balance,
    bonus,
    fallback,
    force_join,
    leaderboard,
    menu,
    numbers,
    referrals,
    support,
    wallet,
    traffic,
)


def build_root_router() -> Router:
    root = Router(name="user_bot_root")
    root.include_router(menu.router)
    root.include_router(force_join.router)
    root.include_router(numbers.router)
    root.include_router(traffic.router)
    root.include_router(balance.router)
    root.include_router(bonus.router)
    root.include_router(wallet.router)
    root.include_router(referrals.router)
    root.include_router(leaderboard.router)
    root.include_router(support.router)
    root.include_router(fallback.router)
    root.errors.register(fallback.error_handler)
    return root
