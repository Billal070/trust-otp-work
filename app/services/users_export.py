"""Chunked, low-RAM users .xlsx export (openpyxl write-only)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bd_time import to_bd_time
from app.db.models import (
    Number,
    OTPLog,
    Panel,
    User,
    UserWallet,
    WithdrawRequest,
)

BATCH_SIZE = 500
MAX_EXPORT_BYTES = 45 * 1024 * 1024
HEADERS = [
    "User ID",
    "Full Name",
    "Username",
    "Status",
    "Balance (BDT)",
    "Total Earned",
    "Total Withdrawn",
    "Pending (BDT)",
    "Total OTPs",
    "Referrals",
    "Wallets",
    "Joined (BD)",
    "Last Active (BD)",
    "Panel",
]


def _clean(value: object) -> str:
    return (
        str(value or "")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("\t", " ")
        .replace("|", "/")
        .strip()
    )


def _safe_text(value: object) -> str:
    text = _clean(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        text = "'" + text
    return text


def _bd_stamp(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return to_bd_time(value).strftime("%Y-%m-%d %H:%M")


def _text_cell(ws, value: object) -> WriteOnlyCell:
    cell = WriteOnlyCell(ws, value=_safe_text(value))
    cell.number_format = "@"
    return cell


def _money_cell(ws, value: object) -> WriteOnlyCell:
    amount = Decimal(str(value or 0)).quantize(Decimal("0.01"))
    cell = WriteOnlyCell(ws, value=float(amount))
    cell.number_format = "0.00"
    return cell


def _header_cell(ws, value: str) -> WriteOnlyCell:
    cell = WriteOnlyCell(ws, value=value)
    cell.font = Font(bold=True, color="FFFFFF")
    cell.fill = PatternFill("solid", fgColor="1F4E78")
    return cell


async def write_users_export(
    session: AsyncSession, path: Path
) -> tuple[int, bool]:
    """Stream users into an .xlsx workbook. Returns (count, truncated)."""
    written = 0
    truncated = False
    last_id = 0
    approx_bytes = 0

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Users")
    # write_only mode: sheet metadata MUST be set before the first append.
    sheet.freeze_panes = "A2"
    widths = [14, 26, 18, 10, 14, 14, 16, 14, 11, 11, 38, 18, 18, 20]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.append([_header_cell(sheet, header) for header in HEADERS])
    row_count = 1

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
                select(
                    UserWallet.user_id,
                    UserWallet.method_name,
                    UserWallet.wallet_address,
                )
                .where(UserWallet.user_id.in_(ids))
                .order_by(UserWallet.user_id, UserWallet.method_name)
            )
        ).all()
        wallets: dict[int, list[str]] = {}
        for user_id, method, address in wallet_rows:
            wallets.setdefault(int(user_id), []).append(
                f"{_clean(method)}:{_clean(address)}"
            )

        panel_rows = (
            await session.execute(
                select(Number.locked_by_user_id, Panel.name)
                .outerjoin(Panel, Panel.id == Number.panel_id)
                .where(
                    Number.locked_by_user_id.in_(ids),
                    Number.status == "locked",
                )
                .distinct()
            )
        ).all()
        panel_map: dict[int, set[str]] = {}
        for user_id, panel_name in panel_rows:
            panel_map.setdefault(int(user_id), set()).add(
                panel_name or "Manual/Legacy"
            )

        for user in users:
            otp_count, earned, last_otp = otp_map.get(
                user.telegram_id, (0, Decimal("0"), None)
            )
            wallet_text = ", ".join(wallets.get(user.telegram_id, [])) or "—"
            row = [
                _text_cell(sheet, user.telegram_id),
                _text_cell(sheet, user.full_name),
                _text_cell(sheet, user.username),
                "Banned" if user.is_banned else "Active",
                _money_cell(sheet, user.balance_bdt),
                _money_cell(sheet, earned),
                _money_cell(sheet, withdrawn.get(user.telegram_id, 0)),
                _money_cell(sheet, pending.get(user.telegram_id, 0)),
                int(otp_count),
                int(referral_map.get(user.telegram_id, 0)),
                _text_cell(sheet, wallet_text),
                _bd_stamp(user.created_at),
                _bd_stamp(last_otp),
                _text_cell(
                    sheet,
                    ", ".join(sorted(panel_map.get(user.telegram_id, {"—"}))),
                ),
            ]
            sheet.append(row)
            row_count += 1
            written += 1
            approx_bytes += sum(len(str(value)) for value in row) + 32

        if approx_bytes >= MAX_EXPORT_BYTES:
            truncated = True
            break

    sheet.auto_filter.ref = f"A1:N{row_count}"
    import asyncio

    await asyncio.to_thread(workbook.save, path)
    return written, truncated
