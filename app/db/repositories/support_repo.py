"""Support ticket persistence and admin-reply state."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SupportTicket, TicketStatus


async def create_ticket(
    session: AsyncSession,
    *,
    user_id: int,
    user_message_id: int | None,
    message_text: str,
) -> SupportTicket:
    ticket = SupportTicket(
        user_id=user_id,
        user_message_id=user_message_id,
        message_text=message_text,
        status=TicketStatus.OPEN,
    )
    session.add(ticket)
    await session.commit()
    return ticket


async def get_ticket(session: AsyncSession, ticket_id: int) -> SupportTicket | None:
    return await session.get(SupportTicket, ticket_id)


async def set_admin_message_id(
    session: AsyncSession, ticket_id: int, admin_message_id: int | None
) -> None:
    ticket = await session.get(SupportTicket, ticket_id)
    if ticket is None:
        return
    ticket.admin_message_id = admin_message_id
    await session.commit()


async def mark_replied(session: AsyncSession, ticket_id: int) -> SupportTicket | None:
    ticket = await session.get(SupportTicket, ticket_id)
    if ticket is None:
        return None
    ticket.status = TicketStatus.REPLIED
    await session.commit()
    return ticket
