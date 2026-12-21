"""Withdrawal requests and balance mutations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    User,
    UserWallet,
    WithdrawRequest,
    WithdrawStatus,
    utcnow,
)
from app.db.repositories import settings_repo
from app.db.transaction import atomic
from app.services.referrals import (
    WithdrawCommissionResult,
    credit_withdraw_commission,
)
from app.services.settings_service import (
    parse_bool_setting,
    parse_withdraw_methods,
)
from app.utils import quantize_money, to_decimal

ERR_USER_NOT_FOUND = "user_not_found"
ERR_BELOW_MINIMUM = "below_minimum"
ERR_INSUFFICIENT_BALANCE = "insufficient_balance"
ERR_INVALID_AMOUNT = "invalid_amount"
ERR_WITHDRAWS_PAUSED = "withdraws_paused"
ERR_METHOD_DISABLED = "method_disabled"
ERR_WALLET_NOT_SET = "wallet_not_set"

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
    commission_result: WithdrawCommissionResult | None = None


@dataclass(frozen=True, slots=True)
class WithdrawSummary:
    today_paid_count: int
    today_paid_bdt: Decimal
    pending_count: int
    pending_bdt: Decimal
    lifetime_paid_count: int
    lifetime_paid_bdt: Decimal


async def get_withdraw_summary(
    session: AsyncSession, *, now: datetime | None = None
) -> WithdrawSummary:
    """Today/pending/lifetime aggregates for the admin Withdraws Hub."""
    moment = now or utcnow()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    today_start = moment.astimezone(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    async def totals(*conditions) -> tuple[int, Decimal]:
        row = (
            await session.execute(
                select(
                    func.count(WithdrawRequest.id),
                    func.coalesce(func.sum(WithdrawRequest.amount_bdt), 0),
                ).where(*conditions)
            )
        ).one()
        return int(row[0] or 0), to_decimal(row[1])

    today_count, today_bdt = await totals(
        WithdrawRequest.status == WithdrawStatus.APPROVED,
        WithdrawRequest.processed_at >= today_start,
    )
    pending_count, pending_bdt = await totals(
        WithdrawRequest.status == WithdrawStatus.PENDING
    )
    lifetime_count, lifetime_bdt = await totals(
        WithdrawRequest.status == WithdrawStatus.APPROVED
    )
    return WithdrawSummary(
        today_paid_count=today_count,
        today_paid_bdt=today_bdt,
        pending_count=pending_count,
        pending_bdt=pending_bdt,
        lifetime_paid_count=lifetime_count,
        lifetime_paid_bdt=lifetime_bdt,
    )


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
        # Re-check pause / method availability inside the write transaction so
        # an admin change cannot race the submission.
        raw_settings = await settings_repo.get_all(session)
        if parse_bool_setting(raw_settings.get("withdraws_paused"), False):
            return None, ERR_WITHDRAWS_PAUSED
        methods = parse_withdraw_methods(raw_settings.get("withdraw_methods"))
        method_enabled = next(
            (
                enabled
                for name, enabled in methods.items()
                if name.casefold() == method.casefold()
            ),
            False,
        )
        if not method_enabled:
            return None, ERR_METHOD_DISABLED

        # Zero-trust payout destination: always the DB-bound wallet for this
        # user/method, never free-text FSM or caller input.
        wallet = await session.scalar(
            select(UserWallet).where(
                UserWallet.user_id == user_id,
                UserWallet.method_name == method,
            )
        )
        if wallet is None:
            return None, ERR_WALLET_NOT_SET
        account_info = wallet.wallet_address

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
    admin_note: str | None = None,
    reject_reason: str | None = None,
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
            request.admin_note = (admin_note or "").strip()[:255] or None
            request.reject_reason = None
        else:
            request.status = WithdrawStatus.REJECTED
            request.reject_reason = (reject_reason or "").strip()[:255] or None
            request.admin_note = None
            if user is not None:
                refund = quantize_money(request.amount_bdt)
                user.balance_bdt = quantize_money(user.balance_bdt + refund)
                refunded = refund
        request.processed_at = utcnow()
        commission_result = None
        if approve:
            # Same transaction as the approval: 5% lifetime referral
            # commission, guarded by the unique withdraw_request_id index.
            commission_result = await credit_withdraw_commission(
                session, withdraw=request, withdrawing_user=user
            )
        await session.flush()

        return WithdrawOutcome(
            outcome=OUTCOME_APPROVED if approve else OUTCOME_REJECTED,
            request=request,
            user=user,
            refunded_amount_bdt=refunded,
            commission_result=commission_result,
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


async def count_requests_by_status(
    session: AsyncSession, status: str
) -> int:
    return int(
        await session.scalar(
            select(func.count(WithdrawRequest.id)).where(
                WithdrawRequest.status == status
            )
        )
        or 0
    )


async def get_status_totals(
    session: AsyncSession, status: str
) -> tuple[int, Decimal]:
    row = (
        await session.execute(
            select(
                func.count(WithdrawRequest.id),
                func.coalesce(func.sum(WithdrawRequest.amount_bdt), 0),
            ).where(WithdrawRequest.status == status)
        )
    ).one()
    return int(row[0] or 0), to_decimal(row[1])


async def get_requests_by_status(
    session: AsyncSession,
    status: str,
    *,
    limit: int = 5,
    offset: int = 0,
) -> list[WithdrawRequest]:
    stmt = (
        select(WithdrawRequest)
        .where(WithdrawRequest.status == status)
        .order_by(WithdrawRequest.created_at.desc(), WithdrawRequest.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list((await session.scalars(stmt)).all())


async def get_user_withdraw_history(
    session: AsyncSession, user_id: int, limit: int = 10
) -> list[WithdrawRequest]:
    return await get_history(session, user_id, limit=limit)


async def get_user_history_page(
    session: AsyncSession, user_id: int, *, limit: int = 5, offset: int = 0
) -> list[WithdrawRequest]:
    stmt = (
        select(WithdrawRequest)
        .where(WithdrawRequest.user_id == user_id)
        .order_by(WithdrawRequest.created_at.desc(), WithdrawRequest.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list((await session.scalars(stmt)).all())


async def get_user_approved_totals(
    session: AsyncSession, user_id: int
) -> tuple[int, Decimal]:
    row = (
        await session.execute(
            select(
                func.count(WithdrawRequest.id),
                func.coalesce(func.sum(WithdrawRequest.amount_bdt), 0),
            ).where(
                WithdrawRequest.user_id == user_id,
                WithdrawRequest.status == WithdrawStatus.APPROVED,
            )
        )
    ).one()
    return int(row[0] or 0), to_decimal(row[1])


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
