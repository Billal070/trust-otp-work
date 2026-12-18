"""Admin notifications and AccessMiddleware behaviour tests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage
from aiogram.types import InlineKeyboardMarkup, User as TgUser

from app.db.models import User
from app.user_bot import notifications
from app.user_bot.middlewares import access as access_module
from app.user_bot.middlewares.access import AccessMiddleware
from app.user_bot.states import SupportStates
from tests.helpers import FakeSession, make_callback, make_message


# ─────────────────────────────────────────────────────────────────────────────
# Notifications
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_send_admin_message_delivers_to_unique_admins() -> None:
    from tests.helpers import FakeBot

    bot = FakeBot()
    markup = InlineKeyboardMarkup(inline_keyboard=[])
    delivered = await notifications.send_admin_message(
        bot, [111, 222, 111], "<b>Alert</b>", markup
    )
    assert [d[0] for d in delivered] == [111, 222]
    assert [m["chat_id"] for m in bot.sent] == [111, 222]
    assert all(m["parse_mode"] == "HTML" for m in bot.sent)
    assert all(m["text"] == "<b>Alert</b>" for m in bot.sent)
    assert all(m["reply_markup"] is markup for m in bot.sent)


@pytest.mark.asyncio
async def test_send_admin_message_empty_admin_list_never_raises() -> None:
    from tests.helpers import FakeBot

    bot = FakeBot()
    assert await notifications.send_admin_message(bot, [], "hello") == []
    assert bot.sent == []


@pytest.mark.asyncio
async def test_send_admin_message_skips_blocked_admin_and_continues() -> None:
    from tests.helpers import FakeBot

    bot = FakeBot(forbidden_chats={222})
    delivered = await notifications.send_admin_message(bot, [111, 222, 333], "hi")
    assert [d[0] for d in delivered] == [111, 333]
    assert [m["chat_id"] for m in bot.sent] == [111, 333]


@pytest.mark.asyncio
async def test_send_admin_message_retries_after_flood_limit(monkeypatch) -> None:
    attempts: list[int] = []
    sleeps: list[float] = []

    class FloodBot:
        async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
            attempts.append(chat_id)
            if len(attempts) == 1:
                raise TelegramRetryAfter(
                    method=SendMessage(chat_id=chat_id, text=text),
                    message="Too Many Requests",
                    retry_after=2,
                )
            return SimpleNamespace(message_id=77)

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(notifications.asyncio, "sleep", fake_sleep)
    delivered = await notifications.send_admin_message(FloodBot(), [111], "hi")
    assert delivered == [(111, 77)]
    assert attempts == [111, 111]
    assert sleeps == [2.5]


@pytest.mark.asyncio
async def test_notify_admins_withdraw_uses_admin_card(monkeypatch) -> None:
    from tests.helpers import FakeBot

    captured: list[dict] = []

    async def fake_send(bot, admin_ids, text, reply_markup=None):
        captured.append({"admin_ids": admin_ids, "text": text, "markup": reply_markup})
        return [(111, 1)]

    monkeypatch.setattr(notifications, "send_admin_message", fake_send)
    request = SimpleNamespace(
        id=3,
        user_id=555,
        method="Nagad",
        account_info="01712345678",
        amount_bdt="50.00",
        created_at=None,
    )
    user = SimpleNamespace(telegram_id=555, username="u", full_name="User")
    delivered = await notifications.notify_admins_withdraw(
        FakeBot(), (111,), request, user
    )
    assert delivered == [(111, 1)]
    assert captured[0]["admin_ids"] == (111,)
    assert "New Withdraw Request #3" in captured[0]["text"]
    assert "Nagad" in captured[0]["text"]


# ─────────────────────────────────────────────────────────────────────────────
# AccessMiddleware
# ─────────────────────────────────────────────────────────────────────────────
class MiddlewareSession(FakeSession):
    def __init__(self) -> None:
        super().__init__()
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        self.closed = True
        return False


class SessionFactory:
    def __init__(self) -> None:
        self.sessions: list[MiddlewareSession] = []

    def __call__(self) -> MiddlewareSession:
        session = MiddlewareSession()
        self.sessions.append(session)
        return session


def _patch_middleware_deps(monkeypatch, *, user, settings):
    factory = SessionFactory()
    calls: list[dict] = []

    async def fake_get_or_create(session, **kwargs):
        calls.append(kwargs)
        return user

    async def fake_load_settings(session, app_settings):
        return settings

    monkeypatch.setattr(access_module, "AsyncSessionLocal", factory)
    monkeypatch.setattr(access_module.user_repo, "get_or_create", fake_get_or_create)
    monkeypatch.setattr(access_module, "load_settings", fake_load_settings)
    return factory, calls


@pytest.mark.asyncio
async def test_middleware_injects_dependencies_and_commits_session(
    monkeypatch, app_settings, bot_settings
) -> None:
    user = SimpleNamespace(telegram_id=555, is_banned=False)
    settings = bot_settings
    factory, calls = _patch_middleware_deps(monkeypatch, user=user, settings=settings)
    middleware = AccessMiddleware(app_settings)
    message, sent = make_message("hello", user_id=555)
    captured: dict = {}

    async def handler(event, data):
        captured.update(data)
        return "handled"

    result = await middleware(handler, message, {"event_from_user": message.from_user})

    assert result == "handled"
    assert sent == []
    assert calls[0]["telegram_id"] == 555
    assert calls[0]["username"] == "tester"
    assert captured["user"] is user
    assert captured["settings"] is settings
    assert isinstance(captured["session"], MiddlewareSession)
    assert captured["session"].closed is True
    assert captured["session"].commits >= 1


@pytest.mark.asyncio
async def test_middleware_blocks_banned_user(monkeypatch, app_settings, bot_settings) -> None:
    user = SimpleNamespace(telegram_id=555, is_banned=True)
    factory, _ = _patch_middleware_deps(monkeypatch, user=user, settings=bot_settings)
    middleware = AccessMiddleware(app_settings)
    message, sent = make_message("hello")
    called = False

    async def handler(event, data):  # pragma: no cover - must not run
        nonlocal called
        called = True

    result = await middleware(handler, message, {})
    assert result is None
    assert called is False
    assert len(sent) == 1
    assert "banned" in sent[0]["text"].lower()
    assert sent[0].get("reply_markup") is None
    assert sent[0]["parse_mode"] == "HTML"
    assert factory.sessions[0].closed is True


@pytest.mark.asyncio
async def test_middleware_blocks_callback_from_banned_user(
    monkeypatch, app_settings, bot_settings
) -> None:
    user = SimpleNamespace(telegram_id=555, is_banned=True)
    _patch_middleware_deps(monkeypatch, user=user, settings=bot_settings)
    middleware = AccessMiddleware(app_settings)
    callback, answered = make_callback("svc:list")

    async def handler(event, data):  # pragma: no cover - must not run
        raise AssertionError("handler must not run")

    assert await middleware(handler, callback, {}) is None
    assert answered[0]["show_alert"] is True
    assert "banned" in answered[0]["text"].lower()


@pytest.mark.asyncio
async def test_middleware_maintenance_blocks_non_admin_but_allows_admin(
    monkeypatch, app_settings, bot_settings
) -> None:
    from dataclasses import replace

    maintenance = replace(bot_settings, maintenance_mode=True)
    middleware = AccessMiddleware(app_settings)

    # Non-admin user 555 is blocked.
    user = SimpleNamespace(telegram_id=555, is_banned=False)
    _patch_middleware_deps(monkeypatch, user=user, settings=maintenance)
    message, sent = make_message("hello", user_id=555)
    ran = False

    async def handler(event, data):  # pragma: no cover - must not run
        global ran
        ran = True
        return "nope"

    assert await middleware(handler, message, {}) is None
    assert ran is False
    assert "Maintenance" in sent[0]["text"]

    # Admin user 111 bypasses maintenance.
    admin = SimpleNamespace(telegram_id=111, is_banned=False)
    _patch_middleware_deps(monkeypatch, user=admin, settings=maintenance)
    admin_message, admin_sent = make_message("hello", user_id=111)

    async def ok_handler(event, data):
        return "ok"

    assert await middleware(ok_handler, admin_message, {}) == "ok"
    assert admin_sent == []


@pytest.mark.asyncio
async def test_middleware_skips_bot_senders(monkeypatch, app_settings, bot_settings) -> None:
    user = SimpleNamespace(telegram_id=555, is_banned=False)
    factory, calls = _patch_middleware_deps(monkeypatch, user=user, settings=bot_settings)
    middleware = AccessMiddleware(app_settings)
    message, sent = make_message("hello")
    bot_message = message.model_copy(
        update={"from_user": TgUser(id=999, is_bot=True, first_name="Helper")}
    )

    async def handler(event, data):  # pragma: no cover - must not run
        raise AssertionError("bot updates must be ignored")

    assert await middleware(handler, bot_message, {}) is None
    assert factory.sessions == []
    assert calls == []
    assert sent == []


def test_access_middleware_constants_use_expected_guard_text() -> None:
    assert "banned" in access_module.BANNED_TEXT.lower()
    assert "Maintenance" in access_module.MAINTENANCE_TEXT
    assert SupportStates.waiting_message is not None
    assert User.__tablename__ == "users"
