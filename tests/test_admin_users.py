"""Admin Users directory, search, detail card and chunked export."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.db.models import (
    BonusClaim,
    Number,
    OTPLog,
    User,
    UserWallet,
    WithdrawRequest,
)
from app.services import users_export
from app.services.bonus import daily_weekly_keys
from app.admin_bot.handlers import users as users_handler
from tests.admin_helpers import seed_rows, sqlite_factory
from tests.helpers import FakeState, make_callback, make_editable_message, make_message


def _user(
    telegram_id: int,
    name: str,
    *,
    username: str | None = None,
    balance: str = "0.00",
    banned: bool = False,
) -> User:
    return User(
        telegram_id=telegram_id,
        full_name=name,
        username=username,
        balance_bdt=Decimal(balance),
        is_banned=banned,
    )


@pytest.mark.asyncio
async def test_users_directory_paginates_ten_per_page() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory, *(_user(1000 + i, f"User {i}") for i in range(12))
        )
        async with factory() as session:
            message, sent = make_message("Users", user_id=111)
            await users_handler.show_users_directory_message(
                message, session=session, page=1
            )
            markup = sent[0]["reply_markup"]
            rows = markup.inline_keyboard
            assert len(rows[0]) == 2  # Search | Export
            assert rows[0][0].text == "Search User"
            assert rows[0][1].text == "Export .xlsx"
            assert rows[0][1].style == "success"
            assert rows[0][1].icon_custom_emoji_id == "5431736674147114227"
            assert (
                len(
                    [
                        row
                        for row in rows[1:]
                        if len(row) == 1
                        and (row[0].callback_data or "").startswith(
                            "adm:usr:open:"
                        )
                    ]
                )
                == 10
            )
            assert rows[-1][0].text == "Back"
            assert all(
                button.style in {"primary", "success", "danger"}
                for row in rows
                for button in row
            )
            nav = next(
                row
                for row in rows
                if any(button.text.startswith("Page ") for button in row)
            )
            assert [button.text for button in nav] == [
                "Page 1/2",
                "Next ▶️",
            ]
            assert all(button.icon_custom_emoji_id is None for button in nav)

            page_msg, page_edits = make_editable_message(chat_id=111)
            page_cb, _ = make_callback(
                "adm:usr:page:2", user_id=111, message=page_msg
            )
            await users_handler.cb_users_page(
                page_cb, state=FakeState(), session=session
            )
            rows2 = page_edits[-1]["reply_markup"].inline_keyboard
            assert (
                len(
                    [
                        row
                        for row in rows2[1:]
                        if len(row) == 1
                        and (row[0].callback_data or "").startswith(
                            "adm:usr:open:"
                        )
                    ]
                )
                == 2
            )
            nav2 = next(
                row
                for row in rows2
                if any(button.text.startswith("Page ") for button in row)
            )
            assert [button.text for button in nav2] == [
                "◀️ Prev",
                "Page 2/2",
            ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "seed_name", "seed_username"),
    [
        ("1001", "Numeric", None),
        ("@TargetName", "By Username", "targetname"),
        ("100%_Real", "100%_Real Name", None),
    ],
)
async def test_user_search_exact_matches_open_card(
    query: str, seed_name: str, seed_username: str | None
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(1001, seed_name, username=seed_username),
            _user(1002, "100XReal Name"),
        )
        async with factory() as session:
            message, sent = make_message(query, user_id=111)
            state = FakeState(state="AdminUserStates:waiting_search")
            await users_handler.user_search_input(
                message, state=state, session=session
            )
            assert state.state is None
            assert "User Card" in sent[-1]["text"]
            assert "&lt;" not in sent[-1]["text"] or seed_name in sent[-1]["text"]


@pytest.mark.asyncio
async def test_user_detail_card_sections_escaping_and_wallets() -> None:
    now = datetime.now(timezone.utc)
    keys = daily_weekly_keys(now)
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(
                555,
                "<script>alert(1)</script>",
                username="evil",
                balance="12.50",
            ),
            _user(777, "Referrer"),
            UserWallet(
                user_id=555,
                method_name="bKash",
                wallet_address="<b>01712345678</b>",
            ),
            OTPLog(
                msisdn="8801711111111",
                cli="Facebook",
                content="code",
                api_time=now,
                api_status="cleared",
                user_id=555,
                reward_bdt=Decimal("1.00"),
                credited_at=now,
            ),
            WithdrawRequest(
                id=1,
                user_id=555,
                method="bKash",
                account_info="01712345678",
                amount_bdt=Decimal("20.00"),
                status="approved",
                created_at=now,
                processed_at=now,
            ),
            BonusClaim(
                user_id=555,
                bonus_type="daily",
                period_key=keys["daily"],
                otp_count_at_claim=300,
                target_at_claim=300,
                reward_bdt=Decimal("20.00"),
            ),
        )
        async with factory() as session:
            session.add(
                BonusClaim(
                    user_id=555,
                    bonus_type="weekly",
                    period_key=keys["weekly"],
                    otp_count_at_claim=3500,
                    target_at_claim=3500,
                    reward_bdt=Decimal("250.00"),
                )
            )
            await session.commit()
            session.add(
                User(
                    telegram_id=888,
                    full_name="Referred User",
                    referred_by_id=555,
                )
            )
            await session.commit()

            msg, edits = make_editable_message(chat_id=111)
            cb, answered = make_callback(
                "adm:usr:open:1:555", user_id=111, message=msg
            )
            await users_handler.cb_users_open(
                cb, state=FakeState(), session=session
            )
            text = edits[-1]["text"]
            assert "&lt;script&gt;" in text
            assert "<script>" not in text
            assert "&lt;b&gt;01712345678&lt;/b&gt;" in text
            assert "Finance" in text
            assert "Activity &amp; Bonus" in text
            assert "Bound Payout Wallets" in text
            assert "Bonus: Daily Claimed | Weekly Claimed" in text
            assert "Referrals: <b>1</b>" in text
            assert "12.50৳" in text
            assert "BD" in text
            assert answered[-1]["show_alert"] is False


@pytest.mark.asyncio
async def test_chunked_export_format_sanitizes_and_preserves_wallets(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(users_export, "BATCH_SIZE", 2)
    now = datetime.now(timezone.utc)
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(1001, "Bad\nName|Injected", username="bad_user"),
            _user(1002, "=SUM(1,2)"),
            _user(1003, "Third User"),
            UserWallet(
                user_id=1001,
                method_name="bKash",
                wallet_address="01712345678",
            ),
            OTPLog(
                msisdn="8801711111111",
                cli="Facebook",
                content="code",
                api_time=now,
                api_status="cleared",
                user_id=1001,
                reward_bdt=Decimal("1.25"),
                credited_at=now,
            ),
            Number(
                id=1,
                panel_id=None,
                msisdn="93786750488",
                range_name="Legacy",
                range_id="legacy",
                status="locked",
                locked_by_user_id=1001,
            ),
            WithdrawRequest(
                id=1,
                user_id=1001,
                method="bKash",
                account_info="01712345678",
                amount_bdt=Decimal("5.00"),
                status="approved",
                created_at=now,
                processed_at=now,
            ),
        )
        async with factory() as session:
            path = tmp_path / "users.xlsx"
            count, truncated = await users_export.write_users_export(
                session, path
            )
            workbook = await asyncio.to_thread(load_workbook, path)

    assert (count, truncated) == (3, False)
    assert workbook.sheetnames == ["Users"]
    sheet = workbook["Users"]
    assert [cell.value for cell in sheet[1]] == users_export.HEADERS
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref == "A1:N4"
    assert sheet.max_row == 4

    # Text cells keep leading zeros / long IDs out of scientific notation.
    assert sheet["A2"].value == "1001"
    assert sheet["A2"].number_format == "@"
    assert sheet["K2"].value == "bKash:01712345678"
    assert sheet["K2"].number_format == "@"
    assert sheet["N2"].value == "Manual/Legacy"
    assert sheet["N2"].number_format == "@"
    assert sheet["B2"].value == "Bad Name/Injected"

    # Formula injection is neutralized, never stored as a formula.
    assert sheet["B3"].value == "'=SUM(1,2)"
    assert sheet["B3"].data_type != "f"

    # Money is numeric with 2-decimal format; counts are ints.
    for column, expected in [("E", 0.0), ("F", 1.25), ("G", 5.0), ("H", 0.0)]:
        cell = sheet[f"{column}2"]
        assert isinstance(cell.value, (int, float))
        assert cell.value == expected
        assert cell.number_format == "0.00"
    assert isinstance(sheet["I2"].value, int)
    assert sheet["I2"].value == 1
    assert isinstance(sheet["J2"].value, int)
    # No OTP/SMS/withdraw history sheets or raw config.
    assert workbook.sheetnames == ["Users"]
