"""Country-code split/format, allocation card and live Add CC toggle."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from aiogram.types import Chat, Message, User as TgUser

from app.db.repositories import number_repo
from app.services.otp_formatting import (
    format_number_with_cc,
    split_country_code,
)
from app.user_bot.constants import CB_CC_TOGGLE
from app.user_bot.handlers import numbers as numbers_handler
from app.user_bot.keyboards.inline import numbers_keyboard
from app.user_bot.views import build_numbers_text
from tests.helpers import make_callback

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("raw", "cc", "local"),
    [
        ("+2347020312535", "234", "7020312535"),
        ("2347020312535", "234", "7020312535"),
        ("93767765923", "93", "767765923"),
        ("255778455182", "255", "778455182"),
        ("8801711111111", "880", "1711111111"),
        ("919876543210", "91", "9876543210"),
        ("923001234567", "92", "3001234567"),
        ("971501234567", "971", "501234567"),
        ("998901234567", "998", "901234567"),
        ("79161234567", "7", "9161234567"),
        ("12125550123", "1", "2125550123"),
        ("14155550199", "1", "4155550199"),
        ("447481582630", "44", "7481582630"),
        ("60123456789", "60", "123456789"),
        ("628123456789", "62", "8123456789"),
        ("393471234567", "39", "3471234567"),
    ],
)
def test_country_code_split_and_format(raw: str, cc: str, local: str) -> None:
    assert split_country_code(raw) == (cc, local)
    assert format_number_with_cc(raw, include_cc=False) == local
    assert format_number_with_cc(raw, include_cc=True) == f"+{cc}{local}"


def test_unknown_calling_code_falls_back_safely() -> None:
    assert split_country_code("999123456") == ("", "999123456")
    assert format_number_with_cc("999123456", include_cc=True) == "999123456"


def test_allocation_card_text_is_bdt_only_and_motivational(bot_settings) -> None:
    numbers = [
        SimpleNamespace(msisdn="2347020312535", range_name="Nigeria 1")
    ]
    text = build_numbers_text(
        numbers,
        "Facebook v1",
        bot_settings,
        display_label="🇳🇬 Nigeria 1",
        rate_bdt=Decimal("1.50"),
    )
    assert "<b>Facebook v1</b>" in text
    assert "<b>Nigeria 1</b>" in text
    assert "Waiting for OTP..." in text
    assert "৳1.50" in text and "Per OTP" in text
    assert "Stay active &amp; keep earning!" in text
    assert "$" not in text and "USD" not in text


def test_number_buttons_are_full_width_one_per_row(bot_settings) -> None:
    numbers = [
        SimpleNamespace(msisdn="2347020312535"),
        SimpleNamespace(msisdn="2347020312536"),
        SimpleNamespace(msisdn="2347020312537"),
    ]
    markup = numbers_keyboard(
        0,
        "r1",
        numbers,
        bot_settings,
        display_label="🇳🇬 Nigeria 1",
        include_cc=False,
    )
    number_rows = markup.inline_keyboard[:3]
    assert all(len(row) == 1 for row in number_rows)
    assert [row[0].text for row in number_rows] == [
        "7020312535",
        "7020312536",
        "7020312537",
    ]
    assert [row[0].copy_text.text for row in number_rows] == [
        "7020312535",
        "7020312536",
        "7020312537",
    ]
    assert all(row[0].style == "success" for row in number_rows)
    action = markup.inline_keyboard[3]
    assert action[0].callback_data == "otp:view"
    assert action[1].callback_data == CB_CC_TOGGLE
    assert "Add CC | +234" in action[1].text
    nav = markup.inline_keyboard[4]
    assert [button.callback_data for button in nav] == ["chg:0:r1", "ctry:0"]
    assert all(button.style in {"primary", "success", "danger"} for row in markup.inline_keyboard for button in row)


def _toggle_message(markup):
    edited: list = []

    class ToggleMessage(Message):
        async def edit_reply_markup(self, reply_markup):
            edited.append(reply_markup)
            return self

    message = ToggleMessage(
        message_id=9001,
        date=NOW,
        chat=Chat(id=555, type="private"),
        from_user=TgUser(id=555, is_bot=False, first_name="Test"),
        text="allocated",
        reply_markup=markup,
    )
    return message, edited


@pytest.mark.asyncio
async def test_allocation_lock_sql_is_postgres_outer_join_safe() -> None:
    from sqlalchemy.dialects import postgresql

    captured = []

    class CaptureSession:
        async def scalars(self, stmt):
            captured.append(stmt)

            class _Rows:
                def all(self):
                    return []

            return _Rows()

    await number_repo._select_available_numbers(
        CaptureSession(),
        service_name="Facebook",
        range_key="r1",
        range_name="Range 1",
        limit=3,
    )
    sql = str(captured[0].compile(dialect=postgresql.dialect())).upper()
    assert "LEFT OUTER JOIN" not in sql
    assert "FOR UPDATE OF NUMBERS" in sql
    assert "SKIP LOCKED" in sql


@pytest.mark.asyncio
async def test_add_remove_cc_toggle_is_stateless_and_does_not_allocate(
    bot_settings,
) -> None:
    markup = numbers_keyboard(
        0,
        "r1",
        [
            SimpleNamespace(msisdn="2347020312535"),
            SimpleNamespace(msisdn="2347020312536"),
        ],
        bot_settings,
        display_label="🇳🇬 Nigeria 1",
    )
    message, edited = _toggle_message(markup)
    callback, answered = make_callback(
        CB_CC_TOGGLE, user_id=555, message=message
    )

    # No in-memory context (simulates a Railway redeploy): parse the keyboard.
    await numbers_handler.cb_toggle_cc(callback)
    assert edited
    toggled = edited[-1]
    number_rows = [row for row in toggled.inline_keyboard if len(row) == 1]
    assert [row[0].copy_text.text for row in number_rows] == [
        "+2347020312535",
        "+2347020312536",
    ]
    toggle_button = next(
        button
        for row in toggled.inline_keyboard
        for button in row
        if button.callback_data == CB_CC_TOGGLE
    )
    assert "Remove CC | +234" in toggle_button.text
    assert "added" in answered[-1]["text"]
    assert "<tg-emoji" not in answered[-1]["text"]

    # Toggle back using only the updated keyboard.
    message2, edited2 = _toggle_message(toggled)
    callback2, answered2 = make_callback(
        CB_CC_TOGGLE, user_id=555, message=message2
    )
    await numbers_handler.cb_toggle_cc(callback2)
    restored = edited2[-1]
    number_rows = [row for row in restored.inline_keyboard if len(row) == 1]
    assert [row[0].copy_text.text for row in number_rows] == [
        "7020312535",
        "7020312536",
    ]
    assert "removed" in answered2[-1]["text"]
    assert "<tg-emoji" not in answered2[-1]["text"]
