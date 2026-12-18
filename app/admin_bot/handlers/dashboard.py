"""📊 Live admin dashboard."""

from __future__ import annotations

from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import CB_DASH_REFRESH, CB_DASHBOARD
from app.admin_bot.keyboards.inline import dashboard_keyboard
from app.admin_bot.views import build_dashboard_text
from app.db.repositories import stats_repo
from app.user_bot.utils import answer_callback, safe_edit

router = Router(name="admin_dashboard")


def _sync_status(number_sync: Any) -> Any:
    return getattr(number_sync, "status", None) if number_sync is not None else None


async def show_dashboard_message(
    message: Message, *, session: AsyncSession, number_sync: Any = None
) -> None:
    stats = await stats_repo.get_dashboard_stats(session)
    await message.answer(
        build_dashboard_text(stats, _sync_status(number_sync)),
        reply_markup=dashboard_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.in_({CB_DASHBOARD, CB_DASH_REFRESH}))
async def cb_dashboard(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    number_sync: Any = None,
) -> None:
    await state.clear()
    stats = await stats_repo.get_dashboard_stats(session)
    await safe_edit(
        call,
        build_dashboard_text(stats, _sync_status(number_sync)),
        dashboard_keyboard(),
    )
    if call.data == CB_DASH_REFRESH:
        await answer_callback(call, "🔄 Updated!")
    else:
        await answer_callback(call)
