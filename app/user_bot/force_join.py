"""Premium Force Join gate card (RichMessage table + HTML fallback)."""

from __future__ import annotations

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    InlineKeyboardMarkup,
    Message,
    RichBlockTableCell,
    RichTextCode,
    RichTextItalic,
)

from app.emojis import PREMIUM_EMOJI_MAP
from app.services.force_join import ForceJoinStatus
from app.user_bot.constants import CB_FJ_VERIFY
from app.user_bot.rich_helpers import rich_custom_emoji, rich_emoji_label
from app.utils import esc

GATE_FOOTER = (
    "Join all channels/groups above, then tap Verify to unlock the bot."
)


def _cell(text, *, align: str = "left") -> RichBlockTableCell:
    return RichBlockTableCell(align=align, valign="middle", text=text)


def build_force_join_gate_rich(status: ForceJoinStatus) -> InputRichMessage:
    rows = []
    for channel, joined in status.results:
        right = (
            rich_emoji_label("✅", "Verified")
            if joined
            else [
                rich_custom_emoji(PREMIUM_EMOJI_MAP.get("❌"), "❌"),
                " ",
                RichTextCode(text="Not Joined"),
            ]
        )
        rows.append(
            [
                _cell(rich_emoji_label("✅" if joined else "🌐", channel.title)),
                _cell(right, align="right"),
            ]
        )
    return InputRichMessage(
        blocks=[
            InputRichBlockSectionHeading(
                text=rich_emoji_label("🔔", "JOIN REQUIRED"), size=1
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
                            RichTextItalic(text=GATE_FOOTER),
                        ]
                    )
                ]
            ),
        ]
    )


def build_force_join_gate_html(status: ForceJoinStatus) -> str:
    lines = ["🔔 <b>JOIN REQUIRED</b>", "━━━━━━━━━━━━━━━━━━━━", ""]
    for channel, joined in status.results:
        lines.append(
            f"{'✅' if joined else '🌐'} <b>{esc(channel.title)}</b> · "
            f"{'✅ Verified' if joined else '❌ Not Joined'}"
        )
    lines.extend(["", f"⚠️ <i>{GATE_FOOTER}</i>"])
    return "\n".join(lines)


def force_join_gate_keyboard(status: ForceJoinStatus) -> InlineKeyboardMarkup:
    from app.button_styles import styled_inline_btn

    rows = []
    for channel, joined in status.results:
        if joined:
            rows.append(
                [
                    styled_inline_btn(
                        f"✅ {channel.title} • Verified",
                        "success",
                        url=channel.invite_url,
                    )
                ]
            )
        else:
            rows.append(
                [
                    styled_inline_btn(
                        f"🌐 Join {channel.title}",
                        "primary",
                        url=channel.invite_url,
                    )
                ]
            )
    rows.append(
        [
            styled_inline_btn(
                "✔️ Verify Membership",
                "success",
                callback_data=CB_FJ_VERIFY,
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_force_join_gate(message: Message, status: ForceJoinStatus) -> None:
    try:
        await message.answer_rich(
            build_force_join_gate_rich(status),
            reply_markup=force_join_gate_keyboard(status),
        )
    except TelegramBadRequest:
        await message.answer(
            build_force_join_gate_html(status),
            reply_markup=force_join_gate_keyboard(status),
            parse_mode="HTML",
        )
