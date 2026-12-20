"""Persistent per-method user wallet addresses."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import UserWallet, utcnow
from app.db.transaction import atomic


async def get_wallet(
    session: AsyncSession, user_id: int, method_name: str
) -> UserWallet | None:
    return (
        await session.scalars(
            select(UserWallet).where(
                UserWallet.user_id == user_id,
                UserWallet.method_name == method_name,
            )
        )
    ).one_or_none()


async def get_wallets(
    session: AsyncSession, user_id: int
) -> dict[str, str]:
    rows = (
        await session.scalars(
            select(UserWallet)
            .where(UserWallet.user_id == user_id)
            .order_by(UserWallet.method_name.asc())
        )
    ).all()
    return {row.method_name: row.wallet_address for row in rows}


async def upsert_wallet(
    session: AsyncSession,
    *,
    user_id: int,
    method_name: str,
    wallet_address: str,
) -> UserWallet:
    """Create or update one wallet atomically (never deletes other methods)."""
    async with atomic(session):
        wallet = (
            await session.scalars(
                select(UserWallet)
                .where(
                    UserWallet.user_id == user_id,
                    UserWallet.method_name == method_name,
                )
                .with_for_update()
            )
        ).one_or_none()
        if wallet is None:
            wallet = UserWallet(
                user_id=user_id,
                method_name=method_name,
                wallet_address=wallet_address,
            )
            session.add(wallet)
        else:
            wallet.wallet_address = wallet_address
            wallet.updated_at = utcnow()
        await session.flush()
        return wallet
