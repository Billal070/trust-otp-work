"""Per-user number allocation cooldown and Admin Settings control."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from app.admin_bot.constants import CB_SET_NUMBER_COOLDOWN
from app.admin_bot.handlers import settings as settings_handler
from app.admin_bot.states import AdminSettingsStates
from app.db.models import Number, NumberStatus, User
from app.db.repositories import number_repo, settings_repo
from app.services.cooldown import NumberAllocationCooldown
from app.services.settings_service import parse_settings
from app.user_bot.handlers import numbers as numbers_handler
from tests.admin_helpers import seed_rows, seed_settings, sqlite_factory
from tests.helpers import FakeState, make_callback, make_editable_message, make_message


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _user(telegram_id: int = 555) -> User:
    return User(
        telegram_id=telegram_id,
        username="tester",
        full_name="Test User",
        balance_bdt=Decimal("0.00"),
    )


def _number(index: int) -> Number:
    return Number(
        id=index,
        msisdn=f"88017000000{index:02d}",
        range_name="BD Robi",
        range_id="r1",
        service_name="Facebook",
        status=NumberStatus.AVAILABLE,
    )


async def _allocate(session, user, settings, data: str = "rng:0:r1"):
    msg, _ = make_editable_message(chat_id=user.telegram_id)
    callback, answered = make_callback(
        data, user_id=user.telegram_id, message=msg
    )
    if data.startswith("chg:"):
        await numbers_handler.cb_change_number(
            callback,
            state=FakeState(),
            session=session,
            user=user,
            settings=settings,
        )
    else:
        await numbers_handler.cb_select_range(
            callback,
            state=FakeState(),
            session=session,
            user=user,
            settings=settings,
        )
    return answered


def test_default_cooldown_is_ten_seconds(app_settings) -> None:
    assert parse_settings({}, app_settings).number_cooldown_seconds == 10
    assert (
        parse_settings(
            {"number_cooldown_seconds": "0"}, app_settings
        ).number_cooldown_seconds
        == 0
    )
    assert (
        parse_settings(
            {"number_cooldown_seconds": "99999"}, app_settings
        ).number_cooldown_seconds
        == 10
    )


@pytest.mark.asyncio
async def test_allocation_starts_cooldown_and_blocks_change_number(
    bot_settings, monkeypatch
) -> None:
    clock = Clock()
    cooldown = NumberAllocationCooldown(clock=clock)
    monkeypatch.setattr(numbers_handler, "allocation_cooldown", cooldown)

    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(), *(_number(i) for i in range(1, 10)))
        async with factory() as session:
            user = await session.get(User, 555)
            first = await _allocate(session, user, bot_settings)
            assert first[-1]["show_alert"] is False
            assert len(await number_repo.get_locked_numbers(session, 555)) == 3

            second = await _allocate(session, user, bot_settings)
            assert second[-1]["show_alert"] is True
            assert "Please wait 10s" in second[-1]["text"]
            assert len(await number_repo.get_locked_numbers(session, 555)) == 3

            changed = await _allocate(session, user, bot_settings, "chg:0:r1")
            assert changed[-1]["show_alert"] is True
            assert "Please wait" in changed[-1]["text"]
            assert len(await number_repo.get_locked_numbers(session, 555)) == 3

            clock.now += 11
            after = await _allocate(session, user, bot_settings)
            assert after[-1]["show_alert"] is False
            assert len(await number_repo.get_locked_numbers(session, 555)) == 6


@pytest.mark.asyncio
async def test_failed_allocation_does_not_start_cooldown(
    bot_settings, monkeypatch
) -> None:
    clock = Clock()
    cooldown = NumberAllocationCooldown(clock=clock)
    monkeypatch.setattr(numbers_handler, "allocation_cooldown", cooldown)

    async with sqlite_factory() as factory:
        await seed_rows(factory, _user(), _number(1), _number(2))
        async with factory() as session:
            user = await session.get(User, 555)
            original = number_repo.request_numbers
            calls = {"count": 0}

            async def flaky(*args, **kwargs):
                calls["count"] += 1
                if calls["count"] == 1:
                    return []
                return await original(*args, **kwargs)

            monkeypatch.setattr(
                numbers_handler.number_repo, "request_numbers", flaky
            )
            first = await _allocate(session, user, bot_settings)
            assert first[-1]["show_alert"] is True
            assert "No numbers are available" in first[-1]["text"]

            # No cooldown was started by the failed attempt.
            second = await _allocate(session, user, bot_settings)
            assert second[-1]["show_alert"] is False
            assert len(await number_repo.get_locked_numbers(session, 555)) == 2


@pytest.mark.asyncio
async def test_zero_cooldown_and_per_user_isolation(
    bot_settings, monkeypatch
) -> None:
    clock = Clock()
    cooldown = NumberAllocationCooldown(clock=clock)
    monkeypatch.setattr(numbers_handler, "allocation_cooldown", cooldown)

    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(555),
            _user(666),
            *(_number(i) for i in range(1, 13)),
        )
        async with factory() as session:
            user_a = await session.get(User, 555)
            user_b = await session.get(User, 666)

            await _allocate(session, user_a, bot_settings)
            # User B is unaffected by A's cooldown.
            blocked_b = await _allocate(session, user_b, bot_settings)
            assert blocked_b[-1]["show_alert"] is False
            assert len(await number_repo.get_locked_numbers(session, 666)) == 3

            zero = replace(bot_settings, number_cooldown_seconds=0)
            back_to_back = await _allocate(session, user_a, zero)
            assert back_to_back[-1]["show_alert"] is False
            assert len(await number_repo.get_locked_numbers(session, 555)) == 6


@pytest.mark.asyncio
async def test_admin_cooldown_setting_fsm_validates_and_updates(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_settings(factory, {"number_cooldown_seconds": "10"})
        async with factory() as session:
            msg, _ = make_editable_message(chat_id=111)
            cb, _ = make_callback(
                CB_SET_NUMBER_COOLDOWN, user_id=111, message=msg
            )
            state = FakeState()
            await settings_handler.cb_set_number_cooldown(
                cb, state=state, session=session, app_settings=app_settings
            )
            assert state.state == AdminSettingsStates.entering_number_cooldown

            for invalid in ("-5", "abc", "99999", "1.5"):
                bad, bad_sent = make_message(invalid, user_id=111)
                await settings_handler.number_cooldown_input(
                    bad,
                    state=state,
                    session=session,
                    app_settings=app_settings,
                )
                assert state.state == AdminSettingsStates.entering_number_cooldown
                assert "Invalid cooldown" in bad_sent[-1]["text"]
                assert (await settings_repo.get_all(session))[
                    "number_cooldown_seconds"
                ] == "10"

            good, good_sent = make_message("25", user_id=111)
            await settings_handler.number_cooldown_input(
                good,
                state=state,
                session=session,
                app_settings=app_settings,
            )
            assert state.state is None
            assert (await settings_repo.get_all(session))[
                "number_cooldown_seconds"
            ] == "25"
            assert "Number Cooldown updated" in good_sent[-1]["text"]

            zero_msg, _ = make_editable_message(chat_id=111)
            zero_cb, _ = make_callback(
                CB_SET_NUMBER_COOLDOWN, user_id=111, message=zero_msg
            )
            zero_state = FakeState()
            await settings_handler.cb_set_number_cooldown(
                zero_cb,
                state=zero_state,
                session=session,
                app_settings=app_settings,
            )
            zero_input, zero_sent = make_message("0", user_id=111)
            await settings_handler.number_cooldown_input(
                zero_input,
                state=zero_state,
                session=session,
                app_settings=app_settings,
            )
            assert (await settings_repo.get_all(session))[
                "number_cooldown_seconds"
            ] == "0"
            assert "(disabled)" in zero_sent[-1]["text"]
