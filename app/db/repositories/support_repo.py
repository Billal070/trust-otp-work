"""Support ticket persistence and admin-reply state."""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SupportTicket, TicketStatus
from app.db.transaction import atomic


async def get_pending_ticket_for_user(
    session: AsyncSession, user_id: int
) -> SupportTicket | None:
    """The user's unanswered ticket (blocks new submissions until handled)."""
    return (
        await session.scalars(
            select(SupportTicket)
            .where(
                SupportTicket.user_id == user_id,
                SupportTicket.status == TicketStatus.OPEN,
            )
            .order_by(SupportTicket.id.desc())
            .limit(1)
        )
    ).first()


async def create_ticket(
    session: AsyncSession,
    *,
    user_id: int,
    user_message_id: int | None,
    message_text: str,
    media_type: str | None = None,
    media_file_name: str | None = None,
    media_file_size: int | None = None,
    user_bot_file_id: str | None = None,
    admin_bot_file_id: str | None = None,
) -> SupportTicket:
    async with atomic(session):
        ticket = SupportTicket(
            user_id=user_id,
            user_message_id=user_message_id,
            message_text=message_text or "",
            media_type=media_type,
            media_file_name=media_file_name,
            media_file_size=media_file_size,
            user_bot_file_id=user_bot_file_id,
            admin_bot_file_id=admin_bot_file_id,
            status=TicketStatus.OPEN,
        )
        session.add(ticket)
        await session.flush()
        return ticket


async def set_media_file_ids(
    session: AsyncSession,
    ticket_id: int,
    *,
    user_bot_file_id: str | None,
    admin_bot_file_id: str | None,
) -> None:
    async with atomic(session):
        await session.execute(
            update(SupportTicket)
            .where(SupportTicket.id == ticket_id)
            .values(
                user_bot_file_id=user_bot_file_id,
                admin_bot_file_id=admin_bot_file_id,
            )
        )


async def close_ticket(
    session: AsyncSession, ticket_id: int
) -> SupportTicket | None:
    async with atomic(session):
        ticket = await session.get(SupportTicket, ticket_id)
        if ticket is None:
            return None
        ticket.status = TicketStatus.CLOSED
        await session.flush()
        return ticket


async def get_ticket(session: AsyncSession, ticket_id: int) -> SupportTicket | None:
    return await session.get(SupportTicket, ticket_id)


async def set_admin_message_id(
    session: AsyncSession, ticket_id: int, admin_message_id: int | None
) -> None:
    async with atomic(session):
        await session.execute(
            update(SupportTicket)
            .where(SupportTicket.id == ticket_id)
            .values(admin_message_id=admin_message_id)
        )


async def mark_replied(session: AsyncSession, ticket_id: int) -> SupportTicket | None:
    async with atomic(session):
        ticket = await session.get(SupportTicket, ticket_id)
        if ticket is None:
            return None
        ticket.status = TicketStatus.REPLIED
        await session.flush()
        return ticket


async def get_open_tickets(
    session: AsyncSession, limit: int = 25
) -> list[SupportTicket]:
    stmt = (
        select(SupportTicket)
        .where(SupportTicket.status == TicketStatus.OPEN)
        .order_by(SupportTicket.created_at.asc(), SupportTicket.id.asc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())
