"""Full-DB backup/restore fidelity, integrity and auto-backup dispatch."""

from __future__ import annotations

import gzip
import json
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.models import (
    BotSetting,
    Number,
    OTPLog,
    Panel,
    User,
    WithdrawRequest,
)
from app.security.crypto import encrypt_secret, reset_key_cache
from app.services import backup_service
from app.services.auto_backup import run_auto_backup_once
from app.services.settings_service import load_settings
from tests.admin_helpers import seed_rows, sqlite_factory

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


async def _seed(factory) -> None:
    await seed_rows(
        factory,
        User(
            telegram_id=555,
            username="tester",
            full_name="Test User",
            balance_bdt=Decimal("12.3456"),
        ),
        Panel(
            id=1,
            name="Lamix",
            provider_type="lamix",
            base_url="https://panel.test",
            api_key_encrypted=encrypt_secret("panel-secret"),
            is_active=True,
        ),
        Number(
            id=1,
            panel_id=1,
            msisdn="8801711111111",
            range_name="BD",
            range_id="r1",
            status="available",
        ),
        OTPLog(
            msisdn="8801711111111",
            cli="Facebook",
            content="code",
            api_time=NOW,
            api_status="cleared",
            user_id=555,
            panel_id=1,
            reward_bdt=Decimal("1.25"),
            credited_at=NOW,
        ),
        WithdrawRequest(
            id=1,
            user_id=555,
            method="bKash",
            account_info="01712345678",
            amount_bdt=Decimal("5.00"),
            status="pending",
            created_at=NOW,
        ),
        BotSetting(
            key="dynamic_admins",
            value=json.dumps(
                {
                    "999": {
                        "label": "Scoped",
                        "scopes": ["support"],
                        "is_superadmin": False,
                        "added_by": 111,
                        "added_at": "",
                    }
                }
            ),
        ),
        BotSetting(key="range_otp_rates", value='{"Range": "2.25"}'),
    )


@pytest.mark.asyncio
async def test_full_roundtrip_restores_rows_types_and_settings(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await _seed(factory)
        async with factory() as session:
            gz_bytes, summary = await backup_service.create_backup_bytes(session)
            assert gz_bytes.startswith(b"\x1f\x8b")
            assert summary["row_counts"]["users"] == 1

            # Wipe and mutate.
            for table in reversed(backup_service.Base.metadata.sorted_tables):
                await session.execute(table.delete())
            await session.commit()
            assert (await session.scalars(select(User))).all() == []

            result = await backup_service.restore_backup_bytes(gz_bytes, session)
            assert result["total_rows"] == summary["total_rows"]

        async with factory() as session:
            user = await session.get(User, 555)
            assert user.balance_bdt == Decimal("12.3456")
            panel = await session.get(Panel, 1)
            assert panel.api_key_encrypted
            log = (await session.scalars(select(OTPLog))).one()
            assert log.api_time.replace(tzinfo=timezone.utc) == NOW
            assert log.reward_bdt == Decimal("1.2500")
            settings = await load_settings(session, app_settings)
            assert settings.dynamic_admins["999"]["label"] == "Scoped"
            assert settings.range_otp_rates["Range"] == Decimal("2.25")


@pytest.mark.asyncio
async def test_integrity_rejects_corrupt_files_without_touching_db() -> None:
    async with sqlite_factory() as factory:
        await _seed(factory)
        async with factory() as session:
            gz_bytes, _ = await backup_service.create_backup_bytes(session)
            raw = json.loads(gzip.decompress(gz_bytes))
            raw["sha256"] = "0" * 64
            bad_checksum = gzip.compress(
                json.dumps(raw).encode(), compresslevel=6
            )
            before = len((await session.scalars(select(User))).all())
            for payload in (b"not-a-gzip", bad_checksum):
                with pytest.raises(ValueError):
                    await backup_service.inspect_backup_bytes(payload)
            assert len((await session.scalars(select(User))).all()) == before


@pytest.mark.asyncio
async def test_encryption_key_mismatch_sets_preview_warning(monkeypatch) -> None:
    async with sqlite_factory() as factory:
        await _seed(factory)
        async with factory() as session:
            gz_bytes, _ = await backup_service.create_backup_bytes(session)

    monkeypatch.setattr(
        "app.security.crypto.get_settings",
        lambda: SimpleNamespace(
            panel_encryption_key="different-key",
            user_bot_token="123456789:AAHtest-token-value",
        ),
    )
    reset_key_cache()
    try:
        preview = await backup_service.inspect_backup_bytes(gz_bytes)
        assert preview.encryption_key_warning is True
        assert preview.total_rows > 0
    finally:
        reset_key_cache()


@pytest.mark.asyncio
async def test_postgres_sequence_reset_runs_for_serial_columns(monkeypatch) -> None:
    executed: list[str] = []

    class FakeSession:
        async def scalar(self, stmt, params=None):
            if params and params.get("tbl") == "users":
                return "users_id_seq"
            return None

        async def execute(self, stmt, params=None):
            executed.append(str(stmt))
            return None

    reset = await backup_service._reset_postgres_sequences(FakeSession())
    assert any(item.startswith("users.") for item in reset)
    assert executed


class _BackupBot:
    def __init__(self):
        self.sent: list[int] = []

    async def send_document(self, chat_id, **kwargs):
        if chat_id == 222:
            raise RuntimeError("blocked")
        self.sent.append(chat_id)


@pytest.mark.asyncio
async def test_auto_backup_toggle_dispatch_once_per_24h(app_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            BotSetting(key="auto_backup_enabled", value="true"),
        )
        bot = _BackupBot()
        assert (
            await run_auto_backup_once(
                bot, factory, app_settings, now=NOW
            )
            is True
        )
        assert bot.sent == [app_settings.admin_ids[0]]
        # A second run inside 24h is skipped and does not crash on the
        # blocked owner.
        assert (
            await run_auto_backup_once(
                bot, factory, app_settings, now=NOW
            )
            is False
        )


def test_backup_keyboard_builders_use_valid_argument_order() -> None:
    from app.admin_bot.keyboards.inline import (
        backup_cancel_keyboard,
        backup_hub_keyboard,
        restore_preview_keyboard,
    )

    markups = [
        backup_hub_keyboard(True),
        backup_hub_keyboard(False),
        restore_preview_keyboard(),
        backup_cancel_keyboard(),
    ]
    for markup in markups:
        for row in markup.inline_keyboard:
            for button in row:
                assert button.style in {"primary", "success", "danger"}
                assert button.callback_data


def test_backup_button_and_scope_are_owner_only(app_settings) -> None:
    from app.admin_bot.keyboards.inline import settings_general_keyboard
    from app.admin_bot.scope_guard import scope_for_callback
    from app.services import admin_rbac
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
    owner_labels = [
        button.text
        for row in settings_general_keyboard(settings, is_owner=True).inline_keyboard
        for button in row
    ]
    normal_labels = [
        button.text
        for row in settings_general_keyboard(settings, is_owner=False).inline_keyboard
        for button in row
    ]
    assert any("Backup & Restore" in label for label in owner_labels)
    assert all("Backup & Restore" not in label for label in normal_labels)

    assert scope_for_callback("adm:backup") == "manage_admins"
    assert scope_for_callback("adm:backup:confirm") == "manage_admins"
    owner = app_settings.admin_ids[0]
    assert admin_rbac.has_scope(app_settings, settings, owner, "manage_admins")
    for user_id in (owner + 1, owner + 2):
        scoped = replace(
            settings,
            dynamic_admins={
                str(user_id): {
                    "label": "",
                    "scopes": ["support", "numbers", "withdrawals"],
                    "is_superadmin": True,
                    "added_by": owner,
                    "added_at": "",
                }
            },
        )
        assert not admin_rbac.has_scope(
            app_settings, scoped, user_id, "manage_admins"
        )
