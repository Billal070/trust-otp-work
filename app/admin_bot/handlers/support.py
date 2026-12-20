"""💬 Support tickets: open list, reply FSM, delivery via the user bot."""

from __future__ import annotations

import logging
from math import ceil

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_SUPPORT_CLOSE_PREFIX,
    CB_SUPPORT_LIST,
    CB_SUPPORT_PAGE_PREFIX,
    CB_SUPPORT_REPLY_CANCEL,
    CB_SUPPORT_REPLY_PREFIX,
)
from app.admin_bot.keyboards.inline import (
    SUPPORT_PER_PAGE,
    support_list_back_keyboard,
    support_page_keyboard,
    support_reply_cancel_keyboard,
)
from app.admin_bot.states import AdminSupportReplyStates
from app.admin_bot.views import (
    build_support_admin_card,
    build_support_list_header,
    build_support_reply_prompt,
    build_support_reply_to_user,
)
from app.db.models import SupportTicket, TicketStatus, User as DBUser
from app.db.repositories import support_repo
from app.services.media_relay import (
    SUPPORT_MAX_FILE_BYTES,
    SUPPORT_MEDIA_TYPES,
    extract_media_from_message,
    relay_media,
)
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, truncate

logger = logging.getLogger(__name__)
router = Router(name="admin_support")


async def _render_support_page(
    session: AsyncSession, page: int = 0
) -> tuple[str, InlineKeyboardMarkup]:
    tickets = await support_repo.get_open_tickets(session, limit=1000)
    total_pages = max(1, ceil(len(tickets) / SUPPORT_PER_PAGE))
    page = min(max(page, 0), total_pages - 1)
    window = tickets[
        page * SUPPORT_PER_PAGE : (page + 1) * SUPPORT_PER_PAGE
    ]
    text = build_support_list_header(
        len(tickets), page=page, total_pages=total_pages
    )
    cards: list[str] = []
    for ticket in window:
        target = await session.get(DBUser, ticket.user_id)
        cards.append(build_support_admin_card(ticket, target))
    if cards:
        text += "\n\n" + "\n\n".join(cards)
    return text, support_page_keyboard(page, total_pages, window)


async def show_support_tickets_message(
    message: Message, *, session: AsyncSession, page: int = 0
) -> None:
    text, keyboard = await _render_support_page(session, page)
    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


@router.callback_query(F.data == CB_SUPPORT_LIST)
async def cb_support_refresh(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    text, keyboard = await _render_support_page(session, 0)
    await safe_edit(call, text, keyboard)
    await answer_callback(call, "🔄 Updated!")


@router.callback_query(F.data.startswith(CB_SUPPORT_PAGE_PREFIX))
async def cb_support_page(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    raw = (call.data or "")[len(CB_SUPPORT_PAGE_PREFIX) :]
    page = int(raw) if raw.isdigit() else 0
    text, keyboard = await _render_support_page(session, page)
    await safe_edit(call, text, keyboard)
    await answer_callback(call)


@router.callback_query(F.data.startswith(CB_SUPPORT_CLOSE_PREFIX))
async def cb_close_ticket(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    raw = (call.data or "")[len(CB_SUPPORT_CLOSE_PREFIX) :]
    if not raw.isdigit():
        await answer_callback(call, "⚠️ Invalid ticket ID.", show_alert=True)
        return
    ticket = await support_repo.close_ticket(session, int(raw))
    await state.clear()
    if ticket is None:
        await answer_callback(call, "⚠️ Ticket not found.", show_alert=True)
        return
    await answer_callback(
        call, f"✅ Ticket #{ticket.id} closed. User unlocked."
    )


@router.callback_query(F.data.startswith(CB_SUPPORT_REPLY_PREFIX))
async def cb_start_reply(
    call: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    raw = (call.data or "")[len(CB_SUPPORT_REPLY_PREFIX) :]
    parts = raw.split(":")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        await answer_callback(call, "⚠️ Invalid reply button.", show_alert=True)
        return
    ticket_id, user_id = int(parts[0]), int(parts[1])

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

    await state.clear()
    await state.set_state(AdminSupportReplyStates.waiting_reply)
    await state.update_data(ticket_id=ticket.id, user_id=ticket.user_id)
    try:
        await call.bot.send_message(
            chat_id=call.from_user.id,
            text=prompt,
            reply_markup=support_reply_cancel_keyboard(),
            parse_mode="HTML",
        )
    except TelegramAPIError:
        logger.exception(
            "Could not send admin support reply prompt to %s", call.from_user.id
        )
        await state.clear()
        await answer_callback(
            call,
            "⚠️ Start the admin bot in a private chat first, then tap Reply again.",
            show_alert=True,
        )
        return
    await answer_callback(call, "✍️ Reply mode active — type your reply below.")


@router.callback_query(F.data == CB_SUPPORT_REPLY_CANCEL)
async def cb_reply_cancel(
    call: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await safe_edit(
        call,
        "❌ <b>Reply cancelled.</b>\nNo message was sent.",
        support_list_back_keyboard(),
    )
    await answer_callback(call)


@router.message(AdminSupportReplyStates.waiting_reply, ~F.text.startswith("/"))
async def admin_reply_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user_bot: Bot | None = None,
) -> None:
    data = await state.get_data()
    ticket_id = data.get("ticket_id")
    target_user_id = data.get("user_id")
    if ticket_id is None or target_user_id is None:
        await state.clear()
        await message.answer(
            "⚠️ <b>Reply session expired.</b>\n"
            "Please tap <b>💬 Reply</b> on the ticket again.",
            parse_mode="HTML",
        )
        return

    extraction = extract_media_from_message(
        message, SUPPORT_MEDIA_TYPES, SUPPORT_MAX_FILE_BYTES
    )
    if extraction.error:
        await message.answer(
            f"❌ {esc(extraction.error)}",
            reply_markup=support_reply_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
    media = extraction.media
    reply_text = (message.html_text or message.text or "").strip()
    if media is None and not reply_text:
        await message.answer(
            "✍️ Send your reply as text, or attach a Photo, File, Voice or "
            "Video (max 2 MB), then tap <b>❌ Cancel</b> to abort.",
            reply_markup=support_reply_cancel_keyboard(),
            parse_mode="HTML",
        )
        return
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

    sender = user_bot if user_bot is not None else bot
    target_file_id: str | None = None
    if media is not None:
        relay = await relay_media(
            bot,
            sender,
            media,
            chat_id=ticket.user_id,
            header=build_support_reply_to_user(
                ticket.id, reply_text or f"{media.media_type} attachment"
            ),
            max_bytes=SUPPORT_MAX_FILE_BYTES,
            include_media_caption=False,
        )
        if not relay.ok:
            await state.clear()
            await message.answer(
                f"❌ <b>Could not deliver the reply</b> for Ticket "
                f"#{ticket.id}: {esc(truncate(relay.error or 'unknown', 300))}\n\n"
                "The ticket remains open.",
                parse_mode="HTML",
            )
            return
        target_file_id = relay.target_file_id
    else:
        try:
            await sender.send_message(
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
    if media is not None:
        await support_repo.set_media_file_ids(
            session,
            ticket.id,
            user_bot_file_id=target_file_id,
            admin_bot_file_id=media.file_id,
        )
    await state.clear()
    await message.answer(
        "✅ <b>Reply delivered!</b>\n\n"
        f"Your reply was sent to the user for <b>Ticket #{ticket.id}</b>. "
        "The ticket is now marked as <b>replied</b>.",
        parse_mode="HTML",
    )
