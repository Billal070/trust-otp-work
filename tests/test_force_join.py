"""Force Join gate, membership checks and Admin CRUD."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetChatMember
from aiogram.types import (
    InputRichBlockBlockQuotation,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
)

from app.admin_bot.handlers import force_join as admin_fj
from app.admin_bot.keyboards.inline import (
    force_join_cancel_keyboard,
    force_join_delete_confirm_keyboard,
    force_join_detail_keyboard,
    force_join_hub_keyboard,
)
from app.db.models import ForceJoinChannel, User
from app.db.repositories import force_join_repo
from app.services.force_join import (
    ForceJoinStatus,
    check_user_force_join,
    invalidate_force_join_cache,
)
from app.user_bot.force_join import (
    build_force_join_gate_rich,
    force_join_gate_keyboard,
)
from app.user_bot.handlers import force_join as user_fj
from app.user_bot.handlers import menu as menu_handler
from tests.admin_helpers import seed_rows, sqlite_factory
from tests.helpers import FakeState, make_callback, make_editable_message, make_message

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
CHANNEL_1 = "-1001111111111"
CHANNEL_2 = "-1002222222222"


def _user(telegram_id: int = 555, name: str = "Test User") -> User:
    return User(
        telegram_id=telegram_id,
        username="tester",
        full_name=name,
        balance_bdt=Decimal("0.00"),
    )


def _channel(index: int, chat_id: str, *, active: bool = True) -> ForceJoinChannel:
    return ForceJoinChannel(
        id=index,
        title=f"Channel {index}",
        chat_id=chat_id,
        invite_url=f"https://t.me/channel{index}",
        is_active=active,
        sort_order=index,
    )


class MemberBot:
    def __init__(self, statuses: dict) -> None:
        self.statuses = statuses
        self.calls: list[tuple] = []

    async def get_chat_member(self, chat_id, user_id):
        self.calls.append((chat_id, user_id))
        value = self.statuses.get(chat_id, "left")
        if isinstance(value, Exception):
            raise value
        if isinstance(value, tuple):
            status, is_member = value
            return SimpleNamespace(status=status, is_member=is_member)
        return SimpleNamespace(status=value, is_member=False)


def _rich_text(node) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, (list, tuple)):
        return "".join(_rich_text(item) for item in node)
    child = getattr(node, "text", None)
    return _rich_text(child) if child is not None else ""


def _emoji_ids(node) -> list[str]:
    from aiogram.types import RichTextCustomEmoji

    if isinstance(node, RichTextCustomEmoji):
        return [node.custom_emoji_id]
    if isinstance(node, (list, tuple)):
        return [item for value in node for item in _emoji_ids(value)]
    child = getattr(node, "text", None)
    return _emoji_ids(child) if child is not None else []


@pytest.mark.asyncio
async def test_zero_active_channels_bypasses_gate() -> None:
    invalidate_force_join_cache()
    async with sqlite_factory() as factory:
        await seed_rows(factory, _channel(1, CHANNEL_1, active=False))
        async with factory() as session:
            status = await check_user_force_join(
                MemberBot({}), session, 555, bypass_cache=True
            )
    assert status.all_joined is True
    assert status.results == ()


@pytest.mark.asyncio
async def test_partial_membership_status_and_rich_gate_card() -> None:
    invalidate_force_join_cache()
    async with sqlite_factory() as factory:
        await seed_rows(
            factory, _channel(1, CHANNEL_1), _channel(2, CHANNEL_2)
        )
        async with factory() as session:
            bot = MemberBot({CHANNEL_1: "member", CHANNEL_2: "left"})
            status = await check_user_force_join(
                bot, session, 555, bypass_cache=True
            )
    assert [joined for _, joined in status.results] == [True, False]
    assert status.all_joined is False
    assert status.missing_titles == ["Channel 2"]

    rich = build_force_join_gate_rich(status)
    assert isinstance(rich, InputRichMessage)
    heading, table, footer = rich.blocks
    assert isinstance(heading, InputRichBlockSectionHeading)
    assert "JOIN REQUIRED" in _rich_text(heading.text)
    assert isinstance(table, InputRichBlockTable)
    assert table.is_bordered is True
    assert len(table.cells) == 2
    assert "Channel 1" in _rich_text(table.cells[0][0].text)
    assert "Channel 2" in _rich_text(table.cells[1][0].text)
    assert "Verified" in _rich_text(table.cells[0][1].text)
    assert "Not Joined" in _rich_text(table.cells[1][1].text)
    assert isinstance(footer, InputRichBlockBlockQuotation)

    rows = force_join_gate_keyboard(status).inline_keyboard
    assert rows[0][0].text == "Channel 1 • Verified"
    assert rows[0][0].url == "https://t.me/channel1"
    assert rows[0][0].style == "success"
    assert rows[1][0].text == "Join Channel 2"
    assert rows[1][0].url == "https://t.me/channel2"
    assert rows[1][0].style == "primary"
    assert rows[2][0].callback_data == "fj:verify"
    assert rows[2][0].style == "success"
    assert all(
        button.style in {"primary", "success", "danger"}
        for row in rows
        for button in row
    )


@pytest.mark.asyncio
async def test_verify_callback_unlocks_and_sends_welcome(bot_settings) -> None:
    invalidate_force_join_cache()
    async with sqlite_factory() as factory:
        await seed_rows(
            factory, _user(), _channel(1, CHANNEL_1), _channel(2, CHANNEL_2)
        )
        async with factory() as session:
            user = await session.get(User, 555)
            bot = MemberBot({CHANNEL_1: "member", CHANNEL_2: "administrator"})
            msg, edits = make_editable_message(chat_id=555)
            callback, answered = make_callback(
                "fj:verify", user_id=555, message=msg
            )
            await user_fj.cb_verify_force_join(
                callback,
                state=FakeState(),
                session=session,
                user=user,
                settings=bot_settings,
                bot=bot,
            )
            assert answered[-1]["text"] == "✅ Verified! Welcome!"
            assert any("ᴡᴇʟᴄᴏᴍᴇ" in item["text"] for item in edits)
            assert any(
                item.get("reply_markup") is not None for item in edits
            )


@pytest.mark.asyncio
async def test_verify_callback_still_missing_refreshes_gate(
    bot_settings, monkeypatch
) -> None:
    invalidate_force_join_cache()
    refreshed: list[ForceJoinStatus] = []

    async def fake_gate(message, status):
        refreshed.append(status)

    monkeypatch.setattr(user_fj, "send_force_join_gate", fake_gate)
    async with sqlite_factory() as factory:
        await seed_rows(
            factory, _user(), _channel(1, CHANNEL_1), _channel(2, CHANNEL_2)
        )
        async with factory() as session:
            user = await session.get(User, 555)
            bot = MemberBot({CHANNEL_1: "member", CHANNEL_2: "left"})
            msg, _ = make_editable_message(chat_id=555)
            callback, answered = make_callback(
                "fj:verify", user_id=555, message=msg
            )
            await user_fj.cb_verify_force_join(
                callback,
                state=FakeState(),
                session=session,
                user=user,
                settings=bot_settings,
                bot=bot,
            )
            assert answered[-1]["show_alert"] is True
            assert "Channel 2" in answered[-1]["text"]
            assert "<tg-emoji" not in answered[-1]["text"]
            assert len(refreshed) == 1
            assert refreshed[0].all_joined is False


@pytest.mark.asyncio
async def test_api_errors_are_treated_as_not_joined_not_crash() -> None:
    invalidate_force_join_cache()
    async with sqlite_factory() as factory:
        await seed_rows(factory, _channel(1, CHANNEL_1))
        async with factory() as session:
            error = TelegramBadRequest(
                method=GetChatMember(chat_id=CHANNEL_1, user_id=555),
                message="Bad Request: chat not found",
            )
            status = await check_user_force_join(
                MemberBot({CHANNEL_1: error}),
                session,
                555,
                bypass_cache=True,
            )
    assert status.all_joined is False
    assert status.results[0][1] is False


@pytest.mark.asyncio
async def test_start_with_referral_links_before_force_join_gate(
    bot_settings, monkeypatch
) -> None:
    invalidate_force_join_cache()
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _user(111, "Alice Referrer"),
            _user(222, "Bob New"),
            _channel(1, CHANNEL_1),
        )
        async with factory() as session:
            new_user = await session.get(User, 222)
            gated: list[ForceJoinStatus] = []

            async def fake_gate(message, status):
                gated.append(status)

            monkeypatch.setattr(menu_handler, "send_force_join_gate", fake_gate)
            message, sent = make_message("/start ref_111", user_id=222)
            await menu_handler.cmd_start(
                message,
                FakeState(),
                session,
                new_user,
                bot_settings,
                is_new_user=True,
                command=SimpleNamespace(args="ref_111"),
                bot=MemberBot({CHANNEL_1: "left"}),
            )
            await session.refresh(new_user)
            assert new_user.referred_by_id == 111
            assert len(gated) == 1
            assert gated[0].all_joined is False
            # Referral notice only; the welcome flow is gated.
            assert len(sent) == 1
            assert "Alice Referrer" in sent[0]["text"]


def test_force_join_validation_helpers() -> None:
    assert admin_fj.validate_chat_id("-1001234567890") == "-1001234567890"
    assert admin_fj.validate_chat_id("@mychannel") == "@mychannel"
    assert admin_fj.validate_chat_id("abc") is None
    assert admin_fj.validate_chat_id("-200123") is None
    assert admin_fj.validate_invite_url("https://t.me/x") == "https://t.me/x"
    assert admin_fj.validate_invite_url("http://t.me/x") == "http://t.me/x"
    assert admin_fj.validate_invite_url("https://example.com") is None


@pytest.mark.asyncio
async def test_admin_force_join_crud_flow() -> None:
    invalidate_force_join_cache()
    async with sqlite_factory() as factory:
        async with factory() as session:
            msg, _ = make_editable_message(chat_id=111)
            cb, _ = make_callback("adm:fj", user_id=111, message=msg)
            state = FakeState()
            await admin_fj.cb_force_join(cb, state=state, session=session)

            add_msg, _ = make_editable_message(chat_id=111)
            add_cb, _ = make_callback("adm:fj:add", user_id=111, message=add_msg)
            await admin_fj.cb_force_join_add(add_cb, state=state)
            assert state.state == admin_fj.AdminForceJoinStates.adding_title

            title, _ = make_message("Official Channel", user_id=111)
            await admin_fj.add_title_input(title, state=state)
            chat_msg, chat_sent = make_message("-1001234567890", user_id=111)
            await admin_fj.add_chat_id_input(chat_msg, state=state)
            assert "Step 3/3" in chat_sent[-1]["text"]
            url, _ = make_message("https://t.me/official", user_id=111)
            await admin_fj.add_invite_url_input(url, state=state, session=session)
            channels = await force_join_repo.list_all(session)
            assert len(channels) == 1
            channel = channels[0]
            assert channel.title == "Official Channel"
            assert channel.chat_id == "-1001234567890"
            assert channel.invite_url == "https://t.me/official"
            assert channel.is_active is True

            view_msg, _ = make_editable_message(chat_id=111)
            view_cb, _ = make_callback(
                f"adm:fj:view:{channel.id}", user_id=111, message=view_msg
            )
            await admin_fj.cb_force_join_view(view_cb, state=state, session=session)

            edit_msg, _ = make_editable_message(chat_id=111)
            edit_cb, _ = make_callback(
                f"adm:fj:et:{channel.id}", user_id=111, message=edit_msg
            )
            await admin_fj.cb_edit_title(edit_cb, state=state)
            new_title, _ = make_message("Renamed Channel", user_id=111)
            await admin_fj.edit_title_input(new_title, state=state, session=session)
            assert (await force_join_repo.get(session, channel.id)).title == (
                "Renamed Channel"
            )

            toggle_msg, _ = make_editable_message(chat_id=111)
            toggle_cb, _ = make_callback(
                f"adm:fj:t:{channel.id}", user_id=111, message=toggle_msg
            )
            await admin_fj.cb_toggle_channel(toggle_cb, state=state, session=session)
            assert (await force_join_repo.get(session, channel.id)).is_active is False

            chat_edit_msg, _ = make_editable_message(chat_id=111)
            chat_edit_cb, _ = make_callback(
                f"adm:fj:ec:{channel.id}", user_id=111, message=chat_edit_msg
            )
            await admin_fj.cb_edit_chat(chat_edit_cb, state=state)
            new_chat, _ = make_message("@newchannel", user_id=111)
            await admin_fj.edit_chat_input(new_chat, state=state, session=session)
            assert (await force_join_repo.get(session, channel.id)).chat_id == (
                "@newchannel"
            )

            url_edit_msg, _ = make_editable_message(chat_id=111)
            url_edit_cb, _ = make_callback(
                f"adm:fj:eu:{channel.id}", user_id=111, message=url_edit_msg
            )
            await admin_fj.cb_edit_url(url_edit_cb, state=state)
            new_url, _ = make_message("http://t.me/new", user_id=111)
            await admin_fj.edit_url_input(new_url, state=state, session=session)
            assert (await force_join_repo.get(session, channel.id)).invite_url == (
                "http://t.me/new"
            )

            del_msg, _ = make_editable_message(chat_id=111)
            del_cb, _ = make_callback(
                f"adm:fj:d:{channel.id}", user_id=111, message=del_msg
            )
            await admin_fj.cb_delete_channel(del_cb, state=state, session=session)
            confirm_msg, _ = make_editable_message(chat_id=111)
            confirm_cb, _ = make_callback(
                f"adm:fj:dk:{channel.id}", user_id=111, message=confirm_msg
            )
            await admin_fj.cb_delete_channel_confirm(
                confirm_cb, state=state, session=session
            )
            assert await force_join_repo.list_all(session) == []


def test_force_join_keyboards_are_fully_colored() -> None:
    channel = _channel(1, CHANNEL_1)
    markups = [
        force_join_hub_keyboard([channel]),
        force_join_detail_keyboard(channel),
        force_join_delete_confirm_keyboard(channel.id),
        force_join_cancel_keyboard(),
        force_join_gate_keyboard(
            ForceJoinStatus(results=((channel, False),), all_joined=False)
        ),
    ]
    for markup in markups:
        for row in markup.inline_keyboard:
            for button in row:
                assert button.style in {"primary", "success", "danger"}
