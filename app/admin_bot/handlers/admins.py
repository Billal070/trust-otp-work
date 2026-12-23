"""Owner-only Manage Admins, scopes and alert preferences."""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_MA_ADD,
    CB_MA_ALERTS,
    CB_MA_ALERT_TOGGLE_PREFIX,
    CB_MA_REMOVE_CONFIRM_PREFIX,
    CB_MA_REMOVE_PREFIX,
    CB_MA_TOGGLE_PREFIX,
    CB_MA_VIEW_PREFIX,
    CB_MANAGE_ADMINS,
)
from app.admin_bot.keyboards.inline import (
    add_admin_cancel_keyboard,
    admin_control_keyboard,
    alert_settings_keyboard,
    manage_admins_keyboard,
    remove_admin_confirm_keyboard,
)
from app.admin_bot.states import AdminRBACStates
from app.config import Settings
from app.emojis import PREMIUM_EMOJI_MAP, premium_emoji_html
from app.premium_emoji_data import ADMIN_USERS_EMOJI_IDS, BONUS_EMOJI_IDS
from app.services import admin_rbac
from app.services.settings_service import BotSettings
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc

logger = logging.getLogger(__name__)
router = Router(name="admin_manage_admins")


def _overview_text(app_settings: Settings, settings: BotSettings) -> str:
    owners = ", ".join(str(owner) for owner in app_settings.admin_ids)
    crown = premium_emoji_html(BONUS_EMOJI_IDS["weekly"], "👑")
    user_icon = premium_emoji_html(ADMIN_USERS_EMOJI_IDS["user"], "👤")
    lines = [
        f"{crown} <b>Manage Admins</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"{crown} <b>Owners:</b> <code>{owners}</code>",
        "   <i>Owner (Protected)</i>",
        "",
        f"{user_icon} <b>Added Admins</b>",
    ]
    if not settings.dynamic_admins:
        lines.append("<i>None yet.</i>")
    for admin_id, entry in settings.dynamic_admins.items():
        access = (
            "SuperAdmin"
            if entry.get("is_superadmin")
            else ", ".join(entry.get("scopes") or [])
            or "No sections"
        )
        label = esc(entry.get("label") or "")
        lines.append(
            f"• {user_icon} {label or 'Admin'} · "
            f"<code>{admin_id}</code> · {access}"
        )
    return "\n".join(lines)


def _control_text(admin_id: str, entry: dict) -> str:
    access = []
    if entry.get("is_superadmin"):
        access.append("SuperAdmin")
    access.extend(entry.get("scopes") or [])
    crown = premium_emoji_html(BONUS_EMOJI_IDS["weekly"], "👑")
    user_icon = premium_emoji_html(ADMIN_USERS_EMOJI_IDS["user"], "👤")
    role_icon = crown if entry.get("is_superadmin") else user_icon
    return (
        f"{user_icon} <b>{esc(entry.get('label') or 'Admin')}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🆔 <code>{admin_id}</code>\n"
        f"{role_icon} <b>Access:</b> "
        f"{', '.join(access) if access else 'No sections'}\n\n"
        "Tap a scope to toggle it instantly."
    )


@router.callback_query(F.data == CB_MANAGE_ADMINS)
async def cb_manage_admins(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
    app_settings: Settings,
) -> None:
    await state.clear()
    await safe_edit(
        call,
        _overview_text(app_settings, settings),
        manage_admins_keyboard(settings.dynamic_admins),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_MA_ADD)
async def cb_add_admin(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminRBACStates.waiting_admin_id)
    await safe_edit(
        call,
        "➕ <b>Add Admin</b>\n\n"
        "Send a numeric Telegram User ID, optionally followed by a name:\n"
        "<code>123456789 Name</code>\n\n"
        "You can also forward a message from that user.",
        add_admin_cancel_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminRBACStates.waiting_admin_id, ~F.text.startswith("/"))
async def add_admin_id_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
    app_settings: Settings,
    bot: Bot,
) -> None:
    raw = (message.text or "").strip()
    parts = raw.split(maxsplit=1)
    label = parts[1].strip() if len(parts) > 1 else ""
    forwarded = getattr(message, "forward_from", None)
    if forwarded is not None:
        admin_id = forwarded.id
        label = label or forwarded.full_name
    elif parts and parts[0].isdigit():
        admin_id = int(parts[0])
    else:
        await message.answer(
            "❌ Send a numeric Telegram ID.",
            reply_markup=add_admin_cancel_keyboard(),
        )
        return
    if admin_id <= 0:
        await message.answer(
            "❌ ID must be a positive integer.",
            reply_markup=add_admin_cancel_keyboard(),
        )
        return
    if admin_rbac.is_owner(app_settings, admin_id):
        await message.answer(
            "❌ This ID is already a protected Owner.",
            reply_markup=add_admin_cancel_keyboard(),
        )
        return

    admins = dict(settings.dynamic_admins)
    created = str(admin_id) not in admins
    entry = admins.get(str(admin_id)) or {
        "label": "",
        "scopes": [],
        "is_superadmin": False,
        "added_by": message.from_user.id if message.from_user else 0,
        "added_at": admin_rbac.now_iso(),
    }
    if label:
        entry["label"] = label
    admins[str(admin_id)] = entry
    await admin_rbac.save_dynamic_admins(session, admins)
    await state.clear()
    logger.info(
        "Admin %s %s by %s",
        admin_id,
        "added" if created else "updated",
        message.from_user.id if message.from_user else "?",
    )
    try:
        await bot.send_message(
            admin_id,
            "🛡️ You were added as an Admin in Trust OTP. "
            "Contact the Owner if you need access.",
        )
    except Exception:  # noqa: BLE001 - best effort welcome
        logger.debug("Could not welcome admin %s", admin_id, exc_info=True)
    await message.answer(
        _control_text(str(admin_id), entry),
        reply_markup=admin_control_keyboard(admin_id, entry),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith(CB_MA_VIEW_PREFIX))
async def cb_view_admin(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
) -> None:
    admin_id = (call.data or "")[len(CB_MA_VIEW_PREFIX) :]
    entry = settings.dynamic_admins.get(admin_id)
    if entry is None:
        await answer_callback(call, "⚠️ Admin not found.", show_alert=True)
        return
    await state.clear()
    await safe_edit(
        call, _control_text(admin_id, entry), admin_control_keyboard(int(admin_id), entry)
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_MA_TOGGLE_PREFIX))
async def cb_toggle_admin_scope(
    call: CallbackQuery,
    settings: BotSettings,
    app_settings: Settings,
    session: AsyncSession,
) -> None:
    payload = (call.data or "")[len(CB_MA_TOGGLE_PREFIX) :]
    raw_id, _, scope = payload.partition(":")
    if not raw_id.isdigit() or not scope:
        await answer_callback(call, "⚠️ Invalid admin toggle.", show_alert=True)
        return
    if admin_rbac.is_owner(app_settings, int(raw_id)):
        await answer_callback(
            call, "⚠️ Owners are protected and cannot be modified.", show_alert=True
        )
        return
    admins = dict(settings.dynamic_admins)
    entry = dict(admins.get(raw_id) or {})
    if not entry:
        await answer_callback(call, "⚠️ Admin not found.", show_alert=True)
        return
    if scope == "super":
        entry["is_superadmin"] = not bool(entry.get("is_superadmin"))
    else:
        scopes = set(entry.get("scopes") or [])
        if scope in scopes:
            scopes.discard(scope)
        else:
            scopes.add(scope)
        entry["scopes"] = sorted(scopes)
    admins[raw_id] = entry
    await admin_rbac.save_dynamic_admins(session, admins)
    await safe_edit(
        call,
        _control_text(raw_id, entry),
        admin_control_keyboard(int(raw_id), entry),
    )
    await answer_callback(call, "Updated.")


@router.callback_query(F.data.startswith(CB_MA_REMOVE_PREFIX))
async def cb_remove_admin(
    call: CallbackQuery, settings: BotSettings, app_settings: Settings
) -> None:
    admin_id = (call.data or "")[len(CB_MA_REMOVE_PREFIX) :]
    if admin_rbac.is_owner(app_settings, int(admin_id)):
        await answer_callback(
            call, "⚠️ Owners are protected.", show_alert=True
        )
        return
    if admin_id not in settings.dynamic_admins:
        await answer_callback(call, "⚠️ Admin not found.", show_alert=True)
        return
    await safe_edit(
        call,
        f"🗑️ Remove admin <code>{admin_id}</code>?",
        remove_admin_confirm_keyboard(int(admin_id)),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_MA_REMOVE_CONFIRM_PREFIX))
async def cb_remove_admin_confirm(
    call: CallbackQuery,
    settings: BotSettings,
    app_settings: Settings,
    session: AsyncSession,
    bot: Bot,
) -> None:
    admin_id = (call.data or "")[len(CB_MA_REMOVE_CONFIRM_PREFIX) :]
    if admin_rbac.is_owner(app_settings, int(admin_id)):
        await answer_callback(
            call, "⚠️ Owners are protected.", show_alert=True
        )
        return
    admins = dict(settings.dynamic_admins)
    if admins.pop(admin_id, None) is None:
        await answer_callback(call, "⚠️ Admin not found.", show_alert=True)
        return
    await admin_rbac.save_dynamic_admins(session, admins)
    logger.info(
        "Admin %s removed by %s", admin_id, call.from_user.id
    )
    try:
        await bot.send_message(
            int(admin_id), "⚠️ Your Admin access in Trust OTP was removed."
        )
    except Exception:  # noqa: BLE001
        logger.debug("Could not notify removed admin", exc_info=True)
    await safe_edit(
        call,
        _overview_text(app_settings, settings),
        manage_admins_keyboard(admins),
    )
    await answer_callback(call, "Admin removed.")


@router.callback_query(F.data == CB_MA_ALERTS)
async def cb_alert_settings(
    call: CallbackQuery,
    settings: BotSettings,
) -> None:
    prefs = settings.owner_alert_prefs.get(str(call.from_user.id)) or {
        "support": True,
        "numbers": True,
        "withdrawals": True,
    }
    bell = premium_emoji_html(PREMIUM_EMOJI_MAP.get("🔔"), "🔔")
    await safe_edit(
        call,
        f"{bell} <b>My Alert Settings</b>\n\n"
        "Turn a section OFF to mute its Owner alerts. If no admin is "
        "assigned to that section, alerts still fall back to all Owners.",
        alert_settings_keyboard(prefs),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_MA_ALERT_TOGGLE_PREFIX))
async def cb_alert_toggle(
    call: CallbackQuery,
    settings: BotSettings,
    session: AsyncSession,
) -> None:
    scope = (call.data or "")[len(CB_MA_ALERT_TOGGLE_PREFIX) :]
    if scope not in admin_rbac.ALERT_SCOPES:
        await answer_callback(call, "⚠️ Invalid alert scope.", show_alert=True)
        return
    prefs = {
        owner: dict(values)
        for owner, values in settings.owner_alert_prefs.items()
    }
    owner_id = str(call.from_user.id)
    current = prefs.get(owner_id) or {
        "support": True,
        "numbers": True,
        "withdrawals": True,
    }
    current[scope] = not bool(current.get(scope, True))
    prefs[owner_id] = current
    await admin_rbac.save_owner_alert_prefs(session, prefs)
    await safe_edit(
        call,
        "🔔 <b>My Alert Settings</b>\n\nUpdated.",
        alert_settings_keyboard(current),
    )
    await answer_callback(
        call, f"{scope.title()} alerts {'ON' if current[scope] else 'OFF'}."
    )
