"""📢 Pro Broadcast FSM: any media → optional CTA → preview → paced send."""

from __future__ import annotations

import asyncio
import logging
import re

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.broadcast import broadcast_media, broadcast_message
from app.admin_bot.constants import (
    CB_BROADCAST_ADD_BUTTON,
    CB_BROADCAST_AUDIENCE_ACTIVE,
    CB_BROADCAST_AUDIENCE_ALL,
    CB_BROADCAST_CANCEL,
    CB_BROADCAST_SEND,
    CB_BROADCAST_SKIP_BUTTON,
    CB_BROADCAST_START,
    CB_BROADCAST_STOP,
)
from app.admin_bot.keyboards.inline import (
    back_home_keyboard,
    broadcast_button_choice_keyboard,
    broadcast_done_keyboard,
    broadcast_preview_keyboard,
    broadcast_prompt_keyboard,
    broadcast_status_keyboard,
)
from app.admin_bot.states import AdminBroadcastStates
from app.admin_bot.views import (
    BROADCAST_PROMPT_TEXT,
    build_broadcast_preview_text,
    build_broadcast_summary,
)
from app.db.repositories import user_repo
from app.emojis import bypass_premium_emojis
from app.services.media_relay import (
    BROADCAST_MAX_FILE_BYTES,
    BROADCAST_MEDIA_TYPES,
    MediaPayload,
    extract_media_from_message,
)
from app.user_bot.utils import answer_callback, safe_edit

logger = logging.getLogger(__name__)
router = Router(name="admin_broadcast")

MAX_TEXT_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_STOP_EVENTS: dict[int, asyncio.Event] = {}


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
    bot: Bot | None = None,
) -> None:
    extraction = extract_media_from_message(
        message, BROADCAST_MEDIA_TYPES, BROADCAST_MAX_FILE_BYTES
    )
    if extraction.error:
        await message.answer(
            f"❌ <b>{extraction.error}</b>",
            reply_markup=broadcast_prompt_keyboard(),
            parse_mode="HTML",
        )
        return

    media = extraction.media
    if media is not None:
        kind = media.media_type
        content = media.caption
        if len(content) > MAX_CAPTION_LENGTH:
            await message.answer(
                "❌ <b>Caption too long.</b> Maximum is "
                f"{MAX_CAPTION_LENGTH} characters.",
                reply_markup=broadcast_prompt_keyboard(),
                parse_mode="HTML",
            )
            return
        media_file_id = media.file_id
        media_file_name = media.file_name
        media_file_size = media.file_size
    elif message.text is not None:
        kind = "text"
        content = message.html_text or ""
        if not content.strip():
            await message.answer(
                "✍️ Please send a non-empty message.",
                reply_markup=broadcast_prompt_keyboard(),
                parse_mode="HTML",
            )
            return
        if len(content) > MAX_TEXT_LENGTH:
            await message.answer(
                "❌ <b>Message too long.</b> Maximum is "
                f"{MAX_TEXT_LENGTH} characters.",
                reply_markup=broadcast_prompt_keyboard(),
                parse_mode="HTML",
            )
            return
        media_file_id = media_file_name = None
        media_file_size = None
    else:
        await message.answer(
            "✍️ Send text or media (Photo, Video, Voice, Audio, "
            "Document, GIF, Video Note) up to 20 MB.",
            reply_markup=broadcast_prompt_keyboard(),
            parse_mode="HTML",
        )
        return

    await state.set_state(AdminBroadcastStates.waiting_button_choice)
    await state.update_data(
        broadcast_kind=kind,
        broadcast_text=content,
        broadcast_media_file_id=media_file_id,
        broadcast_media_file_name=media_file_name,
        broadcast_media_file_size=media_file_size,
        broadcast_button_label=None,
        broadcast_button_url=None,
        broadcast_audience="all",
    )
    await message.answer(
        "🔗 <b>Step 2 · Inline URL Button</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "Want to add an inline link button below the broadcast?",
        reply_markup=broadcast_button_choice_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == CB_BROADCAST_ADD_BUTTON)
async def cb_add_button(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AdminBroadcastStates.waiting_button_text)
    await safe_edit(
        call,
        "🔗 Send the button as <code>Button Text | https://example.com</code>.",
        broadcast_button_choice_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminBroadcastStates.waiting_button_text, ~F.text.startswith("/"))
async def button_text_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    raw = (message.text or "").strip()
    label, _, url = raw.partition("|")
    label, url = label.strip(), url.strip()
    if not label or len(label) > 64 or not _URL_RE.match(url):
        await message.answer(
            "❌ Invalid button. Send <code>Label | https://...</code>.",
            reply_markup=broadcast_button_choice_keyboard(),
            parse_mode="HTML",
        )
        return
    await state.update_data(broadcast_button_label=label, broadcast_button_url=url)
    await _send_preview(message, state, session, bot)


@router.callback_query(F.data == CB_BROADCAST_SKIP_BUTTON)
async def cb_skip_button(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    await state.update_data(broadcast_button_label=None, broadcast_button_url=None)
    await state.set_state(AdminBroadcastStates.preview)
    await _edit_preview(call, state, session)
    await answer_callback(call)


async def _audience_ids(session: AsyncSession, audience: str) -> list[int]:
    if audience == "active":
        return await user_repo.get_active_broadcast_user_ids(session, days=7)
    return await user_repo.get_broadcast_user_ids(session)


def _cta_markup(data: dict):
    label = data.get("broadcast_button_label")
    url = data.get("broadcast_button_url")
    if not label or not url:
        return None
    from app.button_styles import styled_inline_btn
    from aiogram.types import InlineKeyboardMarkup

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [styled_inline_btn(str(label), "primary", url=str(url))]
        ]
    )


async def _preview_parts(data: dict, session: AsyncSession):
    audience = data.get("broadcast_audience") or "all"
    recipients = await _audience_ids(session, audience)
    text = build_broadcast_preview_text(
        kind=str(data.get("broadcast_kind") or "text"),
        recipients=len(recipients),
        audience=audience,
        file_size=data.get("broadcast_media_file_size"),
        caption=str(data.get("broadcast_text") or ""),
        button_label=data.get("broadcast_button_label"),
        button_url=data.get("broadcast_button_url"),
    )
    return text, broadcast_preview_keyboard(audience), audience


async def _preview_media(bot: Bot, chat_id: int, data: dict) -> None:
    kind = data.get("broadcast_kind")
    file_id = data.get("broadcast_media_file_id")
    if kind == "text" or not file_id:
        return
    caption = str(data.get("broadcast_text") or "")[:1024] or None
    kwargs = {"chat_id": chat_id, kind: file_id}
    if kind != "video_note":
        kwargs["caption"] = caption
        kwargs["parse_mode"] = "HTML"
    try:
        with bypass_premium_emojis():
            await getattr(bot, f"send_{kind}")(**kwargs)
    except Exception:  # noqa: BLE001 - preview is best effort
        logger.debug("Could not preview broadcast media", exc_info=True)


async def _send_preview(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot | None = None,
) -> None:
    data = await state.get_data()
    await state.set_state(AdminBroadcastStates.preview)
    text, keyboard, _ = await _preview_parts(data, session)
    with bypass_premium_emojis():
        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")
    if bot is not None:
        await _preview_media(bot, message.chat.id, data)


async def _edit_preview(
    call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    data = await state.get_data()
    text, keyboard, _ = await _preview_parts(data, session)
    await safe_edit(call, text, keyboard)


@router.callback_query(F.data == CB_BROADCAST_AUDIENCE_ALL)
async def cb_audience_all(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.update_data(broadcast_audience="all")
    await _edit_preview(call, state, session)
    await answer_callback(call)


@router.callback_query(F.data == CB_BROADCAST_AUDIENCE_ACTIVE)
async def cb_audience_active(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.update_data(broadcast_audience="active")
    await _edit_preview(call, state, session)
    await answer_callback(call)


def _progress_text(sent: int, blocked: int, failed: int, processed: int, total: int) -> str:
    return (
        "📢 <b>Broadcast in progress…</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📬 <b>Total:</b> {total}\n"
        f"✅ <b>Sent:</b> {sent}\n"
        f"🚫 <b>Blocked/Deactivated:</b> {blocked}\n"
        f"❌ <b>Failed:</b> {failed}\n"
        f"📦 <b>Processed:</b> {processed}/{total}"
    )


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
    content = str(data.get("broadcast_text") or "")
    file_id = data.get("broadcast_media_file_id")
    audience = data.get("broadcast_audience") or "all"
    if not kind:
        await state.clear()
        await answer_callback(
            call, "⚠️ Broadcast session expired. Start again.", show_alert=True
        )
        return
    user_ids = await _audience_ids(session, audience)
    cta = _cta_markup(data)
    sender = user_bot if user_bot is not None else bot
    await state.clear()
    await answer_callback(call, "🚀 Sending broadcast…")

    stop_event = asyncio.Event()
    _STOP_EVENTS[call.from_user.id] = stop_event
    status_message = call.message

    async def progress(sent: int, blocked: int, failed: int, processed: int):
        if status_message is None:
            return
        try:
            await status_message.edit_text(
                _progress_text(sent, blocked, failed, processed, len(user_ids)),
                reply_markup=broadcast_status_keyboard(),
                parse_mode="HTML",
            )
        except Exception:  # noqa: BLE001 - progress update is best effort
            pass

    if status_message is not None:
        await safe_edit(
            call,
            _progress_text(0, 0, 0, 0, len(user_ids)),
            broadcast_status_keyboard(),
        )

    try:
        if kind == "text":
            result = await broadcast_message(
                sender,
                user_ids,
                kind="text",
                text=content,
                reply_markup=cta,
                stop_event=stop_event,
                progress=progress,
            )
        else:
            result = await broadcast_media(
                bot,
                sender,
                user_ids,
                media=MediaPayload(
                    media_type=str(kind),
                    file_id=str(file_id),
                    file_size=data.get("broadcast_media_file_size"),
                    file_name=str(
                        data.get("broadcast_media_file_name") or "file.bin"
                    ),
                    caption=content,
                ),
                caption=content,
                reply_markup=cta,
                stop_event=stop_event,
                progress=progress,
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
    finally:
        _STOP_EVENTS.pop(call.from_user.id, None)

    summary = build_broadcast_summary(
        total=result.total,
        sent=result.sent,
        blocked=result.blocked,
        failed=result.failed,
    )
    await safe_edit(call, summary, broadcast_done_keyboard())


@router.callback_query(F.data == CB_BROADCAST_STOP)
async def cb_broadcast_stop(call: CallbackQuery) -> None:
    event = _STOP_EVENTS.get(call.from_user.id)
    if event is not None:
        event.set()
        await answer_callback(call, "🛑 Stopping broadcast…")
    else:
        await answer_callback(call, "ℹ️ No active broadcast.", show_alert=True)


@router.callback_query(F.data == CB_BROADCAST_CANCEL)
async def cb_broadcast_cancel(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_edit(
        call,
        "❌ <b>Broadcast cancelled.</b>\nNo message was sent.",
        back_home_keyboard(),
    )
    await answer_callback(call)
