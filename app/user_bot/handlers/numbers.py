"""🎯 Get Number flow: service → range → atomic allocation/lock/release."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.db.repositories import number_repo
from app.services.cooldown import allocation_cooldown
from app.services.settings_service import BotSettings
from app.user_bot.constants import (
    CB_CHANGE_PREFIX,
    CB_COUNTRY_PREFIX,
    CB_RANGE_PREFIX,
    CB_RELEASE,
    CB_SERVICE_PREFIX,
    CB_VIEW_OTP,
)
from app.user_bot.keyboards.inline import (
    numbers_keyboard,
    ranges_keyboard,
    released_keyboard,
)
from app.user_bot.utils import answer_callback, safe_edit
from app.user_bot.views import (
    RELEASED_TEXT,
    build_numbers_text,
    build_ranges_text,
)

logger = logging.getLogger(__name__)
router = Router(name="numbers")


def _parse_service_index(raw: str, settings: BotSettings) -> tuple[int, str] | None:
    try:
        index = int(raw)
    except (TypeError, ValueError):
        return None
    if index < 0 or index >= len(settings.enabled_services):
        return None
    return index, settings.enabled_services[index]


def _parse_service_and_key(
    data: str, prefix: str, settings: BotSettings
) -> tuple[int, str] | None:
    """Parse ``prefix:{service_index}:{range_key}`` (range key may contain ':').

    Returns ``(service_index, range_key)`` or ``None`` when malformed/stale.
    """
    payload = data[len(prefix) :] if data.startswith(prefix) else ""
    parts = payload.split(":", 1)
    if len(parts) != 2 or not parts[1]:
        return None
    parsed = _parse_service_index(parts[0], settings)
    if parsed is None:
        return None
    # ``parts[0]`` is the service index; ``parts[1]`` is the range key (which
    # may itself contain a colon, e.g. local fallback keys like ``n:deadbeef``).
    return parsed[0], parts[1]


# ─────────────────────────────────────────────────────────────────────────────
# Step 1 → Step 2: service selected, show available ranges
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith(CB_SERVICE_PREFIX))
async def cb_select_service(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    await state.clear()
    parsed = _parse_service_index(
        call.data[len(CB_SERVICE_PREFIX) :] if call.data else "", settings
    )
    if parsed is None:
        await answer_callback(
            call,
            "⚠️ This service is no longer available. Please choose again.",
            show_alert=True,
        )
        return
    index, service_name = parsed
    ranges = await number_repo.get_available_ranges(session, service_name)
    await safe_edit(
        call,
        build_ranges_text(service_name, ranges),
        ranges_keyboard(index, ranges, settings.range_display_labels, settings.range_otp_rates),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_COUNTRY_PREFIX))
async def cb_country(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    """🌐 COUNTRY: return to this service's country grid."""
    await state.clear()
    parsed = _parse_service_index(
        (call.data or "")[len(CB_COUNTRY_PREFIX) :], settings
    )
    if parsed is None:
        await answer_callback(
            call,
            "⚠️ This service is no longer available. Please choose again.",
            show_alert=True,
        )
        return
    index, service_name = parsed
    ranges = await number_repo.get_available_ranges(session, service_name)
    await safe_edit(
        call,
        build_ranges_text(service_name, ranges),
        ranges_keyboard(index, ranges, settings.range_display_labels, settings.range_otp_rates),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_VIEW_OTP)
async def cb_view_otp(call: CallbackQuery) -> None:
    """📩 VIEW OTP fallback when ``otp_group_url`` is not configured."""
    await answer_callback(
        call,
        "ℹ️ The OTP group link is not configured yet. Please check back later.",
        show_alert=True,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Step 2 → Step 3: range selected, allocate and lock one number
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith(CB_RANGE_PREFIX))
async def cb_select_range(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    data = call.data or ""
    parsed = _parse_service_and_key(data, CB_RANGE_PREFIX, settings)
    if parsed is None:
        await answer_callback(
            call, "⚠️ This range is no longer available. Please choose again.", show_alert=True
        )
        return
    service_index, range_key = parsed
    service_name = settings.enabled_services[service_index]

    async with allocation_cooldown.guard(
        user.telegram_id, settings.number_cooldown_seconds
    ) as guard:
        if guard.remaining:
            await answer_callback(
                call,
                f"⏳ Please wait {guard.remaining}s before getting another number.",
                show_alert=True,
            )
            return

        ranges = await number_repo.get_available_ranges(session, service_name)
        option = next((item for item in ranges if item.key == range_key), None)
        if option is None:
            await safe_edit(
                call,
                build_ranges_text(service_name, ranges),
                ranges_keyboard(
                    service_index,
                    ranges,
                    settings.range_display_labels,
                    settings.range_otp_rates,
                ),
            )
            await answer_callback(
                call,
                "😕 That range is no longer available. Please choose another.",
                show_alert=True,
            )
            return

        numbers = await number_repo.request_numbers(
            session,
            user_id=user.telegram_id,
            service_name=service_name,
            range_key=option.key,
            range_name=option.range_name,
            count=settings.numbers_per_allocation,
        )
        if not numbers:
            fresh_ranges = await number_repo.get_available_ranges(
                session, service_name
            )
            await safe_edit(
                call,
                build_ranges_text(service_name, fresh_ranges),
                ranges_keyboard(
                    service_index,
                    fresh_ranges,
                    settings.range_display_labels,
                    settings.range_otp_rates,
                ),
            )
            await answer_callback(
                call,
                "😕 No numbers are available in this range right now. "
                "Please choose another.",
                show_alert=True,
            )
            return

        # Only a real allocation starts the cooldown.
        guard.mark()

    display_label = settings.range_label(option.range_name)
    await safe_edit(
        call,
        build_numbers_text(
            numbers,
            service_name,
            settings,
            display_label=display_label,
            rate_bdt=settings.range_otp_rate(option.range_name),
        ),
        numbers_keyboard(
            service_index,
            option.key,
            numbers,
            settings,
            display_label=display_label,
        ),
    )
    await answer_callback(call, f"✅ {len(numbers)} number(s) assigned to you!")


# ─────────────────────────────────────────────────────────────────────────────
# 🔄 Change Number: swap to another number in the same service/range
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith(CB_CHANGE_PREFIX))
async def cb_change_number(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    await state.clear()
    parsed = _parse_service_and_key(call.data or "", CB_CHANGE_PREFIX, settings)
    if parsed is None:
        await answer_callback(
            call, "⚠️ This option is no longer available. Please choose a service again.", show_alert=True
        )
        return
    service_index, range_key = parsed
    service_name = settings.enabled_services[service_index]

    async with allocation_cooldown.guard(
        user.telegram_id, settings.number_cooldown_seconds
    ) as guard:
        if guard.remaining:
            await answer_callback(
                call,
                f"⏳ Please wait {guard.remaining}s before getting another number.",
                show_alert=True,
            )
            return

        ranges = await number_repo.get_available_ranges(session, service_name)
        option = next((item for item in ranges if item.key == range_key), None)
        if option is None:
            await answer_callback(
                call,
                "⚠️ No other numbers available in this country right now.",
                show_alert=True,
            )
            return

        numbers = await number_repo.request_numbers(
            session,
            user_id=user.telegram_id,
            service_name=service_name,
            range_key=option.key,
            range_name=option.range_name,
            count=settings.numbers_per_allocation,
            exclude_current=True,
        )
        if not numbers:
            # The current batch is preserved by the repository in this case.
            await answer_callback(
                call,
                "⚠️ No other numbers available in this country right now.",
                show_alert=True,
            )
            return
        guard.mark()

    display_label = settings.range_label(option.range_name)
    try:
        await safe_edit(
            call,
            build_numbers_text(
                numbers,
                service_name,
                settings,
                display_label=display_label,
                rate_bdt=settings.range_otp_rate(option.range_name),
            ),
            numbers_keyboard(
                service_index,
                option.key,
                numbers,
                settings,
                display_label=display_label,
            ),
        )
    except TelegramBadRequest as exc:
        # "message is not modified" (or any transient edit failure) must not
        # break the already-updated allocation.
        logger.debug("Change-number screen edit failed: %s", exc)
    await answer_callback(call, f"🔄 Changed to {len(numbers)} new number(s)!")


# ─────────────────────────────────────────────────────────────────────────────
# 🔓 Release Number
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_RELEASE)
async def cb_release_number(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    user: User,
) -> None:
    await state.clear()
    released = await number_repo.release_user_numbers(session, user.telegram_id)
    if released > 0:
        await safe_edit(call, RELEASED_TEXT, released_keyboard())
        await answer_callback(call, "🔓 Number released.")
    else:
        await safe_edit(
            call,
            "ℹ️ <b>No Number Released</b>\n\n"
            "You don't have a locked number right now. Choose a service to get one.",
            released_keyboard(),
        )
        await answer_callback(call)
