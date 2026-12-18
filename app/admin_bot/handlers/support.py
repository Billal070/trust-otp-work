"""💬 Support tickets: open list, reply FSM, delivery via the user bot."""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.constants import (
    CB_SUPPORT_REPLY_CANCEL,
    CB_SUPPORT_REPLY_PREFIX,
)
from app.admin_bot.keyboards.inline import (
    admin_ticket_keyboard,
    support_list_back_keyboard,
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
from app.user_bot.utils import answer_callback, safe_edit
from app.utils import esc, truncate

logger = logging.getLogger(__name__)
router = Router(name="admin_support")


async def show_support_tickets_message(
    message: Message, *, session: AsyncSession
) -> None:
    tickets = await support_repo.get_open_tickets(session, limit=25)
    await message.answer(
        build_support_list_header(len(tickets)),
        reply_markup=support_list_back_keyboard(),
        parse_mode="HTML",
    )
    for ticket in tickets:
        target = await session.get(DBUser, ticket.user_id)
        await message.answer(
            build_support_admin_card(ticket, target),
            reply_markup=admin_ticket_keyboard(ticket.id, ticket.user_id),
            parse_mode="HTML",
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

    if not message.text or not message.text.strip():
        await message.answer(
            "✍️ Please send your reply as text, or tap <b>❌ Cancel</b>.",
            reply_markup=support_reply_cancel_keyboard(),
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

    sender = user_bot if user_bot is not None else bot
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
    await state.clear()
    await message.answer(
        "✅ <b>Reply delivered!</b>\n\n"
        f"Your reply was sent to the user for <b>Ticket #{ticket.id}</b>. "
        "The ticket is now marked as <b>replied</b>.",
        parse_mode="HTML",
    )
