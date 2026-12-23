"""Manage Files: tracked uploads, service changes, export and cleanup."""

from __future__ import annotations

import logging
import re
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_FILES,
    CB_FILES_CLEAR_CONFIRM,
    CB_FILES_CLEAR_LEGACY,
    CB_FILES_DELETE_CONFIRM_PREFIX,
    CB_FILES_DELETE_PREFIX,
    CB_FILES_EXPORT_PREFIX,
    CB_FILES_PANEL_PREFIX,
    CB_FILES_SERVICE_PREFIX,
    CB_FILES_SERVICE_SET_PREFIX,
    CB_FILES_UPLOAD,
    CB_FILES_UPLOAD_SVC_PREFIX,
    CB_FILES_VIEW_PREFIX,
)
from app.admin_bot.keyboards.inline import (
    file_card_keyboard,
    file_delete_confirm_keyboard,
    file_panel_keyboard,
    file_service_keyboard,
    file_upload_service_keyboard,
    files_hub_keyboard,
    legacy_clear_confirm_keyboard,
)
from app.admin_bot.states import FileUploadStates
from app.bd_time import format_bd_datetime
from app.config import Settings
from app.db.models import Number
from app.db.repositories import number_repo, panel_repo
from app.emojis import bypass_premium_emojis
from app.services import file_stock_service
from app.services.settings_service import BotSettings, load_settings
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, normalize_msisdn, truncate

logger = logging.getLogger(__name__)
router = Router(name="admin_manage_files")
_SPLIT_RE = re.compile(r"[,\n\r]+")
MAX_FILE_BYTES = 5 * 1024 * 1024


def _files(settings: BotSettings) -> dict[str, dict]:
    return dict(settings.uploaded_files)


def _service_label(meta: dict) -> str:
    return meta.get("service_name") or "Hidden"


def _uploaded_at(meta: dict) -> str:
    raw = meta.get("uploaded_at")
    if not raw:
        return "—"
    try:
        return format_bd_datetime(datetime.fromisoformat(raw))
    except ValueError:
        return str(raw)


def _panel_name(panel) -> str:
    return panel.name if panel is not None else "Any Panel"


async def _hub_text(session: AsyncSession, settings: BotSettings):
    files = _files(settings)
    total_available = total_locked = 0
    for meta in files.values():
        available, locked = await file_stock_service.file_live_counts(
            session, meta
        )
        total_available += available
        total_locked += locked
    legacy = await file_stock_service.untracked_legacy_count(session, settings)
    text = (
        "🗂️ <b>Manage Files</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📁 Tracked files: <b>{len(files)}</b>\n"
        f"✅ Available: <b>{total_available}</b> · 🔒 Locked: <b>{total_locked}</b>"
    )
    if legacy:
        text += (
            f"\n\n⚠️ <b>Untracked Legacy Stock:</b> {legacy}\n"
            "<i>Pre-multipanel rows not linked to any tracked file.</i>"
        )
    return text, files


async def _show_hub(
    call: CallbackQuery,
    session: AsyncSession,
    settings: BotSettings,
    notice: str | None = None,
) -> None:
    text, files = await _hub_text(session, settings)
    if notice:
        text = f"{notice}\n\n{text}"
    buttons = []
    for file_id, meta in files.items():
        available, _ = await file_stock_service.file_live_counts(
            session, meta
        )
        buttons.append(
            (
                file_id,
                truncate(f"{meta.get('name') or file_id} ({available})", 36),
            )
        )
    legacy = await file_stock_service.untracked_legacy_count(session, settings)
    await safe_edit(call, text, files_hub_keyboard(buttons, bool(legacy)))


async def _file_meta(
    settings: BotSettings, file_id: str
) -> dict | None:
    return _files(settings).get(file_id)


async def _show_file_card(
    call: CallbackQuery,
    session: AsyncSession,
    settings: BotSettings,
    file_id: str,
    notice: str | None = None,
) -> None:
    meta = await _file_meta(settings, file_id)
    if meta is None:
        await answer_callback(call, "⚠️ File not found.", show_alert=True)
        return
    available, locked = await file_stock_service.file_live_counts(session, meta)
    text = (
        f"📄 <b>{esc(meta.get('name') or file_id)}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🔌 Panel: <b>{esc(meta.get('panel_name') or 'Any Panel')}</b>\n"
        f"🌍 Range: <b>{esc(meta.get('range_name') or 'Unknown')}</b>\n"
        f"🧩 Service: <b>{esc(_service_label(meta))}</b>\n"
        f"🕒 Uploaded: {esc(_uploaded_at(meta))}\n\n"
        f"✅ Available: <b>{available}</b> · 🔒 Locked: <b>{locked}</b>"
    )
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, file_card_keyboard(file_id))


@router.callback_query(F.data == CB_FILES)
async def cb_files(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    await state.clear()
    await _show_hub(call, session, settings)
    await answer_callback(call)


# ─────────────────────────────────────────────────────────────────────────────
# Upload FSM
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_FILES_UPLOAD)
async def cb_files_upload(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    await state.clear()
    await state.set_state(FileUploadStates.choosing_panel)
    panels = [
        panel
        for panel in await panel_repo.list_active(session)
        if (panel.api_key_encrypted or "").strip()
    ]
    await safe_edit(
        call,
        "📤 <b>Upload New File</b>\n\n"
        "Step 1 · Choose the target panel:",
        file_panel_keyboard(panels),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_FILES_PANEL_PREFIX))
async def cb_files_panel(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    raw = (call.data or "")[len(CB_FILES_PANEL_PREFIX) :]
    panel_id = int(raw) if raw.isdigit() else None
    panel = await panel_repo.get(session, panel_id) if panel_id else None
    await state.update_data(
        file_panel_id=panel_id, file_panel_name=_panel_name(panel)
    )
    await state.set_state(FileUploadStates.choosing_service)
    await safe_edit(
        call,
        "📤 <b>Upload New File</b>\n\n"
        f"Panel: <b>{esc(_panel_name(panel))}</b>\n"
        "Step 2 · Choose the service:",
        file_upload_service_keyboard(settings.enabled_services),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_FILES_UPLOAD_SVC_PREFIX))
async def cb_files_upload_service(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
) -> None:
    raw = (call.data or "")[len(CB_FILES_UPLOAD_SVC_PREFIX) :]
    service = None if raw == "none" else settings.enabled_services[int(raw)]
    await state.update_data(file_service_name=service)
    await state.set_state(FileUploadStates.entering_range)
    await safe_edit(
        call,
        "📤 <b>Upload New File</b>\n\n"
        f"Service: <b>{esc(service or 'Unassigned (Hidden)')}</b>\n"
        "Step 3 · Send the range name (max 128 chars).",
        InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _cancel_button(CB_FILES)
                ]
            ]
        ),
    )
    await answer_callback(call)


def _cancel_button(callback: str):
    from app.button_styles import styled_inline_btn

    return styled_inline_btn(
        "Cancel", "danger", callback_data=callback
    )


@router.message(FileUploadStates.entering_range, ~F.text.startswith("/"))
async def files_range_input(message: Message, state: FSMContext) -> None:
    range_name = (message.text or "").strip()
    if not range_name or len(range_name) > 128:
        await message.answer("❌ Send a range name (1–128 chars).")
        return
    await state.update_data(file_range_name=range_name)
    await state.set_state(FileUploadStates.waiting_numbers)
    await message.answer(
        "📤 Step 4 · Send a <b>.txt</b> file or paste numbers "
        "(one per line / comma separated)."
    )


async def _read_numbers(message: Message, bot: Bot) -> tuple[str, str | None]:
    if message.document is not None:
        name = message.document.file_name or "numbers.txt"
        if not name.lower().endswith(".txt"):
            return "", "❌ Only .txt files are supported."
        if message.document.file_size and message.document.file_size > MAX_FILE_BYTES:
            return "", "❌ File is too large (max 5 MB)."
        stream = await bot.download(message.document.file_id)
        raw = stream.read() if stream is not None else b""
        text = (
            raw.decode("utf-8-sig", errors="replace")
            if isinstance(raw, bytes)
            else str(raw)
        )
        return text, name
    if message.text is not None:
        return message.text, None
    return "", "❌ Send a .txt document or pasted text."


@router.message(FileUploadStates.waiting_numbers, ~F.text.startswith("/"))
async def files_numbers_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
    bot: Bot,
) -> None:
    content, filename_or_error = await _read_numbers(message, bot)
    if filename_or_error and filename_or_error.startswith("❌"):
        await message.answer(filename_or_error)
        return
    filename = filename_or_error
    data = await state.get_data()
    panel_id = data.get("file_panel_id")
    range_name = str(data.get("file_range_name") or "Unknown Range")
    service_name = data.get("file_service_name")
    numbers = [
        normalize_msisdn(token)
        for token in _SPLIT_RE.split(content or "")
        if normalize_msisdn(token)
    ]
    unique = list(dict.fromkeys(numbers))
    if not unique:
        await message.answer("❌ No numbers found. Try again or /cancel.")
        return

    panel_condition = (
        Number.panel_id.is_(None)
        if panel_id is None
        else Number.panel_id == panel_id
    )
    existing = set(
        (
            await session.scalars(
                select(Number.msisdn).where(
                    Number.msisdn.in_(unique), panel_condition
                )
            )
        ).all()
    )
    candidates = [item for item in unique if item not in existing]
    added, skipped = await number_repo.upload_numbers(
        session,
        numbers=unique,
        range_name=range_name,
        service_name=service_name,
        panel_id=panel_id,
    )
    files = _files(settings)
    file_id = file_stock_service.new_file_id(files)
    if filename is None:
        stamp = datetime.now().strftime("%H%M")
        filename = f"{range_name}_{stamp}.txt"
    files[file_id] = {
        "file_id": file_id,
        "name": filename,
        "panel_id": panel_id,
        "panel_name": str(data.get("file_panel_name") or "Any Panel"),
        "range_name": range_name,
        "service_name": service_name,
        "msisdns": candidates,
        "uploaded_by": message.from_user.id if message.from_user else 0,
        "uploaded_at": file_stock_service.now_iso(),
    }
    await file_stock_service.save_files(session, files)
    await state.clear()
    await message.answer(
        "✅ <b>File uploaded</b>\n\n"
        f"📄 {esc(filename)}\n"
        f"🔌 Panel: <b>{esc(files[file_id]['panel_name'])}</b>\n"
        f"🌍 Range: <b>{esc(range_name)}</b>\n"
        f"🧩 Service: <b>{esc(service_name or 'Unassigned (Hidden)')}</b>\n"
        f"➕ Inserted: <b>{added}</b> · ⏭️ Skipped: <b>{skipped}</b>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _open_file_button(file_id),
                    _button_manage_files(),
                ]
            ]
        ),
        parse_mode="HTML",
    )


def _open_file_button(file_id: str):
    from app.button_styles import styled_inline_btn

    return styled_inline_btn(
        "Open File",
        "primary",
        callback_data=f"{CB_FILES_VIEW_PREFIX}{file_id}",
    )


def _button_manage_files():
    from app.button_styles import styled_inline_btn

    return styled_inline_btn(
        "Manage Files", "primary", callback_data=CB_FILES
    )


# ─────────────────────────────────────────────────────────────────────────────
# File card actions
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data.startswith(CB_FILES_VIEW_PREFIX))
async def cb_file_view(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    file_id = (call.data or "")[len(CB_FILES_VIEW_PREFIX) :]
    await state.clear()
    await _show_file_card(call, session, settings, file_id)
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_FILES_SERVICE_PREFIX))
async def cb_file_service(
    call: CallbackQuery,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    file_id = (call.data or "")[len(CB_FILES_SERVICE_PREFIX) :]
    meta = await _file_meta(settings, file_id)
    if meta is None:
        await answer_callback(call, "⚠️ File not found.", show_alert=True)
        return
    await safe_edit(
        call,
        f"🧩 Change service for <b>{esc(meta.get('name') or file_id)}</b>:",
        file_service_keyboard(file_id, settings.enabled_services),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_FILES_SERVICE_SET_PREFIX))
async def cb_file_service_set(
    call: CallbackQuery,
    session: AsyncSession,
    settings: BotSettings,
    app_settings: Settings,
) -> None:
    payload = (call.data or "")[len(CB_FILES_SERVICE_SET_PREFIX) :]
    file_id, _, raw = payload.partition(":")
    meta = await _file_meta(settings, file_id)
    if meta is None:
        await answer_callback(call, "⚠️ File not found.", show_alert=True)
        return
    service = None if raw == "none" else settings.enabled_services[int(raw)]
    updated_count = await file_stock_service.change_file_service(
        session, meta, service
    )
    files = _files(settings)
    await file_stock_service.update_file(
        session, files, file_id, service_name=service
    )
    fresh = await load_settings(session, app_settings)
    await _show_file_card(
        call,
        session,
        fresh,
        file_id,
        f"✅ Service set to {esc(service or 'Hidden')} "
        f"({updated_count} number(s)).",
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_FILES_EXPORT_PREFIX))
async def cb_file_export(
    call: CallbackQuery,
    session: AsyncSession,
    settings: BotSettings,
    bot: Bot,
) -> None:
    file_id = (call.data or "")[len(CB_FILES_EXPORT_PREFIX) :]
    meta = await _file_meta(settings, file_id)
    if meta is None:
        await answer_callback(call, "⚠️ File not found.", show_alert=True)
        return
    remaining = await file_stock_service.export_remaining(session, meta)
    if not remaining:
        await answer_callback(
            call, "No available numbers remaining in this file.", show_alert=True
        )
        return
    payload = ("\n".join(remaining) + "\n").encode()
    with bypass_premium_emojis():
        await bot.send_document(
            chat_id=call.from_user.id,
            document=BufferedInputFile(
                payload,
                filename=f"{meta.get('name') or file_id}_remaining.txt",
            ),
            caption=f"📄 {len(remaining)} available number(s)",
        )
    await answer_callback(call, "✅ Export sent.")


@router.callback_query(F.data.startswith(CB_FILES_DELETE_PREFIX))
async def cb_file_delete(
    call: CallbackQuery,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    file_id = (call.data or "")[len(CB_FILES_DELETE_PREFIX) :]
    meta = await _file_meta(settings, file_id)
    if meta is None:
        await answer_callback(call, "⚠️ File not found.", show_alert=True)
        return
    await safe_edit(
        call,
        f"🗑️ Delete <b>{esc(meta.get('name') or file_id)}</b>?\n\n"
        "Available numbers are deleted; locked user numbers are preserved.",
        file_delete_confirm_keyboard(file_id),
    )
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_FILES_DELETE_CONFIRM_PREFIX))
async def cb_file_delete_confirm(
    call: CallbackQuery,
    session: AsyncSession,
    settings: BotSettings,
    app_settings: Settings,
) -> None:
    file_id = (call.data or "")[len(CB_FILES_DELETE_CONFIRM_PREFIX) :]
    meta = await _file_meta(settings, file_id)
    if meta is None:
        await answer_callback(call, "⚠️ File not found.", show_alert=True)
        return
    deleted = await file_stock_service.delete_file_numbers(session, meta)
    files = _files(settings)
    files.pop(file_id, None)
    await file_stock_service.save_files(session, files)
    fresh = await load_settings(session, app_settings)
    await _show_hub(
        call,
        session,
        fresh,
        f"🗑️ Deleted {deleted} available number(s). Locked numbers preserved.",
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_FILES_CLEAR_LEGACY)
async def cb_clear_legacy(
    call: CallbackQuery,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    count = await file_stock_service.untracked_legacy_count(session, settings)
    await safe_edit(
        call,
        f"🧹 Clear <b>{count}</b> untracked legacy available number(s)?\n\n"
        "Tracked files and locked user numbers are never touched.",
        legacy_clear_confirm_keyboard(),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_FILES_CLEAR_CONFIRM)
async def cb_clear_legacy_confirm(
    call: CallbackQuery,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    cleared = await file_stock_service.clear_legacy_stock(session, settings)
    await _show_hub(
        call,
        session,
        settings,
        f"🧹 Cleared {cleared} untracked legacy number(s).",
    )
    await answer_callback(call)
