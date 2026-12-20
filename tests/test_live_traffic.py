"""Live Traffic last-10-minute RichMessage table and share percentages."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from dataclasses import replace
from decimal import Decimal

import pytest
from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    RichTextCustomEmoji,
)

from app.db.models import OTPLog
from app.db.repositories import otp_repo
from app.emojis import PREMIUM_EMOJI_MAP
from app.user_bot.handlers import traffic as traffic_handler
from app.user_bot.keyboards.inline import traffic_keyboard
from app.user_bot.traffic_dashboard import (
    build_live_traffic_html,
    build_live_traffic_rich,
    format_share,
)
from tests.admin_helpers import seed_rows, sqlite_factory
from tests.helpers import FakeState, make_callback

NOW = datetime(2026, 12, 20, 17, 35, tzinfo=timezone.utc)  # 11:35 PM BD


def _otp(range_name: str, index: int, minutes_ago: int) -> OTPLog:
    when = NOW - timedelta(minutes=minutes_ago)
    return OTPLog(
        msisdn=f"88017{index:09d}",
        cli="SMS",
        content=f"code {index}",
        otp_code=str(100000 + index),
        range_name=range_name,
        api_time=when,
        api_status="cleared",
        reward_bdt=Decimal("1.00"),
        credited_at=when,
    )


def _rich_text(node) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, (list, tuple)):
        return "".join(_rich_text(item) for item in node)
    child = getattr(node, "text", None)
    return _rich_text(child) if child is not None else ""


def _emoji_ids(node) -> list[str]:
    if isinstance(node, RichTextCustomEmoji):
        return [node.custom_emoji_id]
    if isinstance(node, (list, tuple)):
        return [item for value in node for item in _emoji_ids(value)]
    child = getattr(node, "text", None)
    return _emoji_ids(child) if child is not None else ""


@pytest.mark.asyncio
async def test_traffic_window_is_strictly_last_ten_minutes() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _otp("Italy v1", 1, 1),
            _otp("Italy v1", 2, 5),
            _otp("Italy v1", 3, 9),
            _otp("Italy v1", 4, 11),
            _otp("Italy v1", 5, 30),
        )
        async with factory() as session:
            rows = await otp_repo.get_range_traffic(
                session, since=NOW - timedelta(minutes=10)
            )
    assert [(row.range_name, row.otp_count) for row in rows] == [
        ("Italy v1", 3)
    ]


@pytest.mark.asyncio
async def test_all_six_ranges_sorted_by_share_without_top5_cap(
    bot_settings,
) -> None:
    counts = {
        "Italy v1": 50,
        "Malaysia v4": 25,
        "Algeria v1": 10,
        "Vietnam v2": 8,
        "Bangladesh v1": 5,
        "Spain v1": 2,
    }
    async with sqlite_factory() as factory:
        logs = []
        index = 0
        for range_name, count in counts.items():
            for _ in range(count):
                logs.append(_otp(range_name, index, 3))
                index += 1
        await seed_rows(factory, *logs)
        async with factory() as session:
            rows = await otp_repo.get_range_traffic(
                session, since=NOW - timedelta(minutes=10)
            )

    assert [row.range_name for row in rows] == list(counts)
    assert [row.otp_count for row in rows] == [50, 25, 10, 8, 5, 2]

    settings = replace(
        bot_settings,
        range_service_map={
            "Italy v1": "Facebook v1",
            "Malaysia v4": "Instagram v2",
            "Algeria v1": "WhatsApp",
            "Vietnam v2": "Telegram v1",
            "Bangladesh v1": "Nagad",
            "Spain v1": "Custom Platform",
        },
        range_display_labels={
            "Italy v1": "🇮🇹 Italy v1",
            "Malaysia v4": "🇲🇾 Malaysia v4",
            "Algeria v1": "🇩🇿 Algeria v1",
            "Vietnam v2": "🇻🇳 Vietnam v2",
            "Bangladesh v1": "🇧🇩 Bangladesh v1",
            "Spain v1": "🇪🇸 Spain v1",
        },
    )
    rich = build_live_traffic_rich(rows, settings, now=NOW)
    assert isinstance(rich, InputRichMessage)
    heading, table, footer = rich.blocks
    assert isinstance(heading, InputRichBlockSectionHeading)
    assert "LIVE TRAFFIC" in _rich_text(heading.text)
    assert isinstance(table, InputRichBlockTable)
    assert table.is_bordered is True
    assert len(table.cells) == 7  # header + all 6 ranges
    assert [cell.text.text for cell in table.cells[0]] == [
        "Range",
        "Platform",
        "Traffic",
    ]
    assert [cell.is_header for cell in table.cells[0]] == [True, True, True]
    traffic_cells = [row[2].text.text for row in table.cells[1:]]
    assert traffic_cells == [
        "50 (50%)",
        "25 (25%)",
        "10 (10%)",
        "8 (8%)",
        "5 (5%)",
        "2 (2%)",
    ]
    assert isinstance(footer, InputRichBlockBlockQuotation)
    footer_text = _rich_text(footer.blocks[0].text)
    assert "Total: 100 OTPs" in footer_text
    assert "11:35 PM (BD)" in footer_text


@pytest.mark.asyncio
async def test_exact_platform_labels_and_premium_ast(bot_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _otp("Italy v1", 1, 1),
            _otp("Malaysia v4", 2, 1),
        )
        async with factory() as session:
            rows = await otp_repo.get_range_traffic(
                session, since=NOW - timedelta(minutes=10)
            )
    settings = replace(
        bot_settings,
        range_service_map={
            "Italy v1": "Facebook v1",
            "Malaysia v4": "Instagram v2",
        },
        range_display_labels={
            "Italy v1": "🇮🇹 Italy v1",
            "Malaysia v4": "🇲🇾 Malaysia v4",
        },
    )
    rich = build_live_traffic_rich(rows, settings, now=NOW)
    table = rich.blocks[1]
    by_range = {
        _rich_text(row[0].text).strip(): row for row in table.cells[1:]
    }
    italy = by_range["Italy v1"]
    assert "Facebook v1" in _rich_text(italy[1].text)
    assert PREMIUM_EMOJI_MAP["🇮🇹"] in _emoji_ids(italy[0].text)
    assert "5323261730283863478" in _emoji_ids(italy[1].text)
    malaysia = by_range["Malaysia v4"]
    assert "Instagram v2" in _rich_text(malaysia[1].text)
    assert PREMIUM_EMOJI_MAP["🇲🇾"] in _emoji_ids(malaysia[0].text)
    assert "5319160079465857105" in _emoji_ids(malaysia[1].text)


@pytest.mark.asyncio
async def test_zero_clutter_empty_state_bd_time_and_html_fallback(
    bot_settings,
) -> None:
    empty = build_live_traffic_rich([], bot_settings, now=NOW)
    assert isinstance(empty.blocks[1], InputRichBlockParagraph)
    assert not any(
        isinstance(block, InputRichBlockTable) for block in empty.blocks
    )
    empty_text = empty.model_dump_json().lower()
    assert "pending" not in empty_text

    async with sqlite_factory() as factory:
        await seed_rows(factory, _otp("Italy v1", 1, 1))
        async with factory() as session:
            rows = await otp_repo.get_range_traffic(
                session, since=NOW - timedelta(minutes=10)
            )
    rich_text = build_live_traffic_rich(rows, bot_settings, now=NOW).model_dump_json().lower()
    html = build_live_traffic_html(rows, bot_settings, now=NOW)
    assert "pending" not in rich_text
    assert "pending" not in html.lower()
    assert "11:35 PM (BD)" in html
    assert "Italy v1" in html


def test_share_formatting_never_shows_zero_for_one_otp() -> None:
    assert format_share(50, 100) == "50%"
    assert format_share(1, 100) == "1%"
    assert format_share(1, 200) == "0.5%"
    assert format_share(1, 100000) == "<0.1%"
    assert format_share(0, 0) == "0%"


@pytest.mark.asyncio
async def test_refresh_callback_resends_and_toasts(monkeypatch, bot_settings) -> None:
    captured: list[tuple] = []

    async def fake_send(message, session, settings):
        captured.append((message, session, settings))

    from tests.helpers import make_editable_message

    monkeypatch.setattr(traffic_handler, "send_live_traffic", fake_send)
    message, _ = make_editable_message(chat_id=555)
    callback, answered = make_callback("refresh:traffic", message=message)
    session = object()
    await traffic_handler.cb_refresh_traffic(
        callback,
        state=FakeState(),
        session=session,
        settings=bot_settings,
    )
    assert captured == [(message, session, bot_settings)]
    assert answered[-1]["text"] == "Updated!"


def test_refresh_keyboard_is_fully_colored() -> None:
    buttons = [
        button
        for row in traffic_keyboard().inline_keyboard
        for button in row
    ]
    assert len(buttons) == 1
    assert buttons[0].callback_data == "refresh:traffic"
    assert buttons[0].style == "success"
