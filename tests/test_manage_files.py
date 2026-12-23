"""Manage Files: tracked uploads, live counts, export/delete and legacy clear."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.admin_bot import constants as c
from app.admin_bot.handlers import manage_files as files_handler
from app.admin_bot.keyboards.inline import files_hub_keyboard
from app.admin_bot.scope_guard import scope_for_callback
from app.db.models import Number, NumberStatus, Panel, User
from app.services import admin_rbac, file_stock_service, settings_service
from app.admin_bot.views import build_numbers_text
from tests.admin_helpers import seed_rows, sqlite_factory
from tests.helpers import FakeBot, FakeState, make_callback, make_editable_message, make_message


async def _seed_panels(factory):
    await seed_rows(
        factory,
        Panel(
            id=1,
            name="Lamix",
            provider_type="lamix",
            base_url="https://a.test",
            api_key_encrypted="encrypted",
            is_active=True,
        ),
        Panel(
            id=2,
            name="OffPanel",
            provider_type="unixsms",
            base_url="https://b.test",
            api_key_encrypted="encrypted",
            is_active=False,
        ),
        User(
            telegram_id=555,
            username="u",
            full_name="U",
            balance_bdt=Decimal("0"),
        ),
    )


@pytest.mark.asyncio
async def test_upload_tracks_inserted_msisdns_with_panel(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await _seed_panels(factory)
        async with factory() as session:
            settings = await settings_service.load_settings(session, app_settings)
            menu_msg, menu_edits = make_editable_message(chat_id=111)
            menu_cb, _ = make_callback(
                c.CB_FILES_UPLOAD, user_id=111, message=menu_msg
            )
            state = FakeState()
            await files_handler.cb_files_upload(
                menu_cb, state=state, session=session, settings=settings
            )
            labels = [
                button.text
                for row in menu_edits[-1]["reply_markup"].inline_keyboard
                for button in row
            ]
            assert "Lamix" in labels
            assert "Any Panel (Unbound)" in labels
            assert "OffPanel" not in labels

            state.data.update(
                {
                    "file_panel_id": 1,
                    "file_panel_name": "Lamix",
                    "file_range_name": "Range A",
                    "file_service_name": "Facebook",
                }
            )
            state.state = files_handler.FileUploadStates.waiting_numbers
            numbers_msg, sent = make_message(
                "01711111111, 01722222222", user_id=111
            )
            await files_handler.files_numbers_input(
                numbers_msg,
                state=state,
                session=session,
                settings=settings,
                bot=FakeBot(),
            )
            loaded = await settings_service.load_settings(session, app_settings)
            assert len(loaded.uploaded_files) == 1
            meta = next(iter(loaded.uploaded_files.values()))
            assert meta["panel_id"] == 1
            assert set(meta["msisdns"]) == {"01711111111", "01722222222"}
            stored = (
                await session.scalars(
                    select(Number).where(Number.panel_id == 1)
                )
            ).all()
            assert {row.msisdn for row in stored} == {
                "01711111111",
                "01722222222",
            }
            assert "File uploaded" in sent[0]["text"]


@pytest.mark.asyncio
async def test_file_operations_preserve_locked_and_other_stock(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await _seed_panels(factory)
        await seed_rows(
            factory,
            Number(
                id=50,
                panel_id=1,
                msisdn="01799999999",
                range_name="Other",
                range_id="other",
                status=NumberStatus.AVAILABLE,
                service_name="Facebook",
            ),
        )
        async with factory() as session:
            settings = await settings_service.load_settings(session, app_settings)
            state = FakeState(
                {
                    "file_panel_id": 1,
                    "file_panel_name": "Lamix",
                    "file_range_name": "Range A",
                    "file_service_name": "Facebook",
                },
                state=files_handler.FileUploadStates.waiting_numbers,
            )
            numbers_msg, _ = make_message(
                "01711111111, 01722222222", user_id=111
            )
            await files_handler.files_numbers_input(
                numbers_msg,
                state=state,
                session=session,
                settings=settings,
                bot=FakeBot(),
            )
            loaded = await settings_service.load_settings(session, app_settings)
            file_id, meta = next(iter(loaded.uploaded_files.items()))

            one = (
                await session.scalars(
                    select(Number).where(Number.msisdn == "01711111111")
                )
            ).one()
            one.status = NumberStatus.LOCKED
            one.locked_by_user_id = 555
            await session.commit()

            available, locked = await file_stock_service.file_live_counts(
                session, meta
            )
            assert (available, locked) == (1, 1)

            service_msg, _ = make_editable_message(chat_id=111)
            service_cb, _ = make_callback(
                f"{c.CB_FILES_SERVICE_SET_PREFIX}{file_id}:1",
                user_id=111,
                message=service_msg,
            )
            await files_handler.cb_file_service_set(
                service_cb,
                session=session,
                settings=loaded,
                app_settings=app_settings,
            )
            available_row = (
                await session.scalars(
                    select(Number).where(Number.msisdn == "01722222222")
                )
            ).one()
            locked_row = await session.get(Number, one.id)
            assert available_row.service_name == "WhatsApp"
            assert locked_row.service_name == "Facebook"

            remaining = await file_stock_service.export_remaining(session, meta)
            assert remaining == ["01722222222"]

            confirm_msg, _ = make_editable_message(chat_id=111)
            confirm_cb, _ = make_callback(
                f"{c.CB_FILES_DELETE_CONFIRM_PREFIX}{file_id}",
                user_id=111,
                message=confirm_msg,
            )
            loaded = await settings_service.load_settings(session, app_settings)
            await files_handler.cb_file_delete_confirm(
                confirm_cb,
                session=session,
                settings=loaded,
                app_settings=app_settings,
            )
            fresh = await settings_service.load_settings(session, app_settings)
            assert file_id not in fresh.uploaded_files
            assert (
                await session.scalars(
                    select(Number).where(Number.msisdn == "01722222222")
                )
            ).all() == []
            preserved = (
                await session.scalars(
                    select(Number).where(Number.msisdn == "01711111111")
                )
            ).one()
            assert preserved.status == NumberStatus.LOCKED
            assert await session.get(Number, 50) is not None


@pytest.mark.asyncio
async def test_clear_legacy_only_removes_untracked_available(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await _seed_panels(factory)
        await seed_rows(
            factory,
            Number(
                id=60,
                panel_id=None,
                msisdn="01760000000",
                range_name="Legacy",
                range_id=None,
                status=NumberStatus.AVAILABLE,
            ),
            Number(
                id=61,
                panel_id=None,
                msisdn="01760000001",
                range_name="Legacy",
                range_id=None,
                status=NumberStatus.LOCKED,
                locked_by_user_id=555,
            ),
        )
        async with factory() as session:
            settings = await settings_service.load_settings(session, app_settings)
            msg, _ = make_editable_message(chat_id=111)
            cb, _ = make_callback(
                c.CB_FILES_CLEAR_CONFIRM, user_id=111, message=msg
            )
            await files_handler.cb_clear_legacy_confirm(
                cb, session=session, settings=settings
            )
            assert await session.get(Number, 60) is None
            assert (await session.get(Number, 61)).status == NumberStatus.LOCKED


def test_files_ui_styles_labels_and_rbac(app_settings) -> None:
    from app.services.settings_service import BotSettings

    settings = BotSettings(
        otp_reward_bdt=Decimal("2"),
        min_withdraw_bdt=Decimal("50"),
        welcome_message="w",
        otp_group_id=None,
        maintenance_mode=False,
        credit_on_pending=True,
        enabled_services=("Facebook",),
        admin_ids=(111, 222),
    )
    markup = files_hub_keyboard([("abcd1234", "File A (5)")], True)
    assert all(
        button.style in {"primary", "success", "danger"}
        for row in markup.inline_keyboard
        for button in row
    )
    assert scope_for_callback(c.CB_FILES) == "numbers"
    assert scope_for_callback(c.CB_FILES_EXPORT_PREFIX + "abcd1234") == "numbers"
    numbers_admin = replace(
        settings,
        dynamic_admins={
            "999": {
                "label": "",
                "scopes": ["numbers"],
                "is_superadmin": False,
                "added_by": 111,
                "added_at": "",
            },
            "998": {
                "label": "",
                "scopes": ["support"],
                "is_superadmin": False,
                "added_by": 111,
                "added_at": "",
            },
        },
    )
    assert admin_rbac.has_scope(app_settings, numbers_admin, 999, "numbers")
    assert not admin_rbac.has_scope(app_settings, numbers_admin, 998, "numbers")

    numbers_text = build_numbers_text(
        settings, None, [("Lamix", 10, True)], 3, None, 1
    )
    assert "Files: 3 (1 file(s))" in numbers_text
    assert "Manual/Legacy" not in numbers_text
