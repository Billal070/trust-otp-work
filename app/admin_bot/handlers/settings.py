"""⚙️ Dynamic bot_settings editor."""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_BONUS_EDIT_PREFIX,
    CB_BONUS_SETTINGS,
    CB_BONUS_TOGGLE_PREFIX,
    CB_RAW_SETTINGS,
    CB_SET_GROUP,
    CB_SET_MIN_WITHDRAW,
    CB_SET_NUMBER_COOLDOWN,
    CB_SET_NUMBERS_PER_ALLOC,
    CB_SET_OTP_GROUP_URL,
    CB_SET_REWARD,
    CB_SET_SERVICES,
    CB_SET_SERVICE_ADD,
    CB_SET_SERVICE_DELETE_PREFIX,
    CB_SET_WELCOME,
    CB_SETTINGS,
    CB_SETTINGS_ALLOCATION,
    CB_SETTINGS_ECONOMY,
    CB_SETTINGS_GENERAL,
    CB_TOGGLE_CREDIT,
    CB_TOGGLE_MAINTENANCE,
)
from app.admin_bot.keyboards.inline import (
    bonus_settings_keyboard,
    fsm_cancel_keyboard,
    raw_settings_keyboard,
    services_manage_keyboard,
    settings_allocation_keyboard,
    settings_economy_keyboard,
    settings_general_keyboard,
    settings_keyboard,
)
from app.admin_bot.states import AdminSettingsStates
from app.admin_bot.views import (
    build_bonus_settings_text,
    build_raw_settings_text,
    build_services_manage_text,
    build_settings_allocation_text,
    build_settings_economy_text,
    build_settings_general_text,
    build_settings_text,
)
from app.config import Settings
from app.db.repositories import settings_repo
from app.services import admin_rbac
from app.emojis import bypass_premium_emojis
from app.services import settings_service
from app.services.range_assignment import unassign_service_everywhere
from app.services.settings_service import (
    MAX_NUMBER_COOLDOWN_SECONDS,
    MAX_NUMBERS_PER_ALLOCATION,
    MIN_NUMBERS_PER_ALLOCATION,
    BotSettings,
    load_settings,
    update_setting,
)
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, format_bdt, format_reward, quantize_money

router = Router(name="admin_settings")

MAX_SETTING_AMOUNT = Decimal("100000000")
_DECIMAL_RE = re.compile(r"^\d+(?:\.\d{1,4})?$")
_CHAT_ID_RE = re.compile(r"^-?\d+$")


def parse_setting_decimal(text: str) -> Decimal | None:
    """Parse a non-negative decimal setting with up to 4 decimal places."""
    cleaned = (text or "").strip().replace(",", "")
    if not cleaned or not _DECIMAL_RE.match(cleaned):
        return None
    try:
        value = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value < 0 or value >= MAX_SETTING_AMOUNT:
        return None
    return quantize_money(value)


async def _current_screen(
    session: AsyncSession, app_settings: Settings | None
) -> tuple[BotSettings, dict[str, str]]:
    current = await load_settings(session, app_settings)
    raw = await settings_repo.get_all(session)
    return current, raw


async def show_settings_message(
    message: Message,
    *,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    current, raw = await _current_screen(session, app_settings)
    await message.answer(
        build_settings_text(current, raw),
        reply_markup=settings_keyboard(current),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_SETTINGS)
async def cb_settings(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    current, raw = await _current_screen(session, app_settings)
    await safe_edit(
        call,
        build_settings_text(current, raw),
        settings_keyboard(current),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_RAW_SETTINGS)
async def cb_raw_settings(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    raw = await settings_repo.get_all(session)
    # Keep raw JSON/HTML literal: no emoji rewriting, no broken entities.
    with bypass_premium_emojis():
        await safe_edit(
            call,
            build_raw_settings_text(raw),
            raw_settings_keyboard(),
        )
    await answer_callback(call)


@router.callback_query(F.data == CB_SETTINGS_ECONOMY)
async def cb_settings_economy(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    current = await load_settings(session, app_settings)
    await safe_edit(
        call,
        build_settings_economy_text(current),
        settings_economy_keyboard(current),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_SETTINGS_ALLOCATION)
async def cb_settings_allocation(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    current = await load_settings(session, app_settings)
    await safe_edit(
        call,
        build_settings_allocation_text(current),
        settings_allocation_keyboard(current),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_SETTINGS_GENERAL)
async def cb_settings_general(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    current = await load_settings(session, app_settings)
    is_owner = bool(
        app_settings is not None
        and admin_rbac.is_owner(app_settings, call.from_user.id)
    )
    await safe_edit(
        call,
        build_settings_general_text(current),
        settings_general_keyboard(current, is_owner=is_owner),
    )
    await answer_callback(call)


# ─────────────────────────────────────────────────────────────────────────────
# Decimal settings: OTP reward & minimum withdraw
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_SET_REWARD)
async def cb_set_reward(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminSettingsStates.entering_otp_reward)
    await safe_edit(
        call,
        "💰 <b>OTP Reward (BDT)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "✍️ Send the new reward per successful OTP in BDT "
        "(e.g. <code>2.50</code>).\n"
        "<i>Up to 4 decimal places; 0 is allowed.</i>",
        fsm_cancel_keyboard(CB_SETTINGS),
    )
    await answer_callback(call)


@router.message(AdminSettingsStates.entering_otp_reward, ~F.text.startswith("/"))
async def reward_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    value = parse_setting_decimal(message.text or "")
    if value is None:
        await message.answer(
            "❌ <b>Invalid amount.</b> Send a non-negative number with up to "
            "4 decimal places (e.g. <code>2.50</code>).",
            reply_markup=fsm_cancel_keyboard(CB_SETTINGS),
            parse_mode="HTML",
        )
        return

    await update_setting(session, "otp_reward_bdt", str(value))
    await state.clear()
    current, raw = await _current_screen(session, app_settings)
    await message.answer(
        "✅ <b>OTP Reward updated</b> to "
        f"<code>{format_reward(current.otp_reward_bdt)} BDT</code>.\n\n"
        + build_settings_text(current, raw),
        reply_markup=settings_keyboard(current),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_SET_MIN_WITHDRAW)
async def cb_set_min_withdraw(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminSettingsStates.entering_min_withdraw)
    await safe_edit(
        call,
        "💸 <b>Minimum Withdraw (BDT)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "✍️ Send the new minimum withdrawal amount in BDT "
        "(e.g. <code>100</code> or <code>50.50</code>).\n"
        "<i>Up to 4 decimal places; 0 is allowed.</i>",
        fsm_cancel_keyboard(CB_SETTINGS),
    )
    await answer_callback(call)


@router.message(AdminSettingsStates.entering_min_withdraw, ~F.text.startswith("/"))
async def min_withdraw_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    value = parse_setting_decimal(message.text or "")
    if value is None:
        await message.answer(
            "❌ <b>Invalid amount.</b> Send a non-negative number with up to "
            "4 decimal places (e.g. <code>100</code>).",
            reply_markup=fsm_cancel_keyboard(CB_SETTINGS),
            parse_mode="HTML",
        )
        return

    await update_setting(session, "min_withdraw_bdt", str(value))
    await state.clear()
    current, raw = await _current_screen(session, app_settings)
    await message.answer(
        "✅ <b>Minimum Withdraw updated</b> to "
        f"<code>{format_bdt(current.min_withdraw_bdt)} BDT</code>.\n\n"
        + build_settings_text(current, raw),
        reply_markup=settings_keyboard(current),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Manage services
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_SET_SERVICES)
async def cb_manage_services(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    current = await load_settings(session, app_settings)
    await safe_edit(
        call,
        build_services_manage_text(current),
        services_manage_keyboard(current.enabled_services),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_SET_SERVICE_ADD)
async def cb_add_service(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminSettingsStates.entering_service_name)
    await safe_edit(
        call,
        "➕ <b>Add Service</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "✍️ Send the service name to add (e.g. <code>Instagram</code>).",
        fsm_cancel_keyboard(CB_SET_SERVICES),
    )
    await answer_callback(call)


@router.message(AdminSettingsStates.entering_service_name, ~F.text.startswith("/"))
async def service_name_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    name = (message.text or "").strip()
    if not name or len(name) > 64:
        await message.answer(
            "❌ Please send a service name between 1 and 64 characters.",
            reply_markup=fsm_cancel_keyboard(CB_SET_SERVICES),
            parse_mode="HTML",
        )
        return

    await state.clear()
    current = await load_settings(session, app_settings)
    services = list(current.enabled_services)
    if any(existing.lower() == name.lower() for existing in services):
        notice = f"ℹ️ <b>{name}</b> is already enabled."
    else:
        services.append(name)
        await update_setting(
            session, "enabled_services", json.dumps(services, ensure_ascii=False)
        )
        notice = f"✅ <b>Service added:</b> {name}"
    current = await load_settings(session, app_settings)
    await message.answer(
        notice + "\n\n" + build_services_manage_text(current),
        reply_markup=services_manage_keyboard(current.enabled_services),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith(CB_SET_SERVICE_DELETE_PREFIX))
async def cb_delete_service(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    raw_index = (call.data or "")[len(CB_SET_SERVICE_DELETE_PREFIX) :]
    if not raw_index.isdigit():
        await answer_callback(call, "⚠️ Invalid service button.", show_alert=True)
        return
    index = int(raw_index)

    current = await load_settings(session, app_settings)
    services = list(current.enabled_services)
    if index < 0 or index >= len(services):
        await answer_callback(
            call,
            "⚠️ The service list changed. Please open Manage Services again.",
            show_alert=True,
        )
        return

    removed = services.pop(index)
    await update_setting(
        session, "enabled_services", json.dumps(services, ensure_ascii=False)
    )
    unassigned = await unassign_service_everywhere(session, removed)
    current = await load_settings(session, app_settings)
    notice = f"➖ <b>Service removed:</b> {removed}"
    if unassigned:
        notice += (
            f"\n🚫 Unassigned {len(unassigned)} range(s): "
            f"{esc(', '.join(unassigned[:5]))}"
        )
    await safe_edit(
        call,
        notice + "\n\n" + build_services_manage_text(current),
        services_manage_keyboard(current.enabled_services),
    )
    await answer_callback(call, f"➖ Removed {removed}.")


# ─────────────────────────────────────────────────────────────────────────────
# Welcome message & OTP group ID
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_SET_WELCOME)
async def cb_set_welcome(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminSettingsStates.entering_welcome)
    await safe_edit(
        call,
        "📝 <b>Welcome Message</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "✍️ Send the new welcome message for /start.\n\n"
        "Supported placeholders: <code>{full_name}</code>, "
        "<code>{otp_reward_bdt}</code>, <code>{min_withdraw_bdt}</code>.\n"
        "Telegram formatting is preserved (HTML is handled safely).",
        fsm_cancel_keyboard(CB_SETTINGS),
    )
    await answer_callback(call)


@router.message(AdminSettingsStates.entering_welcome, ~F.text.startswith("/"))
async def welcome_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    content = (message.html_text or "").strip()
    if not content:
        await message.answer(
            "✍️ Please send the welcome message as text.",
            reply_markup=fsm_cancel_keyboard(CB_SETTINGS),
            parse_mode="HTML",
        )
        return
    if len(content) > 4000:
        await message.answer(
            "❌ The welcome message is too long (maximum 4000 characters).",
            reply_markup=fsm_cancel_keyboard(CB_SETTINGS),
            parse_mode="HTML",
        )
        return

    await update_setting(session, "welcome_message", content)
    await state.clear()
    current, raw = await _current_screen(session, app_settings)
    await message.answer(
        "✅ <b>Welcome Message updated.</b>\n\n"
        + build_settings_text(current, raw),
        reply_markup=settings_keyboard(current),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_SET_GROUP)
async def cb_set_group(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminSettingsStates.entering_group_id)
    await safe_edit(
        call,
        "📢 <b>OTP Group ID</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "✍️ Send the Telegram group/channel chat ID where new OTPs are "
        "forwarded (negative for supergroups, e.g. "
        "<code>-1001234567890</code>).",
        fsm_cancel_keyboard(CB_SETTINGS),
    )
    await answer_callback(call)


@router.message(AdminSettingsStates.entering_group_id, ~F.text.startswith("/"))
async def group_id_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    raw_value = (message.text or "").strip().replace(" ", "")
    if not _CHAT_ID_RE.match(raw_value):
        await message.answer(
            "❌ <b>Invalid chat ID.</b> Send a numeric chat ID such as "
            "<code>-1001234567890</code>.",
            reply_markup=fsm_cancel_keyboard(CB_SETTINGS),
            parse_mode="HTML",
        )
        return
    chat_id = int(raw_value)
    if chat_id == 0:
        await message.answer(
            "❌ <b>Invalid chat ID.</b> Send a non-zero numeric chat ID.",
            reply_markup=fsm_cancel_keyboard(CB_SETTINGS),
            parse_mode="HTML",
        )
        return

    await update_setting(session, "otp_group_id", str(chat_id))
    await state.clear()
    current, raw = await _current_screen(session, app_settings)
    await message.answer(
        f"✅ <b>OTP Group ID updated</b> to <code>{chat_id}</code>.\n\n"
        + build_settings_text(current, raw),
        reply_markup=settings_keyboard(current),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Numbers per allocation & OTP group link
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_SET_NUMBERS_PER_ALLOC)
async def cb_set_numbers_per_allocation(
    call: CallbackQuery, state: FSMContext
) -> None:
    await state.clear()
    await state.set_state(AdminSettingsStates.entering_numbers_per_allocation)
    await safe_edit(
        call,
        "🔢 <b>Numbers Per Allocation</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "✍️ Send how many numbers are allocated at once per request.\n"
        f"<i>Allowed range: {MIN_NUMBERS_PER_ALLOCATION}–"
        f"{MAX_NUMBERS_PER_ALLOCATION}.</i>",
        fsm_cancel_keyboard(CB_SETTINGS),
    )
    await answer_callback(call)


@router.message(
    AdminSettingsStates.entering_numbers_per_allocation, ~F.text.startswith("/")
)
async def numbers_per_allocation_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    raw = (message.text or "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if not MIN_NUMBERS_PER_ALLOCATION <= value <= MAX_NUMBERS_PER_ALLOCATION:
        await message.answer(
            "❌ <b>Invalid count.</b> Send an integer between "
            f"{MIN_NUMBERS_PER_ALLOCATION} and {MAX_NUMBERS_PER_ALLOCATION}.",
            reply_markup=fsm_cancel_keyboard(CB_SETTINGS),
            parse_mode="HTML",
        )
        return

    await update_setting(session, "numbers_per_allocation", str(value))
    await state.clear()
    current, raw_settings = await _current_screen(session, app_settings)
    await message.answer(
        f"✅ <b>Numbers Per Allocation updated</b> to <code>{value}</code>.\n\n"
        + build_settings_text(current, raw_settings),
        reply_markup=settings_keyboard(current),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_SET_NUMBER_COOLDOWN)
async def cb_set_number_cooldown(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    await state.set_state(AdminSettingsStates.entering_number_cooldown)
    current = await load_settings(session, app_settings)
    await safe_edit(
        call,
        "⏱️ <b>Number Cooldown</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Current: <code>{current.number_cooldown_seconds}s</code>\n\n"
        "✍️ Send the cooldown in whole seconds "
        f"(<code>0</code>–<code>{MAX_NUMBER_COOLDOWN_SECONDS}</code>). "
        "<code>0</code> disables it.",
        fsm_cancel_keyboard(CB_SETTINGS),
    )
    await answer_callback(call)


@router.message(AdminSettingsStates.entering_number_cooldown, ~F.text.startswith("/"))
async def number_cooldown_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    raw = (message.text or "").strip()
    if not raw.isdigit() or not 0 <= int(raw) <= MAX_NUMBER_COOLDOWN_SECONDS:
        await message.answer(
            "❌ <b>Invalid cooldown.</b> Send a whole number between "
            f"<code>0</code> and <code>{MAX_NUMBER_COOLDOWN_SECONDS}</code>.",
            reply_markup=fsm_cancel_keyboard(CB_SETTINGS),
            parse_mode="HTML",
        )
        return
    value = int(raw)
    await update_setting(session, "number_cooldown_seconds", str(value))
    await state.clear()
    current, raw_settings = await _current_screen(session, app_settings)
    await message.answer(
        f"✅ <b>Number Cooldown updated</b> to <code>{value}s</code>"
        f"{' (disabled)' if value == 0 else ''}.\n\n"
        + build_settings_text(current, raw_settings),
        reply_markup=settings_keyboard(current),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_SET_OTP_GROUP_URL)
async def cb_set_otp_group_url(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminSettingsStates.entering_otp_group_url)
    await safe_edit(
        call,
        "🔗 <b>OTP Group Link</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "✍️ Send the Telegram group/channel URL opened by the user bot's "
        "<b>📩 VIEW OTP</b> button (e.g. "
        "<code>https://t.me/your_otp_group</code>).\n\n"
        "Send <code>clear</code> to remove the link.",
        fsm_cancel_keyboard(CB_SETTINGS),
    )
    await answer_callback(call)


@router.message(AdminSettingsStates.entering_otp_group_url, ~F.text.startswith("/"))
async def otp_group_url_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    value = (message.text or "").strip()
    if value.lower() in {"clear", "none", "-", "reset"}:
        value = ""
    elif not value.lower().startswith(("https://", "http://")) or len(value) > 512:
        await message.answer(
            "❌ <b>Invalid link.</b> Send a URL starting with "
            "<code>https://</code> or <code>http://</code>, or "
            "<code>clear</code> to remove it.",
            reply_markup=fsm_cancel_keyboard(CB_SETTINGS),
            parse_mode="HTML",
        )
        return

    await update_setting(session, "otp_group_url", value)
    await state.clear()
    current, raw_settings = await _current_screen(session, app_settings)
    shown = value or "removed"
    await message.answer(
        f"✅ <b>OTP Group Link updated</b> ({esc(shown)}).\n\n"
        + build_settings_text(current, raw_settings),
        reply_markup=settings_keyboard(current),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Bonus settings
# ─────────────────────────────────────────────────────────────────────────────
_BONUS_EDIT_FIELDS = {
    "daily_target": ("daily_bonus_target", "🎯 Daily Target", "target"),
    "daily_reward": ("daily_bonus_reward_bdt", "💸 Daily Reward", "reward"),
    "weekly_target": ("weekly_bonus_target", "🎯 Weekly Target", "target"),
    "weekly_reward": ("weekly_bonus_reward_bdt", "💸 Weekly Reward", "reward"),
}


async def _show_bonus_hub(
    call: CallbackQuery,
    session: AsyncSession,
    app_settings: Settings | None,
    notice: str | None = None,
) -> None:
    current = await load_settings(session, app_settings)
    text = build_bonus_settings_text(current)
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, bonus_settings_keyboard(current))


@router.callback_query(F.data == CB_BONUS_SETTINGS)
async def cb_bonus_settings(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    await _show_bonus_hub(call, session, app_settings)
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_BONUS_TOGGLE_PREFIX))
async def cb_bonus_toggle(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    bonus_type = (call.data or "")[len(CB_BONUS_TOGGLE_PREFIX) :]
    if bonus_type not in {"daily", "weekly"}:
        await answer_callback(call, "⚠️ Invalid bonus type.", show_alert=True)
        return
    current = await load_settings(session, app_settings)
    key = f"{bonus_type}_bonus_enabled"
    new_value = not getattr(current, key)
    await update_setting(session, key, "true" if new_value else "false")
    await _show_bonus_hub(
        call,
        session,
        app_settings,
        f"{'✅ Enabled' if new_value else '❌ Disabled'} {bonus_type.title()} Bonus.",
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_BONUS_EDIT_PREFIX))
async def cb_bonus_edit(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    field = (call.data or "")[len(CB_BONUS_EDIT_PREFIX) :]
    config = _BONUS_EDIT_FIELDS.get(field)
    if config is None:
        await answer_callback(call, "⚠️ Invalid bonus setting.", show_alert=True)
        return
    key, title, kind = config
    current = await load_settings(session, app_settings)
    value = getattr(current, key)
    await state.clear()
    await state.set_state(AdminSettingsStates.entering_bonus_value)
    await state.update_data(bonus_setting_key=key, bonus_setting_kind=kind)
    prompt = (
        f"{title}\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Current: <code>{value}</code>\n\n"
        + (
            "✍️ Send a positive whole number (OTPs required)."
            if kind == "target"
            else "✍️ Send a positive BDT amount with up to 2 decimals."
        )
    )
    await safe_edit(call, prompt, fsm_cancel_keyboard(CB_BONUS_SETTINGS))
    await answer_callback(call)


@router.message(AdminSettingsStates.entering_bonus_value, ~F.text.startswith("/"))
async def bonus_value_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    data = await state.get_data()
    key = data.get("bonus_setting_key")
    kind = data.get("bonus_setting_kind")
    raw = (message.text or "").strip()
    if not key or kind is None:
        await state.clear()
        await message.answer("⚠️ Session expired. Open 🎁 Bonus Settings again.")
        return

    if kind == "target":
        if not raw.isdigit() or int(raw) < 1:
            await message.answer(
                "❌ Send a positive whole number (e.g. <code>300</code>).",
                reply_markup=fsm_cancel_keyboard(CB_BONUS_SETTINGS),
                parse_mode="HTML",
            )
            return
        value = str(int(raw))
    else:
        parsed = parse_setting_decimal(raw)
        if parsed is None or parsed <= 0:
            await message.answer(
                "❌ Send a positive BDT amount with up to 2 decimals "
                "(e.g. <code>20.00</code>).",
                reply_markup=fsm_cancel_keyboard(CB_BONUS_SETTINGS),
                parse_mode="HTML",
            )
            return
        value = str(parsed)

    await update_setting(session, key, value)
    await state.clear()
    current = await load_settings(session, app_settings)
    await message.answer(
        f"✅ Bonus setting updated to <code>{value}</code>.\n\n"
        + build_bonus_settings_text(current),
        reply_markup=bonus_settings_keyboard(current),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Instant toggles
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_TOGGLE_CREDIT)
async def cb_toggle_credit(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    current = await load_settings(session, app_settings)
    new_value = not current.credit_on_pending
    await settings_service.update_setting(
        session, "credit_on_pending", "true" if new_value else "false"
    )
    current, raw = await _current_screen(session, app_settings)
    await safe_edit(
        call,
        build_settings_text(current, raw),
        settings_keyboard(current),
    )
    await answer_callback(
        call, f"⏳ Credit on Pending: {'ON' if current.credit_on_pending else 'OFF'}"
    )


@router.callback_query(F.data == CB_TOGGLE_MAINTENANCE)
async def cb_toggle_maintenance(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings | None = None,
) -> None:
    await state.clear()
    current = await load_settings(session, app_settings)
    new_value = not current.maintenance_mode
    await settings_service.update_setting(
        session, "maintenance_mode", "true" if new_value else "false"
    )
    current, raw = await _current_screen(session, app_settings)
    await safe_edit(
        call,
        build_settings_text(current, raw),
        settings_keyboard(current),
    )
    await answer_callback(
        call,
        f"🛠️ Maintenance Mode: {'ON' if current.maintenance_mode else 'OFF'}",
    )
