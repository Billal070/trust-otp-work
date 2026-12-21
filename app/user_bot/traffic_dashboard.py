"""Live Traffic: last-10-minute RichMessage table with share percentages."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
    RichTextItalic,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories import otp_repo
from app.db.repositories.otp_repo import RangeTraffic
from app.emojis import PREMIUM_EMOJI_MAP, get_service_custom_emoji_id
from app.services.settings_service import BotSettings
from app.user_bot.keyboards.inline import traffic_keyboard
from app.user_bot.rich_helpers import (
    RichEditResult,
    edit_rich_or_html,
    rich_custom_emoji,
    rich_emoji_label,
)
from app.utils import esc, split_leading_flag

try:
    BD_TZ = ZoneInfo("Asia/Dhaka")
except ZoneInfoNotFoundError:  # pragma: no cover - Windows without tzdata
    BD_TZ = timezone(timedelta(hours=6))


def bd_time(now: datetime | None = None) -> datetime:
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(BD_TZ)


def format_bd_time(now: datetime | None = None) -> str:
    return bd_time(now).strftime("%I:%M %p").lstrip("0")


def format_share(count: int, total: int) -> str:
    if total <= 0:
        return "0%"
    pct = (count / total) * 100
    if pct < 0.1:
        return "<0.1%"
    if pct < 1:
        return f"{pct:.1f}%"
    return f"{pct:.0f}%"


def _cell(text, *, align: str = "left", header: bool = False) -> RichBlockTableCell:
    return RichBlockTableCell(
        align=align,
        valign="middle",
        text=text,
        is_header=True if header else None,
    )


def _platform(settings: BotSettings, range_name: str) -> str:
    return settings.range_service_map.get(range_name) or "Unassigned"


def _flag_node(settings: BotSettings, range_name: str):
    display = settings.range_label(range_name)
    flag, _ = split_leading_flag(display)
    flag = flag or "🚩"
    return rich_custom_emoji(PREMIUM_EMOJI_MAP.get(flag), flag)


def _platform_node(platform: str):
    brand_id = get_service_custom_emoji_id(platform)
    if brand_id:
        from aiogram.types import RichTextCustomEmoji

        return [
            RichTextCustomEmoji(
                custom_emoji_id=brand_id, alternative_text="🔹"
            ),
            " ",
            platform,
        ]
    return platform


def _total(rows: list[RangeTraffic]) -> int:
    return sum(row.otp_count for row in rows)


def build_live_traffic_rich(
    rows: list[RangeTraffic],
    settings: BotSettings,
    *,
    now: datetime | None = None,
) -> InputRichMessage:
    total = _total(rows)
    blocks: list = [
        InputRichBlockSectionHeading(
            text=rich_emoji_label("🔥", "LIVE TRAFFIC (Last 10m)"), size=1
        )
    ]
    if rows:
        header = [
            _cell(RichTextBold(text="Range"), header=True),
            _cell(RichTextBold(text="Platform"), header=True),
            _cell(RichTextBold(text="Traffic"), align="right", header=True),
        ]
        table_rows = [header]
        for row in rows:
            platform = _platform(settings, row.range_name)
            table_rows.append(
                [
                    _cell(
                        [
                            _flag_node(settings, row.range_name),
                            " ",
                            RichTextBold(text=row.range_name),
                        ]
                    ),
                    _cell(_platform_node(platform)),
                    _cell(
                        RichTextCode(
                            text=(
                                f"{row.otp_count} "
                                f"({format_share(row.otp_count, total)})"
                            )
                        ),
                        align="right",
                    ),
                ]
            )
        blocks.append(InputRichBlockTable(cells=table_rows, is_bordered=True))
    else:
        blocks.append(
            InputRichBlockParagraph(
                text=RichTextItalic(
                    text="No OTPs in the last 10 minutes yet."
                )
            )
        )

    blocks.append(
        InputRichBlockBlockQuotation(
            blocks=[
                InputRichBlockParagraph(
                    text=[
                        rich_custom_emoji(
                            PREMIUM_EMOJI_MAP.get("📊"), "📊"
                        ),
                        " ",
                        RichTextItalic(
                            text=(
                                f"Total: {total} OTPs • Updated: "
                                f"{format_bd_time(now)} (BD)"
                            )
                        ),
                    ]
                )
            ]
        )
    )
    return InputRichMessage(blocks=blocks)


def build_live_traffic_html(
    rows: list[RangeTraffic],
    settings: BotSettings,
    *,
    now: datetime | None = None,
) -> str:
    total = _total(rows)
    lines = [
        "🔥 <b>LIVE TRAFFIC (Last 10m)</b>",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    if rows:
        for row in rows:
            platform = _platform(settings, row.range_name)
            lines.append(
                f"• <b>{esc(row.range_name)}</b> · {esc(platform)} · "
                f"<code>{row.otp_count} "
                f"({format_share(row.otp_count, total)})</code>"
            )
    else:
        lines.append("<i>No OTPs in the last 10 minutes yet.</i>")
    lines.extend(
        [
            "",
            f"<i>📊 Total: {total} OTPs • Updated: "
            f"{format_bd_time(now)} (BD)</i>",
        ]
    )
    return "\n".join(lines)


async def send_live_traffic(
    message: Message,
    session: AsyncSession,
    settings: BotSettings,
    *,
    now: datetime | None = None,
) -> None:
    moment = now or datetime.now(timezone.utc)
    rows = await otp_repo.get_range_traffic(
        session, since=moment - timedelta(minutes=10)
    )
    rich = build_live_traffic_rich(rows, settings, now=moment)
    try:
        await message.answer_rich(rich, reply_markup=traffic_keyboard())
    except TelegramBadRequest:
        await message.answer(
            build_live_traffic_html(rows, settings, now=moment),
            reply_markup=traffic_keyboard(),
            parse_mode="HTML",
        )


async def edit_live_traffic(
    bot: Bot,
    session: AsyncSession,
    settings: BotSettings,
    *,
    chat_id: int,
    message_id: int,
    now: datetime | None = None,
) -> RichEditResult:
    """Refresh Live Traffic in place (never sends or deletes a message)."""
    moment = now or datetime.now(timezone.utc)
    rows = await otp_repo.get_range_traffic(
        session, since=moment - timedelta(minutes=10)
    )
    return await edit_rich_or_html(
        bot,
        chat_id=chat_id,
        message_id=message_id,
        rich_message=build_live_traffic_rich(rows, settings, now=moment),
        fallback_html=build_live_traffic_html(rows, settings, now=moment),
        reply_markup=traffic_keyboard(),
    )
