"""Multi-panel foundation: crypto, registry, bootstrap and isolation."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.models import Number, OTPLog, Panel
from app.providers.base import (
    BasePanelProvider,
    ConnectionTestResult,
    PollResult,
    ProviderNumber,
    ProviderOTP,
)
from app.providers.registry import (
    get_provider_for_panel,
    list_supported_provider_types,
    register_provider,
)
from app.security.crypto import (
    decrypt_secret,
    encrypt_secret,
    reset_key_cache,
)
from app.services.multi_panel import poll_panels_isolated
from app.services.panel_bootstrap import ensure_default_panel
from tests.admin_helpers import seed_rows, sqlite_factory

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def test_encryption_roundtrip_never_leaks_plaintext(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.security.crypto.get_settings",
        lambda: SimpleNamespace(
            panel_encryption_key="unit-test-key",
            user_bot_token="123456789:AAHtest-token-value",
        ),
    )
    reset_key_cache()
    plaintext = "lamix-super-secret-api-key"
    ciphertext = encrypt_secret(plaintext)
    assert plaintext not in ciphertext
    assert decrypt_secret(ciphertext) == plaintext
    reset_key_cache()


class _DummyProvider(BasePanelProvider):
    async def test_connection(self) -> ConnectionTestResult:
        return ConnectionTestResult(ok=True, message="ok")

    async def fetch_numbers(self) -> list[ProviderNumber]:
        return []

    async def poll_otps(self, cursor: str | None) -> PollResult:
        return PollResult(otps=[], next_cursor=cursor)

    async def close(self) -> None:
        return None


def test_registry_supports_lamix_and_plugins() -> None:
    assert "lamix" in list_supported_provider_types()
    register_provider("dummy_panel")(_DummyProvider)
    assert "dummy_panel" in list_supported_provider_types()

    panel = SimpleNamespace(
        id=7,
        name="Dummy",
        provider_type="dummy_panel",
        base_url="https://dummy.test",
        api_key_encrypted=encrypt_secret("secret-key"),
        extra_config='{"region": "BD"}',
    )
    provider = get_provider_for_panel(panel)
    assert isinstance(provider, _DummyProvider)
    assert provider._api_key == "secret-key"
    assert provider.extra_config == {"region": "BD"}


@pytest.mark.asyncio
async def test_default_panel_seed_and_backfill(app_settings) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            Number(
                id=1,
                msisdn="8801711111111",
                range_name="BD Robi",
                range_id="r1",
                status="available",
            ),
            OTPLog(
                msisdn="8801711111111",
                cli="Facebook",
                content="code",
                api_time=NOW,
                api_status="cleared",
            ),
        )
        async with factory() as session:
            panel = await ensure_default_panel(session, app_settings)
            assert panel.name == "Lamix"
            assert panel.provider_type == "lamix"
            assert panel.is_active is True
            assert app_settings.lamix_api_token not in panel.api_key_encrypted
            assert decrypt_secret(panel.api_key_encrypted) == (
                app_settings.lamix_api_token
            )

            number = await session.get(Number, 1)
            log = await session.get(OTPLog, 1)
            assert number.panel_id == panel.id
            assert log.panel_id == panel.id

            same = await ensure_default_panel(session, app_settings)
            assert same.id == panel.id
            assert len((await session.scalars(select(Panel))).all()) == 1


@pytest.mark.asyncio
async def test_default_panel_backfill_is_conflict_safe(
    app_settings,
) -> None:
    async with sqlite_factory() as factory:
        await seed_rows(
            factory,
            Panel(
                id=1,
                name="Lamix",
                provider_type="lamix",
                base_url="https://panel.test",
                api_key_encrypted="encrypted",
                is_active=True,
            ),
            Number(
                id=1,
                panel_id=1,
                msisdn="213553800298",
                range_name="Owned",
                range_id="owned",
                status="available",
            ),
            Number(
                id=2,
                panel_id=None,
                msisdn="213553800298",
                range_name="Collision",
                range_id="collision",
                status="available",
            ),
            Number(
                id=3,
                panel_id=None,
                msisdn="213553800299",
                range_name="Legacy",
                range_id="legacy",
                status="available",
            ),
            Number(
                id=4,
                panel_id=None,
                msisdn="213553800300",
                range_name="Detached",
                range_id="detached",
                status="inactive",
            ),
        )
        async with factory() as session:
            panel = await ensure_default_panel(session, app_settings)
            assert panel.id == 1
            assert (await session.get(Number, 1)).panel_id == 1
            # Collision and detached inactive rows stay untouched.
            assert (await session.get(Number, 2)).panel_id is None
            assert (await session.get(Number, 4)).panel_id is None
            # Safe non-colliding legacy row is backfilled.
            assert (await session.get(Number, 3)).panel_id == 1


class _FailingProvider(_DummyProvider):
    async def poll_otps(self, cursor: str | None) -> PollResult:
        raise RuntimeError("network down")


class _WorkingProvider(_DummyProvider):
    async def poll_otps(self, cursor: str | None) -> PollResult:
        return PollResult(
            otps=[
                ProviderOTP(
                    phone_number="8801711111111",
                    sms_text="123456 is your code",
                    otp_code="123456",
                    sender="Facebook",
                    received_at=NOW,
                    external_id="ext-1",
                )
            ],
            next_cursor="cursor-b",
        )


@pytest.mark.asyncio
async def test_isolated_polling_keeps_other_panels_alive(caplog) -> None:
    panel_a = SimpleNamespace(id=1, name="Panel A", poll_cursor="old-a")
    panel_b = SimpleNamespace(id=2, name="Panel B", poll_cursor=None)
    processed: list[tuple] = []

    async def on_otp(panel, otp):
        processed.append((panel.id, otp.external_id))

    with caplog.at_level(logging.ERROR):
        cursors = await poll_panels_isolated(
            [panel_a, panel_b],
            {
                1: _FailingProvider(
                    panel_id=1, name="Panel A", base_url="x", api_key="k"
                ),
                2: _WorkingProvider(
                    panel_id=2, name="Panel B", base_url="x", api_key="k"
                ),
            },
            on_otp,
        )
    assert processed == [(2, "ext-1")]
    assert panel_a.poll_cursor == "old-a"
    assert panel_b.poll_cursor == "cursor-b"
    assert cursors == {1: "old-a", 2: "cursor-b"}
    assert "panel_id=1" in caplog.text
    assert "Panel A" in caplog.text
