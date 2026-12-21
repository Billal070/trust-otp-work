"""Daily/weekly OTP bonus windows, claims, progress and admin controls."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.admin_bot.constants import (
    CB_BONUS_EDIT_PREFIX,
    CB_BONUS_SETTINGS,
    CB_BONUS_TOGGLE_PREFIX,
)
from app.admin_bot.handlers import settings as settings_handler
from app.admin_bot.states import AdminSettingsStates
from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
)

from app.db.models import OTPLog, User
from app.db.repositories import settings_repo
from app.premium_emoji_data import BONUS_EMOJI_IDS
from app.user_bot.bonus_view import build_bonus_rich
from app.user_bot.keyboards.inline import bonus_keyboard
from app.services.bonus import (
    claim_bonus,
    daily_window,
    get_bonus_status,
    progress_bar,
    weekly_window,
)
from tests.admin_helpers import seed_rows, seed_settings, sqlite_factory
from tests.helpers import FakeState, make_callback, make_editable_message, make_message

# Monday 2026-12-21, 00:01 in Bangladesh (UTC+6).
MONDAY_BD = datetime(2026, 12, 20, 18, 1, tzinfo=timezone.utc)


def _user(telegram_id: int = 555, balance: str = "0.00") -> User:
    return User(
        telegram_id=telegram_id,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal(balance),
    )


def _otp(user_id: int, index: int, when: datetime) -> OTPLog:
    return OTPLog(
        msisdn=f"8801700{index:06d}",
        cli="Facebook",
        content=f"code {index}",
        otp_code=str(100000 + index),
        range_name="BD Robi",
        api_time=when,
        api_status="cleared",
        user_id=user_id,
        reward_bdt=Decimal("1.00"),
        credited_at=when,
    )


def test_daily_and_weekly_windows_reset_at_bd_midnight() -> None:
    daily = daily_window(MONDAY_BD)
    assert daily.start_utc == datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc)
    assert daily.end_utc == datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
    assert daily.period_key == "2026-12-21"

    weekly = weekly_window(MONDAY_BD)
    assert weekly.start_utc == datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc)
    assert weekly.end_utc == datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc)
    assert weekly.period_key == "2026-12-21"


def test_progress_bar_clamps_and_reaches_full() -> None:
    assert progress_bar(0, 300) == ("░░░░░░░░░░", 0)
    assert progress_bar(150, 300) == ("▓▓▓▓▓░░░░░", 50)
    assert progress_bar(299, 300) == ("▓▓▓▓▓▓▓▓▓░", 99)
    assert progress_bar(1000, 300) == ("▓▓▓▓▓▓▓▓▓▓", 100)


@pytest.mark.asyncio
async def test_claim_flow_three_states_and_next_period(bot_settings) -> None:
    settings = replace(
        bot_settings,
        daily_bonus_enabled=True,
        daily_bonus_target=2,
        daily_bonus_reward_bdt=Decimal("5.00"),
    )
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            await seed_rows(factory, _otp(555, 1, MONDAY_BD))
            # 23:59 BD yesterday belongs to the previous daily period.
            await seed_rows(
                factory, _otp(555, 99, MONDAY_BD - timedelta(minutes=2))
            )
            status = await get_bonus_status(
                session, 555, settings, now=MONDAY_BD
            )
            assert status.daily.otp_count == 1
            assert status.daily.remaining == 1
            result = await claim_bonus(
                session, 555, "daily", settings, now=MONDAY_BD
            )
            assert result.status == "ineligible"
            assert result.remaining == 1
            assert (await session.get(User, 555)).balance_bdt == Decimal("0.0000")

            await seed_rows(factory, _otp(555, 2, MONDAY_BD))
            status = await get_bonus_status(
                session, 555, settings, now=MONDAY_BD
            )
            assert status.daily.otp_count == 2
            assert status.daily.progress_pct == 100
            claimed = await claim_bonus(
                session, 555, "daily", settings, now=MONDAY_BD
            )
            assert claimed.status == "claimed"
            assert claimed.reward_bdt == Decimal("5.00")
            assert claimed.new_balance == Decimal("5.0000")
            assert (await session.get(User, 555)).balance_bdt == Decimal("5.0000")

            again = await claim_bonus(
                session, 555, "daily", settings, now=MONDAY_BD
            )
            assert again.status == "already_claimed"
            assert (await session.get(User, 555)).balance_bdt == Decimal("5.0000")

            # Next BD day is a new period.
            next_day = MONDAY_BD + timedelta(days=1)
            await seed_rows(factory, _otp(555, 3, next_day), _otp(555, 4, next_day))
            next_status = await get_bonus_status(
                session, 555, settings, now=next_day
            )
            assert next_status.daily.claimed is False
            next_claim = await claim_bonus(
                session, 555, "daily", settings, now=next_day
            )
            assert next_claim.status == "claimed"
            assert (await session.get(User, 555)).balance_bdt == Decimal("10.0000")


@pytest.mark.asyncio
async def test_weekly_claim_uses_monday_period(bot_settings) -> None:
    settings = replace(
        bot_settings,
        weekly_bonus_enabled=True,
        weekly_bonus_target=1,
        weekly_bonus_reward_bdt=Decimal("10.00"),
    )
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            # Sunday 23:59 BD is the previous week.
            sunday = MONDAY_BD - timedelta(minutes=2)
            await seed_rows(factory, _otp(555, 1, sunday))
            status = await get_bonus_status(
                session, 555, settings, now=MONDAY_BD
            )
            assert status.weekly.otp_count == 0

            await seed_rows(factory, _otp(555, 2, MONDAY_BD))
            claimed = await claim_bonus(
                session, 555, "weekly", settings, now=MONDAY_BD
            )
            assert claimed.status == "claimed"
            assert (await session.get(User, 555)).balance_bdt == Decimal("10.0000")


def _emoji_ids(node) -> list[str]:
    from aiogram.types import RichTextCustomEmoji

    if isinstance(node, RichTextCustomEmoji):
        return [node.custom_emoji_id]
    if isinstance(node, (list, tuple)):
        return [item for value in node for item in _emoji_ids(value)]
    child = getattr(node, "text", None)
    return _emoji_ids(child) if child is not None else []


@pytest.mark.asyncio
async def test_bonus_rich_table_and_clean_three_state_buttons(bot_settings) -> None:
    settings = replace(
        bot_settings,
        daily_bonus_enabled=True,
        daily_bonus_target=2,
        daily_bonus_reward_bdt=Decimal("5.00"),
        weekly_bonus_enabled=True,
        weekly_bonus_target=3,
        weekly_bonus_reward_bdt=Decimal("10.00"),
    )
    async with sqlite_factory() as factory:
        await seed_rows(factory, _user())
        async with factory() as session:
            await seed_rows(
                factory, _otp(555, 1, MONDAY_BD), _otp(555, 2, MONDAY_BD)
            )
            status = await get_bonus_status(
                session, 555, settings, now=MONDAY_BD
            )
            rich = build_bonus_rich(status)
            assert isinstance(rich, InputRichMessage)
            heading, table, footer = rich.blocks
            assert isinstance(heading, InputRichBlockSectionHeading)
            assert BONUS_EMOJI_IDS["header"] in _emoji_ids(heading.text)
            assert isinstance(table, InputRichBlockTable)
            assert table.is_bordered is True
            assert [cell.text.text for cell in table.cells[0]] == [
                "Tier",
                "Progress",
                "Reward",
            ]
            assert all(cell.is_header is True for cell in table.cells[0])
            assert _emoji_ids(table.cells[1][0].text) == [
                BONUS_EMOJI_IDS["daily"]
            ]
            assert _emoji_ids(table.cells[1][2].text) == [
                BONUS_EMOJI_IDS["reward"]
            ]
            assert _emoji_ids(table.cells[2][0].text) == [
                BONUS_EMOJI_IDS["weekly"]
            ]
            assert isinstance(footer, InputRichBlockBlockQuotation)
            assert BONUS_EMOJI_IDS["calendar"] in _emoji_ids(
                footer.blocks[0].text
            )
            serialized = rich.model_dump_json()
            assert "░" not in serialized and "▓" not in serialized

            keyboard = bonus_keyboard(status)
            buttons = [
                button for row in keyboard.inline_keyboard for button in row
            ]
            assert len(buttons) == 2
            assert all(button.text not in {"Refresh", "🔄 Refresh"} for button in buttons)
            daily_button, weekly_button = buttons
            assert daily_button.text == "Claim Daily Bonus (+৳5.00)"
            assert daily_button.style == "success"
            assert daily_button.icon_custom_emoji_id == BONUS_EMOJI_IDS["header"]
            assert weekly_button.text == "Weekly Bonus • Ineligible"
            assert weekly_button.style == "danger"
            assert weekly_button.icon_custom_emoji_id == BONUS_EMOJI_IDS["locked"]

            await claim_bonus(session, 555, "daily", settings, now=MONDAY_BD)
            claimed_status = await get_bonus_status(
                session, 555, settings, now=MONDAY_BD
            )
            claimed_button = bonus_keyboard(claimed_status).inline_keyboard[0][0]
            assert claimed_button.text == "Daily Bonus • Claimed"
            assert claimed_button.style == "primary"
            assert claimed_button.icon_custom_emoji_id == BONUS_EMOJI_IDS["claimed"]


@pytest.mark.asyncio
async def test_admin_bonus_settings_edit_toggle_and_validation(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(factory, {})
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, _ = make_callback(
                CB_BONUS_SETTINGS, user_id=111, message=msg
            )
            await settings_handler.cb_bonus_settings(
                cb, state=FakeState(), session=session, app_settings=app_settings
            )
            assert "Bonus Settings" in edits[-1]["text"]
            buttons = [
                button
                for row in edits[-1]["reply_markup"].inline_keyboard
                for button in row
            ]
            assert all(button.style is not None for button in buttons)

            toggle_msg, _ = make_editable_message(chat_id=111)
            toggle_cb, _ = make_callback(
                f"{CB_BONUS_TOGGLE_PREFIX}daily",
                user_id=111,
                message=toggle_msg,
            )
            await settings_handler.cb_bonus_toggle(
                toggle_cb,
                state=FakeState(),
                session=session,
                app_settings=app_settings,
            )
            assert (await settings_repo.get_all(session))[
                "daily_bonus_enabled"
            ] == "false"

            edit_msg, _ = make_editable_message(chat_id=111)
            edit_cb, _ = make_callback(
                f"{CB_BONUS_EDIT_PREFIX}daily_target",
                user_id=111,
                message=edit_msg,
            )
            state = FakeState()
            await settings_handler.cb_bonus_edit(
                edit_cb, state=state, session=session, app_settings=app_settings
            )
            assert state.state == AdminSettingsStates.entering_bonus_value

            for invalid in ("0", "-10", "abc"):
                bad, bad_sent = make_message(invalid, user_id=111)
                await settings_handler.bonus_value_input(
                    bad,
                    state=state,
                    session=session,
                    app_settings=app_settings,
                )
                assert state.state == AdminSettingsStates.entering_bonus_value
                assert "positive" in bad_sent[-1]["text"].lower()

            good, _ = make_message("250", user_id=111)
            await settings_handler.bonus_value_input(
                good, state=state, session=session, app_settings=app_settings
            )
            assert (await settings_repo.get_all(session))[
                "daily_bonus_target"
            ] == "250"

            reward_state = FakeState()
            reward_msg, _ = make_editable_message(chat_id=111)
            reward_cb, _ = make_callback(
                f"{CB_BONUS_EDIT_PREFIX}daily_reward",
                user_id=111,
                message=reward_msg,
            )
            await settings_handler.cb_bonus_edit(
                reward_cb,
                state=reward_state,
                session=session,
                app_settings=app_settings,
            )
            reward_input, _ = make_message("12.5", user_id=111)
            await settings_handler.bonus_value_input(
                reward_input,
                state=reward_state,
                session=session,
                app_settings=app_settings,
            )
            assert (await settings_repo.get_all(session))[
                "daily_bonus_reward_bdt"
            ] == "12.5000"
