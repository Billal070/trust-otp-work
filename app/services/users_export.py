"""Chunked, low-RAM users .txt export."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bd_time import to_bd_time
from app.db.models import OTPLog, User, UserWallet, WithdrawRequest

BATCH_SIZE = 500
MAX_EXPORT_BYTES = 45 * 1024 * 1024


def _clean(value: object) -> str:
    return (
        str(value or "")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("\t", " ")
        .replace("|", "/")
        .strip()
    )


def _bd_stamp(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return to_bd_time(value).strftime("%Y-%m-%d %H:%M")


async def write_users_export(
    session: AsyncSession, path: Path
) -> tuple[int, bool]:
    """Stream users to ``path`` using keyset batches. Returns (count, truncated)."""
    total = int(await session.scalar(select(func.count(User.telegram_id))) or 0)
    generated = to_bd_time(datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M")
    written = 0
    truncated = False
    last_id = 0

    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(
            f"# trust-otp-work | Users Export | Generated: {generated} BD "
            f"| Total: {total}\n"
        )
        handle.write(
            "user_id | full_name | username | status | balance_bdt | "
            "total_earned | total_withdrawn | pending_bdt | total_otps | "
            "referrals | wallets | joined_bd | last_active_bd\n"
        )

        while True:
            users = (
                await session.scalars(
                    select(User)
                    .where(User.telegram_id > last_id)
                    .order_by(User.telegram_id.asc())
                    .limit(BATCH_SIZE)
                )
            ).all()
            if not users:
                break
            ids = [user.telegram_id for user in users]
            last_id = ids[-1]

            otp_rows = (
                await session.execute(
                    select(
                        OTPLog.user_id,
                        func.count(OTPLog.id),
                        func.coalesce(func.sum(OTPLog.reward_bdt), 0),
                        func.max(OTPLog.api_time),
                    )
                    .where(OTPLog.user_id.in_(ids))
                    .group_by(OTPLog.user_id)
                )
            ).all()
            otp_map = {
                int(row[0]): (int(row[1]), Decimal(str(row[2])), row[3])
                for row in otp_rows
            }

            withdraw_rows = (
                await session.execute(
                    select(
                        WithdrawRequest.user_id,
                        WithdrawRequest.status,
                        func.coalesce(func.sum(WithdrawRequest.amount_bdt), 0),
                    )
                    .where(WithdrawRequest.user_id.in_(ids))
                    .group_by(WithdrawRequest.user_id, WithdrawRequest.status)
                )
            ).all()
            withdrawn: dict[int, Decimal] = {}
            pending: dict[int, Decimal] = {}
            for user_id, status, amount in withdraw_rows:
                if status == "approved":
                    withdrawn[int(user_id)] = Decimal(str(amount))
                elif status == "pending":
                    pending[int(user_id)] = Decimal(str(amount))

            referral_rows = (
                await session.execute(
                    select(User.referred_by_id, func.count(User.telegram_id))
                    .where(User.referred_by_id.in_(ids))
                    .group_by(User.referred_by_id)
                )
            ).all()
            referral_map = {int(row[0]): int(row[1]) for row in referral_rows}

            wallet_rows = (
                await session.execute(
                    select(UserWallet.user_id, UserWallet.method_name, UserWallet.wallet_address)
                    .where(UserWallet.user_id.in_(ids))
                    .order_by(UserWallet.user_id, UserWallet.method_name)
                )
            ).all()
            wallets: dict[int, list[str]] = {}
            for user_id, method, address in wallet_rows:
                wallets.setdefault(int(user_id), []).append(
                    f"{_clean(method)}:{_clean(address)}"
                )

            for user in users:
                otp_count, earned, last_otp = otp_map.get(
                    user.telegram_id, (0, Decimal("0"), None)
                )
                wallet_text = ", ".join(wallets.get(user.telegram_id, [])) or "—"
                handle.write(
                    " | ".join(
                        [
                            str(user.telegram_id),
                            _clean(user.full_name),
                            _clean(user.username),
                            "Banned" if user.is_banned else "Active",
                            f"{user.balance_bdt:.2f}",
                            f"{earned:.2f}",
                            f"{withdrawn.get(user.telegram_id, Decimal('0')):.2f}",
                            f"{pending.get(user.telegram_id, Decimal('0')):.2f}",
                            str(otp_count),
                            str(referral_map.get(user.telegram_id, 0)),
                            wallet_text,
                            _bd_stamp(user.created_at),
                            _bd_stamp(last_otp),
                        ]
                    )
                    + "\n"
                )
                written += 1
            if handle.tell() >= MAX_EXPORT_BYTES:
                truncated = True
                handle.write("… export truncated at upload-size guard\n")
                break
    return written, truncated
