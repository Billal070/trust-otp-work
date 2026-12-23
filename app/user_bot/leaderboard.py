"""Weekly Top-5 OTP leaderboard rendered as a Telegram Rich Message table."""

from __future__ import annotations

from aiogram import Bot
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
    RichTextCustomEmoji,
    RichTextItalic,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.repositories.user_repo import (
    WeeklyTopUser,
    format_leaderboard_name,
    get_daily_top_otp_users,
    get_weekly_top_otp_users,
)
from app.emojis import PREMIUM_EMOJI_MAP
from app.user_bot.keyboards.inline import leaderboard_keyboard
from app.user_bot.rich_helpers import (
    RichEditResult,
    edit_rich_or_html,
    rich_custom_emoji,
    rich_emoji_label,
)
from app.utils import esc

MEDALS = ("👑", "🥈", "🥉", "4️⃣", "5️⃣")
FOOTER_TEXT = "⚡ Top 5 users with the most OTPs this week."
FOOTER_DAILY_TEXT = "⚡ Top 5 users with the most OTPs today."


def _footer_text(period: str) -> str:
    return FOOTER_DAILY_TEXT if period == "daily" else FOOTER_TEXT
EMPTY_TEXT = "No OTPs recorded in the last 7 days yet."
EMPTY_DAILY_TEXT = "No OTPs recorded yet today."


def _empty_text(period: str) -> str:
    return EMPTY_DAILY_TEXT if period == "daily" else EMPTY_TEXT


def _medal(position: int, *, premium_emojis: bool):
    medal = MEDALS[position - 1]
    if premium_emojis and medal in PREMIUM_EMOJI_MAP:
        return RichTextCustomEmoji(
            custom_emoji_id=PREMIUM_EMOJI_MAP[medal],
            alternative_text=medal,
        )
    return medal


def _cell(
    text,
    *,
    align: str = "center",
    is_header: bool = False,
) -> RichBlockTableCell:
    return RichBlockTableCell(
        align=align,
        valign="middle",
        text=text,
        is_header=is_header or None,
    )


def _otp_label(count: int) -> str:
    return f"{count} OTP" if count == 1 else f"{count} OTPs"


def build_weekly_leaderboard_rich(
    entries: list[WeeklyTopUser] | tuple[WeeklyTopUser, ...],
    *,
    premium_emojis: bool = True,
    period: str = "weekly",
) -> InputRichMessage:
    """Build the exact 3-column weekly leaderboard rich message."""
    blocks = [
        InputRichBlockSectionHeading(
            text=rich_emoji_label("🏆", "LEADERBOARD"), size=1
        )
    ]
    if entries:
        header = [
            _cell(RichTextBold(text="#"), is_header=True),
            _cell(RichTextBold(text="Name"), is_header=True),
            _cell(RichTextBold(text="Total OTP"), is_header=True),
        ]
        rows = [header]
        for position, entry in enumerate(entries[:5], start=1):
            name = format_leaderboard_name(entry.full_name, entry.username)
            rows.append(
                [
                    _cell(_medal(position, premium_emojis=premium_emojis)),
                    _cell(RichTextBold(text=name), align="left"),
                    _cell(RichTextCode(text=_otp_label(entry.otp_count)), align="right"),
                ]
            )
        blocks.append(InputRichBlockTable(cells=rows, is_bordered=True))
    else:
        blocks.append(
            InputRichBlockParagraph(
                text=RichTextItalic(text=_empty_text(period))
            )
        )
    blocks.append(
        InputRichBlockBlockQuotation(
            blocks=[
                InputRichBlockParagraph(
                    text=[
                        rich_custom_emoji(
                            PREMIUM_EMOJI_MAP.get("⭐"), "⭐"
                        ),
                        " ",
                        RichTextItalic(text=_footer_text(period)),
                    ]
                )
            ]
        )
    )
    return InputRichMessage(blocks=blocks)


def build_weekly_leaderboard_html(
    entries: list[WeeklyTopUser] | tuple[WeeklyTopUser, ...],
    *,
    period: str = "weekly",
) -> str:
    """HTML fallback used when Telegram rejects the rich payload."""
    lines = ["🏆 <b>WEEKLY LEADERBOARD</b>", ""]
    if entries:
        for position, entry in enumerate(entries[:5], start=1):
            name = format_leaderboard_name(entry.full_name, entry.username)
            lines.append(
                f"{MEDALS[position - 1]} <b>{esc(name)}</b> — "
                f"<code>{_otp_label(entry.otp_count)}</code>"
            )
    else:
        lines.append(f"<i>{_empty_text(period)}</i>")
    lines.extend(["", f"<i>{_footer_text(period)}</i>"])
    return "\n".join(lines)


async def send_weekly_leaderboard(
    message: Message,
    session: AsyncSession,
    *,
    premium_emojis: bool | None = None,
    period: str = "weekly",
) -> InputRichMessage:
    """Send the rich leaderboard, falling back to HTML on Telegram errors."""
    if premium_emojis is None:
        premium_emojis = get_settings().premium_emojis_enabled
    entries = await _entries_for(session, period)
    rich = build_weekly_leaderboard_rich(
        entries, premium_emojis=premium_emojis, period=period
    )
    try:
        await message.answer_rich(
            rich, reply_markup=leaderboard_keyboard(period)
        )
    except TelegramBadRequest:
        await message.answer(
            build_weekly_leaderboard_html(entries, period=period),
            reply_markup=leaderboard_keyboard(period),
            parse_mode="HTML",
        )
    return rich


async def _entries_for(session: AsyncSession, period: str):
    if period == "daily":
        return await get_daily_top_otp_users(session, limit=5)
    return await get_weekly_top_otp_users(session, days=7, limit=5)


async def edit_weekly_leaderboard(
    bot: Bot,
    session: AsyncSession,
    *,
    chat_id: int,
    message_id: int,
    premium_emojis: bool | None = None,
    period: str = "weekly",
) -> RichEditResult:
    """Refresh the leaderboard in place (never sends or deletes a message)."""
    if premium_emojis is None:
        premium_emojis = get_settings().premium_emojis_enabled
    entries = await _entries_for(session, period)
    return await edit_rich_or_html(
        bot,
        chat_id=chat_id,
        message_id=message_id,
        rich_message=build_weekly_leaderboard_rich(
            entries, premium_emojis=premium_emojis, period=period
        ),
        fallback_html=build_weekly_leaderboard_html(entries, period=period),
        reply_markup=leaderboard_keyboard(period),
    )
