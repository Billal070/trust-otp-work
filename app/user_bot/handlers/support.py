"""🔴 Support: user FSM → admin Reply button → admin FSM → user inbox."""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.keyboards.inline import (
    admin_ticket_keyboard as admin_panel_ticket_keyboard,
)
from app.config import get_settings
from app.db.models import SupportTicket, TicketStatus, User as DBUser
from app.db.repositories import support_repo
from app.services.admin_rbac import resolve_alert_recipients
from app.services.media_relay import (
    SUPPORT_MAX_FILE_BYTES,
    SUPPORT_MEDIA_TYPES,
    extract_media_from_message,
    relay_media,
)
from app.services.settings_service import BotSettings
from app.user_bot.constants import (
    CB_SUPPORT_CANCEL,
    CB_SUPPORT_REPLY_CANCEL,
    CB_SUPPORT_REPLY_PREFIX,
)
from app.user_bot.keyboards.inline import (
    admin_reply_prompt_keyboard,
    admin_ticket_keyboard,
    back_button,
    home_keyboard,
    support_prompt_keyboard,
)
from app.user_bot.notifications import send_admin_message
from app.user_bot.states import SupportReplyStates, SupportStates
from app.user_bot.utils import answer_callback, safe_edit
from app.user_bot.views import (
    HOME_TEXT,
    build_support_admin_card,
    build_support_reply_prompt,
    build_support_reply_to_user,
    build_support_ticket_submitted_text,
)
from app.utils import esc, truncate

logger = logging.getLogger(__name__)
router = Router(name="support")


def _submitted_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[back_button()]])


# ─────────────────────────────────────────────────────────────────────────────
# User-side callbacks
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_SUPPORT_CANCEL)
async def cb_support_cancel(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_edit(call, HOME_TEXT, home_keyboard())
    await answer_callback(call, "Support request cancelled.")


# ─────────────────────────────────────────────────────────────────────────────
# Admin-side callbacks
# ─────────────────────────────────────────────────────────────────────────────
@router.callback_query(F.data == CB_SUPPORT_REPLY_CANCEL)
async def cb_admin_reply_cancel(
    call: CallbackQuery,
    state: FSMContext,
    settings: BotSettings,
) -> None:
    if not settings.is_admin(call.from_user.id):
        await answer_callback(call, "⛔ Admins only.", show_alert=True)
        return
    await state.clear()
    await safe_edit(call, "❌ <b>Reply cancelled.</b>\nNo message was sent.", None)
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_SUPPORT_REPLY_PREFIX))
async def cb_admin_start_reply(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
) -> None:
    if not settings.is_admin(call.from_user.id):
        await answer_callback(call, "⛔ Admins only.", show_alert=True)
        return

    raw = (call.data or "")[len(CB_SUPPORT_REPLY_PREFIX) :]
    parts = raw.split(":")
    if len(parts) != 2:
        await answer_callback(call, "⚠️ Invalid reply button.", show_alert=True)
        return
    try:
        ticket_id = int(parts[0])
        user_id = int(parts[1])
    except ValueError:
        await answer_callback(call, "⚠️ Invalid reply button.", show_alert=True)
        return

    ticket = await support_repo.get_ticket(session, ticket_id)
    if ticket is None or ticket.user_id != user_id:
        await answer_callback(call, "⚠️ Support ticket not found.", show_alert=True)
        return
    if ticket.status == TicketStatus.REPLIED:
        await answer_callback(
            call, "✅ This ticket has already been replied to.", show_alert=True
        )
        return

    target = await session.get(DBUser, ticket.user_id)
    prompt = build_support_reply_prompt(ticket, target)

    await state.set_state(SupportReplyStates.waiting_reply)
    await state.update_data(ticket_id=ticket.id, user_id=ticket.user_id)
    try:
        await call.bot.send_message(
            chat_id=call.from_user.id,
            text=prompt,
            reply_markup=admin_reply_prompt_keyboard(),
            parse_mode="HTML",
        )
    except TelegramAPIError:
        logger.exception("Could not send admin reply prompt to %s", call.from_user.id)
        await state.clear()
        await answer_callback(
            call,
            "⚠️ Start the bot in a private chat first, then tap Reply again.",
            show_alert=True,
        )
        return
    await answer_callback(call, "✍️ Reply mode active — type your reply below.")


# ─────────────────────────────────────────────────────────────────────────────
# User FSM: receive message, create ticket, notify all admins
# ─────────────────────────────────────────────────────────────────────────────
@router.message(SupportStates.waiting_message, ~F.text.startswith("/"))
async def support_message_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: DBUser,
    settings: BotSettings,
    bot: Bot,
    admin_bot: Bot | None = None,
) -> None:
    # Re-check inside the FSM: prevents double-tap / race-condition spam.
    pending = await support_repo.get_pending_ticket_for_user(
        session, user.telegram_id
    )
    if pending is not None:
        await state.clear()
        await message.answer(
            "⏳ You already have an active support request "
            f"(#{pending.id}) waiting for an admin reply. Please wait until "
            "an admin replies or resolves it before sending a new message.",
            parse_mode="HTML",
        )
        return

    extraction = extract_media_from_message(
        message, SUPPORT_MEDIA_TYPES, SUPPORT_MAX_FILE_BYTES
    )
    if extraction.error:
        await message.answer(
            f"❌ {esc(extraction.error)}",
            reply_markup=support_prompt_keyboard(),
            parse_mode="HTML",
        )
        return

    media = extraction.media
    text = (message.html_text or message.text or "").strip()
    if media is None and not text:
        await message.answer(
            "✍️ Send a text message or attach a Photo, File, Voice or Video "
            "(max 2 MB), with or without a caption.",
            reply_markup=support_prompt_keyboard(),
            parse_mode="HTML",
        )
        return
    if media is None and len(text) < 2:
        await message.answer(
            "✍️ Please describe your issue in a little more detail.",
            reply_markup=support_prompt_keyboard(),
            parse_mode="HTML",
        )
        return

    ticket = await support_repo.create_ticket(
        session,
        user_id=user.telegram_id,
        user_message_id=message.message_id,
        message_text=text,
        media_type=media.media_type if media else None,
        media_file_name=media.file_name if media else None,
        media_file_size=media.file_size if media else None,
        user_bot_file_id=media.file_id if media else None,
    )

    card = build_support_admin_card(ticket, user)
    keyboard = (
        admin_panel_ticket_keyboard(ticket.id, ticket.user_id)
        if admin_bot is not None
        else admin_ticket_keyboard(ticket.id, ticket.user_id)
    )
    target_bot = admin_bot if admin_bot is not None else bot

    admin_message_id: int | None = None
    admin_file_id: str | None = None
    admin_ids = resolve_alert_recipients(
        get_settings(), settings, "support"
    )
    if media is not None:
        for admin_id in admin_ids:
            relay = await relay_media(
                bot,
                target_bot,
                media,
                chat_id=admin_id,
                header=card,
                reply_markup=keyboard,
                max_bytes=SUPPORT_MAX_FILE_BYTES,
                include_media_caption=False,
            )
            if relay.ok:
                admin_file_id = admin_file_id or relay.target_file_id
                if admin_message_id is None and relay.message is not None:
                    admin_message_id = getattr(
                        relay.message, "message_id", None
                    )
            else:
                await send_admin_message(
                    target_bot, [admin_id], card, keyboard
                )
    else:
        delivered = await send_admin_message(
            target_bot, admin_ids, card, keyboard
        )
        if delivered:
            admin_message_id = delivered[0][1]

    if admin_message_id is not None:
        await support_repo.set_admin_message_id(
            session, ticket.id, admin_message_id
        )
    if admin_file_id is not None:
        await support_repo.set_media_file_ids(
            session,
            ticket.id,
            user_bot_file_id=media.file_id if media else None,
            admin_bot_file_id=admin_file_id,
        )

    await state.clear()
    await message.answer(
        build_support_ticket_submitted_text(ticket.id),
        reply_markup=_submitted_keyboard(),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Admin FSM: deliver reply to the user's inbox and mark ticket replied
# ─────────────────────────────────────────────────────────────────────────────
@router.message(SupportReplyStates.waiting_reply, ~F.text.startswith("/"))
async def admin_reply_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    settings: BotSettings,
    bot: Bot,
) -> None:
    if message.from_user is None or not settings.is_admin(message.from_user.id):
        await state.clear()
        await message.answer("⛔ Admins only.")
        return

    data = await state.get_data()
    ticket_id = data.get("ticket_id")
    target_user_id = data.get("user_id")
    if ticket_id is None or target_user_id is None:
        await state.clear()
        await message.answer(
            "⚠️ <b>Reply session expired.</b>\n"
            "Please tap <b>💬 Reply</b> on the ticket notification again.",
            parse_mode="HTML",
        )
        return

    if not message.text or not message.text.strip():
        await message.answer(
            "✍️ Please send your reply as text, or tap <b>❌ Cancel</b>.",
            reply_markup=admin_reply_prompt_keyboard(),
            parse_mode="HTML",
        )
        return

    reply_text = message.text.strip()
    ticket: SupportTicket | None = await support_repo.get_ticket(
        session, int(ticket_id)
    )
    if ticket is None or ticket.user_id != int(target_user_id):
        await state.clear()
        await message.answer(
            "⚠️ <b>Ticket not found.</b> Reply cancelled.", parse_mode="HTML"
        )
        return
    if ticket.status == TicketStatus.REPLIED:
        await state.clear()
        await message.answer(
            f"✅ <b>Ticket #{ticket.id}</b> has already been replied to.",
            parse_mode="HTML",
        )
        return

    try:
        await bot.send_message(
            chat_id=ticket.user_id,
            text=build_support_reply_to_user(ticket.id, reply_text),
            parse_mode="HTML",
        )
    except TelegramForbiddenError:
        await state.clear()
        await message.answer(
            f"❌ <b>Could not deliver the reply</b> for Ticket #{ticket.id}: "
            "the user has blocked the bot or never started it.\n\n"
            "The ticket remains open — you can try again later.",
            parse_mode="HTML",
        )
        return
    except TelegramAPIError as exc:
        await state.clear()
        await message.answer(
            f"❌ <b>Could not deliver the reply</b> for Ticket #{ticket.id}: "
            f"{esc(truncate(str(exc), 300))}\n\nThe ticket remains open.",
            parse_mode="HTML",
        )
        return

    await support_repo.mark_replied(session, ticket.id)
    await state.clear()
    await message.answer(
        "✅ <b>Reply delivered!</b>\n\n"
        f"Your reply was sent to the user for <b>Ticket #{ticket.id}</b>. "
        "The ticket is now marked as <b>replied</b>.",
        parse_mode="HTML",
    )
