"""📢 Broadcast FSM: compose → preview → paced delivery via the user bot."""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.broadcast import broadcast_message
from app.admin_bot.constants import (
    CB_BROADCAST_CANCEL,
    CB_BROADCAST_SEND,
    CB_BROADCAST_START,
)
from app.admin_bot.keyboards.inline import (
    back_home_keyboard,
    broadcast_done_keyboard,
    broadcast_preview_keyboard,
    broadcast_prompt_keyboard,
)
from app.admin_bot.states import AdminBroadcastStates
from app.admin_bot.views import BROADCAST_PROMPT_TEXT, build_broadcast_summary
from app.db.repositories import user_repo
from app.user_bot.utils import answer_callback, safe_edit

logger = logging.getLogger(__name__)
router = Router(name="admin_broadcast")

MAX_TEXT_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024


async def begin_broadcast_message(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminBroadcastStates.waiting_message)
    await message.answer(
        BROADCAST_PROMPT_TEXT,
        reply_markup=broadcast_prompt_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_BROADCAST_START)
async def cb_broadcast_start(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminBroadcastStates.waiting_message)
    await safe_edit(call, BROADCAST_PROMPT_TEXT, broadcast_prompt_keyboard())
    await answer_callback(call)


@router.message(AdminBroadcastStates.waiting_message, ~F.text.startswith("/"))
async def broadcast_message_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    kind: str
    content: str
    photo_id: str | None = None

    if message.photo:
        kind = "photo"
        photo_id = message.photo[-1].file_id
        content = (message.html_text or "").strip()
        if len(content) > MAX_CAPTION_LENGTH:
            await message.answer(
                "❌ <b>Caption too long.</b> The maximum length for a photo "
                f"caption is {MAX_CAPTION_LENGTH} characters.",
                reply_markup=broadcast_prompt_keyboard(),
                parse_mode="HTML",
            )
            return
    elif message.text is not None:
        kind = "text"
        content = message.html_text or ""
        if not content.strip():
            await message.answer(
                "✍️ Please send a non-empty message or a photo.",
                reply_markup=broadcast_prompt_keyboard(),
                parse_mode="HTML",
            )
            return
        if len(content) > MAX_TEXT_LENGTH:
            await message.answer(
                "❌ <b>Message too long.</b> The maximum length is "
                f"{MAX_TEXT_LENGTH} characters.",
                reply_markup=broadcast_prompt_keyboard(),
                parse_mode="HTML",
            )
            return
    else:
        await message.answer(
            "✍️ Please send the broadcast as <b>text</b> or a <b>photo</b> "
            "(with an optional caption).",
            reply_markup=broadcast_prompt_keyboard(),
            parse_mode="HTML",
        )
        return

    recipients = await user_repo.get_broadcast_user_ids(session)
    await state.clear()
    await state.set_state(AdminBroadcastStates.preview)
    await state.update_data(
        broadcast_kind=kind,
        broadcast_text=content,
        broadcast_photo=photo_id,
    )

    header = (
        "📢 <b>Broadcast Preview</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 <b>Recipients:</b> {len(recipients)} non-banned user(s)\n"
        f"📦 <b>Type:</b> {'🖼️ Photo' if kind == 'photo' else '📝 Text'}\n\n"
        "Review the message below, then tap <b>✅ Send to All Users</b> "
        "to deliver it."
    )
    await message.answer(
        header,
        reply_markup=broadcast_preview_keyboard(),
        parse_mode="HTML",
    )
    if kind == "photo":
        await message.answer_photo(
            photo=photo_id,
            caption=content or None,
            parse_mode="HTML",
        )
    else:
        await message.answer(content, parse_mode="HTML")


@router.callback_query(F.data == CB_BROADCAST_SEND)
async def cb_broadcast_send(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    data = await state.get_data()
    kind = data.get("broadcast_kind")
    content = data.get("broadcast_text") or ""
    photo_id = data.get("broadcast_photo")
    if kind not in {"text", "photo"} or (
        kind == "photo" and not photo_id
    ) or (kind == "text" and not str(content).strip()):
        await state.clear()
        await answer_callback(
            call,
            "⚠️ Broadcast session expired. Please start again from 📢 Broadcast.",
            show_alert=True,
        )
        return

    await state.clear()
    await answer_callback(call, "🚀 Sending broadcast…")

    user_ids = await user_repo.get_broadcast_user_ids(session)
    sender = user_bot if user_bot is not None else bot
    await safe_edit(
        call,
        f"⏳ <b>Sending broadcast</b> to <b>{len(user_ids)}</b> user(s)…\n"
        "<i>Pacing ~20 messages per second.</i>",
        None,
    )
    try:
        result = await broadcast_message(
            sender,
            user_ids,
            kind=kind,
            text=str(content),
            photo_file_id=photo_id,
        )
    except Exception as exc:  # noqa: BLE001 - report failure to the admin
        logger.exception("Broadcast failed unexpectedly")
        await safe_edit(
            call,
            "❌ <b>Broadcast failed unexpectedly.</b>\n\n"
            f"<code>{exc}</code>",
            broadcast_done_keyboard(),
        )
        return

    summary = build_broadcast_summary(
        total=result.total,
        sent=result.sent,
        blocked=result.blocked,
        failed=result.failed,
    )
    await safe_edit(call, summary, broadcast_done_keyboard())


@router.callback_query(F.data == CB_BROADCAST_CANCEL)
async def cb_broadcast_cancel(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_edit(
        call,
        "❌ <b>Broadcast cancelled.</b>\nNo message was sent.",
        back_home_keyboard(),
    )
    await answer_callback(call)
