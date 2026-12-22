"""Tests for Lamix number/range sync and the local-database fallback."""

from __future__ import annotations

import logging

import pytest

from app.db.models import NumberStatus
from app.services import number_sync as number_sync_module
from app.services.lamix_client import (
    LamixAPIError,
    LamixAuthError,
    LamixExtendedAPIDisabledError,
    LamixRateLimitError,
)
from app.services.number_sync import NumberSyncService


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeClient:
    def __init__(self, *, ranges=None, numbers=None, error: Exception | None = None):
        self.ranges = ranges or []
        self.numbers = numbers or []
        self.error = error
        self.calls = 0
        self.sources: list[str] = []

    async def get_ranges(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.ranges

    async def get_all_numbers(self, limit: int = 500, *, source: str = "cdrs"):
        self.sources.append(source)
        if self.error is not None:
            raise self.error
        return self.numbers


class FakeScalars:
    def __init__(self, rows) -> None:
        self._rows = list(rows)

    def all(self):
        return list(self._rows)


class FakeSession:
    def __init__(self) -> None:
        self.transactions = 0
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        self.closed = True
        return False

    async def scalars(self, stmt):
        # Used by _resolve_source() -> settings_repo.get_all(); an empty
        # setting table resolves to the default "cdrs" source.
        return FakeScalars([])

    def in_transaction(self) -> bool:
        return False

    def begin(self):
        self.transactions += 1
        outer = self

        class _Txn:
            async def __aenter__(self):
                return outer

            async def __aexit__(self, *exc_info):
                return False

        return _Txn()


class FakeSessionFactory:
    def __init__(self) -> None:
        self.sessions: list[FakeSession] = []

    def __call__(self) -> FakeSession:
        session = FakeSession()
        self.sessions.append(session)
        return session


def test_build_records_maps_ranges_and_statuses() -> None:
    ranges = [
        {"id": "r1", "name": "UK Mobile", "active": True},
        {"id": "r2", "name": "US Off", "active": False},
    ]
    numbers = [
        {"number": "447700900001", "rangeId": "r1", "status": "active"},
        {"number": "447700900002", "rangeId": "r2", "status": "active"},
        {"number": "447700900003", "rangeId": "unknown", "range": "Fallback", "status": "inactive"},
        {"number": "447700900004", "rangeId": "r1", "status": "unknown"},
        {"number": "  ", "rangeId": "r1", "status": "active"},
        {"number": "447700900005", "range": "No Id", "status": "active"},
        {"number": "+44 7700 900006", "rangeId": "r1", "status": "active"},
    ]

    records = NumberSyncService._build_records(numbers, ranges)

    by_number = {record["msisdn"]: record for record in records}
    assert set(by_number) == {
        "447700900001",
        "447700900002",
        "447700900003",
        "447700900004",
        "447700900005",
        "447700900006",
    }
    assert by_number["447700900001"] == {
        "msisdn": "447700900001",
        "range_name": "UK Mobile",
        "range_id": "r1",
        "service_name": None,
        "active": True,
    }
    # Range flagged inactive by /ranges overrides an "active" number record.
    assert by_number["447700900002"]["active"] is False
    assert by_number["447700900003"]["active"] is False
    assert by_number["447700900003"]["range_name"] == "Fallback"
    assert by_number["447700900004"]["active"] is False
    assert by_number["447700900005"]["range_name"] == "No Id"
    assert by_number["447700900005"]["range_id"] is None
    assert by_number["447700900005"]["active"] is True

    assigned = NumberSyncService._build_records(
        numbers, ranges, {"UK Mobile": "Facebook"}
    )
    assigned_by_number = {record["msisdn"]: record for record in assigned}
    assert assigned_by_number["447700900001"]["service_name"] == "Facebook"
    assert assigned_by_number["447700900002"]["service_name"] is None


@pytest.mark.asyncio
async def test_sync_once_persists_records_in_one_transaction(monkeypatch) -> None:
    client = FakeClient(
        ranges=[{"id": "r1", "name": "UK Mobile", "active": True}],
        numbers=[{"number": "447700900001", "rangeId": "r1", "status": "active"}],
    )
    factory = FakeSessionFactory()
    captured: list[list[dict]] = []

    async def fake_upsert(session, records, panel_id=None):
        captured.append(list(records))
        return len(records)

    monkeypatch.setattr(number_sync_module.number_repo, "upsert_synced_numbers", fake_upsert)
    service = NumberSyncService(client=client, session_factory=factory, interval_seconds=60)

    assert await service.sync_once() is True
    assert len(captured) == 1
    assert captured[0][0]["msisdn"] == "447700900001"
    # One session resolves the dynamic source setting, the next persists.
    assert len(factory.sessions) == 2
    assert all(session.closed is True for session in factory.sessions)
    persist_session = factory.sessions[-1]
    assert persist_session.transactions == 1
    assert client.sources == ["cdrs"]


@pytest.mark.asyncio
async def test_sync_once_skips_writes_when_api_returns_no_numbers(monkeypatch) -> None:
    client = FakeClient(ranges=[], numbers=[])
    factory = FakeSessionFactory()

    async def fail_upsert(session, records):  # pragma: no cover - must not run
        raise AssertionError("upsert should not be called")

    monkeypatch.setattr(number_sync_module.number_repo, "upsert_synced_numbers", fail_upsert)
    service = NumberSyncService(client=client, session_factory=factory)

    assert await service.sync_once() is True
    assert all(session.transactions == 0 for session in factory.sessions)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["module_disabled", "extended_api_disabled"])
async def test_extended_api_disabled_logs_once_and_cools_down(
    code: str, monkeypatch, caplog
) -> None:
    error = LamixExtendedAPIDisabledError(
        "disabled", status_code=403, error_code=code
    )
    client = FakeClient(error=error)
    clock = FakeClock()
    factory = FakeSessionFactory()
    service = NumberSyncService(
        client=client,
        session_factory=factory,
        interval_seconds=900,
        extended_disabled_cooldown_seconds=3600,
        clock=clock,
    )

    with caplog.at_level(logging.WARNING, logger="app.services.number_sync"):
        assert await service.sync_once() is False
        assert await service.sync_once() is False  # paused, no client call

    assert client.calls == 1
    assert all(session.transactions == 0 for session in factory.sessions)
    warnings = [r for r in caplog.records if "Extended API is disabled" in r.getMessage()]
    assert len(warnings) == 1
    assert code in warnings[0].getMessage()

    # After the cooldown the service retries automatically.
    clock.now += 3601
    assert await service.sync_once() is False
    assert client.calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        LamixAuthError("bad token", status_code=401, error_code="invalid_token"),
        LamixRateLimitError("slow down", status_code=429, retry_after=9.0),
        LamixAPIError("server error", status_code=500, error_code="http_error"),
    ],
)
async def test_sync_once_never_raises_for_api_errors(error, monkeypatch) -> None:
    client = FakeClient(error=error)
    factory = FakeSessionFactory()
    service = NumberSyncService(client=client, session_factory=factory)

    assert await service.sync_once() is False
    assert all(session.transactions == 0 for session in factory.sessions)


@pytest.mark.asyncio
async def test_sync_once_preserves_local_data_on_db_failure(monkeypatch, caplog) -> None:
    client = FakeClient(
        ranges=[{"id": "r1", "name": "UK Mobile", "active": True}],
        numbers=[{"number": "447700900001", "rangeId": "r1", "status": "active"}],
    )
    factory = FakeSessionFactory()

    async def broken_upsert(session, records):
        raise RuntimeError("db down")

    monkeypatch.setattr(number_sync_module.number_repo, "upsert_synced_numbers", broken_upsert)
    service = NumberSyncService(client=client, session_factory=factory)

    with caplog.at_level(logging.ERROR, logger="app.services.number_sync"):
        assert await service.sync_once() is False
    assert any("Failed to persist" in record.getMessage() for record in caplog.records)


def test_number_status_constants_cover_check_constraint() -> None:
    assert (NumberStatus.AVAILABLE, NumberStatus.LOCKED, NumberStatus.INACTIVE) == (
        "available",
        "locked",
        "inactive",
    )
