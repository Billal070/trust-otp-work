"""Weekly Top-5 OTP leaderboard: DB window/ranking, names and Rich Message."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendRichMessage
from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichTextBold,
    RichTextCode,
    RichTextCustomEmoji,
)

from app.db.models import OTPLog, User
from app.db.repositories.user_repo import (
    WeeklyTopUser,
    format_leaderboard_name,
    get_daily_top_otp_users,
    get_weekly_top_otp_users,
)
from app.emojis import PREMIUM_EMOJI_MAP
from app.user_bot.leaderboard import (
    EMPTY_TEXT,
    build_weekly_leaderboard_html,
    build_weekly_leaderboard_rich,
    send_weekly_leaderboard,
)
from tests.admin_helpers import seed_rows, sqlite_factory

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _user(telegram_id: int, name: str, username: str | None = None) -> User:
    return User(
        telegram_id=telegram_id,
        full_name=name,
        username=username,
        balance_bdt=Decimal("0.00"),
    )


def _otp(
    user_id: int, index: int, *, when: datetime, msisdn: str = "213600000000"
) -> OTPLog:
    return OTPLog(
        msisdn=f"{msisdn}{user_id}{index:03d}",
        cli="Facebook",
        content=f"code {index}",
        otp_code=str(100000 + index),
        range_name="Algeria",
        api_time=when,
        api_status="cleared",
        user_id=user_id,
        reward_bdt=Decimal("2.0000"),
        credited_at=when,
    )


@pytest.mark.asyncio
async def test_weekly_query_uses_rolling_window_and_strict_top5() -> None:
    counts = {101: 10, 102: 8, 103: 6, 104: 4, 105: 2, 106: 1, 107: 1}
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            *(_user(uid, f"User {uid}") for uid in counts),
            *(
                _otp(uid, index, when=NOW - timedelta(days=1))
                for uid, count in counts.items()
                for index in range(count)
            ),
        )
        # Older than the rolling 7-day window: must be excluded.
        await seed_rows(
            factory,
            *(
                _otp(101, 100 + index, when=NOW - timedelta(days=8))
                for index in range(5)
            ),
        )

        async with factory() as session:
            top = await get_weekly_top_otp_users(session, days=7, limit=5, now=NOW)

        assert [entry.user_id for entry in top] == [101, 102, 103, 104, 105]
        assert [entry.otp_count for entry in top] == [10, 8, 6, 4, 2]


@pytest.mark.asyncio
async def test_daily_and_weekly_period_queries() -> None:
    now = datetime.now(timezone.utc)
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(101, "Today User"),
            _user(102, "Old User"),
            _otp(101, 1, when=now),
            _otp(102, 2, when=now - timedelta(days=3)),
        )
        async with factory() as session:
            daily = await get_daily_top_otp_users(session, limit=5, now=now)
            weekly = await get_weekly_top_otp_users(session, days=7, limit=5)
    assert [(entry.user_id, entry.otp_count) for entry in daily] == [(101, 1)]
    assert {(entry.user_id, entry.otp_count) for entry in weekly} == {
        (101, 1),
        (102, 1),
    }

    async with sqlite_factory() as factory:
        async with factory() as session:
            empty = await get_daily_top_otp_users(session, limit=5, now=now)
            assert empty == []
            rich = build_weekly_leaderboard_rich(
                empty, premium_emojis=True, period="daily"
            )
            html = build_weekly_leaderboard_html(empty, period="daily")
            weekly_html = build_weekly_leaderboard_html(
                weekly, period="weekly"
            )
    assert EMPTY_TEXT not in html
    assert "No OTPs recorded yet today." in html
    assert "today." in html
    assert "this week." in weekly_html
    assert rich is not None


def test_daily_and_weekly_keyboard_states_are_colored() -> None:
    from app.user_bot.keyboards.inline import leaderboard_keyboard

    for period in ("daily", "weekly"):
        markup = leaderboard_keyboard(period)
        buttons = [button for row in markup.inline_keyboard for button in row]
        assert all(
            button.style in {"primary", "success", "danger"}
            for button in buttons
        )
        daily = next(button for button in buttons if button.text == "Daily")
        weekly = next(button for button in buttons if button.text == "Weekly")
        assert daily.style == ("success" if period == "daily" else "primary")
        assert weekly.style == ("success" if period == "weekly" else "primary")


@pytest.mark.parametrize(
    ("full_name", "username", "expected"),
    [
        ("Mushfik Rahman", None, "Mushfik"),
        ("AB.ARAF", None, "AB.ARAF"),
        ("Md Rahim", None, "Md"),
        ("", "alice", "alice"),
        (None, "@bob", "bob"),
        ("   ", None, "User"),
        ("  Mushfik   Rahman  ", "x", "Mushfik"),
    ],
)
def test_first_word_leaderboard_name(
    full_name: str | None, username: str | None, expected: str
) -> None:
    assert format_leaderboard_name(full_name, username) == expected


def _rich_text(node) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, (list, tuple)):
        return "".join(_rich_text(item) for item in node)
    child = getattr(node, "text", None)
    return _rich_text(child) if child is not None else ""


def _entries() -> list[WeeklyTopUser]:
    return [
        WeeklyTopUser(1, "Mushfik Rahman", "mushfik", 12),
        WeeklyTopUser(2, "Alice", None, 9),
        WeeklyTopUser(3, "Bob Khan", "bob", 7),
        WeeklyTopUser(4, "Carol", None, 5),
        WeeklyTopUser(5, "Dave", None, 1),
    ]


def test_rich_leaderboard_has_three_columns_header_and_footer() -> None:
    rich = build_weekly_leaderboard_rich(_entries(), premium_emojis=True)
    assert isinstance(rich, InputRichMessage)

    heading, table, footer = rich.blocks
    assert isinstance(heading, InputRichBlockSectionHeading)
    assert not isinstance(heading.text, str)
    assert "LEADERBOARD" in _rich_text(heading.text)

    assert isinstance(table, InputRichBlockTable)
    assert table.is_bordered is True
    assert len(table.cells) == 6  # header + Top 5
    assert all(len(row) == 3 for row in table.cells)

    header = table.cells[0]
    assert all(cell.is_header is True for cell in header)
    assert [cell.align for cell in header] == ["center", "center", "center"]
    assert [cell.text.text for cell in header] == ["#", "Name", "Total OTP"]

    first = table.cells[1]
    assert isinstance(first[0].text, RichTextCustomEmoji)
    assert first[0].text.custom_emoji_id == PREMIUM_EMOJI_MAP["👑"]
    assert first[0].text.alternative_text == "👑"
    assert isinstance(first[1].text, RichTextBold)
    assert first[1].text.text == "Mushfik"
    assert first[1].align == "left"
    assert isinstance(first[2].text, RichTextCode)
    assert first[2].text.text == "12 OTPs"
    assert first[2].align == "right"

    assert isinstance(table.cells[3][0].text, RichTextCustomEmoji)
    assert table.cells[3][0].text.custom_emoji_id == PREMIUM_EMOJI_MAP["🥉"]
    assert table.cells[4][0].text == "4️⃣"
    assert table.cells[5][0].text == "5️⃣"
    # Singular OTP label.
    assert isinstance(table.cells[5][2].text, RichTextCode)
    assert table.cells[5][2].text.text == "1 OTP"

    assert isinstance(footer, InputRichBlockBlockQuotation)
    quote = footer.blocks[0]
    assert isinstance(quote, InputRichBlockParagraph)
    assert "Top 5 users" in _rich_text(quote.text)


def test_rich_leaderboard_empty_state_has_no_table() -> None:
    rich = build_weekly_leaderboard_rich([], premium_emojis=True)
    assert isinstance(rich, InputRichMessage)
    assert isinstance(rich.blocks[0], InputRichBlockSectionHeading)
    paragraph = rich.blocks[1]
    assert isinstance(paragraph, InputRichBlockParagraph)
    assert paragraph.text.text == EMPTY_TEXT
    assert not any(isinstance(block, InputRichBlockTable) for block in rich.blocks)
    assert "No OTPs recorded" in build_weekly_leaderboard_html([])


class _FakeMessage:
    def __init__(self, *, fail_rich: bool) -> None:
        self.fail_rich = fail_rich
        self.rich_sent: list = []
        self.html_sent: list[dict] = []

    async def answer_rich(self, rich_message, **kwargs):
        if self.fail_rich:
            raise TelegramBadRequest(
                method=SendRichMessage(chat_id=1, rich_message=rich_message),
                message="Bad Request: can't parse rich message",
            )
        self.rich_sent.append((rich_message, kwargs))
        return None

    async def answer(self, text: str, **kwargs):
        self.html_sent.append({"text": text, **kwargs})
        return None


@pytest.mark.asyncio
async def test_refresh_edits_leaderboard_in_place(monkeypatch) -> None:
    from app.user_bot.handlers import leaderboard as leaderboard_handler
    from app.user_bot.rich_helpers import RichEditResult
    from tests.helpers import FakeState, make_callback, make_editable_message

    captured: list[dict] = []

    async def fake_edit(bot, session, **kwargs):
        captured.append({"bot": bot, "session": session, **kwargs})
        return RichEditResult(updated=False)

    monkeypatch.setattr(
        leaderboard_handler, "edit_weekly_leaderboard", fake_edit
    )
    message, _ = make_editable_message(chat_id=555)
    callback, answered = make_callback(
        "refresh:leaderboard", message=message
    )
    bot = object()
    session = object()
    await leaderboard_handler.cb_refresh_leaderboard(
        callback, state=FakeState(), session=session, bot=bot
    )
    assert captured == [
        {
            "bot": bot,
            "session": session,
            "chat_id": 555,
            "message_id": message.message_id,
        }
    ]
    assert answered[-1]["text"] == "Already up to date"


@pytest.mark.asyncio
async def test_send_leaderboard_uses_rich_and_falls_back_on_bad_request() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(101, "Mushfik Rahman"),
            _otp(101, 1, when=NOW - timedelta(days=1)),
        )
        async with factory() as session:
            ok_message = _FakeMessage(fail_rich=False)
            rich = await send_weekly_leaderboard(
                ok_message, session, premium_emojis=True
            )
            assert isinstance(rich, InputRichMessage)
            assert len(ok_message.rich_sent) == 1
            sent_rich, kwargs = ok_message.rich_sent[0]
            assert sent_rich is rich
            assert kwargs["reply_markup"] is not None
            assert all(
                button.style is not None
                for row in kwargs["reply_markup"].inline_keyboard
                for button in row
            )
            assert ok_message.html_sent == []

            bad_message = _FakeMessage(fail_rich=True)
            rich = await send_weekly_leaderboard(
                bad_message, session, premium_emojis=True
            )
            assert isinstance(rich, InputRichMessage)
            assert bad_message.rich_sent == []
            assert len(bad_message.html_sent) == 1
            fallback = bad_message.html_sent[0]
            assert "WEEKLY LEADERBOARD" in fallback["text"]
            assert "Mushfik" in fallback["text"]
            assert fallback["parse_mode"] == "HTML"
