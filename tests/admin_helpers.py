"""Shared helpers for Phase 2 admin-bot tests (in-memory SQLite, fake bots)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from io import BytesIO
from typing import Any

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.methods import SendMessage, SendPhoto
from aiogram.types import Chat, Document, Message, MessageEntity, PhotoSize
from aiogram.types import User as TgUser
from sqlalchemy import BigInteger
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from app.db.models import Base, BotSetting
from app.services.number_sync import SyncStatus
from tests.helpers import FakeBot


@compiles(BigInteger, "sqlite")
def _bigint_as_integer_sqlite(type_, compiler, **kw):
    """Allow BigInteger autoincrement primary keys on SQLite test DBs."""
    return "INTEGER"


@asynccontextmanager
async def sqlite_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def seed_rows(factory, *rows: Any) -> None:
    async with factory() as session:
        async with session.begin():
            for row in rows:
                session.add(row)


async def seed_settings(factory, values: dict[str, str]) -> None:
    await seed_rows(
        factory,
        *(BotSetting(key=key, value=value) for key, value in values.items()),
    )


def _tg_user(user_id: int, first_name: str = "Admin") -> TgUser:
    return TgUser(id=user_id, is_bot=False, first_name=first_name, username="admin")


class DownloadBot(FakeBot):
    """FakeBot with ``download()`` returning configured file bytes."""

    def __init__(self, files: dict[str, bytes] | None = None, **kwargs: Any):
        super().__init__(**kwargs)
        self.files = dict(files or {})

    async def download(self, file: str, destination=None, **kwargs: Any):
        return BytesIO(self.files.get(file, b""))


class BroadcastBot(FakeBot):
    """FakeBot supporting photo broadcasts and simulated bad requests."""

    def __init__(
        self,
        forbidden_chats: set[int] | None = None,
        bad_chats: set[int] | None = None,
    ):
        super().__init__(forbidden_chats=forbidden_chats)
        self.bad_chats = set(bad_chats or set())
        self.photos: list[dict[str, Any]] = []

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: Any = None,
        parse_mode: str | None = None,
    ):
        if chat_id in self.bad_chats:
            raise TelegramBadRequest(
                method=SendMessage(chat_id=chat_id, text=text),
                message="Bad Request: chat not found",
            )
        return await super().send_message(
            chat_id, text, reply_markup=reply_markup, parse_mode=parse_mode
        )

    async def send_photo(
        self,
        chat_id: int,
        photo: str,
        caption: str | None = None,
        parse_mode: str | None = None,
        reply_markup: Any = None,
    ):
        if chat_id in self.forbidden_chats:
            raise TelegramForbiddenError(
                method=SendPhoto(chat_id=chat_id, photo=photo, caption=caption),
                message="Forbidden: bot was blocked by the user",
            )
        if chat_id in self.bad_chats:
            raise TelegramBadRequest(
                method=SendPhoto(chat_id=chat_id, photo=photo, caption=caption),
                message="Bad Request: chat not found",
            )
        self.photos.append(
            {
                "chat_id": chat_id,
                "photo": photo,
                "caption": caption,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
            }
        )
        return {"message_id": 2000 + len(self.photos)}


class FakeNumberSync:
    """Stand-in for NumberSyncService used by admin handlers."""

    def __init__(
        self,
        status: SyncStatus | None = None,
        *,
        post_status: SyncStatus | None = None,
        error: Exception | None = None,
    ) -> None:
        self.status = status
        self._post_status = post_status
        self._error = error
        self.calls: list[bool] = []

    async def sync_once(self, *, force: bool = False) -> bool:
        self.calls.append(force)
        if self._error is not None:
            raise self._error
        if self._post_status is not None:
            self.status = self._post_status
        status = self.status
        return status is not None and status.last_error is None


def make_document_message(
    *,
    file_name: str = "numbers.txt",
    file_id: str = "file-1",
    file_size: int = 32,
    user_id: int = 111,
):
    sent: list[dict[str, Any]] = []

    class FakeDocumentMessage(Message):
        async def answer(self, text: str, **kwargs: Any):
            sent.append({"text": text, **kwargs})
            return None

    message = FakeDocumentMessage(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=_tg_user(user_id),
        document=Document(
            file_id=file_id,
            file_unique_id=f"uniq-{file_id}",
            file_name=file_name,
            file_size=file_size,
        ),
    )
    return message, sent


def make_photo_message(
    *,
    caption: str | None = None,
    file_id: str = "photo-1",
    user_id: int = 111,
):
    sent: list[dict[str, Any]] = []
    photos: list[dict[str, Any]] = []

    class FakePhotoMessage(Message):
        async def answer(self, text: str, **kwargs: Any):
            sent.append({"text": text, **kwargs})
            return None

        async def answer_photo(self, photo: str, caption: str | None = None, **kwargs: Any):
            photos.append({"photo": photo, "caption": caption, **kwargs})
            return None

    message = FakePhotoMessage(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=_tg_user(user_id),
        photo=[
            PhotoSize(file_id="small", file_unique_id="small-u", width=10, height=10),
            PhotoSize(file_id=file_id, file_unique_id="big-u", width=100, height=100),
        ],
        caption=caption,
    )
    return message, sent, photos


def make_formatted_message(
    text: str,
    *,
    entities: list[MessageEntity] | None = None,
    user_id: int = 111,
):
    sent: list[dict[str, Any]] = []

    class FakeFormattedMessage(Message):
        async def answer(self, content: str, **kwargs: Any):
            sent.append({"text": content, **kwargs})
            return None

    message = FakeFormattedMessage(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=_tg_user(user_id),
        text=text,
        entities=entities or [],
    )
    return message, sent
