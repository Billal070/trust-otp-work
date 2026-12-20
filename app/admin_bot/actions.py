"""Shared admin actions used by the admin bot and user-bot fallback."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_bot.views import (
    build_processed_withdraw_card,
    build_withdraw_user_notification,
)
from app.db.models import User, WithdrawRequest
from app.db.repositories import withdraw_repo
from app.db.repositories.withdraw_repo import (
    OUTCOME_ALREADY_PROCESSED,
    OUTCOME_APPROVED,
    OUTCOME_NOT_FOUND,
    WithdrawOutcome,
)
from app.services.referrals import build_withdraw_commission_notification

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class WithdrawActionResult:
    outcome: str
    request: WithdrawRequest | None = None
    user: User | None = None
    refunded_amount_bdt: Decimal = Decimal("0.0000")
    already_status: str | None = None
    admin_text: str | None = None
    user_notified: bool = False
    user_notify_error: str | None = None
    referrer_notified: bool = False


async def notify_user_safe(
    bot: Bot, chat_id: int, text: str
) -> tuple[bool, str | None]:
    """Send an HTML message to a user, never raising for delivery errors."""
    try:
        await bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML")
        return True, None
    except TelegramForbiddenError:
        logger.warning(
            "Could not notify user %s: bot blocked or user never started it",
            chat_id,
        )
        return False, "blocked"
    except TelegramAPIError as exc:
        logger.warning("Could not notify user %s: %s", chat_id, exc)
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001 - notification must never abort action
        logger.exception("Unexpected error notifying user %s", chat_id)
        return False, str(exc)


async def apply_withdraw_decision(
    session: AsyncSession,
    *,
    request_id: int,
    approve: bool,
    notify_bot: Bot,
    admin_note: str | None = None,
    reject_reason: str | None = None,
) -> WithdrawActionResult:
    """Atomically approve/reject a pending request, then notify the user.

    Only a request that is still ``pending`` inside the locked transaction is
    processed. Rejection refunds the amount to the user's balance in the same
    transaction. The user is notified through ``notify_bot`` (normally the
    user bot instance).
    """
    outcome: WithdrawOutcome = await withdraw_repo.process_withdraw_request(
        session,
        request_id=request_id,
        approve=approve,
        admin_note=admin_note,
        reject_reason=reject_reason,
    )
    if outcome.outcome == OUTCOME_NOT_FOUND:
        return WithdrawActionResult(outcome=OUTCOME_NOT_FOUND)

    request = outcome.request
    if request is None:  # pragma: no cover - defensive
        return WithdrawActionResult(outcome=OUTCOME_NOT_FOUND)

    if outcome.outcome == OUTCOME_ALREADY_PROCESSED:
        already_approved = outcome.already_status == "approved"
        admin_text = build_processed_withdraw_card(
            request,
            approved=already_approved,
            refunded_amount=Decimal("0.0000") if already_approved else request.amount_bdt,
            processed_at=getattr(request, "processed_at", None),
        )
        return WithdrawActionResult(
            outcome=OUTCOME_ALREADY_PROCESSED,
            request=request,
            user=outcome.user,
            already_status=outcome.already_status,
            admin_text=admin_text,
        )

    approved = outcome.outcome == OUTCOME_APPROVED
    user = outcome.user
    admin_text = build_processed_withdraw_card(
        request,
        approved=approved,
        refunded_amount=outcome.refunded_amount_bdt,
        processed_at=getattr(request, "processed_at", None),
    )
    user_text = build_withdraw_user_notification(
        request,
        approved=approved,
        refunded_amount=outcome.refunded_amount_bdt,
        new_balance=getattr(user, "balance_bdt", None),
    )
    notified, error = await notify_user_safe(notify_bot, request.user_id, user_text)

    referrer_notified = False
    if outcome.commission_result is not None:
        commission = outcome.commission_result
        referrer_notified, _ = await notify_user_safe(
            notify_bot,
            commission.referrer.telegram_id,
            build_withdraw_commission_notification(commission),
        )

    return WithdrawActionResult(
        outcome=outcome.outcome,
        request=request,
        user=user,
        refunded_amount_bdt=outcome.refunded_amount_bdt,
        admin_text=admin_text,
        user_notified=notified,
        user_notify_error=error,
        referrer_notified=referrer_notified,
    )


def already_processed_alert(status: str | None) -> str:
    if status == "approved":
        return "✅ This request was already approved."
    if status == "rejected":
        return "❌ This request was already rejected."
    return "⚠️ This request was already processed."


def decision_result_alert(result: WithdrawActionResult, *, approve: bool) -> str:
    request_id = result.request.id if result.request is not None else "?"
    if approve:
        base = f"✅ Request #{request_id} approved."
    else:
        base = (
            f"❌ Request #{request_id} rejected & "
            f"{result.refunded_amount_bdt:.2f} BDT refunded."
        )
    if not result.user_notified:
        if result.user_notify_error == "blocked":
            base += " User could not be notified (bot blocked)."
        else:
            base += " User notification failed."
    return base
