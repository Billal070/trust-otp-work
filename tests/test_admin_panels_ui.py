"""Admin Manage Panels UI: grid, overview, control card and add FSM."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from aiogram.types import Chat, Message, User as TgUser

from app.admin_bot.handlers import panels as panels_handler
from app.admin_bot.keyboards.inline import (
    settings_keyboard,
)
from app.admin_bot.states import AdminPanelStates
from app.db.models import Panel
from app.providers.base import (
    BasePanelProvider,
    ConnectionTestResult,
    PollResult,
)
from app.providers.registry import register_provider
from app.security.crypto import decrypt_secret, encrypt_secret
from tests.admin_helpers import seed_rows, sqlite_factory
from tests.helpers import FakeState, make_callback, make_editable_message

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


class _DummyPanelProvider(BasePanelProvider):
    instances: list = []

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.closed = False
        self.tested = False
        type(self).instances.append(self)

    async def test_connection(self) -> ConnectionTestResult:
        self.tested = True
        return ConnectionTestResult(ok=True, message="ok", latency_ms=12)

    async def fetch_numbers(self):
        return []

    async def poll_otps(self, cursor):
        return PollResult(otps=[], next_cursor=cursor)

    async def close(self) -> None:
        self.closed = True


def _deletable_message(text: str):
    deleted: list[bool] = []

    class DeletableMessage(Message):
        async def delete(self):
            deleted.append(True)
            return True

        async def answer(self, content: str, **kwargs):
            return None

    message = DeletableMessage(
        message_id=1,
        date=NOW,
        chat=Chat(id=111, type="private"),
        from_user=TgUser(id=111, is_bot=False, first_name="Admin"),
        text=text,
    )
    return message, deleted


def _panel(panel_id: int, name: str, active: bool = True) -> Panel:
    return Panel(
        id=panel_id,
        name=name,
        provider_type="lamix",
        base_url="https://panel.test",
        api_key_encrypted=encrypt_secret("super-secret-key-1234"),
        is_active=active,
        poll_cursor="cursor-123456789",
        updated_at=NOW,
    )


def test_settings_keyboard_is_two_column_grid_with_manage_panels(
    bot_settings,
) -> None:
    markup = settings_keyboard(bot_settings)
    assert all(len(row) <= 2 for row in markup.inline_keyboard)
    assert all(
        button.style in {"primary", "success", "danger"}
        for row in markup.inline_keyboard
        for button in row
    )
    callbacks = [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
    ]
    assert "adm:panels" in callbacks
    back = markup.inline_keyboard[-1][0]
    assert back.text == "Back"
    assert back.icon_custom_emoji_id == "6206505206197261313"


@pytest.mark.asyncio
async def test_manage_panels_overview_and_control_card_masks_key() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _panel(1, "Lamix", True), _panel(2, "Backup", False))
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, _ = make_callback("adm:panels", user_id=111, message=msg)
            await panels_handler.cb_panels(cb, state=FakeState(), session=session)
            text = edits[-1]["text"]
            assert "Total Panels:</b> 2" in text
            assert "Active:</b> 1" in text
            assert "Inactive:</b> 1" in text
            rows = edits[-1]["reply_markup"].inline_keyboard
            assert all(len(row) <= 2 for row in rows)
            assert all(
                button.style in {"primary", "success", "danger"}
                for row in rows
                for button in row
            )

            card_msg, card_edits = make_editable_message(chat_id=111)
            card_cb, _ = make_callback(
                "adm:panel:view:1", user_id=111, message=card_msg
            )
            await panels_handler.cb_view_panel(
                card_cb, state=FakeState(), session=session
            )
            card = card_edits[-1]["text"]
            assert "****1234" in card
            assert "super-secret-key-1234" not in card
            assert "https://panel.test" in card
            assert "cursor-123456789" in card
            assert "BD" in card
            card_rows = card_edits[-1]["reply_markup"].inline_keyboard
            assert all(len(row) <= 2 for row in card_rows)
            assert all(
                button.style in {"primary", "success", "danger"}
                for row in card_rows
                for button in row
            )


@pytest.mark.asyncio
async def test_add_panel_fsm_deletes_key_encrypts_and_tests(monkeypatch) -> None:
    register_provider("dummy_panel")(_DummyPanelProvider)
    _DummyPanelProvider.instances.clear()
    async with sqlite_factory() as factory:
        async with factory() as session:
            state = FakeState()
            add_msg, add_edits = make_editable_message(chat_id=111)
            add_cb, _ = make_callback(
                "adm:panel:add", user_id=111, message=add_msg
            )
            await panels_handler.cb_add_panel(add_cb, state=state)
            provider_callbacks = [
                b.callback_data
                for row in add_edits[-1]["reply_markup"].inline_keyboard
                for b in row
                if b.callback_data
            ]
            assert "adm:panel:new:lamix" in provider_callbacks
            assert "adm:panel:new:dummy_panel" in provider_callbacks

            select_msg, _ = make_editable_message(chat_id=111)
            select_cb, _ = make_callback(
                "adm:panel:new:dummy_panel", user_id=111, message=select_msg
            )
            await panels_handler.cb_new_provider(select_cb, state=state)
            assert state.state == AdminPanelStates.adding_name

            name_msg, _ = (lambda: (SimpleNamespace(text="Dummy Panel", answer=lambda *a, **k: _none()), None))()
            await panels_handler.add_name_input(name_msg, state=state, session=session)
            assert state.state == AdminPanelStates.adding_url

            bad_url = SimpleNamespace(text="not-a-url", answer=lambda *a, **k: _none())
            await panels_handler.add_url_input(bad_url, state=state)
            assert state.state == AdminPanelStates.adding_url

            good_url = SimpleNamespace(text="https://dummy.test", answer=lambda *a, **k: _none())
            await panels_handler.add_url_input(good_url, state=state)
            assert state.state == AdminPanelStates.adding_api_key

            key_message, deleted = _deletable_message("my-new-secret-key")
            await panels_handler.add_api_key_input(
                key_message, state=state, session=session
            )
            assert deleted == [True]
            panel = (
                await session.scalars(
                    select(Panel).where(Panel.name == "Dummy Panel")
                )
            ).one()
            assert panel.api_key_encrypted != "my-new-secret-key"
            assert decrypt_secret(panel.api_key_encrypted) == "my-new-secret-key"
            assert _DummyPanelProvider.instances[-1].tested is True
            assert _DummyPanelProvider.instances[-1].closed is True


async def _none():
    return None
