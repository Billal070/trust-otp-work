"""RichMessage rendering for the OTP Bonus Center."""

from __future__ import annotations

from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichBlockTableCell,
    RichTextCode,
    RichTextItalic,
)

from app.emojis import premium_emoji_html
from app.premium_emoji_data import BONUS_EMOJI_IDS
from app.services.bonus import BonusStatus
from app.user_bot.rich_helpers import rich_custom_emoji, rich_emoji_label

RESET_TEXT = (
    "Daily resets 12:00 AM • Weekly resets Mon 12:00 AM (BD)"
)
PAUSED_TEXT = "Bonuses are currently paused."


def _cell(text, *, align: str = "left", header: bool = False) -> RichBlockTableCell:
    return RichBlockTableCell(
        align=align,
        valign="middle",
        text=text,
        is_header=True if header else None,
    )


def _row(state) -> list[RichBlockTableCell]:
    title = "Daily" if state.bonus_type == "daily" else "Weekly"
    emoji_key = "daily" if state.bonus_type == "daily" else "weekly"
    return [
        _cell(rich_emoji_label(BONUS_EMOJI_IDS[emoji_key], title)),
        _cell(
            RichTextCode(
                text=(
                    f"{state.otp_count}/{state.target} "
                    f"({state.progress_pct}%)"
                )
            ),
            align="center",
        ),
        _cell(
            rich_emoji_label(
                BONUS_EMOJI_IDS["reward"], f"৳{state.reward_bdt:.2f}"
            ),
            align="right",
        ),
    ]


def build_bonus_rich(status: BonusStatus) -> InputRichMessage:
    blocks: list = [
        InputRichBlockSectionHeading(
            text=rich_emoji_label(
                BONUS_EMOJI_IDS["header"], "OTP BONUS CENTER"
            ),
            size=1,
        )
    ]
    if status.any_enabled:
        rows = [
            [
                _cell(_heading("Tier"), header=True),
                _cell(_heading("Progress"), align="center", header=True),
                _cell(_heading("Reward"), align="right", header=True),
            ]
        ]
        if status.daily.enabled:
            rows.append(_row(status.daily))
        if status.weekly.enabled:
            rows.append(_row(status.weekly))
        blocks.append(InputRichBlockTable(cells=rows, is_bordered=True))
    else:
        blocks.append(
            InputRichBlockParagraph(text=RichTextItalic(text=PAUSED_TEXT))
        )
    blocks.append(
        InputRichBlockBlockQuotation(
            blocks=[
                InputRichBlockParagraph(
                    text=[
                        rich_custom_emoji(
                            BONUS_EMOJI_IDS["calendar"], "📅"
                        ),
                        " ",
                        RichTextItalic(text=RESET_TEXT),
                    ]
                )
            ]
        )
    )
    return InputRichMessage(blocks=blocks)


def _heading(label: str):
    from aiogram.types import RichTextBold

    return RichTextBold(text=label)


def _tg(key: str, fallback: str) -> str:
    return premium_emoji_html(BONUS_EMOJI_IDS[key], fallback)


def build_bonus_html(status: BonusStatus) -> str:
    lines = [
        f"{_tg('header', '🎁')} <b>OTP BONUS CENTER</b>",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    if status.any_enabled:
        if status.daily.enabled:
            daily = status.daily
            lines.append(
                f"{_tg('daily', '⭐')} <b>Daily</b> · "
                f"<code>{daily.otp_count}/{daily.target} "
                f"({daily.progress_pct}%)</code> · "
                f"{_tg('reward', '🏆')} <b>৳{daily.reward_bdt:.2f}</b>"
            )
        if status.weekly.enabled:
            weekly = status.weekly
            lines.append(
                f"{_tg('weekly', '👑')} <b>Weekly</b> · "
                f"<code>{weekly.otp_count}/{weekly.target} "
                f"({weekly.progress_pct}%)</code> · "
                f"{_tg('reward', '🏆')} <b>৳{weekly.reward_bdt:.2f}</b>"
            )
    else:
        lines.append(f"<i>{PAUSED_TEXT}</i>")
    lines.extend(["", f"{_tg('calendar', '📅')} <i>{RESET_TEXT}</i>"])
    return "\n".join(lines)
