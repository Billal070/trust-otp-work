"""Panel-scoped MSISDN uniqueness and per-panel health tracking."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.admin_bot.handlers.panels import _control_text
from app.db.models import Number, Panel
from app.db.repositories import number_repo, panel_repo
from app.security.sanitize import sanitize_panel_error
from tests.admin_helpers import seed_rows, sqlite_factory

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def _panel(panel_id: int, name: str) -> Panel:
    return Panel(
        id=panel_id,
        name=name,
        provider_type="lamix" if panel_id == 1 else "hadisms",
        base_url="https://panel.test",
        api_key_encrypted="encrypted",
        is_active=True,
        updated_at=NOW,
    )


def _record(msisdn: str, panel_id: int | None, range_name: str) -> dict:
    return {
        "msisdn": msisdn,
        "range_name": range_name,
        "range_id": f"r-{range_name}",
        "panel_id": panel_id,
        "active": True,
    }


@pytest.mark.asyncio
async def test_msisdn_coexists_across_panels_and_updates_in_place() -> None:
    async with sqlite_factory() as factory:
        await seed_rows(factory, _panel(1, "A"), _panel(2, "B"))
        async with factory() as session:
            await number_repo.upsert_synced_numbers(
                session, [_record("93786750488", 1, "A-only")], panel_id=1
            )
            await number_repo.upsert_synced_numbers(
                session, [_record("93786750488", 2, "B-only")], panel_id=2
            )
            await session.commit()
            rows = (
                await session.execute(
                    select(Number).order_by(Number.panel_id).execution_options(populate_existing=True)
                )
            ).scalars().all()
            assert len(rows) == 2
            assert [(row.panel_id, row.range_name) for row in rows] == [
                (1, "A-only"),
                (2, "B-only"),
            ]

            # Re-sync Panel B updates ONLY B's row.
            await number_repo.upsert_synced_numbers(
                session, [_record("93786750488", 2, "B-updated")], panel_id=2
            )
            await session.commit()
            rows = (
                await session.execute(
                    select(Number).order_by(Number.panel_id).execution_options(populate_existing=True)
                )
            ).scalars().all()
            assert [(row.panel_id, row.range_name) for row in rows] == [
                (1, "A-only"),
                (2, "B-updated"),
            ]

            # Same-panel duplicate updates in place, never duplicates.
            await number_repo.upsert_synced_numbers(
                session, [_record("93786750488", 2, "B-again")], panel_id=2
            )
            await session.commit()
            b_rows = (
                await session.execute(
                    select(Number).where(Number.panel_id == 2).execution_options(populate_existing=True)
                )
            ).scalars().all()
            assert len(b_rows) == 1
            assert b_rows[0].range_name == "B-again"

            # Legacy NULL stock is also unique per msisdn and updates in place.
            await number_repo.upsert_synced_numbers(
                session, [_record("8801711111111", None, "legacy-1")], panel_id=None
            )
            await number_repo.upsert_synced_numbers(
                session, [_record("8801711111111", None, "legacy-2")], panel_id=None
            )
            await session.commit()
            legacy = (
                await session.execute(
                    select(Number).where(Number.panel_id.is_(None)).execution_options(populate_existing=True)
                )
            ).scalars().all()
            assert len(legacy) == 1
            assert legacy[0].range_name == "legacy-2"


def test_sanitizer_and_alert_threshold_cooldown_recovery() -> None:
    secret = "super-secret-key"
    error = (
        f"Bearer {secret} PHPSESSID=abc123 sesskey=xyz "
        f"?token={secret} password=hunter2"
    )
    sanitized = sanitize_panel_error(error, secrets=(secret,))
    assert secret not in sanitized
    assert "hunter2" not in sanitized
    assert "PHPSESSID=***" in sanitized
    assert "sesskey=***" in sanitized
    assert len(sanitize_panel_error("x" * 500)) == 300

    panel = _panel(1, "A")
    panel.consecutive_failures = 0
    assert panel_repo.record_panel_failure(
        panel, error, secrets=(secret,), now=NOW
    ) is False
    assert panel.consecutive_failures == 1
    assert secret not in (panel.last_error or "")
    assert panel_repo.record_panel_failure(
        panel, error, secrets=(secret,), now=NOW
    ) is False
    assert panel.consecutive_failures == 2
    assert panel_repo.record_panel_failure(
        panel, error, secrets=(secret,), now=NOW
    ) is True
    assert panel.last_alerted_at == NOW

    # Cooldown suppresses a duplicate alert.
    assert panel_repo.record_panel_failure(
        panel, error, secrets=(secret,), now=NOW + timedelta(minutes=5)
    ) is False

    health = panel_repo.record_panel_success(
        panel, now=NOW + timedelta(minutes=6)
    )
    assert health.recovered is True
    assert panel.consecutive_failures == 0
    assert panel.last_error is None
    assert panel.last_alerted_at is None
    assert panel.last_success_at == NOW + timedelta(minutes=6)


def test_healthy_heartbeat_writes_are_throttled() -> None:
    panel = _panel(1, "A")
    panel.last_success_at = NOW - timedelta(minutes=1)
    health = panel_repo.record_panel_success(panel, now=NOW)
    assert health.wrote_success is False
    assert panel.last_success_at == NOW - timedelta(minutes=1)

    health = panel_repo.record_panel_success(
        panel, now=NOW + timedelta(minutes=6)
    )
    assert health.wrote_success is True
    assert panel.last_success_at == NOW + timedelta(minutes=6)

    panel.last_success_at = NOW + timedelta(minutes=6)
    health = panel_repo.record_panel_success(
        panel, had_activity=True, now=NOW + timedelta(minutes=7)
    )
    assert health.wrote_success is True


def test_admin_card_renders_health_ok_and_escaped_warning() -> None:
    healthy = _panel(1, "A")
    healthy.last_success_at = NOW
    text = _control_text("lamix", "Lamix", "", healthy)
    assert "Health:</b> OK" in text
    assert "2026-12-23 12:00 UTC" in text

    failing = _panel(2, "B")
    failing.consecutive_failures = 3
    failing.last_error = "<script>bad</script>"
    text = _control_text("hadisms", "HadiSMS", "http://smshadi.net", failing)
    assert "Health:</b> Warning (3 fails)" in text
    assert "&lt;script&gt;bad&lt;/script&gt;" in text
    assert "<script>bad</script>" not in text


def test_migration_revision_is_linked_and_reversible_entrypoints_exist() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    import importlib.util
    from pathlib import Path

    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    script = ScriptDirectory.from_config(config)
    revision = script.get_revision("0011_panel_msisdn_health")
    assert revision.down_revision == "0010_panels"

    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0011_panel_msisdn_health.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0011", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.upgrade)
    assert callable(module.downgrade)
