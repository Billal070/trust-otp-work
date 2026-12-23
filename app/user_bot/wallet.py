"""USER WALLET DASHBOARD (RichMessage table + HTML fallback)."""

from __future__ import annotations

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    Message,
    RichBlockTableCell,
    RichTextBold,
    RichTextCode,
    RichTextItalic,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, WithdrawRequest
from app.db.repositories import wallet_repo
from app.emojis import (
    PREMIUM_EMOJI_MAP,
    get_payment_method_custom_emoji_id,
    payment_method_icon_html,
)
from app.services.settings_service import BotSettings
from app.user_bot.keyboards.inline import wallet_dashboard_keyboard
from app.user_bot.rich_helpers import rich_custom_emoji, rich_emoji_label
from app.utils import esc, format_utc

FOOTER = "⚠️ Double-check your wallet! Wrong details = no refund."


def _cell(text, *, align: str = "left") -> RichBlockTableCell:
    return RichBlockTableCell(align=align, valign="middle", text=text)


def build_wallet_dashboard_rich(
    user: User, methods: list[tuple[str, str | None]]
) -> InputRichMessage:
    rows = [
        [
            _cell(rich_emoji_label("📌", "User ID")),
            _cell(RichTextCode(text=str(user.telegram_id)), align="right"),
        ],
        [
            _cell(rich_emoji_label("💸", "Available Balance")),
            _cell(RichTextBold(text=f"{user.balance_bdt:.2f}৳"), align="right"),
        ],
    ]
    if methods:
        for name, address in methods:
            brand_id = get_payment_method_custom_emoji_id(name)
            rows.append(
                [
                    _cell(rich_emoji_label(brand_id or "💵", name)),
                    _cell(
                        RichTextCode(text=address or "Not Set"),
                        align="right",
                    ),
                ]
            )
    else:
        rows.append(
            [
                _cell(rich_emoji_label("💵", "Payment methods")),
                _cell(RichTextCode(text="None enabled"), align="right"),
            ]
        )

    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                text=rich_emoji_label("👝", "USER WALLET DASHBOARD"), size=1
            ),
            InputRichBlockTable(cells=rows, is_bordered=True),
            InputRichBlockBlockQuotation(
                blocks=[
                    InputRichBlockParagraph(
                        text=[
                            rich_custom_emoji(
                                PREMIUM_EMOJI_MAP.get("⚠️"), "⚠️"
                            ),
                            " ",
                            RichTextItalic(text=FOOTER),
                        ]
                    )
                ]
            ),
        ]
    )


def build_wallet_dashboard_html(
    user: User, methods: list[tuple[str, str | None]]
) -> str:
    lines = [
        "👝 <b>USER WALLET DASHBOARD</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📌 <b>User ID:</b> <code>{user.telegram_id}</code>",
        f"💵 <b>Available Balance:</b> <b>{user.balance_bdt:.2f}৳</b>",
        "",
    ]
    if methods:
        for name, address in methods:
            lines.append(
                f"{payment_method_icon_html(name)} <b>{esc(name)}:</b> "
                f"<code>{esc(address) if address else 'Not Set'}</code>"
            )
    else:
        lines.append("<i>No payment methods enabled.</i>")
    lines.extend(["", f"<i>{FOOTER}</i>"])
    return "\n".join(lines)


async def send_wallet_dashboard(
    message: Message,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    wallets = await wallet_repo.get_wallets(session, user.telegram_id)
    methods = [
        (name, wallets.get(name))
        for name in settings.enabled_withdraw_methods
    ]
    rich = build_wallet_dashboard_rich(user, methods)
    try:
        await message.answer_rich(rich, reply_markup=wallet_dashboard_keyboard())
    except TelegramBadRequest:
        await message.answer(
            build_wallet_dashboard_html(user, methods),
            reply_markup=wallet_dashboard_keyboard(),
            parse_mode="HTML",
        )


_STATUS_BADGES = {
    "pending": "❗️ Pending",
    "approved": "✅ Approved",
    "rejected": "❌ Rejected",
}


async def edit_wallet_dashboard(
    call,
    session: AsyncSession,
    user: User,
    settings: BotSettings,
) -> None:
    """Edit the current inline message into the Wallet Dashboard."""
    if call.message is None:
        return
    wallets = await wallet_repo.get_wallets(session, user.telegram_id)
    methods = [
        (name, wallets.get(name))
        for name in settings.enabled_withdraw_methods
    ]
    rich = build_wallet_dashboard_rich(user, methods)
    fallback = build_wallet_dashboard_html(user, methods)
    try:
        await call.message.edit_text(
            rich_message=rich, reply_markup=wallet_dashboard_keyboard()
        )
        return
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
    try:
        await call.message.edit_text(
            text=fallback,
            parse_mode="HTML",
            reply_markup=wallet_dashboard_keyboard(),
        )
    except TelegramBadRequest:
        try:
            await call.message.answer(
                fallback,
                reply_markup=wallet_dashboard_keyboard(),
                parse_mode="HTML",
            )
        except Exception:  # noqa: BLE001 - final graceful fallback
            pass


def build_wallet_history_text(requests: list[WithdrawRequest]) -> str:
    lines = ["📊 <b>Withdraw History</b>", "━━━━━━━━━━━━━━━━━━━━", ""]
    if not requests:
        lines.append("<i>No withdrawal history yet.</i>")
        return "\n".join(lines)
    for request in requests:
        badge = _STATUS_BADGES.get(request.status, request.status.title())
        lines.extend(
            [
                f"{payment_method_icon_html(request.method)} "
                f"<b>{esc(request.method)}</b> · "
                f"<b>{request.amount_bdt:.2f}৳</b>",
                f"📝 <code>{esc(request.account_info)}</code>",
                f"📌 {badge} · 🕒 {esc(format_utc(request.created_at))}",
                "",
            ]
        )
    return "\n".join(lines).rstrip()

