"""Withdrawal requests and balance mutations."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, WithdrawRequest, WithdrawStatus, utcnow
from app.db.transaction import atomic
from app.utils import quantize_money, to_decimal

ERR_USER_NOT_FOUND = "user_not_found"
ERR_BELOW_MINIMUM = "below_minimum"
ERR_INSUFFICIENT_BALANCE = "insufficient_balance"
ERR_INVALID_AMOUNT = "invalid_amount"

OUTCOME_APPROVED = "approved"
OUTCOME_REJECTED = "rejected"
OUTCOME_NOT_FOUND = "not_found"
OUTCOME_ALREADY_PROCESSED = "already_processed"


@dataclass(frozen=True, slots=True)
class WithdrawOutcome:
    """Result of an admin approve/reject attempt."""

    outcome: str
    request: WithdrawRequest | None = None
    user: User | None = None
    refunded_amount_bdt: Decimal = Decimal("0.0000")
    already_status: str | None = None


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


async def process_withdraw_request(
    session: AsyncSession,
    *,
    request_id: int,
    approve: bool,
) -> WithdrawOutcome:
    """Approve or reject a pending request exactly once.

    The request row is locked ``FOR UPDATE`` and its status is checked inside
    the transaction, so double clicks or concurrent admins can never process
    (or refund) the same request twice. Rejecting also refunds ``amount_bdt``
    to the user's balance atomically.
    """
    async with atomic(session):
        request = (
            await session.scalars(
                select(WithdrawRequest)
                .where(WithdrawRequest.id == request_id)
                .with_for_update()
            )
        ).one_or_none()
        if request is None:
            return WithdrawOutcome(outcome=OUTCOME_NOT_FOUND)

        if request.status != WithdrawStatus.PENDING:
            return WithdrawOutcome(
                outcome=OUTCOME_ALREADY_PROCESSED,
                request=request,
                already_status=request.status,
            )

        user = (
            await session.scalars(
                select(User)
                .where(User.telegram_id == request.user_id)
                .with_for_update()
            )
        ).one_or_none()

        refunded = Decimal("0.0000")
        if approve:
            request.status = WithdrawStatus.APPROVED
        else:
            request.status = WithdrawStatus.REJECTED
            if user is not None:
                refund = quantize_money(request.amount_bdt)
                user.balance_bdt = quantize_money(user.balance_bdt + refund)
                refunded = refund
        request.processed_at = utcnow()
        await session.flush()

        return WithdrawOutcome(
            outcome=OUTCOME_APPROVED if approve else OUTCOME_REJECTED,
            request=request,
            user=user,
            refunded_amount_bdt=refunded,
        )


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


async def get_pending_requests(
    session: AsyncSession, limit: int = 25
) -> list[WithdrawRequest]:
    stmt = (
        select(WithdrawRequest)
        .where(WithdrawRequest.status == WithdrawStatus.PENDING)
        .order_by(WithdrawRequest.created_at.asc(), WithdrawRequest.id.asc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def get_pending_totals(session: AsyncSession) -> tuple[int, Decimal]:
    row = (
        await session.execute(
            select(
                func.count(WithdrawRequest.id).label("count"),
                func.coalesce(func.sum(WithdrawRequest.amount_bdt), 0).label("total"),
            ).where(WithdrawRequest.status == WithdrawStatus.PENDING)
        )
    ).one()
    return int(row.count or 0), to_decimal(row.total)
