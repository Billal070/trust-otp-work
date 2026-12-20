"""CRUD for force-join channels/groups."""

from __future__ import annotations

from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ForceJoinChannel, utcnow
from app.db.transaction import atomic


async def list_all(session: AsyncSession) -> list[ForceJoinChannel]:
    return list(
        (
            await session.scalars(
                select(ForceJoinChannel).order_by(
                    ForceJoinChannel.sort_order.asc(),
                    ForceJoinChannel.id.asc(),
                )
            )
        ).all()
    )


async def list_active(session: AsyncSession) -> list[ForceJoinChannel]:
    return list(
        (
            await session.scalars(
                select(ForceJoinChannel)
                .where(ForceJoinChannel.is_active.is_(True))
                .order_by(
                    ForceJoinChannel.sort_order.asc(),
                    ForceJoinChannel.id.asc(),
                )
            )
        ).all()
    )


async def get(session: AsyncSession, channel_id: int) -> ForceJoinChannel | None:
    return await session.get(ForceJoinChannel, channel_id)


async def create(
    session: AsyncSession,
    *,
    title: str,
    chat_id: str,
    invite_url: str,
    sort_order: int = 0,
) -> ForceJoinChannel:
    async with atomic(session):
        channel = ForceJoinChannel(
            title=title.strip(),
            chat_id=chat_id.strip(),
            invite_url=invite_url.strip(),
            is_active=True,
            sort_order=sort_order,
        )
        session.add(channel)
        await session.flush()
        return channel


async def update(
    session: AsyncSession,
    channel_id: int,
    *,
    title: str | None = None,
    chat_id: str | None = None,
    invite_url: str | None = None,
) -> ForceJoinChannel | None:
    async with atomic(session):
        channel = (
            await session.scalars(
                select(ForceJoinChannel)
                .where(ForceJoinChannel.id == channel_id)
                .with_for_update()
            )
        ).one_or_none()
        if channel is None:
            return None
        if title is not None:
            channel.title = title.strip()
        if chat_id is not None:
            channel.chat_id = chat_id.strip()
        if invite_url is not None:
            channel.invite_url = invite_url.strip()
        channel.updated_at = utcnow()
        await session.flush()
        return channel


async def toggle_active(
    session: AsyncSession, channel_id: int
) -> ForceJoinChannel | None:
    async with atomic(session):
        channel = (
            await session.scalars(
                select(ForceJoinChannel)
                .where(ForceJoinChannel.id == channel_id)
                .with_for_update()
            )
        ).one_or_none()
        if channel is None:
            return None
        channel.is_active = not channel.is_active
        channel.updated_at = utcnow()
        await session.flush()
        return channel


async def delete(session: AsyncSession, channel_id: int) -> bool:
    async with atomic(session):
        result = await session.execute(
            sa_delete(ForceJoinChannel).where(
                ForceJoinChannel.id == channel_id
            )
        )
        return bool(result.rowcount)
