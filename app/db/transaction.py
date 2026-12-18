"""Helpers for safe write transactions on async SQLAlchemy sessions."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession


@asynccontextmanager
async def atomic(session: AsyncSession) -> AsyncIterator[None]:
    """Open an atomic write transaction, tolerating an earlier read query.

    SQLAlchemy 2 auto-begins a transaction on the first SELECT. Handlers often
    read first (e.g. list available ranges) and then call a repository that
    writes atomically. A plain ``async with session.begin()`` in that state
    raises ``InvalidRequestError: A transaction is already begun on this
    Session``.

    Any transaction active on entry is expected to be a read-only autobegin
    transaction, so it is committed first. Sessions created by
    ``AsyncSessionLocal`` use ``expire_on_commit=False``, keeping previously
    loaded ORM attributes usable without an implicit lazy load. A
    ``begin_nested()`` savepoint is deliberately not used: releasing it would
    leave the outer autobegin transaction open, and closing the handler's
    session would then roll back the write.
    """
    if session.in_transaction():
        await session.commit()
    async with session.begin():
        yield
