"""Lightweight fakes for aiogram/DB objects so handlers can be tested offline."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage
from aiogram.types import CallbackQuery, Chat, Message, User as TgUser


def make_tg_user(user_id: int = 555, first_name: str = "Test") -> TgUser:
    return TgUser(id=user_id, is_bot=False, first_name=first_name, username="tester")


def make_message(
    text: str | None = None,
    *,
    user_id: int = 555,
    message_id: int = 1,
    first_name: str = "Test",
):
    sent: list[dict[str, Any]] = []

    class FakeMessage(Message):
        async def answer(self, text: str, **kwargs: Any):
            sent.append({"text": text, **kwargs})
            return None

        async def answer_rich(self, rich_message, **kwargs: Any):
            sent.append({"rich_message": rich_message, **kwargs})
            return None

    message = FakeMessage(
        message_id=message_id,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=TgUser(
            id=user_id, is_bot=False, first_name=first_name, username="tester"
        ),
        text=text,
    )
    return message, sent


def make_callback(
    data: str,
    *,
    user_id: int = 555,
    first_name: str = "Test",
    message: Message | None = None,
    bot: Any = None,
):
    answered: list[dict[str, Any]] = []

    class FakeCallback(CallbackQuery):
        async def answer(self, text: str | None = None, show_alert: bool = False):
            answered.append({"text": text, "show_alert": show_alert})
            return None

    callback = FakeCallback(
        id="cb-1",
        from_user=TgUser(
            id=user_id, is_bot=False, first_name=first_name, username="tester"
        ),
        chat_instance="chat-instance",
        data=data,
        message=message,
    )
    if bot is not None:
        callback._bot = bot
    return callback, answered


def make_editable_message(*, chat_id: int = 555):
    """A fake message that records ``edit_text`` calls (for safe_edit tests)."""
    edits: list[dict[str, Any]] = []

    class EditableMessage(Message):
        async def edit_text(self, text: str | None = None, **kwargs: Any):
            edits.append({"text": text, **kwargs})
            return self

        async def answer(self, text: str, **kwargs: Any):  # pragma: no cover
            edits.append({"text": text, "fallback": True, **kwargs})
            return None

        async def answer_rich(self, rich_message, **kwargs: Any):
            edits.append({"rich_message": rich_message, **kwargs})
            return None

    message = EditableMessage(
        message_id=10,
        date=datetime.now(timezone.utc),
        chat=Chat(id=chat_id, type="private"),
        from_user=TgUser(id=chat_id, is_bot=False, first_name="Test"),
        text="old",
    )
    return message, edits


class FakeState:
    def __init__(self, data: dict[str, Any] | None = None, state: Any = None):
        self.data: dict[str, Any] = dict(data or {})
        self.state = state
        self.cleared = 0

    async def get_data(self) -> dict[str, Any]:
        return dict(self.data)

    async def update_data(self, **kwargs: Any) -> None:
        self.data.update(kwargs)

    async def set_state(self, state: Any) -> None:
        self.state = state

    async def clear(self) -> None:
        self.data.clear()
        self.state = None
        self.cleared += 1


class FakeBot:
    def __init__(self, forbidden_chats: set[int] | None = None):
        self.sent: list[dict[str, Any]] = []
        self.forbidden_chats = set(forbidden_chats or set())

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: Any = None,
        parse_mode: str | None = None,
    ):
        if chat_id in self.forbidden_chats:
            raise TelegramForbiddenError(
                method=SendMessage(chat_id=chat_id, text=text),
                message="Forbidden: bot was blocked by the user",
            )
        self.sent.append(
            {
                "chat_id": chat_id,
                "text": text,
                "reply_markup": reply_markup,
                "parse_mode": parse_mode,
            }
        )
        return SimpleNamespace(message_id=1000 + len(self.sent))


class FakeSession:
    """Minimal AsyncSession stand-in for handler tests."""

    def __init__(
        self,
        scalar_results: list[Any] | None = None,
        get_results: dict[Any, Any] | None = None,
        scalars_results: list[list[Any]] | None = None,
    ):
        self._scalar_results = list(scalar_results or [])
        self._get_results = dict(get_results or {})
        self._scalars_results = list(scalars_results or [])
        self.commits = 0

    async def scalar(self, stmt: Any) -> Any:
        if self._scalar_results:
            return self._scalar_results.pop(0)
        return None

    async def scalars(self, stmt: Any):
        rows = self._scalars_results.pop(0) if self._scalars_results else []

        class _Result:
            def all(self):
                return list(rows)

            def first(self):
                return rows[0] if rows else None

            def one_or_none(self):
                return rows[0] if len(rows) == 1 else None

        return _Result()

    async def get(self, model: Any, key: Any) -> Any:
        return self._get_results.get((model, key), self._get_results.get(key))

    async def commit(self) -> None:
        self.commits += 1
