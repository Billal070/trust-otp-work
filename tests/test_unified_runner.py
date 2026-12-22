"""Tests for the unified Phase 2 process entrypoint (app.main)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.methods import GetMe

from app import main as main_module
from app.config import Settings


class FakeSession:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class FakeBot:
    def __init__(self, *, token: str = "token", fail_get_me: Exception | None = None):
        self.token = token
        self.session = FakeSession()
        self.commands: list = []
        self.fail_get_me = fail_get_me
        self.me_calls = 0

    async def set_my_commands(self, commands) -> None:
        self.commands = list(commands)

    async def get_me(self):
        self.me_calls += 1
        if self.fail_get_me is not None:
            raise self.fail_get_me
        return SimpleNamespace(id=42, username="trust_test_bot")


class FakeDispatcher:
    def __init__(self, name: str, *, block: bool = False) -> None:
        self.name = name
        self.block = block
        self.stop_event = asyncio.Event()
        self.poll_calls: list[tuple[object, dict]] = []
        self.stop_calls = 0

    def resolve_used_update_types(self) -> list[str]:
        return ["message", "callback_query"]

    async def start_polling(self, bot, **kwargs) -> None:
        self.poll_calls.append((bot, kwargs))
        if self.block:
            await self.stop_event.wait()

    async def stop_polling(self) -> None:
        self.stop_calls += 1
        self.stop_event.set()


class FakeSessionContext:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *exc_info):
        return False


class FakeWorker:
    def __init__(self, name: str, started: list[str], **kwargs) -> None:
        self.name = name
        self.started = started
        self.kwargs = kwargs

    async def run(self) -> None:
        self.started.append(self.name)
        await asyncio.Event().wait()  # cancelled during shutdown


async def _configure_runner(monkeypatch, app_settings, *, admin_token=None):
    """Patch every external dependency of app.main.run_application."""
    started: list[str] = []
    state: dict = {
        "started": started,
        "lamix_closed": False,
        "disposed": False,
        "seeded": [],
        "workers": {},
        "user_bot": FakeBot(token=app_settings.user_bot_token),
        "admin_dp_built": 0,
        "user_dp": FakeDispatcher("user", block=True),
        "admin_dp": FakeDispatcher("admin", block=False),
    }

    def fake_create_bots(settings):
        return state["user_bot"], state.get("admin_bot")

    def fake_build_user_dp(settings):
        state["user_dp_settings"] = settings
        return state["user_dp"]

    def fake_build_admin_dp(settings):
        state["admin_dp_built"] += 1
        state["admin_dp_settings"] = settings
        return state["admin_dp"]

    class FakeLamix:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def aclose(self) -> None:
            state["lamix_closed"] = True

    def fake_number_sync(**kwargs):
        worker = FakeWorker("number_sync", started, **kwargs)
        state["workers"]["number_sync"] = worker
        return worker

    def fake_poller(**kwargs):
        worker = FakeWorker("otp_poller", started, **kwargs)
        state["workers"]["otp_poller"] = worker
        return worker

    async def fake_seed(session, settings):
        state["seeded"].append(settings)

    async def fake_ensure_panel(session, settings):
        state["panel_seeded"] = True

    async def fake_dispose() -> None:
        state["disposed"] = True

    monkeypatch.setattr(main_module, "create_bots", fake_create_bots)
    monkeypatch.setattr(main_module, "build_user_dispatcher", fake_build_user_dp)
    monkeypatch.setattr(main_module, "build_admin_dispatcher", fake_build_admin_dp)
    monkeypatch.setattr(main_module, "LamixClient", FakeLamix)
    monkeypatch.setattr(main_module, "OTPPoller", fake_poller)
    monkeypatch.setattr(main_module, "NumberSyncService", fake_number_sync)
    monkeypatch.setattr(main_module, "AsyncSessionLocal", FakeSessionContext)
    monkeypatch.setattr(main_module, "seed_default_settings", fake_seed)
    monkeypatch.setattr(main_module, "ensure_default_panel", fake_ensure_panel)

    async def fake_count_panels(session):
        return state.get("panel_count", 0)

    monkeypatch.setattr(
        main_module.panel_repo, "count_panels", fake_count_panels
    )
    monkeypatch.setattr(main_module, "dispose_engine", fake_dispose)
    return state


@pytest.mark.asyncio
async def test_create_bots_without_admin_token_warns_and_returns_user_bot_only(
    app_settings, caplog
) -> None:
    app_settings = app_settings.model_copy(update={"admin_bot_token": None})
    with caplog.at_level(logging.WARNING, logger="app.main"):
        user_bot, admin_bot = main_module.create_bots(app_settings)
    try:
        assert user_bot is not None
        assert admin_bot is None
        assert any(
            "ADMIN_BOT_TOKEN is not configured" in record.getMessage()
            for record in caplog.records
        )
        assert any(
            "user bot will continue normally" in record.getMessage()
            for record in caplog.records
        )
    finally:
        await user_bot.session.close()


@pytest.mark.asyncio
async def test_create_bots_with_blank_admin_token_disables_admin_bot(
    app_settings, caplog
) -> None:
    app_settings = app_settings.model_copy(update={"admin_bot_token": "   "})
    with caplog.at_level(logging.WARNING, logger="app.main"):
        user_bot, admin_bot = main_module.create_bots(app_settings)
    try:
        assert admin_bot is None
        assert any(
            "ADMIN_BOT_TOKEN is not configured" in record.getMessage()
            for record in caplog.records
        )
    finally:
        await user_bot.session.close()


@pytest.mark.asyncio
async def test_create_bots_with_admin_token_creates_admin_bot(app_settings) -> None:
    app_settings = app_settings.model_copy(
        update={"admin_bot_token": "222222222:AAHtest-admin-token"}
    )
    user_bot, admin_bot = main_module.create_bots(app_settings)
    try:
        assert user_bot is not None
        assert admin_bot is not None
        assert admin_bot.token != user_bot.token
    finally:
        await user_bot.session.close()
        await admin_bot.session.close()


@pytest.mark.asyncio
async def test_run_application_without_admin_token_runs_user_bot_and_workers(
    app_settings, monkeypatch, caplog
) -> None:
    app_settings = app_settings.model_copy(
        update={"admin_bot_token": None, "port": None}
    )
    state = await _configure_runner(monkeypatch, app_settings)
    # Only the user poller exists here; let it return so shutdown runs.
    state["user_dp"].block = False
    user_bot: FakeBot = state["user_bot"]

    with caplog.at_level(logging.INFO, logger="app.main"):
        await main_module.run_application(app_settings)

    # Migrations have already run in main(); default settings are seeded here.
    assert state["seeded"] == [app_settings]

    # User bot connected and started polling with admin_bot=None.
    assert user_bot.me_calls == 1
    assert [command.command for command in user_bot.commands] == ["start", "cancel"]
    assert len(state["user_dp"].poll_calls) == 1
    polled_bot, kwargs = state["user_dp"].poll_calls[0]
    assert polled_bot is user_bot
    assert kwargs["admin_bot"] is None
    assert kwargs["handle_signals"] is False
    assert kwargs["close_bot_session"] is False
    assert kwargs["allowed_updates"] == ["message", "callback_query"]

    # No admin dispatcher was built/polled.
    assert state["admin_dp_built"] == 0
    assert state["admin_dp"].poll_calls == []

    # Both shared background workers were started and then cancelled cleanly.
    assert set(state["started"]) == {"number_sync", "otp_poller"}
    assert state["workers"]["number_sync"].kwargs["interval_seconds"] == (
        app_settings.number_sync_interval_seconds
    )
    assert state["workers"]["otp_poller"].kwargs["bot"] is user_bot

    # Cleanup happened.
    assert state["lamix_closed"] is True
    assert user_bot.session.closed is True
    assert state["disposed"] is True
    messages = [record.getMessage() for record in caplog.records]
    assert any("Admin panel bot is not polling" in message for message in messages)
    assert any("Unified bot process stopped cleanly" in message for message in messages)


@pytest.mark.asyncio
async def test_run_application_prefers_multi_panel_workers_when_panels_exist(
    app_settings, monkeypatch
) -> None:
    app_settings = app_settings.model_copy(
        update={"admin_bot_token": None, "port": None}
    )
    state = await _configure_runner(monkeypatch, app_settings)
    state["panel_count"] = 1
    state["user_dp"].block = False
    started: list[str] = []

    class FakePanelWorker:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        async def run_otp_loop(self) -> None:
            started.append("multi_otp")
            await asyncio.Event().wait()

        async def run_sync_loop(self) -> None:
            started.append("multi_sync")
            await asyncio.Event().wait()

    monkeypatch.setattr(main_module, "MultiPanelWorker", FakePanelWorker)
    await main_module.run_application(app_settings)

    assert started == ["multi_otp", "multi_sync"]
    # The legacy single-Lamix workers did not run.
    assert state["started"] == []


@pytest.mark.asyncio
async def test_run_application_with_admin_token_polls_both_bots_and_shares_services(
    app_settings, monkeypatch
) -> None:
    app_settings = app_settings.model_copy(
        update={"admin_bot_token": "222222222:AAHtest-admin-token", "port": None}
    )
    state = await _configure_runner(monkeypatch, app_settings)
    state["admin_bot"] = FakeBot(token=app_settings.admin_bot_token)
    user_bot: FakeBot = state["user_bot"]
    admin_bot: FakeBot = state["admin_bot"]

    await main_module.run_application(app_settings)

    assert state["admin_dp_built"] == 1
    assert state["admin_dp_settings"] is app_settings
    assert state["user_dp_settings"] is app_settings

    assert user_bot.me_calls == 1
    assert admin_bot.me_calls == 1
    assert [command.command for command in admin_bot.commands] == [
        "start",
        "cancel",
    ]

    # User bot poller receives the admin bot for cross-bot notifications.
    assert len(state["user_dp"].poll_calls) == 1
    _, user_kwargs = state["user_dp"].poll_calls[0]
    assert user_kwargs["admin_bot"] is admin_bot
    assert user_kwargs["handle_signals"] is False

    # Admin poller receives the user bot + shared number sync service.
    assert len(state["admin_dp"].poll_calls) == 1
    polled_admin_bot, admin_kwargs = state["admin_dp"].poll_calls[0]
    assert polled_admin_bot is admin_bot
    assert admin_kwargs["user_bot"] is user_bot
    assert admin_kwargs["admin_bot"] is admin_bot
    assert admin_kwargs["number_sync"] is state["workers"]["number_sync"]
    assert admin_kwargs["handle_signals"] is False
    assert admin_kwargs["close_bot_session"] is False
    assert admin_kwargs["allowed_updates"] == ["message", "callback_query"]

    # The admin poller finished first, so the user poller was stopped cleanly.
    assert state["user_dp"].stop_calls == 1
    assert state["admin_dp"].stop_calls == 0

    # Both bot sessions and shared resources were closed.
    assert user_bot.session.closed is True
    assert admin_bot.session.closed is True
    assert state["lamix_closed"] is True
    assert state["disposed"] is True


@pytest.mark.asyncio
async def test_run_application_continues_user_bot_when_admin_token_rejected(
    app_settings, monkeypatch, caplog
) -> None:
    app_settings = app_settings.model_copy(
        update={"admin_bot_token": "222222222:bad-admin-token", "port": None}
    )
    state = await _configure_runner(monkeypatch, app_settings)
    # The user poller is the only poller; let it return so the test can await
    # run_application's shutdown path.
    state["user_dp"].block = False
    rejected = FakeBot(
        token=app_settings.admin_bot_token,
        fail_get_me=TelegramUnauthorizedError(
            method=GetMe(), message="Unauthorized"
        ),
    )
    state["admin_bot"] = rejected
    user_bot: FakeBot = state["user_bot"]

    with caplog.at_level(logging.WARNING, logger="app.main"):
        await main_module.run_application(app_settings)

    # Admin bot failed get_me -> closed, not polled; user bot continued.
    assert rejected.session.closed is True
    assert state["admin_dp"].poll_calls == []
    assert len(state["user_dp"].poll_calls) == 1
    _, user_kwargs = state["user_dp"].poll_calls[0]
    assert user_kwargs["admin_bot"] is None
    assert user_bot.session.closed is True
    assert any(
        "Admin bot could not start" in record.getMessage()
        for record in caplog.records
    )
    assert any(
        "user bot is running normally" in record.getMessage()
        for record in caplog.records
    )


def test_procfile_runs_unified_entrypoint() -> None:
    procfile = Path(__file__).resolve().parents[1] / "Procfile"
    content = procfile.read_text(encoding="utf-8").strip()
    assert content == "web: python -m app.main"


def test_env_example_documents_admin_bot_token() -> None:
    env_example = Path(__file__).resolve().parents[1] / ".env.example"
    content = env_example.read_text(encoding="utf-8")
    assert "ADMIN_BOT_TOKEN=" in content
    assert "disable admin-bot polling" in content
    # No real-looking secret should be committed.
    for line in content.splitlines():
        if line.startswith("ADMIN_BOT_TOKEN="):
            assert line.strip() == "ADMIN_BOT_TOKEN="


def test_app_settings_without_admin_token_has_none(app_settings) -> None:
    settings = Settings(
        _env_file=None,
        user_bot_token="123456789:AAHtest-token-value",
        database_url="postgresql://postgres:postgres@localhost:5432/trust_otp_test",
        lamix_api_token="test-lamix-token",
        admin_bot_token="",
        admin_ids=[111],
    )
    assert settings.admin_bot_token is None
    assert settings.user_bot_token == app_settings.user_bot_token
