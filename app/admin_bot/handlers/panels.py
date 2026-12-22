"""Admin Manage Panels UI (CRUD, test connection, sync)."""

from __future__ import annotations

import asyncio
import logging
import re

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_PANEL_ADD,
    CB_PANEL_DELETE_CONFIRM_PREFIX,
    CB_PANEL_DELETE_PREFIX,
    CB_PANEL_EDIT_KEY_PREFIX,
    CB_PANEL_EDIT_URL_PREFIX,
    CB_PANEL_NEW_PROVIDER_PREFIX,
    CB_PANEL_SYNC_ALL,
    CB_PANEL_SYNC_PREFIX,
    CB_PANEL_TEST_PREFIX,
    CB_PANEL_TOGGLE_PREFIX,
    CB_PANEL_VIEW_PREFIX,
    CB_PANELS,
)
from app.admin_bot.keyboards.inline import (
    panel_cancel_keyboard,
    panel_control_keyboard,
    panel_delete_confirm_keyboard,
    panel_provider_keyboard,
    panels_overview_keyboard,
)
from app.admin_bot.states import AdminPanelStates
from app.bd_time import format_bd_datetime
from app.db.repositories import panel_repo
from app.providers.registry import (
    get_provider_for_panel,
    list_supported_provider_types,
)
from app.security.crypto import decrypt_secret, encrypt_secret
from app.services.panel_sync import sync_panel_numbers
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, truncate

logger = logging.getLogger(__name__)
router = Router(name="admin_panels")
_SYNC_LOCK = asyncio.Lock()
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)


def _mask_key(panel) -> str:
    try:
        plain = decrypt_secret(panel.api_key_encrypted)
    except ValueError:
        return "****"
    return f"****{plain[-4:]}" if len(plain) >= 4 else "****"


def _safe_error(error: object, panel) -> str:
    text = str(error or "unknown error")
    try:
        secret = decrypt_secret(panel.api_key_encrypted)
        if secret:
            text = text.replace(secret, "***")
    except ValueError:
        pass
    return truncate(text, 120)


def _overview_text(panels: list, total: int, active: int, inactive: int) -> str:
    lines = [
        "🔌 <b>Manage Panels</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📦 <b>Total Panels:</b> {total} · ✅ <b>Active:</b> {active} · "
        f"🔒 <b>Inactive:</b> {inactive}",
        "",
    ]
    if panels:
        for panel in panels:
            lines.append(
                f"{'🟢' if panel.is_active else '🔒'} "
                f"<b>{esc(panel.name)}</b> · "
                f"<code>{esc(panel.provider_type)}</code>"
            )
    else:
        lines.append("<i>No panels configured.</i>")
    return "\n".join(lines)


def _card_text(panel, notice: str | None = None) -> str:
    status = "🟢 <b>Active</b>" if panel.is_active else "🔒 <b>OFF</b>"
    cursor = truncate(panel.poll_cursor or "None", 32)
    lines = [
        f"🔌 <b>Panel:</b> {esc(panel.name)}",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🧩 <b>Provider:</b> <code>{esc(panel.provider_type)}</code>",
        f"📌 <b>Status:</b> {status}",
        f"🌐 <b>Base URL:</b> <code>{esc(panel.base_url)}</code>",
        f"🔑 <b>API Key:</b> <code>{_mask_key(panel)}</code>",
        f"🎚️ <b>Poll Cursor:</b> <code>{esc(cursor)}</code>",
        f"🕒 <b>Updated:</b> {esc(format_bd_datetime(panel.updated_at))}",
    ]
    if notice:
        lines.extend(["", notice])
    return "\n".join(lines)


async def _show_overview(
    call: CallbackQuery, session: AsyncSession, notice: str | None = None
) -> None:
    panels = await panel_repo.list_panels(session)
    total, active, inactive = await panel_repo.counts(session)
    text = _overview_text(panels, total, active, inactive)
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, panels_overview_keyboard(panels))


async def _show_card(
    call: CallbackQuery,
    session: AsyncSession,
    panel_id: int,
    notice: str | None = None,
) -> None:
    panel = await panel_repo.get(session, panel_id)
    if panel is None:
        await answer_callback(call, "⚠️ Panel not found.", show_alert=True)
        return
    await safe_edit(call, _card_text(panel, notice), panel_control_keyboard(panel))


@router.callback_query(F.data == CB_PANELS)
async def cb_panels(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    await state.clear()
    await _show_overview(call, session)
    await answer_callback(call)


@router.callback_query(F.data == CB_PANEL_ADD)
async def cb_add_panel(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_edit(
        call,
        "➕ <b>Add Panel</b>\n\nSelect a provider type:",
        panel_provider_keyboard(list_supported_provider_types()),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_PANEL_NEW_PROVIDER_PREFIX))
async def cb_new_provider(call: CallbackQuery, state: FSMContext) -> None:
    provider_type = (call.data or "")[len(CB_PANEL_NEW_PROVIDER_PREFIX) :]
    await state.clear()
    await state.set_state(AdminPanelStates.adding_name)
    await state.update_data(panel_provider_type=provider_type)
    await safe_edit(
        call,
        f"➕ <b>Add Panel · {esc(provider_type)}</b>\n\n"
        "Send the <b>Panel Name</b> (2–60 characters).",
        panel_cancel_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminPanelStates.adding_name, ~F.text.startswith("/"))
async def add_name_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    name = (message.text or "").strip()
    if not 2 <= len(name) <= 60:
        await message.answer(
            "❌ Send a panel name between 2 and 60 characters.",
            reply_markup=panel_cancel_keyboard(),
        )
        return
    if await panel_repo.name_exists(session, name):
        await message.answer(
            "❌ A panel with that name already exists.",
            reply_markup=panel_cancel_keyboard(),
        )
        return
    await state.update_data(panel_name=name)
    await state.set_state(AdminPanelStates.adding_url)
    await message.answer(
        "🌐 Send the <b>Base URL</b> (http:// or https://).",
        reply_markup=panel_cancel_keyboard(),
    )


@router.message(AdminPanelStates.adding_url, ~F.text.startswith("/"))
async def add_url_input(message: Message, state: FSMContext) -> None:
    url = (message.text or "").strip()
    if not _URL_RE.match(url):
        await message.answer(
            "❌ Invalid URL. It must start with http:// or https://.",
            reply_markup=panel_cancel_keyboard(),
        )
        return
    await state.update_data(panel_base_url=url)
    await state.set_state(AdminPanelStates.adding_api_key)
    await message.answer(
        "🔑 Send the <b>API Key</b>. It will be deleted from chat "
        "immediately and stored encrypted.",
        reply_markup=panel_cancel_keyboard(),
    )


@router.message(AdminPanelStates.adding_api_key, ~F.text.startswith("/"))
async def add_api_key_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    api_key = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:  # noqa: BLE001 - never block on chat deletion
        pass
    if not api_key:
        await message.answer(
            "❌ API key cannot be empty.",
            reply_markup=panel_cancel_keyboard(),
        )
        return
    data = await state.get_data()
    panel = await panel_repo.create(
        session,
        name=str(data.get("panel_name")),
        provider_type=str(data.get("panel_provider_type")),
        base_url=str(data.get("panel_base_url")),
        api_key_encrypted=encrypt_secret(api_key),
    )
    await state.clear()
    provider = None
    try:
        provider = get_provider_for_panel(panel)
        result = await provider.test_connection()
        notice = (
            f"✅ Connected ({result.latency_ms}ms)"
            if result.ok
            else f"⚠️ Failed: {esc(_safe_error(result.message, panel))}"
        )
    except Exception as exc:  # noqa: BLE001
        notice = f"⚠️ Failed: {esc(_safe_error(exc, panel))}"
    finally:
        if provider is not None:
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                logger.debug("Provider close failed", exc_info=True)
    await message.answer(
        _card_text(panel, notice), reply_markup=panel_control_keyboard(panel)
    )


@router.callback_query(F.data.startswith(CB_PANEL_VIEW_PREFIX))
async def cb_view_panel(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_VIEW_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    await _show_card(call, session, int(raw))
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_PANEL_TOGGLE_PREFIX))
async def cb_toggle_panel(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_TOGGLE_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    panel = await panel_repo.toggle_active(session, int(raw))
    if panel is None:
        await answer_callback(call, "⚠️ Panel not found.", show_alert=True)
        return
    await _show_card(call, session, panel.id)
    await answer_callback(
        call, "✅ Panel activated." if panel.is_active else "🔒 Panel disabled."
    )


@router.callback_query(F.data.startswith(CB_PANEL_TEST_PREFIX))
async def cb_test_panel(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_TEST_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    panel = await panel_repo.get(session, int(raw))
    if panel is None:
        await answer_callback(call, "⚠️ Panel not found.", show_alert=True)
        return
    provider = None
    try:
        provider = get_provider_for_panel(panel)
        result = await provider.test_connection()
        toast = (
            f"Connected ({result.latency_ms}ms)"
            if result.ok
            else f"Failed: {_safe_error(result.message, panel)}"
        )
    except Exception as exc:  # noqa: BLE001
        toast = f"Failed: {_safe_error(exc, panel)}"
    finally:
        if provider is not None:
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                logger.debug("Provider close failed", exc_info=True)
    await answer_callback(call, toast, show_alert=True)


@router.callback_query(F.data.startswith(CB_PANEL_SYNC_PREFIX))
async def cb_sync_panel(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_SYNC_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    panel = await panel_repo.get(session, int(raw))
    if panel is None:
        await answer_callback(call, "⚠️ Panel not found.", show_alert=True)
        return
    if _SYNC_LOCK.locked():
        await answer_callback(call, "⏳ Sync already running.")
        return
    async with _SYNC_LOCK:
        synced, error = await sync_panel_numbers(panel, session)
    await _show_card(
        call,
        session,
        panel.id,
        (
            f"❌ Sync failed: {esc(_safe_error(error, panel))}"
            if error
            else f"✅ Synced {synced} number(s)."
        ),
    )
    await answer_callback(call, "✅ Sync complete." if not error else "❌ Sync failed.")


@router.callback_query(F.data == CB_PANEL_SYNC_ALL)
async def cb_sync_all(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    await state.clear()
    if _SYNC_LOCK.locked():
        await answer_callback(call, "⏳ Sync already running.")
        return
    async with _SYNC_LOCK:
        panels = await panel_repo.list_active(session)
        results = []
        for panel in panels:
            synced, error = await sync_panel_numbers(panel, session)
            results.append(
                f"{panel.name}: "
                + (
                    f"❌ {truncate(_safe_error(error, panel), 32)}"
                    if error
                    else f"+{synced} synced"
                )
            )
    await _show_overview(
        call,
        session,
        "🔄 <b>Sync All</b>\n" + "\n".join(results),
    )
    await answer_callback(call, "✅ Sync All finished.")


@router.callback_query(F.data.startswith(CB_PANEL_EDIT_URL_PREFIX))
async def cb_edit_url(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_EDIT_URL_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminPanelStates.editing_url)
    await state.update_data(panel_id=int(raw))
    await safe_edit(
        call,
        "🌐 Send the new Base URL (http:// or https://).",
        panel_cancel_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminPanelStates.editing_url, ~F.text.startswith("/"))
async def edit_url_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    url = (message.text or "").strip()
    if not _URL_RE.match(url):
        await message.answer(
            "❌ Invalid URL. It must start with http:// or https://.",
            reply_markup=panel_cancel_keyboard(),
        )
        return
    data = await state.get_data()
    panel = await panel_repo.update_fields(
        session, int(data.get("panel_id")), base_url=url
    )
    await state.clear()
    if panel is not None:
        await message.answer(
            _card_text(panel, "✅ Base URL updated."),
            reply_markup=panel_control_keyboard(panel),
        )


@router.callback_query(F.data.startswith(CB_PANEL_EDIT_KEY_PREFIX))
async def cb_edit_key(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_EDIT_KEY_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminPanelStates.editing_key)
    await state.update_data(panel_id=int(raw))
    await safe_edit(
        call,
        "🔑 Send the new API Key. It will be deleted from chat immediately.",
        panel_cancel_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminPanelStates.editing_key, ~F.text.startswith("/"))
async def edit_key_input(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    api_key = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:  # noqa: BLE001
        pass
    if not api_key:
        await message.answer(
            "❌ API key cannot be empty.",
            reply_markup=panel_cancel_keyboard(),
        )
        return
    data = await state.get_data()
    panel = await panel_repo.update_fields(
        session,
        int(data.get("panel_id")),
        api_key_encrypted=encrypt_secret(api_key),
    )
    await state.clear()
    if panel is not None:
        await message.answer(
            _card_text(panel, "✅ API key updated."),
            reply_markup=panel_control_keyboard(panel),
        )


@router.callback_query(F.data.startswith(CB_PANEL_DELETE_PREFIX))
async def cb_delete_panel(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_DELETE_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    panel = await panel_repo.get(session, int(raw))
    if panel is None:
        await answer_callback(call, "⚠️ Panel not found.", show_alert=True)
        return
    await safe_edit(
        call,
        f"🗑️ <b>Delete {esc(panel.name)}?</b>\n\n"
        "Numbers and OTP logs will be detached (panel_id = NULL).",
        panel_delete_confirm_keyboard(panel.id),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_PANEL_DELETE_CONFIRM_PREFIX))
async def cb_delete_panel_confirm(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    raw = (call.data or "")[len(CB_PANEL_DELETE_CONFIRM_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid panel ID.", show_alert=True)
        return
    await state.clear()
    deleted = await panel_repo.delete(session, int(raw))
    await _show_overview(
        call,
        session,
        "✅ Panel deleted." if deleted else "⚠️ Panel not found.",
    )
    await answer_callback(call)
