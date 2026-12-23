"""Owner-only full-database Backup & Restore."""

from __future__ import annotations

import asyncio
import tempfile
from io import BytesIO
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_BACKUP,
    CB_BACKUP_AUTO_TOGGLE,
    CB_BACKUP_CANCEL,
    CB_BACKUP_CONFIRM,
    CB_BACKUP_NOW,
    CB_BACKUP_RESTORE,
)
from app.admin_bot.keyboards.inline import (
    backup_cancel_keyboard,
    backup_hub_keyboard,
    restore_preview_keyboard,
)
from app.admin_bot.states import AdminBackupStates
from app.config import Settings
from app.emojis import bypass_premium_emojis
from app.services import admin_rbac, settings_service
from app.services.backup_service import (
    create_backup_bytes,
    inspect_backup_bytes,
    restore_backup_bytes,
)
from app.services.settings_service import BotSettings
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc

router = Router(name="admin_backup")


def _hub_text(settings: BotSettings) -> str:
    auto = "ON" if settings.auto_backup_enabled else "OFF"
    last = settings.last_auto_backup_at or "Never"
    return (
        "💾 <b>Backup & Restore</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🔁 <b>Auto-Backup (24h):</b> {auto}\n"
        f"🕒 <b>Last Auto-Backup:</b> <code>{esc(last)}</code>\n\n"
        "💡 <i>For server migration keep the same </i>"
        "<code>PANEL_ENCRYPTION_KEY</code><i> so panel credentials "
        "restore correctly.</i>"
    )


async def _show_hub(
    call: CallbackQuery, settings: BotSettings, notice: str | None = None
) -> None:
    text = _hub_text(settings)
    if notice:
        text = f"{notice}\n\n{text}"
    await safe_edit(call, text, backup_hub_keyboard(settings.auto_backup_enabled))


@router.callback_query(F.data == CB_BACKUP)
async def cb_backup(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
    app_settings: Settings,
) -> None:
    await state.clear()
    if not admin_rbac.is_owner(app_settings, call.from_user.id):
        await answer_callback(call, "Owner only.", show_alert=True)
        return
    await _show_hub(call, settings)
    await answer_callback(call)


@router.callback_query(F.data == CB_BACKUP_NOW)
async def cb_backup_now(
    call: CallbackQuery,
    session: AsyncSession,
    bot: Bot,
    app_settings: Settings,
) -> None:
    if not admin_rbac.is_owner(app_settings, call.from_user.id):
        await answer_callback(call, "Owner only.", show_alert=True)
        return
    await answer_callback(call, "Preparing backup…")
    gz_bytes, summary = await create_backup_bytes(session)
    counts = summary["row_counts"]
    caption = (
        "💾 <b>Trust OTP Backup</b>\n\n"
        f"👥 Users: {counts.get('users', 0)}\n"
        f"🔌 Panels: {counts.get('panels', 0)}\n"
        f"📱 Numbers: {counts.get('numbers', 0)}\n"
        f"🔔 OTP Logs: {counts.get('otp_logs', 0)}\n"
        f"💸 Withdrawals: {counts.get('withdraw_requests', 0)}\n\n"
        "⚠️ Keep <code>PANEL_ENCRYPTION_KEY</code> safe to restore "
        "encrypted panel keys."
    )
    with bypass_premium_emojis():
        await bot.send_document(
            chat_id=call.from_user.id,
            document=BufferedInputFile(gz_bytes, filename=summary["filename"]),
            caption=caption,
            parse_mode="HTML",
        )


@router.callback_query(F.data == CB_BACKUP_AUTO_TOGGLE)
async def cb_backup_auto_toggle(
    call: CallbackQuery,
    session: AsyncSession,
    app_settings: Settings,
    settings: BotSettings,
) -> None:
    if not admin_rbac.is_owner(app_settings, call.from_user.id):
        await answer_callback(call, "Owner only.", show_alert=True)
        return
    new_value = not settings.auto_backup_enabled
    await settings_service.update_setting(
        session, "auto_backup_enabled", "true" if new_value else "false"
    )
    fresh = await settings_service.load_settings(session, app_settings)
    await _show_hub(
        call,
        fresh,
        f"Auto-Backup {'enabled' if new_value else 'disabled'}.",
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_BACKUP_RESTORE)
async def cb_backup_restore(
    call: CallbackQuery,
    state: FSMContext,
    app_settings: Settings,
) -> None:
    if not admin_rbac.is_owner(app_settings, call.from_user.id):
        await answer_callback(call, "Owner only.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AdminBackupStates.waiting_file)
    await safe_edit(
        call,
        "📤 <b>Restore Backup</b>\n\n"
        "Upload a <code>.json.gz</code> backup file. I will validate it "
        "before touching the database.",
        backup_cancel_keyboard(),
    )
    await answer_callback(call)


@router.callback_query(F.data == CB_BACKUP_CANCEL)
async def cb_backup_cancel(
    call: CallbackQuery,
    state: FSMContext,
    app_settings: Settings,
    settings: BotSettings,
) -> None:
    data = await state.get_data()
    path = data.get("backup_path")
    if path:
        await asyncio.to_thread(Path(path).unlink, missing_ok=True)
    await state.clear()
    if admin_rbac.is_owner(app_settings, call.from_user.id):
        await _show_hub(call, settings, "Restore cancelled.")
    await answer_callback(call)


@router.message(AdminBackupStates.waiting_file, F.document)
async def backup_file_input(
    message: Message,
    state: FSMContext,
    bot: Bot,
) -> None:
    document = message.document
    filename = (document.file_name or "").lower()
    if not filename.endswith(".json.gz"):
        await message.answer(
            "❌ Please upload a <code>.json.gz</code> backup.",
            reply_markup=backup_cancel_keyboard(),
        )
        return
    if document.file_size and document.file_size > 50 * 1024 * 1024:
        await message.answer(
            "❌ File is too large.",
            reply_markup=backup_cancel_keyboard(),
        )
        return

    buffer = BytesIO()
    await bot.download(document.file_id, destination=buffer)
    raw = buffer.getvalue()
    try:
        preview = await inspect_backup_bytes(raw)
    except ValueError as exc:
        await message.answer(
            f"❌ {esc(str(exc))}",
            reply_markup=backup_cancel_keyboard(),
        )
        return

    temp = tempfile.NamedTemporaryFile(suffix=".json.gz", delete=False)
    temp.write(raw)
    temp.close()
    await state.update_data(backup_path=temp.name)

    counts = "\n".join(
        f"• {esc(name)}: {count}"
        for name, count in sorted(preview.row_counts.items())
    )
    warning = (
        "\n\n⚠️ <b>Encryption key mismatch:</b> panel credentials may not "
        "decrypt after restore."
        if preview.encryption_key_warning
        else ""
    )
    await message.answer(
        "🧾 <b>Restore Preview</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🕒 Exported: <code>{esc(preview.exported_at)}</code>\n"
        f"📦 Total rows: <b>{preview.total_rows}</b>\n\n"
        f"<pre>{counts}</pre>{warning}\n\n"
        "⚠️ <b>This will REPLACE all current database data.</b>",
        reply_markup=restore_preview_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_BACKUP_CONFIRM)
async def cb_backup_confirm(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    app_settings: Settings,
) -> None:
    if not admin_rbac.is_owner(app_settings, call.from_user.id):
        await answer_callback(call, "Owner only.", show_alert=True)
        return
    data = await state.get_data()
    path = data.get("backup_path")
    if not path:
        await state.clear()
        await answer_callback(call, "Backup session expired.", show_alert=True)
        return
    gz_bytes = await asyncio.to_thread(Path(path).read_bytes)
    try:
        summary = await restore_backup_bytes(gz_bytes, session)
    finally:
        await asyncio.to_thread(Path(path).unlink, missing_ok=True)
    await state.clear()
    await safe_edit(
        call,
        "✅ <b>Restore Complete</b>\n\n"
        f"📦 Tables: {len(summary['tables'])}\n"
        f"🔢 Rows restored: <b>{summary['total_rows']}</b>",
        backup_hub_keyboard(False),
    )
    await answer_callback(call, "Restore complete.")
