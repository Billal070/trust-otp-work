"""Admin Manage Panels UI: grid, overview, control card and add FSM."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from aiogram.types import Chat, Message, User as TgUser

from app.admin_bot.handlers import panels as panels_handler
from app.admin_bot.keyboards.inline import (
    settings_keyboard,
)
from app.admin_bot.states import AdminPanelStates
from app.db.models import Number, Panel
from app.db.repositories import panel_repo
from app.providers.base import (
    BasePanelProvider,
    ConnectionTestResult,
    PollResult,
)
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


def _panel(
    panel_id: int,
    name: str,
    active: bool = True,
    *,
    provider_type: str = "lamix",
    extra_config: str | None = None,
) -> Panel:
    return Panel(
        id=panel_id,
        name=name,
        provider_type=provider_type,
        base_url="https://panel.test",
        api_key_encrypted=encrypt_secret("super-secret-key-1234"),
        is_active=active,
        poll_cursor="cursor-123456789",
        extra_config=extra_config,
        updated_at=NOW,
    )


@pytest.mark.asyncio
async def test_auto_captcha_section_and_dummy_plugin() -> None:
    from app.providers.registry import PROVIDER_REGISTRY, register_provider

    class _AutoDummy(_DummyPanelProvider):
        display_name = "Dummy"
        panel_category = "auto_captcha"

    register_provider("dummy_auto")(_AutoDummy)
    try:
        async with sqlite_factory() as factory:
            await seed_rows(
                factory,
                _panel(1, "Lamix", True),
                _panel(2, "Unix", True),
                _panel(3, "Hadi", True, provider_type="hadisms"),
            )
            async with factory() as session:
                auto_msg, auto_edits = make_editable_message(chat_id=111)
                auto_cb, _ = make_callback(
                    "adm:panels:auto", user_id=111, message=auto_msg
                )
                await panels_handler.cb_auto_captcha_panels(
                    auto_cb, state=FakeState(), session=session
                )
                auto_labels = [
                    b.text
                    for row in auto_edits[-1]["reply_markup"].inline_keyboard
                    for b in row
                ]
                assert "HadiSMS Control" in auto_labels
                assert "Dummy Control" in auto_labels
                assert "Lamix Control" not in auto_labels

                bd_msg, bd_edits = make_editable_message(chat_id=111)
                bd_cb, _ = make_callback(
                    "adm:panels:bd", user_id=111, message=bd_msg
                )
                await panels_handler.cb_bangladesh_panels(
                    bd_cb, state=FakeState(), session=session
                )
                bd_labels = [
                    b.text
                    for row in bd_edits[-1]["reply_markup"].inline_keyboard
                    for b in row
                ]
                assert "Lamix Control" in bd_labels
                assert "UnixSMS Control" in bd_labels
                assert "PS Call Control" in bd_labels
                assert "HadiSMS Control" not in bd_labels
                assert "Dummy Control" not in bd_labels

                hadi_msg, hadi_edits = make_editable_message(chat_id=111)
                hadi_cb, _ = make_callback(
                    "adm:panel:ctl:hadisms", user_id=111, message=hadi_msg
                )
                await panels_handler.cb_provider_control(
                    hadi_cb, state=FakeState(), session=session
                )
                hadi_back = hadi_edits[-1]["reply_markup"].inline_keyboard[-1][0]
                assert hadi_back.callback_data == "adm:panels:auto"

                lamix_msg, lamix_edits = make_editable_message(chat_id=111)
                lamix_cb, _ = make_callback(
                    "adm:panel:ctl:lamix", user_id=111, message=lamix_msg
                )
                await panels_handler.cb_provider_control(
                    lamix_cb, state=FakeState(), session=session
                )
                lamix_back = lamix_edits[-1]["reply_markup"].inline_keyboard[-1][0]
                assert lamix_back.callback_data == "adm:panels:bd"
    finally:
        PROVIDER_REGISTRY.pop("dummy_auto", None)


@pytest.mark.asyncio
async def test_entries_uses_one_batch_panel_query(monkeypatch) -> None:
    from app.providers.registry import list_registered_providers

    calls: list[list[str]] = []

    async def batch(session, provider_types):
        calls.append(list(provider_types))
        return []

    async def single(session, provider_type):  # pragma: no cover - must not run
        raise AssertionError("per-provider query must not be used")

    monkeypatch.setattr(panel_repo, "get_by_provider_types", batch)
    monkeypatch.setattr(panel_repo, "get_by_provider_type", single)
    async with sqlite_factory() as factory:
        async with factory() as session:
            entries = await panels_handler._entries(session)
    assert len(calls) == 1
    assert calls[0] == [entry[0] for entry in list_registered_providers()]
    assert [entry[0] for entry in entries] == calls[0]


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
    assert "adm:panels" not in callbacks
    back = markup.inline_keyboard[-1][0]
    assert back.text == "Back"
    assert back.icon_custom_emoji_id == "6206505206197261313"


@pytest.mark.asyncio
async def test_manage_panels_flow_and_control_card_masks_key() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _panel(1, "Lamix", True))
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, _ = make_callback("adm:panels", user_id=111, message=msg)
            await panels_handler.cb_panels(cb, state=FakeState(), session=session)
            text = edits[-1]["text"]
            assert "Providers:</b> 4" in text
            assert "Keys set:</b> 1" in text
            assert "Active:</b> 1" in text
            rows = edits[-1]["reply_markup"].inline_keyboard
            assert rows[0][0].text == "Bangladesh Panels"
            assert rows[0][1].text == "Auto Captcha Panels"
            assert rows[1][0].text == "Sync All"
            assert rows[-1][0].icon_custom_emoji_id == "6206505206197261313"
            assert rows[-1][0].callback_data == "adm:numbers"
            assert rows[0][0].icon_custom_emoji_id == "5447410659077661506"
            assert rows[0][1].icon_custom_emoji_id == "5895242866057286055"
            assert rows[1][0].icon_custom_emoji_id == "5895577117592128901"
            assert all(len(row) <= 2 for row in rows)

            bd_msg, bd_edits = make_editable_message(chat_id=111)
            bd_cb, _ = make_callback(
                "adm:panels:bd", user_id=111, message=bd_msg
            )
            await panels_handler.cb_bangladesh_panels(
                bd_cb, state=FakeState(), session=session
            )
            labels = [
                b.text for row in bd_edits[-1]["reply_markup"].inline_keyboard for b in row
            ]
            assert "Lamix Control" in labels
            assert "UnixSMS Control" in labels
            provider_buttons = {
                b.text: b
                for row in bd_edits[-1]["reply_markup"].inline_keyboard[:-1]
                for b in row
            }
            assert provider_buttons["Lamix Control"].style == "primary"
            assert provider_buttons["Lamix Control"].icon_custom_emoji_id == "5447410659077661506"
            assert provider_buttons["UnixSMS Control"].style == "danger"
            assert provider_buttons["UnixSMS Control"].icon_custom_emoji_id == "5447410659077661506"

            card_msg, card_edits = make_editable_message(chat_id=111)
            card_cb, _ = make_callback(
                "adm:panel:ctl:lamix", user_id=111, message=card_msg
            )
            await panels_handler.cb_provider_control(
                card_cb, state=FakeState(), session=session
            )
            card = card_edits[-1]["text"]
            assert "Lamix Control Panel" in card
            assert "****1234" in card
            assert "super-secret-key-1234" not in card
            assert "https://panel.test" in card
            assert "cursor-123456789" in card
            assert "BD" in card
            card_labels = [
                b.text for row in card_edits[-1]["reply_markup"].inline_keyboard for b in row
            ]
            for expected in ["Edit API Key", "Remove Key", "Turn OFF", "Test Connection", "Sync Numbers", "Back"]:
                assert expected in card_labels
            assert "Source:</b> <code>cdrs</code>" in card
            assert "Source: cdrs" in card_labels
            assert "Edit URL" not in card_labels
            assert "Delete Panel" not in card_labels
            assert all(
                b.style in {"primary", "success", "danger"}
                for row in card_edits[-1]["reply_markup"].inline_keyboard
                for b in row
            )

            unset_msg, unset_edits = make_editable_message(chat_id=111)
            unset_cb, _ = make_callback(
                "adm:panel:ctl:unixsms", user_id=111, message=unset_msg
            )
            await panels_handler.cb_provider_control(
                unset_cb, state=FakeState(), session=session
            )
            unset_text = unset_edits[-1]["text"]
            assert "Not Set" in unset_text
            assert "Source:" not in unset_text
            unset_labels = [
                b.text for row in unset_edits[-1]["reply_markup"].inline_keyboard for b in row
            ]
            assert "Set API Key" in unset_labels
            assert "Back" in unset_labels


@pytest.mark.asyncio
async def test_set_and_remove_key_with_empty_key_guards(monkeypatch) -> None:
    _DummyPanelProvider.instances.clear()

    def fake_provider(panel):
        return _DummyPanelProvider(
            panel_id=panel.id,
            name=panel.name,
            base_url=panel.base_url,
            api_key="dummy",
        )

    monkeypatch.setattr(panels_handler, "get_provider_for_panel", fake_provider)
    async with sqlite_factory() as factory:
        async with factory() as session:
            state = FakeState()
            key_menu_msg, _ = make_editable_message(chat_id=111)
            key_menu_cb, _ = make_callback(
                "adm:panel:key:unixsms", user_id=111, message=key_menu_msg
            )
            await panels_handler.cb_set_key(key_menu_cb, state=state, session=session)
            assert state.state == AdminPanelStates.setting_key

            key_message, deleted = _deletable_message("my-new-secret-key-1234")
            await panels_handler.key_input(key_message, state=state, session=session)
            assert deleted == [True]
            panel = await panel_repo.get_by_provider_type(session, "unixsms")
            assert panel is not None
            assert panel.api_key_encrypted != "my-new-secret-key-1234"
            assert decrypt_secret(panel.api_key_encrypted) == "my-new-secret-key-1234"
            assert panel.is_active is True
            assert _DummyPanelProvider.instances[-1].tested is True
            assert _DummyPanelProvider.instances[-1].closed is True

            # Keep cursor and existing number FK when removing the key.
            panel.poll_cursor = "keep-me"
            session.add(
                Number(
                    id=50,
                    msisdn="8801700000050",
                    range_name="Keep",
                    range_id="keep",
                    status="available",
                    panel_id=panel.id,
                )
            )
            await session.commit()

            remove_msg, _ = make_editable_message(chat_id=111)
            remove_cb, _ = make_callback(
                "adm:panel:rm:unixsms", user_id=111, message=remove_msg
            )
            await panels_handler.cb_remove_key(remove_cb, state=FakeState(), session=session)
            confirm_msg, confirm_edits = make_editable_message(chat_id=111)
            confirm_cb, _ = make_callback(
                "adm:panel:rmok:unixsms", user_id=111, message=confirm_msg
            )
            await panels_handler.cb_remove_key_confirm(
                confirm_cb, state=FakeState(), session=session
            )
            panel = await panel_repo.get_by_provider_type(session, "unixsms")
            assert panel.api_key_encrypted == ""
            assert panel.is_active is False
            assert panel.poll_cursor == "keep-me"
            assert (await session.get(Number, 50)).panel_id == panel.id
            assert "Not Set" in confirm_edits[-1]["text"]

            with pytest.raises(ValueError):
                from app.providers.registry import get_provider_for_panel as real_get

                real_get(panel)

            # Toggle is blocked without a key.
            toggle_msg, _ = make_editable_message(chat_id=111)
            toggle_cb, toggle_answered = make_callback(
                f"adm:panel:t:{panel.id}", user_id=111, message=toggle_msg
            )
            await panels_handler.cb_toggle_panel(
                toggle_cb, state=FakeState(), session=session
            )
            assert toggle_answered[-1]["show_alert"] is True
            assert "Please set an API key first." in toggle_answered[-1]["text"]


@pytest.mark.asyncio
async def test_unixsms_filter_toggle_persists_and_lamix_has_no_filter() -> None:
    import json

    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _panel(1, "Lamix", True),
            _panel(
                2,
                "Unix",
                True,
                provider_type="unixsms",
                extra_config="{}",
            ),
        )
        async with factory() as session:
            msg, edits = make_editable_message(chat_id=111)
            cb, _ = make_callback(
                "adm:panel:ctl:unixsms", user_id=111, message=msg
            )
            await panels_handler.cb_provider_control(
                cb, state=FakeState(), session=session
            )
            text = edits[-1]["text"]
            assert "Sync Filter:</b> Available" in text
            labels = [
                b.text for row in edits[-1]["reply_markup"].inline_keyboard for b in row
            ]
            assert "Sync Numbers" in labels
            assert "Filter: Available" in labels

            toggle_msg, toggle_edits = make_editable_message(chat_id=111)
            toggle_cb, _ = make_callback(
                "adm:panel:filter:unixsms", user_id=111, message=toggle_msg
            )
            await panels_handler.cb_toggle_filter(
                toggle_cb, state=FakeState(), session=session
            )
            panel = await panel_repo.get_by_provider_type(session, "unixsms")
            assert json.loads(panel.extra_config)["allocation_filter"] == "all"
            assert "Sync Filter:</b> All" in toggle_edits[-1]["text"]
            toggle_labels = [
                b.text
                for row in toggle_edits[-1]["reply_markup"].inline_keyboard
                for b in row
            ]
            assert "Filter: All" in toggle_labels

            lamix_msg, lamix_edits = make_editable_message(chat_id=111)
            lamix_cb, _ = make_callback(
                "adm:panel:ctl:lamix", user_id=111, message=lamix_msg
            )
            await panels_handler.cb_provider_control(
                lamix_cb, state=FakeState(), session=session
            )
            lamix_labels = [
                b.text
                for row in lamix_edits[-1]["reply_markup"].inline_keyboard
                for b in row
            ]
            assert all("Filter:" not in label for label in lamix_labels)


@pytest.mark.asyncio
async def test_sync_reports_fetched_and_new_counts_with_available_hint(
    monkeypatch,
) -> None:
    from app.services.panel_sync import PanelSyncResult

    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            _panel(
                1,
                "Unix",
                True,
                provider_type="unixsms",
                extra_config='{"allocation_filter": "available"}',
            ),
        )
        async with factory() as session:
            panel = await panel_repo.get_by_provider_type(session, "unixsms")

            async def fake_sync(panel, session):
                return PanelSyncResult(fetched=50, added=12)

            monkeypatch.setattr(panels_handler, "sync_panel_numbers", fake_sync)
            msg, edits = make_editable_message(chat_id=111)
            cb, _ = make_callback(
                f"adm:panel:sync:{panel.id}", user_id=111, message=msg
            )
            await panels_handler.cb_sync_panel(
                cb, state=FakeState(), session=session
            )
            assert "50 fetched (12 new)" in edits[-1]["text"]

            async def empty_sync(panel, session):
                return PanelSyncResult(fetched=0, added=0)

            monkeypatch.setattr(panels_handler, "sync_panel_numbers", empty_sync)
            msg2, edits2 = make_editable_message(chat_id=111)
            cb2, _ = make_callback(
                f"adm:panel:sync:{panel.id}", user_id=111, message=msg2
            )
            await panels_handler.cb_sync_panel(
                cb2, state=FakeState(), session=session
            )
            assert "0 fetched (0 new)" in edits2[-1]["text"]
            assert "Try switching Filter to All" in edits2[-1]["text"]
