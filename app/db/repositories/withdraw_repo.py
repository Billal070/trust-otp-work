"""Withdrawal requests and balance mutations."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, WithdrawRequest, WithdrawStatus
from app.db.transaction import atomic
from app.utils import quantize_money

ERR_USER_NOT_FOUND = "user_not_found"
ERR_BELOW_MINIMUM = "below_minimum"
ERR_INSUFFICIENT_BALANCE = "insufficient_balance"
ERR_INVALID_AMOUNT = "invalid_amount"


async def create_withdraw_request(
    session: AsyncSession,
    *,
    user_id: int,
    method: str,
    account_info: str,
    amount_bdt: Decimal,
    min_withdraw_bdt: Decimal,
) -> tuple[WithdrawRequest | None, str | None]:
    """Validate and deduct balance atomically, then create a pending request.

    The user row is locked ``FOR UPDATE`` so concurrent withdrawal requests
    (or OTP credits) cannot overspend the balance.
    """
    async with atomic(session):
        user = (
            await session.scalars(
                select(User).where(User.telegram_id == user_id).with_for_update()
            )
        ).one_or_none()
        if user is None:
            return None, ERR_USER_NOT_FOUND

        amount = quantize_money(amount_bdt)
        minimum = quantize_money(min_withdraw_bdt)
        if amount <= 0:
            return None, ERR_INVALID_AMOUNT
        if amount < minimum:
            return None, ERR_BELOW_MINIMUM
        if amount > user.balance_bdt:
            return None, ERR_INSUFFICIENT_BALANCE

        user.balance_bdt = quantize_money(user.balance_bdt - amount)
        request = WithdrawRequest(
            user_id=user_id,
            method=method,
            account_info=account_info,
            amount_bdt=amount,
            status=WithdrawStatus.PENDING,
        )
        session.add(request)
        await session.flush()
        return request, None


async def get_history(
    session: AsyncSession, user_id: int, limit: int = 10
) -> list[WithdrawRequest]:
    stmt = (
        select(WithdrawRequest)
        .where(WithdrawRequest.user_id == user_id)
        .order_by(WithdrawRequest.created_at.desc(), WithdrawRequest.id.desc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())
